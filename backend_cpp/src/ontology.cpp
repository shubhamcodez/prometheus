#include "prometheus/ontology.hpp"
#include "prometheus/auth.hpp"
#include "prometheus/config.hpp"

#include <cmath>
#include <stdexcept>

namespace prometheus {

OntologyStore& OntologyStore::instance() {
    static OntologyStore store;
    return store;
}

OntologyStore::~OntologyStore() {
    std::scoped_lock lock(mu_);
    if (db_) {
        sqlite3_close(db_);
        db_ = nullptr;
    }
}

void OntologyStore::exec_sql(const char* sql) {
    char* err = nullptr;
    if (sqlite3_exec(db_, sql, nullptr, nullptr, &err) != SQLITE_OK) {
        std::string msg = err ? err : "sqlite error";
        if (err) sqlite3_free(err);
        throw std::runtime_error("OntologyStore SQL error: " + msg);
    }
}

void OntologyStore::init_if_needed() {
    std::scoped_lock lock(mu_);
    const auto path = (ConfigStore::instance().data_root() / "ontology" / "ontology.sqlite").string();
    if (db_ && opened_path_ == path) return;
    if (db_) {
        sqlite3_close(db_);
        db_ = nullptr;
    }
    if (sqlite3_open(path.c_str(), &db_) != SQLITE_OK) {
        throw std::runtime_error("Failed to open ontology.sqlite");
    }
    opened_path_ = path;
    exec_sql("PRAGMA journal_mode=WAL;");
    exec_sql("PRAGMA synchronous=NORMAL;");
    exec_sql("PRAGMA foreign_keys=ON;");

    exec_sql(R"SQL(
        CREATE TABLE IF NOT EXISTS ont_entities (
            id TEXT PRIMARY KEY,
            entity_type TEXT NOT NULL,
            canonical_name TEXT NOT NULL,
            props_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_ont_entities_type_name
            ON ont_entities(entity_type, canonical_name);

        CREATE TABLE IF NOT EXISTS ont_claims (
            id TEXT PRIMARY KEY,
            subject_id TEXT NOT NULL,
            predicate TEXT NOT NULL,
            object_value TEXT NOT NULL,
            functional INTEGER NOT NULL DEFAULT 0,
            source_id TEXT NOT NULL DEFAULT '',
            confidence REAL NOT NULL DEFAULT 1.0,
            valid_from TEXT NOT NULL,
            valid_to TEXT,
            retracted INTEGER NOT NULL DEFAULT 0
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_ontology_functional_active
            ON ont_claims(subject_id, predicate)
            WHERE functional = 1 AND valid_to IS NULL AND retracted = 0;

        CREATE TABLE IF NOT EXISTS ont_provenance (
            id TEXT PRIMARY KEY,
            artifact_id TEXT NOT NULL,
            derived_from_id TEXT NOT NULL,
            activity TEXT NOT NULL,
            meta_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            retracted INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_ont_prov_artifact ON ont_provenance(artifact_id);
        CREATE INDEX IF NOT EXISTS idx_ont_prov_parent ON ont_provenance(derived_from_id);
    )SQL");
}

std::string OntologyStore::upsert_entity(std::string_view entity_type, std::string_view canonical_name, const nlohmann::json& props) {
    init_if_needed();
    std::scoped_lock lock(mu_);
    const std::string id = "ent_" + AuthManager::sha256_hex(std::string(entity_type) + ":" + std::string(canonical_name)).substr(0, 16);
    const std::string now = iso_utc_now();
    const std::string pjson = props.dump();

    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(
        db_,
        "INSERT INTO ont_entities(id, entity_type, canonical_name, props_json, created_at) "
        "VALUES(?1, ?2, ?3, ?4, ?5) "
        "ON CONFLICT(entity_type, canonical_name) DO UPDATE SET props_json=excluded.props_json;",
        -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, id.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 2, entity_type.data(), static_cast<int>(entity_type.size()), SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 3, canonical_name.data(), static_cast<int>(canonical_name.size()), SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 4, pjson.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 5, now.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);
    return id;
}

std::string OntologyStore::assert_claim(
    std::string_view subject_id,
    std::string_view predicate,
    std::string_view object_value,
    bool functional,
    std::string_view source_id,
    double confidence) {
    init_if_needed();
    std::scoped_lock lock(mu_);
    const std::string now = iso_utc_now();
    if (functional) {
        sqlite3_stmt* close_stmt = nullptr;
        sqlite3_prepare_v2(
            db_,
            "UPDATE ont_claims SET valid_to = ?1 "
            "WHERE subject_id = ?2 AND predicate = ?3 AND functional = 1 AND valid_to IS NULL AND retracted = 0;",
            -1, &close_stmt, nullptr);
        sqlite3_bind_text(close_stmt, 1, now.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(close_stmt, 2, subject_id.data(), static_cast<int>(subject_id.size()), SQLITE_TRANSIENT);
        sqlite3_bind_text(close_stmt, 3, predicate.data(), static_cast<int>(predicate.size()), SQLITE_TRANSIENT);
        sqlite3_step(close_stmt);
        sqlite3_finalize(close_stmt);
    }

    const std::string id = "clm_" + AuthManager::random_hex(8);
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(
        db_,
        "INSERT INTO ont_claims(id, subject_id, predicate, object_value, functional, source_id, confidence, valid_from) "
        "VALUES(?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8);",
        -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, id.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 2, subject_id.data(), static_cast<int>(subject_id.size()), SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 3, predicate.data(), static_cast<int>(predicate.size()), SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 4, object_value.data(), static_cast<int>(object_value.size()), SQLITE_TRANSIENT);
    sqlite3_bind_int(stmt, 5, functional ? 1 : 0);
    sqlite3_bind_text(stmt, 6, source_id.data(), static_cast<int>(source_id.size()), SQLITE_TRANSIENT);
    sqlite3_bind_double(stmt, 7, confidence);
    sqlite3_bind_text(stmt, 8, now.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);
    return id;
}

nlohmann::json OntologyStore::expand_untrusted(std::string_view query, int max_hops, int limit) {
    init_if_needed();
    std::scoped_lock lock(mu_);
    nlohmann::json rows = nlohmann::json::array();
    std::string pattern = "%" + std::string(query) + "%";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(
        db_,
        "SELECT c.id, c.subject_id, c.predicate, c.object_value, c.confidence, "
        "       (SELECT COUNT(*) FROM ont_claims c2 WHERE c2.subject_id = c.subject_id AND c2.retracted = 0) AS deg "
        "FROM ont_claims c "
        "WHERE c.retracted = 0 AND c.valid_to IS NULL "
        "  AND (c.predicate LIKE ?1 OR c.object_value LIKE ?1 OR c.subject_id LIKE ?1) "
        "LIMIT ?2;",
        -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, pattern.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_int(stmt, 2, std::max(1, limit));
    while (sqlite3_step(stmt) == SQLITE_ROW) {
        int deg = std::max(1, sqlite3_column_int(stmt, 5));
        double conf = sqlite3_column_double(stmt, 4);
        double damped = conf / std::sqrt(static_cast<double>(deg));
        rows.push_back({
            {"id", reinterpret_cast<const char*>(sqlite3_column_text(stmt, 0))},
            {"subject_id", reinterpret_cast<const char*>(sqlite3_column_text(stmt, 1))},
            {"predicate", reinterpret_cast<const char*>(sqlite3_column_text(stmt, 2))},
            {"object_value", reinterpret_cast<const char*>(sqlite3_column_text(stmt, 3))},
            {"score", damped},
            {"trust", "untrusted_retrieved"},
            {"max_hops", max_hops},
        });
    }
    sqlite3_finalize(stmt);
    return rows;
}

void OntologyStore::record_provenance(std::string_view artifact_id, std::string_view derived_from_id, std::string_view activity, const nlohmann::json& meta) {
    init_if_needed();
    std::scoped_lock lock(mu_);
    const std::string id = "prv_" + AuthManager::random_hex(8);
    const std::string now = iso_utc_now();
    const std::string mjson = meta.dump();
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(
        db_,
        "INSERT INTO ont_provenance(id, artifact_id, derived_from_id, activity, meta_json, created_at) "
        "VALUES(?1, ?2, ?3, ?4, ?5, ?6);",
        -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, id.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 2, artifact_id.data(), static_cast<int>(artifact_id.size()), SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 3, derived_from_id.data(), static_cast<int>(derived_from_id.size()), SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 4, activity.data(), static_cast<int>(activity.size()), SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 5, mjson.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 6, now.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);
}

nlohmann::json OntologyStore::lineage_for(std::string_view artifact_id) {
    init_if_needed();
    std::scoped_lock lock(mu_);
    nlohmann::json edges = nlohmann::json::array();
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(
        db_,
        "WITH RECURSIVE anc(artifact_id, derived_from_id, activity, depth) AS ("
        "  SELECT artifact_id, derived_from_id, activity, 1 FROM ont_provenance WHERE artifact_id = ?1 AND retracted = 0 "
        "  UNION ALL "
        "  SELECT p.artifact_id, p.derived_from_id, p.activity, a.depth + 1 "
        "  FROM ont_provenance p JOIN anc a ON p.artifact_id = a.derived_from_id "
        "  WHERE p.retracted = 0 AND a.depth < 16"
        ") SELECT artifact_id, derived_from_id, activity, depth FROM anc;",
        -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, artifact_id.data(), static_cast<int>(artifact_id.size()), SQLITE_TRANSIENT);
    while (sqlite3_step(stmt) == SQLITE_ROW) {
        edges.push_back({
            {"artifact_id", reinterpret_cast<const char*>(sqlite3_column_text(stmt, 0))},
            {"derived_from_id", reinterpret_cast<const char*>(sqlite3_column_text(stmt, 1))},
            {"activity", reinterpret_cast<const char*>(sqlite3_column_text(stmt, 2))},
            {"depth", sqlite3_column_int(stmt, 3)},
        });
    }
    sqlite3_finalize(stmt);
    return edges;
}

int OntologyStore::cascade_retract_source(std::string_view source_id) {
    init_if_needed();
    std::scoped_lock lock(mu_);
    int changed = 0;
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(
        db_,
        "WITH RECURSIVE desc_art(id) AS ("
        "  SELECT ?1 "
        "  UNION "
        "  SELECT p.artifact_id FROM ont_provenance p JOIN desc_art d ON p.derived_from_id = d.id"
        ") UPDATE ont_claims SET retracted = 1 WHERE source_id IN (SELECT id FROM desc_art) AND retracted = 0;",
        -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, source_id.data(), static_cast<int>(source_id.size()), SQLITE_TRANSIENT);
    sqlite3_step(stmt);
    changed += sqlite3_changes(db_);
    sqlite3_finalize(stmt);

    sqlite3_prepare_v2(
        db_,
        "WITH RECURSIVE desc_art(id) AS ("
        "  SELECT ?1 "
        "  UNION "
        "  SELECT p.artifact_id FROM ont_provenance p JOIN desc_art d ON p.derived_from_id = d.id"
        ") UPDATE ont_provenance SET retracted = 1 WHERE (derived_from_id IN (SELECT id FROM desc_art) OR artifact_id IN (SELECT id FROM desc_art)) AND retracted = 0;",
        -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, source_id.data(), static_cast<int>(source_id.size()), SQLITE_TRANSIENT);
    sqlite3_step(stmt);
    changed += sqlite3_changes(db_);
    sqlite3_finalize(stmt);
    return changed;
}

ActionDecision OntologyStore::authorize_action(
    std::string_view action_name,
    std::string_view run_mode,
    std::string_view autonomy,
    bool screen_armed,
    bool developer_mode) const {
    const bool read_only_mode = (run_mode == "ask" || run_mode == "plan");
    const bool architect_mode = (run_mode == "architect");
    const bool draft_mode = (run_mode == "draft");

    // Hard-refused browser commerce/destructive actions in runtime code.
    if (action_name == "browser.pay" || action_name == "browser.buy" || action_name == "browser.delete") {
        return {false, false, "Refused in runtime code: destructive/commerce browser action.", "browser_write", "browser"};
    }

    // Developer-mode-only ML / benchmark / raw tuning actions.
    if (action_name.starts_with("dev.")) {
        if (!developer_mode) {
            return {false, false, "Developer Mode is disabled in Settings.", "dev_lab", "developer"};
        }
        return {true, false, "Allowed under Developer Mode.", "dev_lab", "developer"};
    }

    // Read-only finance/market-data stays allowed in Ask/Plan.
    if (action_name == "finance.read" || action_name == "memory.read" || action_name == "workspace.read") {
        return {true, false, "Read-only action allowed.", "read", "local"};
    }

    // Desktop actions require Armed + non-readonly + non-architect.
    if (action_name.starts_with("desktop.")) {
        if (read_only_mode || architect_mode) {
            return {false, false, "Desktop control is blocked in Ask, Plan, and Architect modes.", "desktop_input", "desktop"};
        }
        if (!screen_armed) {
            return {false, false, "Screen control is disarmed in Settings.", "desktop_input", "desktop"};
        }
        const bool wait = draft_mode || autonomy == "draft" || autonomy == "gated" || autonomy == "recommend";
        return {!wait, wait, wait ? "Waiting on HITL approval for desktop action." : "Allowed.", "desktop_input", "desktop"};
    }

    // Write specialists: shell, coding_write, browser, google_write, mcp
    if (action_name == "shell.exec" || action_name == "coding.write" || action_name == "browser.act" ||
        action_name == "google.write" || action_name == "mcp.call") {
        if (read_only_mode || (architect_mode && action_name != "coding.proposal")) {
            return {false, false, "Write specialist blocked in Ask/Plan/Architect mode.", "write", std::string(action_name)};
        }
        const bool wait = draft_mode || autonomy == "draft" || autonomy == "gated" || autonomy == "recommend";
        return {!wait, wait, wait ? "Waiting on HITL approval." : "Allowed.", "write", std::string(action_name)};
    }

    return {true, false, "Allowed.", "general", "local"};
}

nlohmann::json OntologyStore::summary_payload(int max_nodes) {
    init_if_needed();
    std::scoped_lock lock(mu_);
    nlohmann::json entities = nlohmann::json::array();
    nlohmann::json claims = nlohmann::json::array();
    nlohmann::json provenance = nlohmann::json::array();

    auto run_query = [&](const char* sql, auto&& on_row) {
        sqlite3_stmt* stmt = nullptr;
        if (sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr) == SQLITE_OK) {
            sqlite3_bind_int(stmt, 1, std::max(1, max_nodes));
            while (sqlite3_step(stmt) == SQLITE_ROW) on_row(stmt);
            sqlite3_finalize(stmt);
        }
    };

    run_query("SELECT id, entity_type, canonical_name, created_at FROM ont_entities ORDER BY created_at DESC LIMIT ?1;", [&](sqlite3_stmt* s) {
        entities.push_back({
            {"id", reinterpret_cast<const char*>(sqlite3_column_text(s, 0))},
            {"type", reinterpret_cast<const char*>(sqlite3_column_text(s, 1))},
            {"name", reinterpret_cast<const char*>(sqlite3_column_text(s, 2))},
            {"created_at", reinterpret_cast<const char*>(sqlite3_column_text(s, 3))},
        });
    });

    run_query("SELECT id, subject_id, predicate, object_value, confidence, valid_from FROM ont_claims WHERE retracted = 0 AND valid_to IS NULL ORDER BY valid_from DESC LIMIT ?1;", [&](sqlite3_stmt* s) {
        claims.push_back({
            {"id", reinterpret_cast<const char*>(sqlite3_column_text(s, 0))},
            {"subject_id", reinterpret_cast<const char*>(sqlite3_column_text(s, 1))},
            {"predicate", reinterpret_cast<const char*>(sqlite3_column_text(s, 2))},
            {"object_value", reinterpret_cast<const char*>(sqlite3_column_text(s, 3))},
            {"confidence", sqlite3_column_double(s, 4)},
            {"valid_from", reinterpret_cast<const char*>(sqlite3_column_text(s, 5))},
        });
    });

    run_query("SELECT artifact_id, derived_from_id, activity, created_at FROM ont_provenance WHERE retracted = 0 ORDER BY created_at DESC LIMIT ?1;", [&](sqlite3_stmt* s) {
        provenance.push_back({
            {"artifact_id", reinterpret_cast<const char*>(sqlite3_column_text(s, 0))},
            {"derived_from_id", reinterpret_cast<const char*>(sqlite3_column_text(s, 1))},
            {"activity", reinterpret_cast<const char*>(sqlite3_column_text(s, 2))},
            {"created_at", reinterpret_cast<const char*>(sqlite3_column_text(s, 3))},
        });
    });

    return {
        {"entities", entities},
        {"claims", claims},
        {"provenance", provenance},
        {"counts", {
            {"entities", entities.size()},
            {"claims", claims.size()},
            {"provenance", provenance.size()},
        }},
    };
}

} // namespace prometheus
