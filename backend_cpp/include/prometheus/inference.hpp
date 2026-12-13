#pragma once

#include <atomic>
#include <condition_variable>
#include <mutex>
#include <nlohmann/json.hpp>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

namespace prometheus {

struct GgufHint {
    int block_count = 0;
    int head_count_kv = 0;
    int head_count = 0;
    int key_length = 0;
    int embedding_length = 0;
    int expert_count = 0;
    bool valid = false;
};

struct HardwareDevice {
    std::string kind;   // gpu | npu | tpu | cpu
    std::string vendor; // nvidia | amd | intel | qualcomm | apple | google | cpu
    std::string name;
    double memory_gb = 0.0;
    bool memory_shared = true;
    std::string source;
};

struct HardwareSnapshot {
    std::string os;
    std::string arch;
    double system_ram_gb = 0.0;
    double free_ram_gb = 0.0;
    double usable_memory_gb = 2.0;
    std::string usable_from = "fallback";
    std::vector<HardwareDevice> devices;
    bool has_gpu = false;
    bool has_npu = false;
    bool has_tpu = false;
    std::string recommended_runtime = "cpu";
};

struct InferenceBudget {
    std::string device = "cpu";
    std::string runtime = "llama.cpp-cpu";
    std::string profile = "cpu_only";
    int max_concurrent_local_slots = 1;
    int context_tokens = 4096;
    int vram_mb = 0;
    int ram_mb = 0;
    int headroom_mb = 4096;
    std::string kv_cache = "q8_0"; // f16 | q8_0 | k8v4 | fp8
    std::string offload = "none";  // none | partial | all | npu
    double reference_gb = 2.5;
    bool reliable = true;
    std::string notes;
};

// Unified Inference Engine combining JARVIS local_models/hardware/accelerators + Finetuner inference/quantization planner.
class InferenceEngine {
public:
    static InferenceEngine& instance();

    // Hardware detection & caching.
    HardwareSnapshot detect_hardware(bool force = false);
    nlohmann::json hardware_json(bool force = false);

    // Binary GGUF v2/v3 header reader (does not map weights).
    static GgufHint read_gguf_hint(const std::string& path);

    // Unified inference budget + MoE offload + asymmetric KV-cache planner.
    InferenceBudget plan_inference_budget(const HardwareSnapshot& hw, const nlohmann::json& dev_overrides = nlohmann::json::object()) const;
    nlohmann::json plan_local_launch(const InferenceBudget& budget, double model_gb, const std::string& model_path = "") const;
    nlohmann::json plan_moe_offload(int layers, int experts, double memory_gb, bool speculative_draft = false) const;
    nlohmann::json quantization_matrix() const;

    // Ranked accelerator chain (NPU > TPU > GPU > CPU).
    nlohmann::json accelerator_plan(bool force_probe = false);

    // Catalog, local model status, and external OpenAI-compatible endpoint management.
    nlohmann::json catalog_status();
    nlohmann::json connect_endpoint(const std::string& base_url, const std::string& model = "");
    nlohmann::json clear_endpoint();
    nlohmann::json runtime_status();

    // Concurrent local generation slot lease (RAII).
    class SlotLease {
    public:
        SlotLease(InferenceEngine& eng, bool acquired) : eng_(&eng), acquired_(acquired) {}
        ~SlotLease() { if (acquired_ && eng_) eng_->release_slot(); }
        SlotLease(const SlotLease&) = delete;
        SlotLease& operator=(const SlotLease&) = delete;
        SlotLease(SlotLease&& o) noexcept : eng_(o.eng_), acquired_(o.acquired_) { o.eng_ = nullptr; o.acquired_ = false; }
        SlotLease& operator=(SlotLease&& o) noexcept {
            if (this != &o) {
                if (acquired_ && eng_) eng_->release_slot();
                eng_ = o.eng_; acquired_ = o.acquired_;
                o.eng_ = nullptr; o.acquired_ = false;
            }
            return *this;
        }
        bool acquired() const { return acquired_; }
    private:
        InferenceEngine* eng_ = nullptr;
        bool acquired_ = false;
    };
    SlotLease acquire_slot(bool wait = true);

    // Active OpenAI-compatible local base_url if bound.
    std::string active_local_base_url() const;
    std::string active_local_model() const;

private:
    InferenceEngine() = default;
    void release_slot();

    mutable std::mutex mu_;
    std::condition_variable slot_cv_;
    int active_slots_ = 0;
    int max_slots_ = 1;
    std::optional<HardwareSnapshot> hw_cache_;
    double hw_cache_at_ = 0.0;

    std::string active_backend_;
    std::string active_model_id_;
    std::string active_base_url_;
    std::string active_remote_model_;
};

} // namespace prometheus
