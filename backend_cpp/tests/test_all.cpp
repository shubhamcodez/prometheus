#include "prometheus/agents.hpp"
#include "prometheus/auth.hpp"
#include "prometheus/config.hpp"
#include "prometheus/http_server.hpp"
#include "prometheus/inference.hpp"
#include "prometheus/memory.hpp"
#include "prometheus/observability.hpp"
#include "prometheus/ontology.hpp"
#include "prometheus/workspace.hpp"

#include <cassert>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <vector>

namespace fs = std::filesystem;

#define CHECK(cond)                                                                                \
    do {                                                                                           \
        if (!(cond)) {                                                                             \
            std::cerr << "FAIL [" << __FILE__ << ":" << __LINE__ << "]: " #cond << std::endl;      \
            return 1;                                                                              \
        }                                                                                          \
    } while (0)

int main() {
    const auto tmp = fs::temp_directory_path() / ("prometheus_cpp26_test_" + prometheus::AuthManager::random_hex(4));
    fs::create_directories(tmp);
    prometheus::ConfigStore::instance().set_data_root_override(tmp);

    // 1. Config & Developer Mode default off
    CHECK(!prometheus::ConfigStore::instance().is_developer_mode());
    CHECK(prometheus::ConfigStore::instance().get().run_mode == "ask");

    // 2. Auth: 64-hex token, DPAPI seal/unseal, redaction, /ready handshake
    const auto tok = prometheus::AuthManager::instance().local_token();
    CHECK(tok.size() == 64);
    CHECK(prometheus::AuthManager::instance().verify_token(tok));
    CHECK(!prometheus::AuthManager::instance().verify_token("weak"));
    const auto sealed = prometheus::AuthManager::seal_secret("super-secret-key-123");
    const auto unsealed = prometheus::AuthManager::unseal_secret(sealed);
    CHECK(unsealed.has_value() && *unsealed == "super-secret-key-123");
    const auto red = prometheus::AuthManager::redact("token sk-1234567890abcdef and xai-abcdef1234567890");
    CHECK(red.find("sk-123456") == std::string::npos);
    CHECK(red.find("xai-abcdef") == std::string::npos);
    const auto ready = prometheus::AuthManager::instance().ready_payload();
    CHECK(ready.value("ok", false) == true);
    CHECK(ready.value("product", "") == "prometheus");
    CHECK(ready.value("build_version", "") == "0.5.0");
    CHECK(ready.value("protocol_version", 0) >= 1);

    // 3. HTTP /dev/* runtime gate MUST return 403 when developer_mode == false, and 200 when true
    {
        auto r403 = prometheus::HttpServer::dispatch("GET", "/dev/status", "", tok);
        CHECK(r403.status == 403);
        auto toggle = prometheus::HttpServer::dispatch("POST", "/settings/developer-mode", R"({"enabled":true})", tok);
        CHECK(toggle.status == 200);
        CHECK(prometheus::ConfigStore::instance().is_developer_mode());
        auto r200 = prometheus::HttpServer::dispatch("GET", "/dev/status", "", tok);
        CHECK(r200.status == 200);
        prometheus::ConfigStore::instance().set_developer_mode(false);
    }

    // 4. Ontology SQLite WAL + functional claims + PROV-O cascade retraction + ActionSpec lattice
    {
        auto& ont = prometheus::OntologyStore::instance();
        ont.init_if_needed();
        auto ent = ont.upsert_entity("model", "qwen25-7b");
        ont.assert_claim(ent, "quant", "Q4_K_M", true, "src_1");
        ont.assert_claim(ent, "quant", "Q8_0", true, "src_2"); // closes previous functional active claim
        ont.record_provenance("art_child", "art_root", "quantize");
        auto lin = ont.lineage_for("art_child");
        CHECK(lin.size() == 1);
        int retracted = ont.cascade_retract_source("art_root");
        CHECK(retracted >= 1);
        CHECK(ont.lineage_for("art_child").empty());

        // ActionSpec runtime guardrails
        CHECK(!ont.authorize_action("browser.pay", "agent", "limited_auto", true, true).allowed);
        CHECK(!ont.authorize_action("dev.train", "agent", "limited_auto", true, false).allowed);
        CHECK(ont.authorize_action("dev.train", "ask", "draft", false, true).allowed);
        CHECK(ont.authorize_action("finance.read", "ask", "draft", false, false).allowed);
        CHECK(!ont.authorize_action("shell.exec", "ask", "limited_auto", false, false).allowed);
        CHECK(!ont.authorize_action("desktop.click", "agent", "limited_auto", false, false).allowed);
    }

    // 5. SIMD cosine + Memory Engine + Writeback + 2D PCA + JSONL chat log
    {
        std::vector<float> a{1.0f, 0.0f, 0.0f, 0.0f, 1.0f, 0.0f, 0.0f, 0.0f};
        std::vector<float> b{1.0f, 0.0f, 0.0f, 0.0f, 1.0f, 0.0f, 0.0f, 0.0f};
        CHECK(std::fabs(prometheus::MemoryEngine::simd_cosine(a, b) - 1.0f) < 1e-5f);

        auto& mem = prometheus::MemoryEngine::instance();
        mem.reload();
        mem.upsert_fact("User's stack is C++26 and React", "stack", {1.0f, 0.2f, 0.1f, 0.0f});
        mem.upsert_fact("User's goal is fast local inference", "goal", {0.2f, 1.0f, 0.3f, 0.1f});
        mem.upsert_fact("User's editor is Cursor", "editor", {0.1f, 0.3f, 1.0f, 0.2f});
        auto hits = mem.search("local inference", {0.2f, 1.0f, 0.3f, 0.1f}, 2);
        CHECK(!hits.empty());
        CHECK(hits[0].item.key == "goal");

        auto wb = mem.extract_and_store_writeback("My timezone is PST.");
        CHECK(wb.has_value() && wb->key == "timezone");

        auto map_payload = mem.projection_map_payload();
        CHECK(map_payload["points"].size() == 3);

        auto chat = mem.create_chat();
        const auto cid = chat.value("id", "");
        CHECK(mem.append_chat_message(cid, {"user", "Hello Prometheus v0.5.0", 0.0, {}}));
        auto loaded = mem.load_chat(cid);
        CHECK(loaded.has_value());
        CHECK(loaded->value("title", "") == "Hello Prometheus v0.5.0");
    }

    // 6. Unified Inference Engine: synthetic GGUF v3 header parser + budgeter + MoE offload
    {
        const auto gguf_path = tmp / "mini.gguf";
        std::ofstream ofs(gguf_path, std::ios::binary);
        const char magic[4] = {'G', 'G', 'U', 'F'};
        uint32_t ver = 3;
        uint64_t tensors = 0, kvs = 2;
        ofs.write(magic, 4);
        ofs.write(reinterpret_cast<const char*>(&ver), 4);
        ofs.write(reinterpret_cast<const char*>(&tensors), 8);
        ofs.write(reinterpret_cast<const char*>(&kvs), 8);
        auto write_kv_u32 = [&](const std::string& k, uint32_t v) {
            uint64_t kl = k.size();
            uint32_t vt = 4;
            ofs.write(reinterpret_cast<const char*>(&kl), 8);
            ofs.write(k.data(), static_cast<std::streamsize>(kl));
            ofs.write(reinterpret_cast<const char*>(&vt), 4);
            ofs.write(reinterpret_cast<const char*>(&v), 4);
        };
        write_kv_u32("llama.block_count", 32);
        write_kv_u32("llama.expert_count", 8);
        ofs.close();

        auto hint = prometheus::InferenceEngine::read_gguf_hint(gguf_path.string());
        CHECK(hint.valid);
        CHECK(hint.block_count == 32);
        CHECK(hint.expert_count == 8);

        auto moe = prometheus::InferenceEngine::instance().plan_moe_offload(32, 8, 10.0, true);
        CHECK(moe.value("moe", false) == true);
        CHECK(moe.value("n_cpu_moe", 0) == 16);
        CHECK(moe.value("spec_draft_n_cpu_moe", 0) == 16);
    }

    // 7. Observability: Telemetry + RunManifest atomic lineage
    {
        auto& obs = prometheus::ObservabilityHub::instance();
        auto tel = obs.telemetry_json();
        CHECK(tel.contains("ram_total_gb"));
        auto man = obs.write_run_manifest("run_test_1", "train", "completed", {{"api_key", "sk-secret1234567890"}}, {{"loss", 0.42}}, {{"policy_model", "/tmp/model"}});
        CHECK(man.value("run_id", "") == "run_test_1");
        CHECK(obs.list_manifests(10).size() >= 1);
    }

    // 8. Supervisor gate: Ask drops write specialists, keeps read-only finance
    {
        auto& rt = prometheus::AgentRuntime::instance();
        auto d_ask_shell = rt.plan_turn("run shell git status", "ask", false);
        CHECK(d_ask_shell.steps.empty());
        auto d_ask_fin = rt.plan_turn("check ticker AAPL stock price", "ask", false);
        CHECK(d_ask_fin.steps.size() == 1 && d_ask_fin.steps[0].tool == "finance");
    }

    std::error_code ec;
    fs::remove_all(tmp, ec);
    std::cout << "ALL C++26 UNIT TESTS PASSED (v0.5.0)" << std::endl;
    return 0;
}
