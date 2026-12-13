#include "prometheus/inference.hpp"
#include "prometheus/config.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstring>
#include <fstream>
#include <sstream>

#ifdef _WIN32
#include <windows.h>
#endif

namespace prometheus {

static double gb_from_bytes(unsigned long long bytes) {
    return std::round((static_cast<double>(bytes) / (1024.0 * 1024.0 * 1024.0)) * 100.0) / 100.0;
}

static std::string run_hidden_probe(const std::string& cmd) {
#ifdef _WIN32
    SECURITY_ATTRIBUTES sa{sizeof(SECURITY_ATTRIBUTES), nullptr, TRUE};
    HANDLE r = nullptr, w = nullptr;
    if (!CreatePipe(&r, &w, &sa, 0)) return {};
    SetHandleInformation(r, HANDLE_FLAG_INHERIT, 0);
    STARTUPINFOA si{};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
    si.wShowWindow = SW_HIDE;
    si.hStdOutput = w;
    si.hStdError = w;
    PROCESS_INFORMATION pi{};
    std::vector<char> mutable_cmd(cmd.begin(), cmd.end());
    mutable_cmd.push_back('\0');
    BOOL ok = CreateProcessA(nullptr, mutable_cmd.data(), nullptr, nullptr, TRUE, CREATE_NO_WINDOW, nullptr, nullptr, &si, &pi);
    CloseHandle(w);
    if (!ok) {
        CloseHandle(r);
        return {};
    }
    WaitForSingleObject(pi.hProcess, 4000);
    std::string out;
    std::array<char, 4096> buf{};
    DWORD got = 0;
    while (ReadFile(r, buf.data(), static_cast<DWORD>(buf.size()), &got, nullptr) && got > 0) {
        if (out.size() < 65536) out.append(buf.data(), got);
    }
    CloseHandle(r);
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return out;
#else
    (void)cmd;
    return {};
#endif
}

InferenceEngine& InferenceEngine::instance() {
    static InferenceEngine eng;
    return eng;
}

HardwareSnapshot InferenceEngine::detect_hardware(bool force) {
    {
        std::scoped_lock lock(mu_);
        if (!force && hw_cache_ && (unix_now_sec() - hw_cache_at_) < 300.0) {
            return *hw_cache_;
        }
    }

    HardwareSnapshot hw;
#ifdef _WIN32
    hw.os = "Windows";
#if defined(_M_ARM64) || defined(__aarch64__)
    hw.arch = "ARM64";
#else
    hw.arch = "AMD64";
#endif
    MEMORYSTATUSEX st{};
    st.dwLength = sizeof(st);
    if (GlobalMemoryStatusEx(&st)) {
        hw.system_ram_gb = gb_from_bytes(st.ullTotalPhys);
        hw.free_ram_gb = gb_from_bytes(st.ullAvailPhys);
    }
#elif defined(__APPLE__)
    hw.os = "macOS";
    hw.arch = "arm64";
#else
    hw.os = "Linux";
    hw.arch = "x86_64";
#endif

    // Check NVIDIA discrete GPUs via nvidia-smi.
    auto nv = run_hidden_probe("nvidia-smi --query-gpu=name,memory.total --format=csv,noheader,nounits");
    if (!nv.empty() && nv.find("not recognized") == std::string::npos && nv.find("failed") == std::string::npos) {
        std::istringstream iss(nv);
        std::string line;
        while (std::getline(iss, line)) {
            auto comma = line.find(',');
            if (comma == std::string::npos) continue;
            std::string name = line.substr(0, comma);
            std::string mem_s = line.substr(comma + 1);
            try {
                double mib = std::stod(mem_s);
                hw.devices.push_back({"gpu", "nvidia", name, std::round((mib / 1024.0) * 100.0) / 100.0, false, "nvidia-smi"});
            } catch (...) {}
        }
    }

#if defined(_WIN32) && (defined(_M_ARM64) || defined(__aarch64__))
    // Snapdragon Windows ARM64 systems carry Qualcomm Hexagon NPU + Adreno unified graphics.
    hw.devices.push_back({"npu", "qualcomm", "Qualcomm Hexagon NPU", 0.0, true, "arm64-platform"});
    hw.devices.push_back({"gpu", "qualcomm", "Qualcomm Adreno GPU", 0.0, true, "arm64-platform"});
#endif

    for (const auto& d : hw.devices) {
        if (d.kind == "gpu") hw.has_gpu = true;
        if (d.kind == "npu") hw.has_npu = true;
        if (d.kind == "tpu") hw.has_tpu = true;
    }

    double dedicated = 0.0;
    for (const auto& d : hw.devices) {
        if (d.kind == "gpu" && !d.memory_shared && d.memory_gb > dedicated) dedicated = d.memory_gb;
    }
    if (dedicated > 0.0) {
        hw.usable_memory_gb = dedicated;
        hw.usable_from = "dedicated_gpu";
        hw.recommended_runtime = "win-cuda-12.4-x64";
    } else if (hw.system_ram_gb > 0.0) {
        if (hw.system_ram_gb >= 64.0) hw.usable_memory_gb = std::min(hw.system_ram_gb * 0.30, 24.0);
        else if (hw.system_ram_gb >= 48.0) hw.usable_memory_gb = std::min(hw.system_ram_gb * 0.30, 14.0);
        else hw.usable_memory_gb = std::min(hw.system_ram_gb * 0.28, 8.5);
        hw.usable_from = "unified_or_system_ram";
        hw.recommended_runtime = (hw.arch == "ARM64") ? "win-cpu-arm64" : "win-cpu-x64";
    }

    {
        std::scoped_lock lock(mu_);
        hw_cache_ = hw;
        hw_cache_at_ = unix_now_sec();
    }
    return hw;
}

nlohmann::json InferenceEngine::hardware_json(bool force) {
    auto hw = detect_hardware(force);
    nlohmann::json devs = nlohmann::json::array();
    for (const auto& d : hw.devices) {
        devs.push_back({
            {"kind", d.kind},
            {"vendor", d.vendor},
            {"name", d.name},
            {"memory_gb", d.memory_gb > 0 ? nlohmann::json(d.memory_gb) : nlohmann::json(nullptr)},
            {"memory_shared", d.memory_shared},
            {"source", d.source},
        });
    }
    return {
        {"os", hw.os},
        {"arch", hw.arch},
        {"system_ram_gb", hw.system_ram_gb},
        {"free_ram_gb", hw.free_ram_gb},
        {"usable_memory_gb", hw.usable_memory_gb},
        {"usable_from", hw.usable_from},
        {"devices", devs},
        {"has_gpu", hw.has_gpu},
        {"has_npu", hw.has_npu},
        {"has_tpu", hw.has_tpu},
        {"accelerator_count", hw.devices.size()},
        {"recommended_runtime", hw.recommended_runtime},
        {"probe", "ready"},
    };
}

// Little-endian binary reader helpers for GGUF v2/v3 headers.
template <typename T>
static bool read_le(const std::vector<unsigned char>& buf, std::size_t& cur, T& out) {
    if (cur + sizeof(T) > buf.size()) return false;
    std::memcpy(&out, buf.data() + cur, sizeof(T));
    cur += sizeof(T);
    return true;
}

static bool skip_gguf_val(const std::vector<unsigned char>& buf, std::size_t& cur, uint32_t vtype, int depth = 0) {
    if (depth > 4) return false;
    static const std::array<int, 13> kScalarSizes = {1, 1, 2, 2, 4, 4, 4, 1, -1, -1, 8, 8, 8};
    if (vtype == 8) {
        uint64_t len = 0;
        if (!read_le(buf, cur, len) || len > 8'000'000 || cur + len > buf.size()) return false;
        cur += static_cast<std::size_t>(len);
        return true;
    }
    if (vtype == 9) {
        uint32_t elem = 0;
        uint64_t cnt = 0;
        if (!read_le(buf, cur, elem) || !read_le(buf, cur, cnt) || cnt > 2'000'000) return false;
        for (uint64_t i = 0; i < cnt; ++i) {
            if (!skip_gguf_val(buf, cur, elem, depth + 1)) return false;
        }
        return true;
    }
    if (vtype < kScalarSizes.size() && kScalarSizes[vtype] > 0) {
        if (cur + static_cast<std::size_t>(kScalarSizes[vtype]) > buf.size()) return false;
        cur += static_cast<std::size_t>(kScalarSizes[vtype]);
        return true;
    }
    return false;
}

GgufHint InferenceEngine::read_gguf_hint(const std::string& path) {
    GgufHint hint;
    std::ifstream ifs(path, std::ios::binary);
    if (!ifs) return hint;
    std::vector<unsigned char> buf(4 * 1024 * 1024);
    ifs.read(reinterpret_cast<char*>(buf.data()), static_cast<std::streamsize>(buf.size()));
    buf.resize(static_cast<std::size_t>(ifs.gcount()));
    if (buf.size() < 24 || std::memcmp(buf.data(), "GGUF", 4) != 0) return hint;

    std::size_t cur = 4;
    uint32_t version = 0;
    uint64_t tensor_count = 0, kv_count = 0;
    if (!read_le(buf, cur, version) || (version != 2 && version != 3)) return hint;
    if (!read_le(buf, cur, tensor_count) || !read_le(buf, cur, kv_count) || kv_count > 100'000) return hint;

    hint.valid = true;
    for (uint64_t i = 0; i < kv_count && cur < buf.size(); ++i) {
        uint64_t klen = 0;
        if (!read_le(buf, cur, klen) || klen > 512 || cur + klen + 4 > buf.size()) break;
        std::string key(reinterpret_cast<const char*>(buf.data() + cur), static_cast<std::size_t>(klen));
        cur += static_cast<std::size_t>(klen);
        uint32_t vtype = 0;
        if (!read_le(buf, cur, vtype)) break;

        int64_t scalar = -1;
        if (vtype == 4) { uint32_t v = 0; if (!read_le(buf, cur, v)) break; scalar = v; }
        else if (vtype == 5) { int32_t v = 0; if (!read_le(buf, cur, v)) break; scalar = v; }
        else if (vtype == 10) { uint64_t v = 0; if (!read_le(buf, cur, v)) break; scalar = static_cast<int64_t>(v); }
        else if (vtype == 11) { int64_t v = 0; if (!read_le(buf, cur, v)) break; scalar = v; }
        else { if (!skip_gguf_val(buf, cur, vtype)) break; }

        if (scalar > 0) {
            auto ends = [&](std::string_view suf) {
                return key == suf || (key.size() > suf.size() + 1 && key[key.size() - suf.size() - 1] == '.' && key.ends_with(suf));
            };
            if (ends("block_count")) hint.block_count = static_cast<int>(scalar);
            else if (ends("attention.head_count_kv")) hint.head_count_kv = static_cast<int>(scalar);
            else if (ends("attention.head_count")) hint.head_count = static_cast<int>(scalar);
            else if (ends("attention.key_length")) hint.key_length = static_cast<int>(scalar);
            else if (ends("embedding_length")) hint.embedding_length = static_cast<int>(scalar);
            else if (ends("expert_count")) hint.expert_count = static_cast<int>(scalar);
        }
    }
    return hint;
}

InferenceBudget InferenceEngine::plan_inference_budget(const HardwareSnapshot& hw, const nlohmann::json& dev_overrides) const {
    InferenceBudget b;
    b.ram_mb = static_cast<int>(std::round(hw.system_ram_gb * 1024.0));
    if (b.ram_mb <= 0) {
        b.reliable = false;
        b.context_tokens = 2048;
        b.notes = "System RAM unavailable; conservative CPU fallback.";
        return b;
    }
    b.headroom_mb = std::max(2048, std::min(8192, b.ram_mb / 4));

    // Check discrete NVIDIA GPU
    for (const auto& d : hw.devices) {
        if (d.kind == "gpu" && d.vendor == "nvidia" && !d.memory_shared && d.memory_gb > 0) {
            b.device = "cuda";
            b.runtime = "llama.cpp-cuda";
            b.vram_mb = static_cast<int>(std::round(d.memory_gb * 1024.0));
            b.profile = (b.vram_mb >= 16384 && b.ram_mb >= 32768) ? "high_memory_gpu" : "discrete_gpu";
            b.kv_cache = (b.vram_mb < 16384) ? "k8v4" : "q8_0";
            b.context_tokens = (b.vram_mb >= 16384) ? 16384 : 8192;
            b.max_concurrent_local_slots = (b.profile == "high_memory_gpu" && b.ram_mb >= 49152) ? 2 : 1;
            b.offload = "all";
            b.reference_gb = (b.vram_mb >= 20480) ? 9.0 : (b.vram_mb >= 10240 ? 4.9 : 2.5);
            b.notes = "NVIDIA CUDA verified. Unified budgeter active.";
            break;
        }
    }

    if (b.device == "cpu") {
        b.profile = "cpu_only";
        b.kv_cache = "q8_0";
        b.context_tokens = (b.ram_mb >= 57344) ? 16384 : (b.ram_mb >= 24576 ? 8192 : 4096);
        b.reference_gb = (b.ram_mb >= 57344) ? 9.0 : (b.ram_mb >= 24576 ? 4.9 : 2.5);
        b.notes = hw.has_npu
            ? "Unified CPU plan (Qualcomm/Intel NPU available via GenieX/OpenVINO specialist recipes)."
            : "Unified CPU plan with q8_0 KV cache and mmap weights.";
    }

    // Apply Developer Mode overrides only if provided.
    if (dev_overrides.is_object()) {
        std::string kv = dev_overrides.value("kv_cache_override", "auto");
        if (kv == "f16" || kv == "q8_0" || kv == "k8v4" || kv == "fp8") b.kv_cache = kv;
        std::string pref = dev_overrides.value("preferred_accelerator", "auto");
        if (pref != "auto" && !pref.empty()) b.device = pref;
    }
    return b;
}

nlohmann::json InferenceEngine::plan_moe_offload(int layers, int experts, double memory_gb, bool speculative_draft) const {
    if (experts <= 1) return {{"moe", false}};
    const int layer_count = layers > 0 ? layers : 32;
    nlohmann::json out = {{"moe", true}, {"moe_experts", experts}, {"gpu_layers", 99}};
    if (memory_gb < 8.0) {
        out["cpu_moe"] = true;
        out["n_cpu_moe"] = 0;
        out["gpu_layers"] = std::max(8, layer_count / 4);
        out["moe_note"] = "Extreme VRAM pressure: --cpu-moe keeps all experts in RAM.";
    } else if (memory_gb < 12.0) {
        out["n_cpu_moe"] = std::max(2, layer_count / 2);
        out["moe_note"] = "Tight VRAM: partial expert offload (--n-cpu-moe).";
    } else if (memory_gb < 24.0) {
        out["n_cpu_moe"] = std::max(1, layer_count / 4);
        out["moe_note"] = "Medium VRAM: partial expert offload (--n-cpu-moe).";
    } else {
        out["n_cpu_moe"] = 0;
        out["moe_note"] = "Roomy VRAM: all MoE experts on GPU (-ngl 99).";
    }
    if (speculative_draft && memory_gb < 24.0) {
        out["spec_draft_n_cpu_moe"] = std::max(1, layer_count / 2);
    }
    return out;
}

nlohmann::json InferenceEngine::plan_local_launch(const InferenceBudget& budget, double model_gb, const std::string& model_path) const {
    GgufHint hint;
    if (!model_path.empty() && model_path.ends_with(".gguf")) {
        hint = read_gguf_hint(model_path);
    }
    const double mem_gb = budget.vram_mb > 0 ? (budget.vram_mb / 1024.0) : (budget.ram_mb / 1024.0);
    auto moe = plan_moe_offload(hint.block_count, hint.expert_count, mem_gb, false);
    int ngl = (budget.device == "cpu" || budget.device == "npu") ? 0 : 99;
    if (moe.value("moe", false) && budget.vram_mb > 0 && budget.vram_mb < 24576) {
        ngl = moe.value("gpu_layers", 0);
    }
    return {
        {"n_ctx", budget.context_tokens},
        {"ngl", ngl},
        {"n_parallel", budget.max_concurrent_local_slots},
        {"kv_cache", budget.kv_cache},
        {"device", budget.device},
        {"runtime", budget.runtime},
        {"model_gb", model_gb},
        {"gguf_hint", {
            {"valid", hint.valid},
            {"block_count", hint.block_count},
            {"head_count_kv", hint.head_count_kv},
            {"expert_count", hint.expert_count},
        }},
        {"moe_offload", moe},
    };
}

nlohmann::json InferenceEngine::quantization_matrix() const {
    return {
        {"backends", {
            {
                {"id", "gguf"}, {"name", "GGUF / llama.cpp"}, {"output_format", "gguf"},
                {"bits", {2, 3, 4, 5, 6, 8}},
                {"targets", {"cpu", "nvidia_gpu", "amd_gpu", "intel_gpu", "apple_gpu"}},
                {"engines", {"llamacpp"}},
            },
            {
                {"id", "openvino"}, {"name", "OpenVINO IR"}, {"output_format", "openvino_ir"},
                {"bits", {4, 8}},
                {"targets", {"cpu", "intel_gpu", "intel_npu"}},
                {"engines", {"openvino"}},
            },
            {
                {"id", "onnx"}, {"name", "ONNX Runtime / QNN HTP"}, {"output_format", "onnx"},
                {"bits", {8}},
                {"targets", {"cpu", "qualcomm_npu"}},
                {"engines", {"onnxruntime", "geniex"}},
            },
            {
                {"id", "awq"}, {"name", "AWQ 4-bit"}, {"output_format", "safetensors"},
                {"bits", {4}},
                {"targets", {"nvidia_gpu"}},
                {"engines", {"vllm", "tensorrt_llm", "tgi"}},
            },
        }},
        {"gguf_quant_types", {"Q2_K", "Q3_K_M", "Q4_K_M", "Q5_K_M", "Q6_K", "Q8_0", "IQ3_M", "IQ4_XS"}},
    };
}

nlohmann::json InferenceEngine::accelerator_plan(bool force_probe) {
    auto hw = detect_hardware(force_probe);
    nlohmann::json candidates = nlohmann::json::array();
    nlohmann::json order = nlohmann::json::array();

    if (hw.has_npu) {
        candidates.push_back({{"id", "qnn-npu"}, {"label", "Qualcomm Hexagon NPU (GenieX / QNN HTP)"}, {"kind", "npu"}, {"engine", "geniex"}, {"available", true}});
        order.push_back("qnn-npu");
    }
    for (const auto& d : hw.devices) {
        if (d.kind == "gpu" && d.vendor == "nvidia") {
            candidates.push_back({{"id", "cuda"}, {"label", "NVIDIA GPU (llama.cpp CUDA / vLLM)"}, {"kind", "gpu"}, {"engine", "llama_server"}, {"available", true}});
            order.push_back("cuda");
        }
    }
    candidates.push_back({{"id", "cpu"}, {"label", "CPU (llama.cpp " + hw.arch + ")"}, {"kind", "cpu"}, {"engine", "llama_server"}, {"available", true}});
    order.push_back("cpu");

    return {
        {"candidates", candidates},
        {"order", order},
        {"chosen", order.empty() ? "cpu" : order[0].get<std::string>()},
        {"hardware", hardware_json(false)},
    };
}

nlohmann::json InferenceEngine::catalog_status() {
    auto hw = detect_hardware(false);
    auto cfg = ConfigStore::instance().to_json();
    auto budget = plan_inference_budget(hw, cfg["dev"]);

    nlohmann::json catalog = nlohmann::json::array({
        {{"id", "smollm2-360m-q8"}, {"name", "SmolLM2 360M Instruct (Q8)"}, {"params", "360M"}, {"quant", "Q8_0"}, {"size_gb", 0.4}, {"min_vram_gb", 1.0}, {"repo_id", "HuggingFaceTB/SmolLM2-360M-Instruct-GGUF"}},
        {{"id", "llama32-1b-q4"}, {"name", "Llama 3.2 1B Instruct (Q4)"}, {"params", "1B"}, {"quant", "Q4_K_M"}, {"size_gb", 0.8}, {"min_vram_gb", 1.8}, {"repo_id", "bartowski/Llama-3.2-1B-Instruct-GGUF"}},
        {{"id", "qwen25-3b-q4"}, {"name", "Qwen2.5 3B Instruct (Q4)"}, {"params", "3B"}, {"quant", "Q4_K_M"}, {"size_gb", 2.0}, {"min_vram_gb", 3.6}, {"repo_id", "bartowski/Qwen2.5-3B-Instruct-GGUF"}},
        {{"id", "qwen25-7b-q4"}, {"name", "Qwen2.5 7B Instruct (Q4)"}, {"params", "7B"}, {"quant", "Q4_K_M"}, {"size_gb", 4.7}, {"min_vram_gb", 6.5}, {"repo_id", "bartowski/Qwen2.5-7B-Instruct-GGUF"}},
        {{"id", "llama31-8b-q4"}, {"name", "Llama 3.1 8B Instruct (Q4)"}, {"params", "8B"}, {"quant", "Q4_K_M"}, {"size_gb", 4.9}, {"min_vram_gb", 7.5}, {"repo_id", "bartowski/Meta-Llama-3.1-8B-Instruct-GGUF"}},
        {{"id", "qwen3-4b-qairt"}, {"name", "Qwen3 4B Instruct (Hexagon NPU)"}, {"params", "4B"}, {"quant", "qairt"}, {"size_gb", 2.5}, {"min_vram_gb", 4.0}, {"engine", "geniex"}, {"repo_id", "ai-hub-models/Qwen3-4B-Instruct-2507"}},
    });

    for (auto& item : catalog) {
        const double sz = item.value("size_gb", 1.0);
        item["fits"] = (sz <= budget.reference_gb + 0.1);
        item["installed"] = false;
        item["loaded"] = (active_model_id_ == item.value("id", ""));
    }

    return {
        {"hardware", hardware_json(false)},
        {"budget", {
            {"device", budget.device},
            {"runtime", budget.runtime},
            {"profile", budget.profile},
            {"context_tokens", budget.context_tokens},
            {"max_concurrent_local_slots", budget.max_concurrent_local_slots},
            {"kv_cache", budget.kv_cache},
            {"offload", budget.offload},
            {"headroom_mb", budget.headroom_mb},
            {"reference_gb", budget.reference_gb},
            {"reliable", budget.reliable},
            {"notes", budget.notes},
        }},
        {"accelerators", accelerator_plan(false)},
        {"quantization", quantization_matrix()},
        {"catalog", catalog},
        {"runtime", runtime_status()},
    };
}

nlohmann::json InferenceEngine::connect_endpoint(const std::string& base_url, const std::string& model) {
    std::scoped_lock lock(mu_);
    active_backend_ = "openai_compat";
    active_model_id_ = "external";
    active_base_url_ = base_url;
    active_remote_model_ = model.empty() ? "local" : model;
    ConfigStore::instance().update({
        {"local_endpoint", base_url},
        {"local_endpoint_model", active_remote_model_},
        {"llm_provider", "local"},
    });
    return {{"ok", true}, {"base_url", active_base_url_}, {"model", active_remote_model_}, {"backend", active_backend_}};
}

nlohmann::json InferenceEngine::clear_endpoint() {
    std::scoped_lock lock(mu_);
    active_backend_.clear();
    active_model_id_.clear();
    active_base_url_.clear();
    active_remote_model_.clear();
    ConfigStore::instance().update({{"local_endpoint", ""}, {"local_endpoint_model", ""}});
    return {{"ok", true}};
}

nlohmann::json InferenceEngine::runtime_status() {
    std::scoped_lock lock(mu_);
    return {
        {"status", active_base_url_.empty() ? "idle" : "ready"},
        {"ready", !active_base_url_.empty()},
        {"backend", active_backend_.empty() ? "none" : active_backend_},
        {"model_id", active_model_id_},
        {"base_url", active_base_url_},
        {"remote_model", active_remote_model_},
        {"active_slots", active_slots_},
        {"max_slots", max_slots_},
    };
}

InferenceEngine::SlotLease InferenceEngine::acquire_slot(bool wait) {
    std::unique_lock lock(mu_);
    if (!wait && active_slots_ >= max_slots_) {
        return SlotLease(*this, false);
    }
    slot_cv_.wait(lock, [&] { return active_slots_ < max_slots_; });
    ++active_slots_;
    return SlotLease(*this, true);
}

void InferenceEngine::release_slot() {
    std::scoped_lock lock(mu_);
    if (active_slots_ > 0) --active_slots_;
    slot_cv_.notify_all();
}

std::string InferenceEngine::active_local_base_url() const {
    std::scoped_lock lock(mu_);
    if (!active_base_url_.empty()) return active_base_url_;
    return ConfigStore::instance().get().local_endpoint;
}

std::string InferenceEngine::active_local_model() const {
    std::scoped_lock lock(mu_);
    if (!active_remote_model_.empty()) return active_remote_model_;
    auto m = ConfigStore::instance().get().local_endpoint_model;
    return m.empty() ? "local" : m;
}

} // namespace prometheus
