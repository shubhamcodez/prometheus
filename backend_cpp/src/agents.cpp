#include "prometheus/agents.hpp"
#include "prometheus/auth.hpp"
#include "prometheus/config.hpp"
#include "prometheus/inference.hpp"
#include "prometheus/memory.hpp"
#include "prometheus/observability.hpp"
#include "prometheus/ontology.hpp"
#include "prometheus/py_worker_client.hpp"
#include "prometheus/workspace.hpp"

#include <algorithm>
#include <curl/curl.h>
#include <filesystem>
#include <fstream>
#include <sstream>

namespace prometheus {

namespace fs = std::filesystem;

static std::size_t curl_collect_str(char* ptr, std::size_t size, std::size_t nmemb, void* userdata) {
    auto* s = static_cast<std::string*>(userdata);
    s->append(ptr, size * nmemb);
    return size * nmemb;
}

AgentRuntime& AgentRuntime::instance() {
    static AgentRuntime rt;
    return rt;
}

static std::string lower_copy(std::string_view s) {
    std::string out(s);
    for (auto& c : out) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return out;
}

std::vector<PlanStep> AgentRuntime::apply_supervisor_gates(const std::vector<PlanStep>& steps, std::string_view run_mode) {
    const bool drop_writes = (run_mode == "ask" || run_mode == "plan");
    if (!drop_writes) return steps;
    std::vector<PlanStep> out;
    for (const auto& s : steps) {
        // Ask and Plan drop write specialists (shell, coding, desktop, browser, google, mcp) but keep read-only finance.
        if (s.tool == "shell" || s.tool == "coding" || s.tool == "desktop" ||
            s.tool == "browser" || s.tool == "google" || s.tool == "mcp") {
            continue;
        }
        out.push_back(s);
    }
    return out;
}

SupervisorDecision AgentRuntime::plan_turn(std::string_view message, std::string_view run_mode, bool coding_mode) const {
    SupervisorDecision dec;
    const std::string low = lower_copy(message);
    std::vector<PlanStep> raw;

    if (low.find("run shell") != std::string::npos || low.find("run command") != std::string::npos || low.find("git status") != std::string::npos) {
        raw.push_back({std::string(message), "shell-task", "shell"});
    } else if (coding_mode && (low.find("fix ") != std::string::npos || low.find("edit ") != std::string::npos || low.find("refactor") != std::string::npos)) {
        raw.push_back({std::string(message), "code-task", "coding"});
    } else if (low.find("ticker ") != std::string::npos || low.find("stock price") != std::string::npos || low.find("p/e ratio") != std::string::npos) {
        raw.push_back({std::string(message), "market-data", "finance"});
    } else if (low.find("open website") != std::string::npos || low.find("browse to") != std::string::npos) {
        raw.push_back({std::string(message), "browser-task", "browser"});
    }

    dec.steps = apply_supervisor_gates(raw, run_mode);
    dec.route = dec.steps.empty() ? "chat" : "run_agent_plan";
    if (!raw.empty() && dec.steps.empty()) {
        dec.note = "Write specialists were gated off in " + std::string(run_mode) + " mode.";
    }
    return dec;
}

std::string AgentRuntime::provider_endpoint(std::string_view provider, std::string& model_out) const {
    const auto cfg = ConfigStore::instance().get();
    model_out = cfg.model_name;
    if (provider == "xai") {
        if (model_out.empty()) model_out = "grok-3-mini";
        return "https://api.x.ai/v1/chat/completions";
    }
    if (provider == "deepseek") {
        if (model_out.empty()) model_out = "deepseek-chat";
        return "https://api.deepseek.com/v1/chat/completions";
    }
    if (provider == "kimi") {
        if (model_out.empty()) model_out = "moonshot-v1-8k";
        return "https://api.moonshot.cn/v1/chat/completions";
    }
    if (provider == "glm") {
        if (model_out.empty()) model_out = "glm-4-flash";
        return "https://open.bigmodel.cn/api/paas/v4/chat/completions";
    }
    if (provider == "local") {
        auto base = InferenceEngine::instance().active_local_base_url();
        model_out = InferenceEngine::instance().active_local_model();
        if (base.empty()) return {};
        while (!base.empty() && base.back() == '/') base.pop_back();
        if (base.ends_with("/v1")) return base + "/chat/completions";
        return base + "/v1/chat/completions";
    }
    if (model_out.empty()) model_out = "gpt-4o-mini";
    return "https://api.openai.com/v1/chat/completions";
}

nlohmann::json AgentRuntime::call_llm(
    const nlohmann::json& messages,
    const std::function<void(const std::string&)>& on_delta) {
    const auto cfg = ConfigStore::instance().get();
    const std::string prov = cfg.llm_provider;
    std::string model;
    const std::string url = provider_endpoint(prov, model);
    const std::string api_key = (prov == "local") ? "local" : AuthManager::instance().get_provider_key(prov);

    if (url.empty() || (prov != "local" && api_key.empty())) {
        std::string fallback = "No API key or local inference server is configured for provider '" + prov +
            "'. Open Settings -> Models & Providers to add a key or connect a local model.";
        if (on_delta) on_delta(fallback);
        return {{"ok", false}, {"content", fallback}, {"provider", prov}, {"model", model}, {"token_input", 0}, {"token_output", 0}};
    }

    // Acquire local generation slot if local.
    std::optional<InferenceEngine::SlotLease> lease;
    if (prov == "local") {
        lease.emplace(InferenceEngine::instance().acquire_slot(true));
    }

    CURL* curl = curl_easy_init();
    if (!curl) return {{"ok", false}, {"content", "libcurl init failed"}};

    nlohmann::json req_body = {
        {"model", model},
        {"messages", messages},
        {"temperature", 0.4},
        {"stream", false},
    };
    const std::string payload = req_body.dump();
    std::string resp;
    struct curl_slist* hdrs = nullptr;
    hdrs = curl_slist_append(hdrs, "Content-Type: application/json");
    const std::string auth_hdr = "Authorization: Bearer " + api_key;
    hdrs = curl_slist_append(hdrs, auth_hdr.c_str());

    curl_easy_setopt(curl, CURLOPT_URL, url.c_str());
    curl_easy_setopt(curl, CURLOPT_HTTPHEADER, hdrs);
    curl_easy_setopt(curl, CURLOPT_POSTFIELDS, payload.c_str());
    curl_easy_setopt(curl, CURLOPT_POSTFIELDSIZE, static_cast<long>(payload.size()));
    curl_easy_setopt(curl, CURLOPT_TIMEOUT, 90L);
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, curl_collect_str);
    curl_easy_setopt(curl, CURLOPT_WRITEDATA, &resp);

