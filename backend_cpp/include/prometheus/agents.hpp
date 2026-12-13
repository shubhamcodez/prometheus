#pragma once

#include <functional>
#include <mutex>
#include <nlohmann/json.hpp>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

namespace prometheus {

struct PlanStep {
    std::string goal;
    std::string skill;
    std::string tool; // "", "coding", "shell", "desktop", "browser", "finance", "google", "mcp"
};

struct SupervisorDecision {
    std::string route = "chat"; // "chat" | "run_agent_plan" | "scheduled"
    std::vector<PlanStep> steps;
    std::string note;
};

struct RunRecord {
    std::string run_id;
    std::string chat_id;
    std::string status = "running"; // running | blocked | completed | cancelled | error
    std::string route = "chat";
    std::string steer_note;
    bool cancelled = false;
    double started_at = 0.0;
    double finished_at = 0.0;
};

// Native C++26 Agent Orchestrator (replaces LangGraph StateGraph), LLM Clients, Custom Agents, HITL, Voice, Plugins.
class AgentRuntime {
public:
    static AgentRuntime& instance();

    // Supervisor + execution policy gating (Ask/Plan drop write specialists, keep finance).
    SupervisorDecision plan_turn(std::string_view message, std::string_view run_mode, bool coding_mode) const;
    static std::vector<PlanStep> apply_supervisor_gates(const std::vector<PlanStep>& steps, std::string_view run_mode);

    // Execute a chat/agent turn with optional streaming delta callback.
    nlohmann::json execute_turn(
        const std::string& chat_id,
        const std::string& message,
        bool coding_mode,
        const std::function<void(const std::string&)>& on_delta = nullptr);

    // Streaming or non-streaming multi-provider LLM call (OpenAI, xAI, Anthropic, DeepSeek, GLM, Kimi, Local).
    nlohmann::json call_llm(
        const nlohmann::json& messages,
        const std::function<void(const std::string&)>& on_delta = nullptr);

    // Run control (stop, steer, list live runs) & HITL approvals.
    nlohmann::json list_runs() const;
    bool cancel_run(std::string_view run_id);
    bool steer_run(std::string_view run_id, std::string_view note);
    nlohmann::json list_approvals() const;
    nlohmann::json resolve_approval(std::string_view approval_id, bool approve);

    // Custom agents (<data>/custom_agents/<id>/agent.json).
    nlohmann::json list_custom_agents() const;
    nlohmann::json create_custom_agent(const nlohmann::json& spec);
    bool delete_custom_agent(std::string_view id);

    // Voice session (mints xAI ephemeral token + builds context pack).
    nlohmann::json create_voice_session(std::string_view chat_id, bool web_search);

    // Plugins catalog & personal info.
    nlohmann::json list_plugins() const;
    nlohmann::json toggle_plugin(std::string_view id, bool enabled);

private:
    AgentRuntime() = default;
    std::string provider_endpoint(std::string_view provider, std::string& model_out) const;

    mutable std::mutex mu_;
    std::unordered_map<std::string, RunRecord> runs_;
};

} // namespace prometheus
