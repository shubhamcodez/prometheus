#include "prometheus/observability.hpp"
#include "prometheus/auth.hpp"
#include "prometheus/config.hpp"
#include "prometheus/inference.hpp"
#include "prometheus/ontology.hpp"

#include <algorithm>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <sstream>

#ifdef _WIN32
#include <windows.h>
#endif

namespace prometheus {

namespace fs = std::filesystem;

ObservabilityHub& ObservabilityHub::instance() {
    static ObservabilityHub hub;
    return hub;
}

static std::string local_date_yyyy_mm_dd() {
    const auto now = std::time(nullptr);
    std::tm tm_loc{};
#ifdef _WIN32
    localtime_s(&tm_loc, &now);
#else
    localtime_r(&now, &tm_loc);
#endif
    std::ostringstream oss;
    oss << std::put_time(&tm_loc, "%Y-%m-%d");
    return oss.str();
}

TelemetrySample ObservabilityHub::sample_telemetry() {
    TelemetrySample s;
    s.ts = unix_now_sec();

#ifdef _WIN32
    MEMORYSTATUSEX mst{};
    mst.dwLength = sizeof(mst);
    if (GlobalMemoryStatusEx(&mst)) {
        const double total = static_cast<double>(mst.ullTotalPhys) / (1024.0 * 1024.0 * 1024.0);
        const double avail = static_cast<double>(mst.ullAvailPhys) / (1024.0 * 1024.0 * 1024.0);
        s.ram_total_gb = std::round(total * 100.0) / 100.0;
        s.ram_used_gb = std::round((total - avail) * 100.0) / 100.0;
    }

    FILETIME idle_ft{}, kernel_ft{}, user_ft{};
    if (GetSystemTimes(&idle_ft, &kernel_ft, &user_ft)) {
        auto to_u64 = [](FILETIME ft) {
            return (static_cast<unsigned long long>(ft.dwHighDateTime) << 32) | ft.dwLowDateTime;
        };
        const auto idle = to_u64(idle_ft);
        const auto kernel = to_u64(kernel_ft);
        const auto user = to_u64(user_ft);
        std::scoped_lock lock(mu_);
        if (prev_kernel_ != 0 || prev_user_ != 0) {
            const auto d_idle = idle - prev_idle_;
            const auto d_total = (kernel - prev_kernel_) + (user - prev_user_);
            if (d_total > 0) {
                s.cpu_percent = std::clamp(100.0 * static_cast<double>(d_total - d_idle) / static_cast<double>(d_total), 0.0, 100.0);
            }
        }
        prev_idle_ = idle;
        prev_kernel_ = kernel;
        prev_user_ = user;
    }
#endif

    auto hw = InferenceEngine::instance().detect_hardware(false);
    for (const auto& d : hw.devices) {
        if (d.kind == "gpu" && !s.gpu_available) {
            s.gpu_available = true;
            s.gpu_name = d.name;
            s.gpu_mem_total_gb = d.memory_gb;
        } else if (d.kind == "npu" && !s.npu_available) {
            s.npu_available = true;
            s.npu_name = d.name;
        } else if (d.kind == "tpu" && !s.tpu_available) {
            s.tpu_available = true;
            s.tpu_name = d.name;
        }
    }

    {
        std::scoped_lock lock(mu_);
        ring_.push_back(s);
        if (ring_.size() > 120) ring_.erase(ring_.begin());
    }
    return s;
}

static nlohmann::json telemetry_to_json(const TelemetrySample& s) {
    return {
        {"ts", s.ts},
        {"cpu_percent", std::round(s.cpu_percent * 10.0) / 10.0},
        {"ram_used_gb", s.ram_used_gb},
        {"ram_total_gb", s.ram_total_gb},
        {"gpu_available", s.gpu_available},
        {"gpu_name", s.gpu_name},
        {"gpu_util_percent", s.gpu_util_percent},
        {"gpu_mem_used_gb", s.gpu_mem_used_gb},
        {"gpu_mem_total_gb", s.gpu_mem_total_gb},
        {"gpu_temp_c", s.gpu_temp_c},
        {"npu_available", s.npu_available},
        {"npu_name", s.npu_name},
        {"npu_util_percent", s.npu_util_percent},
        {"tpu_available", s.tpu_available},
        {"tpu_name", s.tpu_name},
    };
}

nlohmann::json ObservabilityHub::telemetry_json() {
    return telemetry_to_json(sample_telemetry());
}

nlohmann::json ObservabilityHub::telemetry_history_json(int limit) {
    sample_telemetry();
    std::scoped_lock lock(mu_);
    nlohmann::json arr = nlohmann::json::array();
    const std::size_t start = ring_.size() > static_cast<std::size_t>(limit) ? (ring_.size() - static_cast<std::size_t>(limit)) : 0;
    for (std::size_t i = start; i < ring_.size(); ++i) arr.push_back(telemetry_to_json(ring_[i]));
    return {{"samples", arr}, {"latest", ring_.empty() ? nlohmann::json::object() : telemetry_to_json(ring_.back())}};
}

void ObservabilityHub::append_redacted_jsonl(const std::string& rel_path, const nlohmann::json& row) const {
    const auto p = ConfigStore::instance().data_root() / "prometheus-observability" / rel_path;
    std::error_code ec;
    fs::create_directories(p.parent_path(), ec);
    std::ofstream ofs(p, std::ios::binary | std::ios::app);
    if (!ofs) return;
    ofs << AuthManager::redact(row.dump()) << "\n";
    ofs.flush();
}

void ObservabilityHub::update_daily_usage_locked(const nlohmann::json& trace_row) const {
    const auto day = local_date_yyyy_mm_dd();
    const auto p = ConfigStore::instance().data_root() / "prometheus-observability" / "usage" / (day + ".json");
    nlohmann::json doc = {
        {"date", day},
        {"requests", 0},
        {"success", 0},
        {"failure", 0},
        {"tokens_in", 0},
        {"tokens_out", 0},
        {"providers", nlohmann::json::object()},
    };
    if (std::ifstream ifs(p); ifs) {
        try { doc = nlohmann::json::parse(ifs); } catch (...) {}
    }
    doc["requests"] = doc.value("requests", 0) + 1;
    if (trace_row.value("success", true)) doc["success"] = doc.value("success", 0) + 1;
    else doc["failure"] = doc.value("failure", 0) + 1;
    doc["tokens_in"] = doc.value("tokens_in", 0) + trace_row.value("token_input", 0);
    doc["tokens_out"] = doc.value("tokens_out", 0) + trace_row.value("token_output", 0);
    const std::string prov = trace_row.value("provider", "local");
    if (!doc.contains("providers") || !doc["providers"].is_object()) doc["providers"] = nlohmann::json::object();
    doc["providers"][prov] = doc["providers"].value(prov, 0) + 1;
    atomic_write_file(p, doc.dump(2) + "\n");
}

void ObservabilityHub::record_trace(const nlohmann::json& trace_row) {
    nlohmann::json row = trace_row.is_object() ? trace_row : nlohmann::json::object();
    if (!row.contains("ts")) row["ts"] = iso_utc_now();
    append_redacted_jsonl("traces/trace.jsonl", row);
    std::scoped_lock lock(mu_);
    counters_["turns.total"] += 1.0;
    counters_[row.value("success", true) ? "turns.success" : "turns.error"] += 1.0;
    counters_["turn.tokens_in"] += row.value("token_input", 0);
    counters_["turn.tokens_out"] += row.value("token_output", 0);
    update_daily_usage_locked(row);
}

void ObservabilityHub::record_span(const nlohmann::json& span_row) {
    nlohmann::json row = span_row.is_object() ? span_row : nlohmann::json::object();
    if (!row.contains("ts")) row["ts"] = iso_utc_now();
    append_redacted_jsonl("traces/spans.jsonl", row);
}

static nlohmann::json tail_jsonl(const fs::path& p, int limit, std::string_view filter_trace_id = "") {
    nlohmann::json arr = nlohmann::json::array();
    std::ifstream ifs(p);
    if (!ifs) return arr;
    std::vector<nlohmann::json> rows;
    std::string line;
    while (std::getline(ifs, line)) {
        if (line.empty()) continue;
        try {
            auto j = nlohmann::json::parse(line);
            if (!filter_trace_id.empty() && j.value("trace_id", "") != filter_trace_id) continue;
            rows.push_back(std::move(j));
        } catch (...) {}
    }
    const std::size_t start = rows.size() > static_cast<std::size_t>(limit) ? (rows.size() - static_cast<std::size_t>(limit)) : 0;
    for (std::size_t i = start; i < rows.size(); ++i) arr.push_back(rows[i]);
    return arr;
}

nlohmann::json ObservabilityHub::read_traces(int limit) const {
    return tail_jsonl(ConfigStore::instance().data_root() / "prometheus-observability" / "traces" / "trace.jsonl", limit);
}

nlohmann::json ObservabilityHub::read_spans(int limit, std::string_view trace_id) const {
    return tail_jsonl(ConfigStore::instance().data_root() / "prometheus-observability" / "traces" / "spans.jsonl", limit, trace_id);
}

nlohmann::json ObservabilityHub::usage_history(std::string_view range) const {
    const auto dir = ConfigStore::instance().data_root() / "prometheus-observability" / "usage";
    nlohmann::json days = nlohmann::json::array();
    std::error_code ec;
    int max_days = 7;
    if (range == "day") max_days = 1;
    else if (range == "month") max_days = 30;
    else if (range == "quarter") max_days = 90;
    else if (range == "year") max_days = 365;
    else if (range == "all") max_days = 3650;

    std::vector<fs::path> files;
    if (fs::is_directory(dir, ec)) {
        for (const auto& e : fs::directory_iterator(dir, ec)) {
            if (e.is_regular_file() && e.path().extension() == ".json") files.push_back(e.path());
        }
    }
    std::sort(files.begin(), files.end());
    const std::size_t start = files.size() > static_cast<std::size_t>(max_days) ? (files.size() - static_cast<std::size_t>(max_days)) : 0;
    int total_req = 0, total_in = 0, total_out = 0;
    for (std::size_t i = start; i < files.size(); ++i) {
        if (std::ifstream ifs(files[i]); ifs) {
            try {
                auto d = nlohmann::json::parse(ifs);
                total_req += d.value("requests", 0);
                total_in += d.value("tokens_in", 0);
                total_out += d.value("tokens_out", 0);
                days.push_back(d);
            } catch (...) {}
        }
    }
    return {
        {"range", std::string(range)},
        {"days", days},
        {"totals", {{"requests", total_req}, {"tokens_in", total_in}, {"tokens_out", total_out}}},
    };
}

nlohmann::json ObservabilityHub::write_run_manifest(
    std::string_view run_id,
    std::string_view action,
    std::string_view status,
    const nlohmann::json& config_redacted,
    const nlohmann::json& metrics,
    const nlohmann::json& artifacts) {
    const std::string cfg_str = AuthManager::redact(config_redacted.dump());
    const std::string digest = AuthManager::sha256_hex(cfg_str);
    nlohmann::json manifest = {
        {"run_id", std::string(run_id)},
        {"action", std::string(action)},
        {"status", std::string(status)},
        {"config_digest", digest},
        {"timestamp", iso_utc_now()},
        {"metrics", metrics},
        {"artifacts", artifacts},
        {"environment", {{"version", std::string(kBuildVersion)}, {"backend", "cpp26"}}},
    };
    const auto p = ConfigStore::instance().data_root() / "prometheus-observability" / "manifests" / (std::string(run_id) + ".json");
    atomic_write_file(p, manifest.dump(2) + "\n");

    // Link artifacts into OntologyStore PROV-O lineage.
    try {
        if (artifacts.is_object()) {
            for (auto& [k, v] : artifacts.items()) {
                OntologyStore::instance().record_provenance(
                    std::string(run_id) + ":" + k,
                    digest,
                    std::string(action),
                    {{"uri", v}, {"status", std::string(status)}});
            }
        }
    } catch (...) {}
    return manifest;
}

nlohmann::json ObservabilityHub::list_manifests(int limit) const {
    const auto dir = ConfigStore::instance().data_root() / "prometheus-observability" / "manifests";
    nlohmann::json out = nlohmann::json::array();
    std::error_code ec;
    std::vector<fs::path> files;
    if (fs::is_directory(dir, ec)) {
        for (const auto& e : fs::directory_iterator(dir, ec)) {
            if (e.is_regular_file() && e.path().extension() == ".json") files.push_back(e.path());
        }
    }
    std::sort(files.begin(), files.end(), std::greater<>());
    for (std::size_t i = 0; i < std::min<std::size_t>(files.size(), static_cast<std::size_t>(limit)); ++i) {
        if (std::ifstream ifs(files[i]); ifs) {
            try { out.push_back(nlohmann::json::parse(ifs)); } catch (...) {}
        }
    }
    return out;
}

void ObservabilityHub::inc_counter(std::string_view key, double delta) {
    std::scoped_lock lock(mu_);
    counters_[std::string(key)] += delta;
}

nlohmann::json ObservabilityHub::metrics_json() const {
    std::scoped_lock lock(mu_);
    nlohmann::json live = nlohmann::json::object();
    for (const auto& [k, v] : counters_) live[k] = v;
    return {{"live", live}, {"backend", "cpp26"}};
}

nlohmann::json ObservabilityHub::get_harness_files() const {
    const auto dir = ConfigStore::instance().data_root() / "harness";
    nlohmann::json out = nlohmann::json::object();
    for (const char* f : {"guardrails.md", "memory.md", "tool_guidance.md"}) {
        std::ifstream ifs(dir / f);
        std::ostringstream oss;
        if (ifs) oss << ifs.rdbuf();
        out[f] = oss.str();
    }
    return out;
}

bool ObservabilityHub::update_harness_file(std::string_view name, std::string_view content) {
    if (name != "guardrails.md" && name != "memory.md" && name != "tool_guidance.md") return false;
    return atomic_write_file(ConfigStore::instance().data_root() / "harness" / std::string(name), content);
}

nlohmann::json ObservabilityHub::optimization_summary() const {
    auto traces = read_traces(200);
    int total = 0, ok = 0;
    for (const auto& t : traces) {
        ++total;
        if (t.value("success", true)) ++ok;
    }
    return {
        {"trace_count", total},
        {"success_rate", total > 0 ? (static_cast<double>(ok) / static_cast<double>(total)) : 1.0},
        {"manifests_count", list_manifests(100).size()},
        {"metrics", metrics_json()["live"]},
    };
}

} // namespace prometheus
