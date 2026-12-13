#pragma once

#include <mutex>
#include <nlohmann/json.hpp>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

namespace prometheus {

struct MemoryItem {
    std::string id;
    std::string kind; // "fact" | "episodic" | "summary"
    std::string key;  // e.g. "name", "timezone", "editor", "stack", "goal", "project"
    std::string text;
    std::vector<float> embedding;
    std::vector<std::string> neighbors;
    double importance = 0.5;
    double strength = 7.0; // decay days
    double ts_start = 0.0;
    double ts_end = 0.0;
    double last_used = 0.0;
    int uses = 0;
};

struct MemoryHit {
    MemoryItem item;
    double score = 0.0;
};

struct ChatMessage {
    std::string role;
    std::string content;
    double ts = 0.0;
    nlohmann::json meta = nlohmann::json::object();
};

class MemoryEngine {
public:
    static MemoryEngine& instance();

    // SIMD cosine similarity (ARM64 NEON / AVX2 / scalar fallback).
    static float simd_cosine(const std::vector<float>& a, const std::vector<float>& b);

    // Memory index (<data>/memory/items.jsonl + strength.json).
    void reload();
    MemoryItem upsert_fact(std::string_view text, std::string_view explicit_key = "", const std::vector<float>& embedding = {});
    bool delete_item(std::string_view id);
    std::vector<MemoryHit> search(std::string_view query, const std::vector<float>& query_emb = {}, int top_k = 6);
    nlohmann::json list_facts() const;
    nlohmann::json status_payload() const;

    // 2D PCA projection of stored embeddings for GET /memory/map.
    nlohmann::json projection_map_payload() const;

    // Deterministic first-person write-back fact extractor (zero chat-model call).
    std::optional<MemoryItem> extract_and_store_writeback(std::string_view user_text);

    // Identity files (<data>/identity/SOUL.md, USER.md, MEMORY.md).
    nlohmann::json get_identity_files() const;
    bool set_identity_file(std::string_view name, std::string_view content);

    // Prompt assembly: stable prefix (identity + core facts in key/id order) + dynamic retrieved context.
    nlohmann::json assemble_turn_context(std::string_view user_query, std::string_view chat_id = "");

    // Append-only JSONL chat log (<data>/chats/<id>.jsonl).
    nlohmann::json create_chat(std::string_view title = "New chat");
    nlohmann::json list_chats() const;
    std::optional<nlohmann::json> load_chat(std::string_view chat_id) const;
    bool append_chat_message(std::string_view chat_id, const ChatMessage& msg);
    bool delete_chat(std::string_view chat_id);
    nlohmann::json search_chats(std::string_view query, int limit = 20) const;

    // Bookmarks (<data>/memory/bookmarks.json).
    nlohmann::json list_bookmarks() const;
    nlohmann::json add_bookmark(const nlohmann::json& bm);
    bool delete_bookmark(std::string_view id);

private:
    MemoryEngine();
    void persist_locked() const;
    void persist_strength_locked() const;

    mutable std::mutex mu_;
    std::vector<MemoryItem> items_;
};

} // namespace prometheus