    CURLcode rc = curl_easy_perform(curl);
    long http_code = 0;
    curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &http_code);
    curl_slist_free_all(hdrs);
    curl_easy_cleanup(curl);

    if (rc != CURLE_OK) {
        std::string err = std::string("LLM request error: ") + curl_easy_strerror(rc);
        if (on_delta) on_delta(err);
        return {{"ok", false}, {"content", err}, {"provider", prov}, {"model", model}};
    }

    try {
        auto j = nlohmann::json::parse(resp);
        if (j.contains("choices") && j["choices"].is_array() && !j["choices"].empty()) {
            std::string content = j["choices"][0]["message"].value("content", "");
            int tin = j.contains("usage") ? j["usage"].value("prompt_tokens", 0) : 0;
            int tout = j.contains("usage") ? j["usage"].value("completion_tokens", 0) : 0;
            if (on_delta && !content.empty()) on_delta(content);
            return {{"ok", true}, {"content", content}, {"provider", prov}, {"model", model}, {"token_input", tin}, {"token_output", tout}};
        }
        std::string err = "Provider HTTP " + std::to_string(http_code) + ": " + resp.substr(0, 400);
        if (on_delta) on_delta(err);
        return {{"ok", false}, {"content", err}, {"provider", prov}, {"model", model}};
    } catch (...) {
        std::string err = "Unparseable provider response (HTTP " + std::to_string(http_code) + ")";
        if (on_delta) on_delta(err);
        return {{"ok", false}, {"content", err}, {"provider", prov}, {"model", model}};
    }
}

