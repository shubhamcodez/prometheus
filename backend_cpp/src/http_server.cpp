#include "prometheus/http_server.hpp"
#include "prometheus/agents.hpp"
#include "prometheus/auth.hpp"
#include "prometheus/config.hpp"
#include "prometheus/inference.hpp"
#include "prometheus/memory.hpp"
#include "prometheus/observability.hpp"
#include "prometheus/ontology.hpp"
#include "prometheus/py_worker_client.hpp"
#include "prometheus/workspace.hpp"

#include <boost/asio.hpp>
#include <boost/beast/core.hpp>
#include <boost/beast/http.hpp>
#include <iostream>
#include <sstream>
#include <thread>
#include <unordered_map>

namespace prometheus {

namespace beast = boost::beast;
namespace http = beast::http;
namespace net = boost::asio;
using tcp = net::ip::tcp;

static HttpResponseData json_resp(int code, const nlohmann::json& j) {
    return {code, "application/json; charset=utf-8", j.dump()};
}

static std::string url_decode(std::string_view in) {
    std::string out;
    out.reserve(in.size());
    for (std::size_t i = 0; i < in.size(); ++i) {
        if (in[i] == '%' && i + 2 < in.size()) {
            auto hex = std::string(in.substr(i + 1, 2));
            try {
                out.push_back(static_cast<char>(std::stoi(hex, nullptr, 16)));
                i += 2;
                continue;
            } catch (...) {}
        } else if (in[i] == '+') {
            out.push_back(' ');
            continue;
        }
        out.push_back(in[i]);
    }
    return out;
}

static void split_target(std::string_view target, std::string& path_out, std::unordered_map<std::string, std::string>& query_out) {
    auto q = target.find('?');
    path_out = std::string(q == std::string_view::npos ? target : target.substr(0, q));
    if (q == std::string_view::npos) return;
    auto qs = target.substr(q + 1);
    while (!qs.empty()) {
        auto amp = qs.find('&');
        auto pair = (amp == std::string_view::npos) ? qs : qs.substr(0, amp);
        auto eq = pair.find('=');
        if (eq != std::string_view::npos) {
            query_out[url_decode(pair.substr(0, eq))] = url_decode(pair.substr(eq + 1));
        } else if (!pair.empty()) {
            query_out[url_decode(pair)] = "";
        }
        if (amp == std::string_view::npos) break;
        qs.remove_prefix(amp + 1);
    }
}

static nlohmann::json parse_body_json(std::string_view body) {
    if (body.empty()) return nlohmann::json::object();
    try {
        auto j = nlohmann::json::parse(body);
        return j.is_object() ? j : nlohmann::json::object();
    } catch (...) {
        return nlohmann::json::object();
    }
}

static bool dev_mode_gate(HttpResponseData& err_out) {
    if (!ConfigStore::instance().is_developer_mode()) {
        err_out = json_resp(403, {
            {"ok", false},
            {"error", "Developer Mode is disabled. Enable Settings -> Developer Mode to access this endpoint."},
            {"code", "developer_mode_disabled"},
        });
        return false;
    }
    return true;
}

HttpResponseData HttpServer::dispatch(
    std::string_view method,
    std::string_view target,
    std::string_view body,
    std::string_view token_header) {
    std::string path;
    std::unordered_map<std::string, std::string> qs;
    split_target(target, path, qs);

    // Strip optional /api prefix for Vite proxy compatibility.
    if (path.rfind("/api/", 0) == 0) path = path.substr(4);

    if (method == "OPTIONS") {
        return {204, "text/plain", ""};
    }

    // Unauthenticated health probe.
    if (method == "GET" && path == "/health") {
        return json_resp(200, {
            {"ok", true},
            {"product", std::string(kProductName)},
            {"version", std::string(kBuildVersion)},
            {"backend", "cpp26"},
        });
    }

    // Loopback token check when X-Prometheus-Token is required (non-empty check in packaged mode or when header sent).
    if (!token_header.empty() && !AuthManager::instance().verify_token(token_header)) {
        return json_resp(401, {{"ok", false}, {"error", "Invalid X-Prometheus-Token"}});
    }

    if (method == "GET" && path == "/ready") {
        return json_resp(200, AuthManager::instance().ready_payload());
    }

    // ─── Settings & Developer Mode Toggle ───────────────────────────────────
    if (method == "GET" && path == "/settings/runtime") {
        auto rt = ConfigStore::instance().to_json();
        rt["providers"] = AuthManager::instance().provider_key_status();
        rt["inference"] = InferenceEngine::instance().catalog_status();
        rt["identity"] = MemoryEngine::instance().get_identity_files();
        return json_resp(200, rt);
    }
    if ((method == "POST" || method == "PUT" || method == "PATCH") && path == "/settings/runtime") {
        auto patch = parse_body_json(body);
        ConfigStore::instance().update(patch);
        return json_resp(200, {{"ok", true}, {"runtime", ConfigStore::instance().to_json()}});
    }
    if ((method == "POST" || method == "PUT") && path == "/settings/developer-mode") {
        auto j = parse_body_json(body);
        bool en = j.value("enabled", j.value("developer_mode", false));
        ConfigStore::instance().set_developer_mode(en);
        return json_resp(200, {{"ok", true}, {"developer_mode", en}});
    }
    if (method == "POST" && path == "/settings/keys") {
        auto j = parse_body_json(body);
        auto prov = j.value("provider", "");
        auto key = j.value("key", "");
        if (prov.empty()) return json_resp(400, {{"ok", false}, {"error", "provider required"}});
        bool ok = key.empty() ? AuthManager::instance().delete_provider_key(prov)
                              : AuthManager::instance().set_provider_key(prov, key);
        return json_resp(ok ? 200 : 500, {{"ok", ok}, {"providers", AuthManager::instance().provider_key_status()}});
    }
    if (method == "GET" && path == "/settings/identity") {
        return json_resp(200, MemoryEngine::instance().get_identity_files());
    }
    if (method == "POST" && path == "/settings/identity") {
        auto j = parse_body_json(body);
        bool ok = MemoryEngine::instance().set_identity_file(j.value("name", ""), j.value("content", ""));
        return json_resp(ok ? 200 : 400, {{"ok", ok}});
    }
    if (method == "GET" && path == "/settings/local-models") {
        return json_resp(200, InferenceEngine::instance().catalog_status());
    }
    if (method == "POST" && path == "/settings/local-endpoint") {
        auto j = parse_body_json(body);
        auto url = j.value("url", j.value("base_url", ""));
        if (url.empty()) return json_resp(200, InferenceEngine::instance().clear_endpoint());
        return json_resp(200, InferenceEngine::instance().connect_endpoint(url, j.value("model", "")));
    }

    // ─── Chats & Turns ──────────────────────────────────────────────────────
    if (method == "GET" && path == "/chat/list") {
        return json_resp(200, {{"chats", MemoryEngine::instance().list_chats()}});
    }
    if (method == "POST" && path == "/chat/new") {
        auto j = parse_body_json(body);
        return json_resp(200, MemoryEngine::instance().create_chat(j.value("title", "New chat")));
    }
    if (method == "GET" && path == "/chat/search") {
        return json_resp(200, {{"hits", MemoryEngine::instance().search_chats(qs["q"], 25)}});
    }
    if (method == "GET" && path.rfind("/chat/load/", 0) == 0) {
        auto id = path.substr(11);
        auto loaded = MemoryEngine::instance().load_chat(id);
        if (!loaded) return json_resp(404, {{"ok", false}, {"error", "Chat not found"}});
        return json_resp(200, *loaded);
    }
    if (method == "DELETE" && path.rfind("/chat/", 0) == 0) {
        auto id = path.substr(6);
        bool ok = MemoryEngine::instance().delete_chat(id);
        return json_resp(ok ? 200 : 404, {{"ok", ok}});
    }
    if (method == "POST" && path == "/chat/send-message") {
        auto j = parse_body_json(body);
        auto res = AgentRuntime::instance().execute_turn(
            j.value("chat_id", ""),
            j.value("message", ""),
            j.value("coding_mode", false));
        return json_resp(200, res);
    }
    if (method == "POST" && path == "/chat/send-message/stream") {
        auto j = parse_body_json(body);
        std::ostringstream sse;
        auto res = AgentRuntime::instance().execute_turn(
            j.value("chat_id", ""),
            j.value("message", ""),
            j.value("coding_mode", false),
            [&](const std::string& delta) {
                sse << "event: delta\ndata: " << nlohmann::json({{"delta", delta}}).dump() << "\n\n";
            });
        sse << "event: done\ndata: " << res.dump() << "\n\n";
        return {200, "text/event-stream; charset=utf-8", sse.str()};
    }

    // ─── Memory & Ontology ──────────────────────────────────────────────────
    if (method == "GET" && path == "/memory/status") {
        return json_resp(200, MemoryEngine::instance().status_payload());
    }
    if (method == "GET" && path == "/memory/facts") {
        return json_resp(200, {{"facts", MemoryEngine::instance().list_facts()}});
    }
    if (method == "POST" && path == "/memory/facts") {
        auto j = parse_body_json(body);
        auto item = MemoryEngine::instance().upsert_fact(j.value("text", ""), j.value("key", ""));
        return json_resp(200, {{"ok", true}, {"id", item.id}, {"key", item.key}, {"text", item.text}});
    }
    if (method == "DELETE" && path.rfind("/memory/facts/", 0) == 0) {
        bool ok = MemoryEngine::instance().delete_item(path.substr(14));
        return json_resp(ok ? 200 : 404, {{"ok", ok}});
    }
    if (method == "GET" && path == "/memory/map") {
        return json_resp(200, MemoryEngine::instance().projection_map_payload());
    }
    if (method == "GET" && path == "/memory/ontology") {
        return json_resp(200, OntologyStore::instance().summary_payload());
    }
    if (method == "GET" && path == "/bookmarks") {
        return json_resp(200, {{"bookmarks", MemoryEngine::instance().list_bookmarks()}});
    }
    if (method == "POST" && path == "/bookmarks") {
        return json_resp(200, MemoryEngine::instance().add_bookmark(parse_body_json(body)));
    }
    if (method == "DELETE" && path.rfind("/bookmarks/", 0) == 0) {
        bool ok = MemoryEngine::instance().delete_bookmark(path.substr(11));
        return json_resp(ok ? 200 : 404, {{"ok", ok}});
    }

    // ─── Workspace, Folder Grants & Shell ───────────────────────────────────
    if (method == "GET" && path == "/workspace/status") {
        return json_resp(200, WorkspaceEngine::instance().status());
    }
    if (method == "POST" && path == "/workspace/root") {
        auto j = parse_body_json(body);
        return json_resp(200, WorkspaceEngine::instance().set_workspace_root(j.value("path", "")));
    }
    if (method == "GET" && path == "/workspace/tree") {
        return json_resp(200, WorkspaceEngine::instance().list_tree(qs["dir"]));
    }
    if (method == "GET" && path == "/workspace/file") {
        return json_resp(200, WorkspaceEngine::instance().read_file_excerpt(qs["path"]));
    }
    if (method == "POST" && path == "/workspace/file") {
        const auto cfg = ConfigStore::instance().get();
        auto auth = OntologyStore::instance().authorize_action("coding.write", cfg.run_mode, cfg.autonomy, cfg.screen_control == "armed", cfg.developer_mode);
        if (!auth.allowed && !auth.requires_hitl) {
            return json_resp(403, {{"ok", false}, {"error", auth.reason}});
        }
        auto j = parse_body_json(body);
        return json_resp(200, WorkspaceEngine::instance().write_file(j.value("path", ""), j.value("content", "")));
    }
    if (method == "GET" && path == "/workspace/grep") {
        return json_resp(200, WorkspaceEngine::instance().grep_files(qs["q"], qs["dir"]));
    }
    if (method == "GET" && path == "/folders/grants") {
        return json_resp(200, {{"grants", WorkspaceEngine::instance().list_grants()}});
    }
    if (method == "POST" && path == "/folders/grants") {
        auto j = parse_body_json(body);
        auto r = WorkspaceEngine::instance().add_grant(j.value("path", ""), j.value("mode", "read"));
        return json_resp(r.value("ok", false) ? 200 : 400, r);
    }
    if (method == "DELETE" && path == "/folders/grants") {
        auto j = parse_body_json(body);
        return json_resp(200, {{"ok", WorkspaceEngine::instance().remove_grant(j.value("path", qs["path"]))}});
    }
    if (method == "POST" && path == "/shell/run") {
        const auto cfg = ConfigStore::instance().get();
        auto auth = OntologyStore::instance().authorize_action("shell.exec", cfg.run_mode, cfg.autonomy, false, cfg.developer_mode);
        if (!auth.allowed) return json_resp(403, {{"ok", false}, {"error", auth.reason}, {"requires_hitl", auth.requires_hitl}});
        auto j = parse_body_json(body);
        auto r = WorkspaceEngine::instance().run_command(j.value("command", ""), j.value("cwd", ""), j.value("timeout_sec", 30));
        return json_resp(200, {
            {"ok", r.ok}, {"exit_code", r.exit_code}, {"stdout", r.stdout_text},
            {"stderr", r.stderr_text}, {"timed_out", r.timed_out}, {"duration_sec", r.duration_sec},
        });
    }

    // ─── Runs, Approvals, Custom Agents, Voice, Plugins ─────────────────────
    if (method == "GET" && path == "/agent/runs") {
        return json_resp(200, {{"runs", AgentRuntime::instance().list_runs()}, {"approvals", AgentRuntime::instance().list_approvals()}});
    }
    if (method == "POST" && path == "/agent/cancel") {
        auto j = parse_body_json(body);
        return json_resp(200, {{"ok", AgentRuntime::instance().cancel_run(j.value("run_id", ""))}});
    }
    if (method == "POST" && path == "/agent/steer") {
        auto j = parse_body_json(body);
        return json_resp(200, {{"ok", AgentRuntime::instance().steer_run(j.value("run_id", ""), j.value("note", ""))}});
    }
    if (method == "POST" && path == "/agent/approvals/resolve") {
        auto j = parse_body_json(body);
        return json_resp(200, AgentRuntime::instance().resolve_approval(j.value("id", ""), j.value("approve", false)));
    }
    if (method == "GET" && path == "/custom-agents") {
        return json_resp(200, {{"agents", AgentRuntime::instance().list_custom_agents()}});
    }
    if (method == "POST" && path == "/custom-agents") {
        return json_resp(200, AgentRuntime::instance().create_custom_agent(parse_body_json(body)));
    }
    if (method == "DELETE" && path.rfind("/custom-agents/", 0) == 0) {
        return json_resp(200, {{"ok", AgentRuntime::instance().delete_custom_agent(path.substr(15))}});
    }
    if (method == "POST" && path == "/voice/session") {
        auto j = parse_body_json(body);
        return json_resp(200, AgentRuntime::instance().create_voice_session(j.value("chat_id", ""), j.value("web_search", false)));
    }
    if (method == "POST" && path == "/voice/turn") {
        auto j = parse_body_json(body);
        const auto cid = j.value("chat_id", "");
        if (!cid.empty()) {
            MemoryEngine::instance().append_chat_message(cid, {"user", j.value("user", ""), unix_now_sec(), {{"voice", true}}});
            MemoryEngine::instance().append_chat_message(cid, {"assistant", j.value("assistant", ""), unix_now_sec(), {{"voice", true}}});
        }
        MemoryEngine::instance().extract_and_store_writeback(j.value("user", ""));
        return json_resp(200, {{"ok", true}});
    }
    if (method == "POST" && path == "/voice/recall") {
        auto j = parse_body_json(body);
        auto hits = MemoryEngine::instance().search(j.value("query", ""), {}, 5);
        nlohmann::json out = nlohmann::json::array();
        for (const auto& h : hits) out.push_back({{"id", h.item.id}, {"text", h.item.text}, {"score", h.score}});
        return json_resp(200, {{"hits", out}});
    }
    if (method == "POST" && path == "/voice/remember") {
        auto j = parse_body_json(body);
        auto item = MemoryEngine::instance().upsert_fact(j.value("fact", j.value("text", "")), j.value("key", ""));
        return json_resp(200, {{"ok", true}, {"id", item.id}});
    }
    if (method == "GET" && path == "/plugins") {
        return json_resp(200, {{"plugins", AgentRuntime::instance().list_plugins()}});
    }
    if (method == "POST" && path == "/plugins/toggle") {
        auto j = parse_body_json(body);
        return json_resp(200, AgentRuntime::instance().toggle_plugin(j.value("id", ""), j.value("enabled", false)));
    }

    // ─── Observability & Usage (Standard Read) ──────────────────────────────
    if (method == "GET" && path == "/observability/telemetry") {
        return json_resp(200, ObservabilityHub::instance().telemetry_history_json(60));
    }
    if (method == "GET" && path == "/observability/usage/history") {
        auto range = qs.contains("range") ? qs["range"] : std::string("week");
        return json_resp(200, ObservabilityHub::instance().usage_history(range));
    }
    if (method == "GET" && path == "/observability/traces") {
        return json_resp(200, {{"traces", ObservabilityHub::instance().read_traces(100)}});
    }
    if (method == "GET" && path == "/observability/spans") {
        return json_resp(200, {{"spans", ObservabilityHub::instance().read_spans(200, qs["trace_id"])}});
    }
    if (method == "GET" && path == "/observability/metrics") {
        return json_resp(200, ObservabilityHub::instance().metrics_json());
    }
    if (method == "GET" && path == "/observability/optimization") {
        return json_resp(200, ObservabilityHub::instance().optimization_summary());
    }
    if (method == "GET" && path == "/observability/manifests") {
        return json_resp(200, {{"manifests", ObservabilityHub::instance().list_manifests(50)}});
    }

    // ─── Developer Mode Gated Endpoints (/dev/*) ────────────────────────────
    // Enforced in runtime C++26 code: returns HTTP 403 whenever Settings -> Developer Mode is OFF.
    if (path.rfind("/dev/", 0) == 0) {
        HttpResponseData gate_err;
        if (!dev_mode_gate(gate_err)) return gate_err;

        if (method == "GET" && path == "/dev/status") {
            return json_resp(200, {
                {"ok", true},
                {"developer_mode", true},
                {"version", std::string(kBuildVersion)},
                {"py_worker_healthy", PyWorkerClient::instance().is_healthy()},
                {"telemetry", ObservabilityHub::instance().telemetry_json()},
                {"inference", InferenceEngine::instance().catalog_status()},
                {"harness", ObservabilityHub::instance().get_harness_files()},
                {"manifests", ObservabilityHub::instance().list_manifests(20)},
            });
        }
        if (method == "GET" && path == "/dev/methods") {
            auto r = PyWorkerClient::instance().call("ml.methods");
            if (r.value("ok", false)) return json_resp(200, r["result"]);
            return json_resp(200, {
                {"methods", {
                    {{"id", "sft"}, {"name", "Supervised Fine-Tuning (SFT)"}, {"description", "Instruction/chat fine-tuning with LoRA, QLoRA, or full weights."}},
                    {{"id", "dpo"}, {"name", "Direct Preference Optimization (DPO)"}, {"description", "Preference alignment on chosen/rejected pairs."}},
                    {{"id", "grpo"}, {"name", "Group Relative Policy Optimization (GRPO)"}, {"description", "RLVR verifiable reward training."}},
                    {{"id", "ppo"}, {"name", "Proximal Policy Optimization (PPO)"}, {"description", "Policy training with scalar reward model."}},
                    {{"id", "kto"}, {"name", "Kahneman-Tversky Optimization (KTO)"}, {"description", "Unpaired binary preference optimization."}},
                    {{"id", "orpo"}, {"name", "Odds Ratio Preference Optimization (ORPO)"}, {"description", "Reference-free preference alignment."}},
                    {{"id", "rloo"}, {"name", "REINFORCE Leave-One-Out (RLOO)"}, {"description", "Low-variance RL post-training."}},
                    {{"id", "reward"}, {"name", "Reward Model"}, {"description", "Train a scalar reward model for PPO."}},
                    {{"id", "wsp"}, {"name", "Weight-Space Programming (WSP)"}, {"description", "Editor-LLM guided weight edits with benchmark probes."}},
                }},
            });
        }
        if (method == "GET" && path == "/dev/eval-tasks") {
            auto r = PyWorkerClient::instance().call("ml.eval_tasks");
            if (r.value("ok", false)) return json_resp(200, r["result"]);
            return json_resp(200, {
                {"tasks", {
                    {{"id", "gold"}, {"name", "JARVIS Gold Suite"}, {"category", "jarvis"}, {"metric", "pass@1"}},
                    {{"id", "swe"}, {"name", "JARVIS SWE Harness"}, {"category", "jarvis"}, {"metric", "pass@1"}},
                    {{"id", "humaneval"}, {"name", "HumanEval Code"}, {"category", "code"}, {"metric", "pass@1"}},
                    {{"id", "gsm8k"}, {"name", "GSM8K Math"}, {"category", "math"}, {"metric", "acc"}},
                    {{"id", "financebench"}, {"name", "FinanceBench"}, {"category", "finance"}, {"metric", "acc"}},
                    {{"id", "flare_finqa"}, {"name", "FLARE FinQA"}, {"category", "finance"}, {"metric", "acc"}},
                }},
            });
        }
        if (method == "GET" && path == "/dev/datasets") {
            auto r = PyWorkerClient::instance().call("ml.datasets");
            if (r.value("ok", false)) return json_resp(200, r["result"]);
            return json_resp(200, {{"presets", nlohmann::json::array()}});
        }
        if (method == "GET" && path == "/dev/quantize/specs") {
            return json_resp(200, InferenceEngine::instance().quantization_matrix());
        }
        if (method == "POST" && path == "/dev/inference/plan") {
            auto j = parse_body_json(body);
            auto hw = InferenceEngine::instance().detect_hardware(j.value("force_probe", false));
            auto budget = InferenceEngine::instance().plan_inference_budget(hw, j);
            auto launch = InferenceEngine::instance().plan_local_launch(budget, j.value("model_gb", 2.5), j.value("model_path", ""));
            return json_resp(200, {{"ok", true}, {"launch", launch}});
        }
        if (method == "POST" && path == "/dev/train/start") {
            auto j = parse_body_json(body);
            auto r = PyWorkerClient::instance().call("ml.train.start", j, 30);
            if (r.value("ok", false)) {
                auto jid = r["result"].value("job_id", "train_job");
                ObservabilityHub::instance().write_run_manifest(jid, "train", "running", j, nlohmann::json::object(), nlohmann::json::object());
            }
            return json_resp(r.value("ok", false) ? 200 : 503, r);
        }
        if (method == "POST" && path == "/dev/distill/start") {
            auto j = parse_body_json(body);
            auto r = PyWorkerClient::instance().call("ml.distill.start", j, 30);
            if (r.value("ok", false)) {
                auto jid = r["result"].value("job_id", "distill_job");
                ObservabilityHub::instance().write_run_manifest(jid, "distill", "running", j, nlohmann::json::object(), nlohmann::json::object());
            }
            return json_resp(r.value("ok", false) ? 200 : 503, r);
        }
        if (method == "POST" && path == "/dev/wsp/start") {
            auto j = parse_body_json(body);
            auto r = PyWorkerClient::instance().call("ml.wsp.start", j, 30);
            if (r.value("ok", false)) {
                auto jid = r["result"].value("job_id", "wsp_job");
                ObservabilityHub::instance().write_run_manifest(jid, "wsp", "running", j, nlohmann::json::object(), nlohmann::json::object());
            }
            return json_resp(r.value("ok", false) ? 200 : 503, r);
        }
        if (method == "POST" && path == "/dev/evals/start") {
            auto j = parse_body_json(body);
            auto r = PyWorkerClient::instance().call("ml.eval.start", j, 30);
            if (r.value("ok", false)) {
                auto jid = r["result"].value("job_id", "eval_job");
                ObservabilityHub::instance().write_run_manifest(jid, "evaluate", "running", j, nlohmann::json::object(), nlohmann::json::object());
            }
            return json_resp(r.value("ok", false) ? 200 : 503, r);
        }
        if (method == "POST" && path == "/dev/analysis/start") {
            auto j = parse_body_json(body);
            auto r = PyWorkerClient::instance().call("ml.analyze.start", j, 30);
            if (r.value("ok", false)) {
                auto jid = r["result"].value("job_id", "analyze_job");
                ObservabilityHub::instance().write_run_manifest(jid, "analyze", "running", j, nlohmann::json::object(), nlohmann::json::object());
            }
            return json_resp(r.value("ok", false) ? 200 : 503, r);
        }
        if (method == "POST" && path == "/dev/quantize/start") {
            auto j = parse_body_json(body);
            auto r = PyWorkerClient::instance().call("ml.quantize.start", j, 30);
            if (r.value("ok", false)) {
                auto jid = r["result"].value("job_id", "quant_job");
                ObservabilityHub::instance().write_run_manifest(jid, "quantize", "running", j, nlohmann::json::object(), nlohmann::json::object());
            }
            return json_resp(r.value("ok", false) ? 200 : 503, r);
        }
        if (method == "GET" && path == "/dev/jobs") {
            auto r = PyWorkerClient::instance().call("jobs.list");
            if (r.value("ok", false)) return json_resp(200, r["result"]);
            return json_resp(200, {{"jobs", nlohmann::json::array()}});
        }
        if (method == "POST" && path == "/dev/jobs/cancel") {
            return json_resp(200, PyWorkerClient::instance().call("jobs.cancel", parse_body_json(body)));
        }
        if (method == "GET" && path == "/dev/harness") {
            return json_resp(200, ObservabilityHub::instance().get_harness_files());
        }
        if (method == "POST" && path == "/dev/harness") {
            auto j = parse_body_json(body);
            bool ok = ObservabilityHub::instance().update_harness_file(j.value("name", ""), j.value("content", ""));
            return json_resp(ok ? 200 : 400, {{"ok", ok}});
        }
        if (method == "GET" && path == "/dev/manifests") {
            return json_resp(200, {{"manifests", ObservabilityHub::instance().list_manifests(50)}});
        }
    }

    // Python sandbox tool endpoint (delegates to isolated Python leaf worker).
    if (method == "POST" && path == "/tools/python-sandbox") {
        auto j = parse_body_json(body);
        return json_resp(200, PyWorkerClient::instance().call("tool.python_sandbox", j, 60));
    }

    return json_resp(404, {{"ok", false}, {"error", "Route not found: " + path}});
}

HttpServer::HttpServer(std::string host, int port) : host_(std::move(host)), port_(port) {}
HttpServer::~HttpServer() { stop(); }
void HttpServer::stop() { stopping_.store(true); }

static void handle_session(tcp::socket socket) {
    beast::flat_buffer buffer;
    try {
        for (;;) {
            http::request<http::string_body> req;
            beast::error_code ec;
            http::read(socket, buffer, req, ec);
            if (ec == http::error::end_of_stream || ec) break;

            std::string tok;
            if (auto it = req.find("X-Prometheus-Token"); it != req.end()) {
                tok = std::string(it->value());
            }

            auto out = HttpServer::dispatch(req.method_string(), req.target(), req.body(), tok);
            http::response<http::string_body> res{static_cast<http::status>(out.status), req.version()};
            res.set(http::field::server, "Prometheus-Cpp26/0.5.0");
            res.set(http::field::content_type, out.content_type);
            res.set(http::field::access_control_allow_origin, "*");
            res.set(http::field::access_control_allow_headers, "Content-Type, Authorization, X-Prometheus-Token");
            res.set(http::field::access_control_allow_methods, "GET, POST, PUT, PATCH, DELETE, OPTIONS");
            res.keep_alive(req.keep_alive());
            res.body() = std::move(out.body);
            res.prepare_payload();

            http::write(socket, res, ec);
            if (ec || !req.keep_alive()) break;
        }
    } catch (...) {
    }
    beast::error_code shut_ec;
    socket.shutdown(tcp::socket::shutdown_send, shut_ec);
}

void HttpServer::run() {
    net::io_context ioc{1};
    auto addr = net::ip::make_address(host_);
    tcp::acceptor acceptor{ioc, {addr, static_cast<unsigned short>(port_)}};
    acceptor.set_option(net::socket_base::reuse_address(true));
    std::cout << "[prometheus-cpp26] v" << kBuildVersion << " listening on http://" << host_ << ":" << port_ << std::endl;

    while (!stopping_.load()) {
        tcp::socket socket{ioc};
        beast::error_code ec;
        acceptor.accept(socket, ec);
        if (ec) continue;
        std::thread(handle_session, std::move(socket)).detach();
    }
}

} // namespace prometheus
