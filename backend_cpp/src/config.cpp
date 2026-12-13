#include "prometheus/config.hpp"

#include <chrono>
#include <cstdlib>
#include <ctime>
#include <fstream>
#include <iomanip>
#include <sstream>

#ifdef _WIN32
#include <io.h>
#include <windows.h>
#else
#include <unistd.h>
#endif

namespace prometheus {

namespace fs = std::filesystem;

static bool env_truthy(const char* name) {
    const char* v = std::getenv(name);
    if (!v) return false;
    std::string s(v);
    for (auto& c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return s == "1" || s == "true" || s == "yes" || s == "on";
}

std::string iso_utc_now() {
    using namespace std::chrono;
    const auto now = system_clock::now();
    const auto t = system_clock::to_time_t(now);
    std::tm tm_utc{};
#ifdef _WIN32
    gmtime_s(&tm_utc, &t);
#else
    gmtime_r(&t, &tm_utc);
#endif
    std::ostringstream oss;
    oss << std::put_time(&tm_utc, "%Y-%m-%dT%H:%M:%SZ");
    return oss.str();
}

double unix_now_sec() {
    using namespace std::chrono;
    return duration<double>(system_clock::now().time_since_epoch()).count();
}

bool atomic_write_file(const fs::path& path, std::string_view content) {
    std::error_code ec;
    if (path.has_parent_path()) {
        fs::create_directories(path.parent_path(), ec);
    }
    auto tmp = path;
    tmp += ".tmp." + std::to_string(static_cast<long long>(unix_now_sec() * 1000000.0));
    {
        std::ofstream ofs(tmp, std::ios::binary | std::ios::trunc);
        if (!ofs) return false;
        ofs.write(content.data(), static_cast<std::streamsize>(content.size()));
        ofs.flush();
        if (!ofs.good()) return false;
    }
#ifdef _WIN32
    if (!MoveFileExW(tmp.c_str(), path.c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) {
        fs::remove(tmp, ec);
        return false;
    }
    return true;
#else
    fs::rename(tmp, path, ec);
    if (ec) {
        fs::remove(tmp, ec);
        return false;
    }
    return true;
#endif
}

ConfigStore& ConfigStore::instance() {
    static ConfigStore store;
    return store;
}

ConfigStore::ConfigStore() {
    reload();
}

void ConfigStore::set_data_root_override(const fs::path& path) {
    std::scoped_lock lock(mu_);
    data_root_override_ = path;
    ensure_dirs();
    // Reload without recursive lock
    cfg_ = AppConfig{};
    const auto p = config_path();
    std::ifstream ifs(p);
    if (ifs) {
        try {
            auto j = nlohmann::json::parse(ifs);
            if (j.is_object()) {
                if (j.contains("run_mode")) cfg_.run_mode = j.value("run_mode", cfg_.run_mode);
                if (j.contains("developer_mode")) cfg_.developer_mode = j.value("developer_mode", false);
                if (j.contains("llm_provider")) cfg_.llm_provider = j.value("llm_provider", cfg_.llm_provider);
            }
        } catch (...) {}
    }
}

bool ConfigStore::is_packaged() const {
    return env_truthy("PROMETHEUS_PACKAGED");
}

fs::path ConfigStore::repo_root() const {
    std::error_code ec;
    auto cur = fs::current_path(ec);
    for (int i = 0; i < 6; ++i) {
        if (fs::exists(cur / "AGENTS.md", ec) || fs::exists(cur / "backend", ec)) {
            return cur;
        }
        if (!cur.has_parent_path() || cur.parent_path() == cur) break;
        cur = cur.parent_path();
    }
    return fs::current_path(ec);
}

fs::path ConfigStore::data_root() const {
    if (!data_root_override_.empty()) return data_root_override_;
    if (const char* env = std::getenv("PROMETHEUS_DATA_DIR"); env && *env) {
        return fs::path(env);
    }
    if (is_packaged()) {
#ifdef _WIN32
        if (const char* appdata = std::getenv("APPDATA"); appdata && *appdata) {
            return fs::path(appdata) / "Prometheus";
        }
#else
        if (const char* home = std::getenv("HOME"); home && *home) {
            return fs::path(home) / ".local" / "share" / "Prometheus";
        }
#endif
    }
    return repo_root() / "user_data";
}

fs::path ConfigStore::config_path() const {
    // JSON-compatible YAML so both Python PyYAML and C++ nlohmann::json read/write identically.
    return data_root() / "prometheus-config.json";
}

fs::path ConfigStore::chats_dir() const {
    auto pointer = data_root() / "prometheus-chats-dir.txt";
    std::ifstream ifs(pointer);
    if (ifs) {
        std::string line;
        std::getline(ifs, line);
        while (!line.empty() && (line.back() == '\r' || line.back() == '\n' || line.back() == ' ')) {
            line.pop_back();
        }
        if (!line.empty()) return fs::path(line);
    }
    return data_root() / "chats";
}

void ConfigStore::ensure_dirs() const {
    std::error_code ec;
    const auto root = data_root();
    for (const char* sub : {
             "memory",
             "identity",
             "secrets",
             "chats",
             "custom_agents",
             "harness",
             "models",
             "ontology",
             "prometheus-observability/traces",
             "prometheus-observability/logs",
             "prometheus-observability/usage",
             "prometheus-observability/optimization",
             "prometheus-observability/manifests",
             "prometheus-shell-work",
             "runtime",
             "lab_runs"}) {
        fs::create_directories(root / sub, ec);
    }
}

static std::string trim_str(std::string s) {
    while (!s.empty() && std::isspace(static_cast<unsigned char>(s.front()))) s.erase(s.begin());
    while (!s.empty() && std::isspace(static_cast<unsigned char>(s.back()))) s.pop_back();
    if (s.size() >= 2 && ((s.front() == '"' && s.back() == '"') || (s.front() == '\'' && s.back() == '\''))) {
        s = s.substr(1, s.size() - 2);
    }
    return s;
}

void ConfigStore::reload() {
    std::scoped_lock lock(mu_);
    ensure_dirs();
    cfg_ = AppConfig{};

    // 1. Read legacy prometheus-config.yaml top-level key: value pairs for seamless migration.
    const auto yaml_path = data_root() / "prometheus-config.yaml";
    if (std::ifstream yfs(yaml_path); yfs) {
        std::string line;
        while (std::getline(yfs, line)) {
            if (line.empty() || line[0] == '#' || line[0] == ' ' || line[0] == '\t') continue;
            auto colon = line.find(':');
            if (colon == std::string::npos) continue;
            auto k = trim_str(line.substr(0, colon));
            auto v = trim_str(line.substr(colon + 1));
            if (v.empty()) continue;
            if (k == "run_mode") cfg_.run_mode = v;
            else if (k == "assistance_mode") cfg_.assistance_mode = v;
            else if (k == "autonomy") cfg_.autonomy = v;
            else if (k == "screen_control") cfg_.screen_control = v;
            else if (k == "llm_provider") cfg_.llm_provider = v;
            else if (k == "model_name") cfg_.model_name = v;
            else if (k == "local_model_id") cfg_.local_model_id = v;
            else if (k == "local_endpoint") cfg_.local_endpoint = v;
            else if (k == "local_endpoint_model") cfg_.local_endpoint_model = v;
            else if (k == "workspace_root") cfg_.workspace_root = v;
            else if (k == "developer_mode") cfg_.developer_mode = (v == "true" || v == "1" || v == "yes");
        }
    }

    // 2. Overlay structured JSON config if present.
    if (std::ifstream jfs(config_path()); jfs) {
        try {
            auto j = nlohmann::json::parse(jfs);
            if (j.is_object()) {
                cfg_.run_mode = j.value("run_mode", cfg_.run_mode);
                cfg_.assistance_mode = j.value("assistance_mode", cfg_.assistance_mode);
                cfg_.autonomy = j.value("autonomy", cfg_.autonomy);
                cfg_.screen_control = j.value("screen_control", cfg_.screen_control);
                cfg_.llm_provider = j.value("llm_provider", cfg_.llm_provider);
                cfg_.model_name = j.value("model_name", cfg_.model_name);
                cfg_.local_model_id = j.value("local_model_id", cfg_.local_model_id);
                cfg_.local_endpoint = j.value("local_endpoint", cfg_.local_endpoint);
                cfg_.local_endpoint_model = j.value("local_endpoint_model", cfg_.local_endpoint_model);
                cfg_.workspace_root = j.value("workspace_root", cfg_.workspace_root);
                cfg_.developer_mode = j.value("developer_mode", cfg_.developer_mode);
                cfg_.dreaming_enabled = j.value("dreaming_enabled", cfg_.dreaming_enabled);
                cfg_.web_search_enabled = j.value("web_search_enabled", cfg_.web_search_enabled);
                cfg_.quiet_hours_start = j.value("quiet_hours_start", cfg_.quiet_hours_start);
                cfg_.quiet_hours_end = j.value("quiet_hours_end", cfg_.quiet_hours_end);
                if (j.contains("dev") && j["dev"].is_object()) {
                    const auto& d = j["dev"];
                    cfg_.dev.enable_raw_telemetry = d.value("enable_raw_telemetry", cfg_.dev.enable_raw_telemetry);
                    cfg_.dev.telemetry_interval_ms = d.value("telemetry_interval_ms", cfg_.dev.telemetry_interval_ms);
                    cfg_.dev.allow_inference_overrides = d.value("allow_inference_overrides", cfg_.dev.allow_inference_overrides);
                    cfg_.dev.preferred_accelerator = d.value("preferred_accelerator", cfg_.dev.preferred_accelerator);
                    cfg_.dev.kv_cache_override = d.value("kv_cache_override", cfg_.dev.kv_cache_override);
                    cfg_.dev.moe_cpu_layers_override = d.value("moe_cpu_layers_override", cfg_.dev.moe_cpu_layers_override);
                    cfg_.dev.enable_harness_promote = d.value("enable_harness_promote", cfg_.dev.enable_harness_promote);
                    cfg_.dev.enable_shell_override = d.value("enable_shell_override", cfg_.dev.enable_shell_override);
                }
            }
        } catch (...) {
        }
    }
}

AppConfig ConfigStore::get() const {
    std::scoped_lock lock(mu_);
    return cfg_;
}

nlohmann::json ConfigStore::to_json() const {
    std::scoped_lock lock(mu_);
    return {
        {"version", std::string(kBuildVersion)},
        {"backend_engine", "cpp26"},
        {"run_mode", cfg_.run_mode},
        {"assistance_mode", cfg_.assistance_mode},
        {"autonomy", cfg_.autonomy},
        {"screen_control", cfg_.screen_control},
        {"llm_provider", cfg_.llm_provider},
        {"model_name", cfg_.model_name},
        {"local_model_id", cfg_.local_model_id},
        {"local_endpoint", cfg_.local_endpoint},
        {"local_endpoint_model", cfg_.local_endpoint_model},
        {"workspace_root", cfg_.workspace_root},
        {"developer_mode", cfg_.developer_mode},
        {"dreaming_enabled", cfg_.dreaming_enabled},
        {"web_search_enabled", cfg_.web_search_enabled},
        {"quiet_hours_start", cfg_.quiet_hours_start},
        {"quiet_hours_end", cfg_.quiet_hours_end},
        {"context", {
            {"system_stable_tokens", cfg_.context.system_stable_tokens},
            {"system_dynamic_tokens", cfg_.context.system_dynamic_tokens},
            {"history_tokens", cfg_.context.history_tokens},
            {"memory_tokens", cfg_.context.memory_tokens},
            {"facts_tokens", cfg_.context.facts_tokens},
            {"identity_tokens", cfg_.context.identity_tokens},
        }},
        {"dev", {
            {"enable_raw_telemetry", cfg_.dev.enable_raw_telemetry},
            {"telemetry_interval_ms", cfg_.dev.telemetry_interval_ms},
            {"allow_inference_overrides", cfg_.dev.allow_inference_overrides},
            {"preferred_accelerator", cfg_.dev.preferred_accelerator},
            {"kv_cache_override", cfg_.dev.kv_cache_override},
            {"moe_cpu_layers_override", cfg_.dev.moe_cpu_layers_override},
            {"enable_harness_promote", cfg_.dev.enable_harness_promote},
            {"enable_shell_override", cfg_.dev.enable_shell_override},
        }},
    };
}

void ConfigStore::save_locked() const {
    nlohmann::json j = {
        {"run_mode", cfg_.run_mode},
        {"assistance_mode", cfg_.assistance_mode},
        {"autonomy", cfg_.autonomy},
        {"screen_control", cfg_.screen_control},
        {"llm_provider", cfg_.llm_provider},
        {"model_name", cfg_.model_name},
        {"local_model_id", cfg_.local_model_id},
        {"local_endpoint", cfg_.local_endpoint},
        {"local_endpoint_model", cfg_.local_endpoint_model},
        {"workspace_root", cfg_.workspace_root},
        {"developer_mode", cfg_.developer_mode},
        {"dreaming_enabled", cfg_.dreaming_enabled},
        {"web_search_enabled", cfg_.web_search_enabled},
        {"quiet_hours_start", cfg_.quiet_hours_start},
        {"quiet_hours_end", cfg_.quiet_hours_end},
        {"dev", {
            {"enable_raw_telemetry", cfg_.dev.enable_raw_telemetry},
            {"telemetry_interval_ms", cfg_.dev.telemetry_interval_ms},
            {"allow_inference_overrides", cfg_.dev.allow_inference_overrides},
            {"preferred_accelerator", cfg_.dev.preferred_accelerator},
            {"kv_cache_override", cfg_.dev.kv_cache_override},
            {"moe_cpu_layers_override", cfg_.dev.moe_cpu_layers_override},
            {"enable_harness_promote", cfg_.dev.enable_harness_promote},
            {"enable_shell_override", cfg_.dev.enable_shell_override},
        }},
    };
    atomic_write_file(config_path(), j.dump(2) + "\n");
}

AppConfig ConfigStore::update(const nlohmann::json& patch) {
    std::scoped_lock lock(mu_);
    if (patch.is_object()) {
        if (patch.contains("run_mode")) {
            auto m = patch.value("run_mode", cfg_.run_mode);
            if (m == "ask" || m == "agent" || m == "plan" || m == "architect" || m == "draft") {
                cfg_.run_mode = m;
            }
        }
        if (patch.contains("assistance_mode")) {
            auto m = patch.value("assistance_mode", cfg_.assistance_mode);
            if (m == "do" || m == "collaborate" || m == "coach") cfg_.assistance_mode = m;
        }
        if (patch.contains("autonomy")) cfg_.autonomy = patch.value("autonomy", cfg_.autonomy);
        if (patch.contains("screen_control")) cfg_.screen_control = patch.value("screen_control", cfg_.screen_control);
        if (patch.contains("llm_provider")) cfg_.llm_provider = patch.value("llm_provider", cfg_.llm_provider);
        if (patch.contains("model_name")) cfg_.model_name = patch.value("model_name", cfg_.model_name);
        if (patch.contains("local_model_id")) cfg_.local_model_id = patch.value("local_model_id", cfg_.local_model_id);
        if (patch.contains("local_endpoint")) cfg_.local_endpoint = patch.value("local_endpoint", cfg_.local_endpoint);
        if (patch.contains("local_endpoint_model")) cfg_.local_endpoint_model = patch.value("local_endpoint_model", cfg_.local_endpoint_model);
        if (patch.contains("workspace_root")) cfg_.workspace_root = patch.value("workspace_root", cfg_.workspace_root);
        if (patch.contains("developer_mode") && patch["developer_mode"].is_boolean()) {
            cfg_.developer_mode = patch["developer_mode"].get<bool>();
        }
        if (patch.contains("dreaming_enabled") && patch["dreaming_enabled"].is_boolean()) {
            cfg_.dreaming_enabled = patch["dreaming_enabled"].get<bool>();
        }
        if (patch.contains("web_search_enabled") && patch["web_search_enabled"].is_boolean()) {
            cfg_.web_search_enabled = patch["web_search_enabled"].get<bool>();
        }
        if (patch.contains("dev") && patch["dev"].is_object()) {
            const auto& d = patch["dev"];
            cfg_.dev.enable_raw_telemetry = d.value("enable_raw_telemetry", cfg_.dev.enable_raw_telemetry);
            cfg_.dev.telemetry_interval_ms = std::clamp(d.value("telemetry_interval_ms", cfg_.dev.telemetry_interval_ms), 250, 10000);
            cfg_.dev.allow_inference_overrides = d.value("allow_inference_overrides", cfg_.dev.allow_inference_overrides);
            cfg_.dev.preferred_accelerator = d.value("preferred_accelerator", cfg_.dev.preferred_accelerator);
            cfg_.dev.kv_cache_override = d.value("kv_cache_override", cfg_.dev.kv_cache_override);
            cfg_.dev.moe_cpu_layers_override = d.value("moe_cpu_layers_override", cfg_.dev.moe_cpu_layers_override);
            cfg_.dev.enable_harness_promote = d.value("enable_harness_promote", cfg_.dev.enable_harness_promote);
            cfg_.dev.enable_shell_override = d.value("enable_shell_override", cfg_.dev.enable_shell_override);
        }
        save_locked();
    }
    return cfg_;
}

bool ConfigStore::is_developer_mode() const {
    std::scoped_lock lock(mu_);
    return cfg_.developer_mode;
}

bool ConfigStore::set_developer_mode(bool enabled) {
    std::scoped_lock lock(mu_);
    cfg_.developer_mode = enabled;
    save_locked();
    return cfg_.developer_mode;
}

} // namespace prometheus