nlohmann::json AgentRuntime::execute_turn(
    const std::string& chat_id,
    const std::string& message,
    bool coding_mode,
    const std::function<void(const std::string&)>& on_delta) {
    const double t0 = unix_now_sec();
    const std::string run_id = "run_" + AuthManager::random_hex(6);
    const std::string trace_id = "trc_" + AuthManager::random_hex(8);
    const auto cfg = ConfigStore::instance().get();

    {
        std::scoped_lock lock(mu_);
        runs_[run_id] = {run_id, chat_id, "running", "chat", "", false, t0, 0.0};
    }

    if (!chat_id.empty()) {
        MemoryEngine::instance().append_chat_message(chat_id, {"user", message, t0, {}});
    }

    auto decision = plan_turn(message, cfg.run_mode, coding_mode);
    ObservabilityHub::instance().record_span({
        {"trace_id", trace_id},
        {"span", "supervisor"},
        {"route", decision.route},
        {"run_mode", cfg.run_mode},
        {"steps", decision.steps.size()},
    });

    auto ctx = MemoryEngine::instance().assemble_turn_context(message, chat_id);
    nlohmann::json llm_msgs = nlohmann::json::array();
    llm_msgs.push_back({{"role", "system"}, {"content", ctx.value("stable_system", "") + "\n" + ctx.value("dynamic_system", "")}});
    for (const auto& m : ctx["recent_messages"]) {
        llm_msgs.push_back({{"role", m.value("role", "user")}, {"content", m.value("content", "")}});
    }
    if (llm_msgs.size() == 1) {
        llm_msgs.push_back({{"role", "user"}, {"content", message}});
    }

    std::string reply_text;
    bool ok = true;
    int tin = 0, tout = 0;

    if (decision.route == "run_agent_plan" && !decision.steps.empty()) {
        const auto& step = decision.steps[0];
        auto auth = OntologyStore::instance().authorize_action(
            step.tool + ".exec", cfg.run_mode, cfg.autonomy, cfg.screen_control == "armed", cfg.developer_mode);
        if (auth.requires_hitl) {
            reply_text = "Approval required (" + auth.reason + ") before running `" + step.skill + "`.";
            if (on_delta) on_delta(reply_text);
            std::scoped_lock lock(mu_);
            runs_[run_id].status = "blocked";
        } else if (!auth.allowed) {
            reply_text = "Blocked by execution policy: " + auth.reason;
            if (on_delta) on_delta(reply_text);
        } else if (step.tool == "finance") {
            auto r = PyWorkerClient::instance().call("tool.finance", {{"tickers", nlohmann::json::array({"SPY"})}});
            reply_text = r.dump(2);
            if (on_delta) on_delta(reply_text);
        } else {
            auto llm = call_llm(llm_msgs, on_delta);
            reply_text = llm.value("content", "");
            ok = llm.value("ok", false);
            tin = llm.value("token_input", 0);
            tout = llm.value("token_output", 0);
        }
    } else {
        auto llm = call_llm(llm_msgs, on_delta);
        reply_text = llm.value("content", "");
        ok = llm.value("ok", false);
        tin = llm.value("token_input", 0);
        tout = llm.value("token_output", 0);
    }

    const double t1 = unix_now_sec();
    if (!chat_id.empty()) {
        MemoryEngine::instance().append_chat_message(chat_id, {"assistant", reply_text, t1, {{"trace_id", trace_id}, {"route", decision.route}}});
    }
    // Deterministic first-person write-back (no extra model call).
    MemoryEngine::instance().extract_and_store_writeback(message);

    ObservabilityHub::instance().record_trace({
        {"trace_id", trace_id},
        {"run_id", run_id},
        {"provider", cfg.llm_provider},
        {"route", decision.route},
        {"message", message.substr(0, 500)},
        {"reply", reply_text.substr(0, 500)},
        {"success", ok},
        {"duration_sec", t1 - t0},
        {"token_input", tin},
        {"token_output", tout},
    });

    {
        std::scoped_lock lock(mu_);
        if (runs_[run_id].status == "running") runs_[run_id].status = ok ? "completed" : "error";
        runs_[run_id].finished_at = t1;
    }

    return {
        {"ok", ok},
        {"run_id", run_id},
        {"trace_id", trace_id},
        {"chat_id", chat_id},
        {"route", decision.route},
        {"reply", reply_text},
        {"duration_sec", t1 - t0},
    };
}

