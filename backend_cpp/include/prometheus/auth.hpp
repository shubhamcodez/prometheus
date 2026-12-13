#pragma once

#include <nlohmann/json.hpp>
#include <optional>
#include <string>
#include <string_view>

namespace prometheus {

// Cryptographic helpers, DPAPI secret box, 64-hex loopback API token, LLM key store, and redaction.
class AuthManager {
public:
    static AuthManager& instance();

    // Returns the active 64-hex loopback API token, creating one if absent/weak.
    std::string local_token();
    std::string rotate_token();
    bool verify_token(std::string_view candidate);

    // Sidecar handshake payload matching src-tauri/src/lib.rs verify_ready_body().
    nlohmann::json ready_payload();

    // DPAPI-backed secret sealing (Windows CryptProtectData) with labeled fallback elsewhere.
    static std::string seal_secret(std::string_view plaintext);
    static std::optional<std::string> unseal_secret(std::string_view envelope);

    // LLM provider API keys (<data>/secrets/llm-keys.json + env / checkout .env fallback).
    std::string get_provider_key(std::string_view provider);
    bool set_provider_key(std::string_view provider, std::string_view key);
    bool delete_provider_key(std::string_view provider);
    nlohmann::json provider_key_status();

    // Deterministic redaction before writing traces, spans, checkpoints, or logs.
    static std::string redact(std::string_view input);
    static std::string sha256_hex(std::string_view data);
    static std::string sha256_file_hex(const std::string& path);
    static std::string random_hex(std::size_t num_bytes);

private:
    AuthManager();
    void load_dotenv_once();

    std::string session_nonce_;
    bool dotenv_loaded_ = false;
    std::unordered_map<std::string, std::string> dotenv_cache_;
};

} // namespace prometheus
