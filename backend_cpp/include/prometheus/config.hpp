#pragma once

#include <filesystem>
#include <mutex>
#include <nlohmann/json.hpp>
#include <string>
#include <string_view>

namespace prometheus {

inline constexpr std::string_view kBuildVersion = "0.5.0";
inline constexpr int kHandshakeProtocolVersion = 1;
inline constexpr std::string_view kProductName = "prometheus";

struct ContextBudgets {
    int system_stable_tokens = 2500;
    int system_dynamic_tokens = 1500;
    int history_tokens = 6000;
    int memory_tokens = 1200;
    int facts_tokens = 600;
    int identity_tokens = 800;
};

struct DevOptions {
    bool enable_raw_telemetry = true;
    int telemetry_interval_ms = 1000;
    bool allow_inference_overrides = true;
    std::string preferred_accelerator = "auto";
    std::string kv_cache_override = "auto";
    int moe_cpu_layers_override = -1; // -1 = auto
    bool enable_harness_promote = true;
    bool enable_shell_override = false;
};

struct AppConfig {
    std::string run_mode = "ask";           // ask | agent | plan | architect | draft
    std::string assistance_mode = "do";     // do | collaborate | coach
    std::string autonomy = "draft";         // recommend | draft | low_risk_auto | gated | limited_auto
    std::string screen_control = "disarmed";// disarmed | armed
    std::string llm_provider = "openai";    // openai | xai | anthropic | deepseek | glm | kimi | local
    std::string model_name = "";
    std::string local_model_id = "";
    std::string local_endpoint = "";
    std::string local_endpoint_model = "";
    std::string workspace_root = "";
    bool developer_mode = false;            // OS-style Settings -> Developer Mode toggle
    bool dreaming_enabled = false;
    bool web_search_enabled = true;
    int quiet_hours_start = -1;
    int quiet_hours_end = -1;
    ContextBudgets context{};
    DevOptions dev{};
};

class ConfigStore {
public:
    static ConfigStore& instance();

    std::filesystem::path data_root() const;
    std::filesystem::path repo_root() const;
    std::filesystem::path config_path() const;
    std::filesystem::path chats_dir() const;
    bool is_packaged() const;

    AppConfig get() const;
    nlohmann::json to_json() const;
    AppConfig update(const nlohmann::json& patch);
    bool is_developer_mode() const;
    bool set_developer_mode(bool enabled);

    void reload();
    void save_locked() const;

    // For tests to override data_root cleanly.
    void set_data_root_override(const std::filesystem::path& path);

private:
    ConfigStore();
    void ensure_dirs() const;

    mutable std::mutex mu_;
    AppConfig cfg_;
    std::filesystem::path data_root_override_;
};

// Atomic file write with fsync/flush + rename.
bool atomic_write_file(const std::filesystem::path& path, std::string_view content);
std::string iso_utc_now();
double unix_now_sec();

} // namespace prometheus