nlohmann::json AgentRuntime::list_runs() const {
    std::scoped_lock lock(mu_);
    nlohmann::json arr = nlohmann::json::array();
    for (const auto& [_, r] : runs_) {
        arr.push_back({
            {"run_id", r.run_id},
            {"chat_id", r.chat_id},
            {"status", r.status},
            {"route", r.route},
            {"started_at", r.started_at},
            {"finished_at", r.finished_at},
            {"steer_note", r.steer_note},
        });
    }
    return arr;
}

bool AgentRuntime::cancel_run(std::string_view run_id) {
    std::scoped_lock lock(mu_);
    auto it = runs_.find(std::string(run_id));
    if (it == runs_.end()) return false;
    it->second.cancelled = true;
    it->second.status = "cancelled";
    it->second.finished_at = unix_now_sec();
    return true;
}

bool AgentRuntime::steer_run(std::string_view run_id, std::string_view note) {
    std::scoped_lock lock(mu_);
    auto it = runs_.find(std::string(run_id));
    if (it == runs_.end()) return false;
    it->second.steer_note = std::string(note);
    return true;
}

nlohmann::json AgentRuntime::list_approvals() const {
    const auto p = ConfigStore::instance().data_root() / "memory" / "pending_approvals.json";
    if (std::ifstream ifs(p); ifs) {
        try {
            auto j = nlohmann::json::parse(ifs);
            if (j.is_array()) return j;
        } catch (...) {}
    }
    return nlohmann::json::array();
}

nlohmann::json AgentRuntime::resolve_approval(std::string_view approval_id, bool approve) {
    auto arr = list_approvals();
    nlohmann::json next = nlohmann::json::array();
    bool found = false;
    for (auto& item : arr) {
        if (item.value("id", "") == approval_id) {
            found = true;
        } else {
            next.push_back(item);
        }
    }
    if (found) {
        atomic_write_file(ConfigStore::instance().data_root() / "memory" / "pending_approvals.json", next.dump(2) + "\n");
    }
    return {{"ok", found}, {"id", std::string(approval_id)}, {"decision", approve ? "approved" : "denied"}};
}

nlohmann::json AgentRuntime::list_custom_agents() const {
    const auto dir = ConfigStore::instance().data_root() / "custom_agents";
    nlohmann::json arr = nlohmann::json::array();
    std::error_code ec;
    if (!fs::is_directory(dir, ec)) return arr;
    for (const auto& entry : fs::directory_iterator(dir, ec)) {
        if (!entry.is_directory()) continue;
        const auto p = entry.path() / "agent.json";
        if (std::ifstream ifs(p); ifs) {
            try { arr.push_back(nlohmann::json::parse(ifs)); } catch (...) {}
        }
    }
    return arr;
}

nlohmann::json AgentRuntime::create_custom_agent(const nlohmann::json& spec) {
    nlohmann::json a = spec.is_object() ? spec : nlohmann::json::object();
    std::string id = a.value("id", "");
    if (id.empty()) id = "agt_" + AuthManager::random_hex(6);
    a["id"] = id;
    a["name"] = a.value("name", "Custom Agent");
    a["created_at"] = iso_utc_now();
    a["scope_ready"] = a.value("scope_ready", true);
    const auto p = ConfigStore::instance().data_root() / "custom_agents" / id / "agent.json";
    atomic_write_file(p, a.dump(2) + "\n");
    return a;
}

