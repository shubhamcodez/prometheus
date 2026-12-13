#pragma once

#include <mutex>
#include <nlohmann/json.hpp>
#include <sqlite3.h>
#include <string>
#include <string_view>
#include <vector>

namespace prometheus {

struct ActionDecision {
    bool allowed = false;
    bool requires_hitl = false;
    std::string reason;
    std::string capability;
    std::string surface;
};

// SQLite WAL bi-temporal ontology + PROV-O provenance + ActionSpec authorization + runtime stores.
class OntologyStore {
public:
    static OntologyStore& instance();
    ~OntologyStore();

    void init_if_needed();

    // Entities & Bi-temporal claims (with functional active uniqueness).
    std::string upsert_entity(std::string_view entity_type, std::string_view canonical_name, const nlohmann::json& props = nlohmann::json::object());
    std::string assert_claim(
        std::string_view subject_id,
        std::string_view predicate,
        std::string_view object_value,
        bool functional = false,
        std::string_view source_id = "",
        double confidence = 1.0);

    // Hub-damped 2-hop untrusted_retrieved graph expansion.
    nlohmann::json expand_untrusted(std::string_view query, int max_hops = 2, int limit = 16);

    // W3C PROV-O lineage + WITH RECURSIVE cascade retraction.
    void record_provenance(std::string_view artifact_id, std::string_view derived_from_id, std::string_view activity, const nlohmann::json& meta = nlohmann::json::object());
    nlohmann::json lineage_for(std::string_view artifact_id);
    int cascade_retract_source(std::string_view source_id);

    // ActionSpec capability/surface lattice authorization (runtime guardrail).
    ActionDecision authorize_action(
        std::string_view action_name,
        std::string_view run_mode,
        std::string_view autonomy,
        bool screen_armed,
        bool developer_mode) const;

    // Export graph summary for GET /memory/ontology and MemoryMap.jsx.
    nlohmann::json summary_payload(int max_nodes = 150);

private:
    OntologyStore() = default;
    void exec_sql(const char* sql);

    std::mutex mu_;
    sqlite3* db_ = nullptr;
    std::string opened_path_;
};

} // namespace prometheus
