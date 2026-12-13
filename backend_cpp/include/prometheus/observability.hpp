#pragma once

#include <atomic>
#include <mutex>
#include <nlohmann/json.hpp>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

namespace prometheus {

struct TelemetrySample {
    double ts = 0.0;
    double cpu_percent = 0.0;
    double ram_used_gb = 0.0;
    double ram_total_gb = 0.0;
    bool gpu_available = false;
    std::string gpu_name;
    double gpu_util_percent = 0.0;
    double gpu_mem_used_gb = 0.0;
    double gpu_mem_total_gb = 0.0;
    double gpu_temp_c = 0.0;
    bool npu_available = false;
    std::string npu_name;
    double npu_util_percent = 0.0;
    bool tpu_available = false;
    std::string tpu_name;
};

// Native C++26 Observability + Harness engine:
// - Lock-free / low-overhead CPU, RAM, GPU, NPU, TPU telemetry (replaces Qt StatsPoller)
// - Hierarchical spans (spans.jsonl), traces (trace.jsonl), daily usage (YYYY-MM-DD.json)
// - Atomic RunManifest with SHA-256 artifact lineage linked to OntologyStore PROV-O
// - Harness files (guardrails.md, memory.md, tool_guidance.md) & /improve evidence store
class ObservabilityHub {
public:
    static ObservabilityHub& instance();

    // Live hardware telemetry sample + rolling ring buffer (last 120 samples).
    TelemetrySample sample_telemetry();
    nlohmann::json telemetry_json();
    nlohmann::json telemetry_history_json(int limit = 60);

    // Traces & hierarchical spans (redacted before disk).
    void record_trace(const nlohmann::json& trace_row);
    void record_span(const nlohmann::json& span_row);
    nlohmann::json read_traces(int limit = 100) const;
    nlohmann::json read_spans(int limit = 200, std::string_view trace_id = "") const;
    nlohmann::json usage_history(std::string_view range = "week") const;

    // Atomic RunManifest (merged from finetuner/core/artifacts.py) + PROV-O link.
    nlohmann::json write_run_manifest(
        std::string_view run_id,
        std::string_view action,
        std::string_view status,
        const nlohmann::json& config_redacted,
        const nlohmann::json& metrics,
        const nlohmann::json& artifacts);
    nlohmann::json list_manifests(int limit = 50) const;

    // Metrics counters & harness files.
    void inc_counter(std::string_view key, double delta = 1.0);
    nlohmann::json metrics_json() const;
    nlohmann::json get_harness_files() const;
    bool update_harness_file(std::string_view name, std::string_view content);
    nlohmann::json optimization_summary() const;

private:
    ObservabilityHub() = default;
    void append_redacted_jsonl(const std::string& rel_path, const nlohmann::json& row) const;
    void update_daily_usage_locked(const nlohmann::json& trace_row) const;

    mutable std::mutex mu_;
    std::vector<TelemetrySample> ring_;
    std::unordered_map<std::string, double> counters_;
    unsigned long long prev_idle_ = 0;
    unsigned long long prev_kernel_ = 0;
    unsigned long long prev_user_ = 0;
};

} // namespace prometheus