bool AgentRuntime::delete_custom_agent(std::string_view id) {
    std::error_code ec;
    return fs::remove_all(ConfigStore::instance().data_root() / "custom_agents" / std::string(id), ec) > 0;
}

nlohmann::json AgentRuntime::create_voice_session(std::string_view chat_id, bool web_search) {
    const std::string xai_key = AuthManager::instance().get_provider_key("xai");
    if (xai_key.empty()) {
        return {{"ok", false}, {"error", "Voice requires an xAI API key in Settings."}};
    }
    CURL* curl = curl_easy_init();
    if (!curl) return {{"ok", false}, {"error", "libcurl init failed"}};

    std::string resp;
    struct curl_slist* hdrs = nullptr;
    hdrs = curl_slist_append(hdrs, "Content-Type: application/json");
    const std::string auth_hdr = "Authorization: Bearer " + xai_key;
    hdrs = curl_slist_append(hdrs, auth_hdr.c_str());
    const std::string body = nlohmann::json({{"expires_after", {{"seconds", 300}}}}).dump();

    curl_easy_setopt(curl, CURLOPT_URL, "https://api.x.ai/v1/realtime/client_secrets");
    curl_easy_setopt(curl, CURLOPT_HTTPHEADER, hdrs);
    curl_easy_setopt(curl, CURLOPT_POSTFIELDS, body.c_str());
    curl_easy_setopt(curl, CURLOPT_POSTFIELDSIZE, static_cast<long>(body.size()));
    curl_easy_setopt(curl, CURLOPT_TIMEOUT, 15L);
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, curl_collect_str);
    curl_easy_setopt(curl, CURLOPT_WRITEDATA, &resp);
    CURLcode rc = curl_easy_perform(curl);
    curl_slist_free_all(hdrs);
    curl_easy_cleanup(curl);

    if (rc != CURLE_OK) {
        return {{"ok", false}, {"error", std::string("xAI token request failed: ") + curl_easy_strerror(rc)}};
    }
    try {
        auto tok = nlohmann::json::parse(resp);
        auto ctx = MemoryEngine::instance().assemble_turn_context("", chat_id);
        return {
            {"ok", true},
            {"session_id", "vs_" + AuthManager::random_hex(6)},
            {"client_secret", tok},
            {"voice", "eve"},
            {"web_search", web_search},
            {"context", ctx},
        };
    } catch (...) {
        return {{"ok", false}, {"error", "Invalid response from xAI realtime client_secrets"}};
    }
}

nlohmann::json AgentRuntime::list_plugins() const {
    const auto cat = ConfigStore::instance().repo_root() / "backend" / "plugins" / "catalog.json";
    nlohmann::json out = nlohmann::json::array();
    if (std::ifstream ifs(cat); ifs) {
        try {
            auto j = nlohmann::json::parse(ifs);
            if (j.is_array()) out = j;
            else if (j.is_object() && j.contains("plugins")) out = j["plugins"];
        } catch (...) {}
    }
    const auto state_p = ConfigStore::instance().data_root() / "plugins-state.json";
    nlohmann::json st = nlohmann::json::object();
    if (std::ifstream ifs(state_p); ifs) {
        try { st = nlohmann::json::parse(ifs); } catch (...) {}
    }
    for (auto& item : out) {
        const std::string id = item.value("id", "");
        item["enabled"] = st.value(id, item.value("enabled", false));
    }
    return out;
}

nlohmann::json AgentRuntime::toggle_plugin(std::string_view id, bool enabled) {
    const auto state_p = ConfigStore::instance().data_root() / "plugins-state.json";
    nlohmann::json st = nlohmann::json::object();
    if (std::ifstream ifs(state_p); ifs) {
        try { st = nlohmann::json::parse(ifs); } catch (...) {}
    }
    st[std::string(id)] = enabled;
    atomic_write_file(state_p, st.dump(2) + "\n");
    return {{"ok", true}, {"id", std::string(id)}, {"enabled", enabled}};
}

} // namespace prometheus
