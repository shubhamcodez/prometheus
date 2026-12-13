#include "prometheus/auth.hpp"
#include "prometheus/config.hpp"

#include <algorithm>
#include <array>
#include <cstdlib>
#include <fstream>
#include <iomanip>
#include <openssl/evp.h>
#include <openssl/rand.h>
#include <openssl/sha.h>
#include <regex>
#include <sstream>
#include <vector>

#ifdef _WIN32
#include <windows.h>
#include <wincrypt.h>
#endif

namespace prometheus {

namespace fs = std::filesystem;

static std::string base64_encode(const unsigned char* data, std::size_t len) {
    if (!data || len == 0) return {};
    std::string out(4 * ((len + 2) / 3), '\0');
    int written = EVP_EncodeBlock(reinterpret_cast<unsigned char*>(out.data()), data, static_cast<int>(len));
    if (written < 0) return {};
    out.resize(static_cast<std::size_t>(written));
    return out;
}

static std::optional<std::string> base64_decode(std::string_view b64) {
    if (b64.empty()) return std::string{};
    std::string clean;
    clean.reserve(b64.size());
    for (char c : b64) {
        if (!std::isspace(static_cast<unsigned char>(c))) clean.push_back(c);
    }
    if (clean.size() % 4 != 0) return std::nullopt;
    std::vector<unsigned char> out((clean.size() / 4) * 3);
    int n = EVP_DecodeBlock(out.data(), reinterpret_cast<const unsigned char*>(clean.data()), static_cast<int>(clean.size()));
    if (n < 0) return std::nullopt;
    std::size_t pad = 0;
    if (!clean.empty() && clean.back() == '=') ++pad;
    if (clean.size() >= 2 && clean[clean.size() - 2] == '=') ++pad;
    if (static_cast<std::size_t>(n) < pad) return std::nullopt;
    return std::string(reinterpret_cast<const char*>(out.data()), static_cast<std::size_t>(n) - pad);
}

static bool is_valid_64hex(std::string_view s) {
    if (s.size() != 64) return false;
    bool all_same = true;
    for (char c : s) {
        const bool hex = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F');
        if (!hex) return false;
        if (c != s[0]) all_same = false;
    }
    return !all_same;
}

AuthManager& AuthManager::instance() {
    static AuthManager mgr;
    return mgr;
}

AuthManager::AuthManager() : session_nonce_(random_hex(16)) {}

std::string AuthManager::random_hex(std::size_t num_bytes) {
    std::vector<unsigned char> buf(num_bytes);
    RAND_bytes(buf.data(), static_cast<int>(buf.size()));
    std::ostringstream oss;
    for (auto b : buf) {
        oss << std::hex << std::setw(2) << std::setfill('0') << static_cast<int>(b);
    }
    return oss.str();
}

std::string AuthManager::sha256_hex(std::string_view data) {
    unsigned char hash[SHA256_DIGEST_LENGTH]{};
    SHA256(reinterpret_cast<const unsigned char*>(data.data()), data.size(), hash);
    std::ostringstream oss;
    for (auto b : hash) {
        oss << std::hex << std::setw(2) << std::setfill('0') << static_cast<int>(b);
    }
    return oss.str();
}

std::string AuthManager::sha256_file_hex(const std::string& path) {
    std::ifstream ifs(path, std::ios::binary);
    if (!ifs) return {};
    EVP_MD_CTX* ctx = EVP_MD_CTX_new();
    if (!ctx) return {};
    EVP_DigestInit_ex(ctx, EVP_sha256(), nullptr);
    std::array<char, 65536> buf{};
    while (ifs) {
        ifs.read(buf.data(), static_cast<std::streamsize>(buf.size()));
        const auto got = ifs.gcount();
        if (got > 0) EVP_DigestUpdate(ctx, buf.data(), static_cast<std::size_t>(got));
    }
    unsigned char hash[EVP_MAX_MD_SIZE]{};
    unsigned int len = 0;
    EVP_DigestFinal_ex(ctx, hash, &len);
    EVP_MD_CTX_free(ctx);
    std::ostringstream oss;
    for (unsigned int i = 0; i < len; ++i) {
        oss << std::hex << std::setw(2) << std::setfill('0') << static_cast<int>(hash[i]);
    }
    return oss.str();
}

std::string AuthManager::local_token() {
    const auto p = ConfigStore::instance().data_root() / "secrets" / "prometheus-api-token";
    if (std::ifstream ifs(p); ifs) {
        std::string tok;
        std::getline(ifs, tok);
        while (!tok.empty() && std::isspace(static_cast<unsigned char>(tok.back()))) tok.pop_back();
        if (is_valid_64hex(tok)) return tok;
    }
    return rotate_token();
}

std::string AuthManager::rotate_token() {
    const auto tok = random_hex(32);
    const auto p = ConfigStore::instance().data_root() / "secrets" / "prometheus-api-token";
    atomic_write_file(p, tok + "\n");
    return tok;
}

bool AuthManager::verify_token(std::string_view candidate) {
    const auto expected = local_token();
    if (candidate.size() != expected.size()) return false;
    unsigned char diff = 0;
    for (std::size_t i = 0; i < expected.size(); ++i) {
        diff |= static_cast<unsigned char>(candidate[i]) ^ static_cast<unsigned char>(expected[i]);
    }
    return diff == 0;
}

nlohmann::json AuthManager::ready_payload() {
    std::string launch_nonce;
    if (const char* v = std::getenv("PROMETHEUS_LAUNCH_NONCE"); v && *v) {
        launch_nonce = v;
    }
    std::error_code ec;
    auto dr = ConfigStore::instance().data_root();
    auto canon = fs::weakly_canonical(dr, ec);
    std::string dr_str = (ec ? dr : canon).generic_string();
    return {
        {"ok", true},
        {"product", std::string(kProductName)},
        {"protocol_version", kHandshakeProtocolVersion},
        {"build_version", std::string(kBuildVersion)},
        {"backend_engine", "cpp26"},
        {"session_nonce", session_nonce_},
        {"launch_nonce", launch_nonce},
        {"data_root", {{"path", dr_str}}},
    };
}

std::string AuthManager::seal_secret(std::string_view plaintext) {
#ifdef _WIN32
    DATA_BLOB in_blob{};
    in_blob.pbData = reinterpret_cast<BYTE*>(const_cast<char*>(plaintext.data()));
    in_blob.cbData = static_cast<DWORD>(plaintext.size());
    DATA_BLOB out_blob{};
    if (CryptProtectData(&in_blob, L"PrometheusSecret", nullptr, nullptr, nullptr, CRYPTPROTECT_UI_FORBIDDEN, &out_blob)) {
        auto encoded = base64_encode(out_blob.pbData, out_blob.cbData);
        LocalFree(out_blob.pbData);
        return "dpapi:v1:" + encoded;
    }
#endif
    return "plain:v1:" + base64_encode(reinterpret_cast<const unsigned char*>(plaintext.data()), plaintext.size());
}

std::optional<std::string> AuthManager::unseal_secret(std::string_view envelope) {
    if (envelope.starts_with("dpapi:v1:")) {
#ifdef _WIN32
        auto raw = base64_decode(envelope.substr(9));
        if (!raw) return std::nullopt;
        DATA_BLOB in_blob{};
        in_blob.pbData = reinterpret_cast<BYTE*>(raw->data());
        in_blob.cbData = static_cast<DWORD>(raw->size());
        DATA_BLOB out_blob{};
        if (CryptUnprotectData(&in_blob, nullptr, nullptr, nullptr, nullptr, CRYPTPROTECT_UI_FORBIDDEN, &out_blob)) {
            std::string res(reinterpret_cast<const char*>(out_blob.pbData), out_blob.cbData);
            LocalFree(out_blob.pbData);
            return res;
        }
#endif
        return std::nullopt;
    }
    if (envelope.starts_with("plain:v1:")) {
        return base64_decode(envelope.substr(9));
    }
    return std::string(envelope);
}

static std::string provider_env_var(std::string_view provider) {
    if (provider == "openai") return "OPENAI_API_KEY";
    if (provider == "xai") return "XAI_API_KEY";
    if (provider == "anthropic") return "ANTHROPIC_API_KEY";
    if (provider == "deepseek") return "DEEPSEEK_API_KEY";
    if (provider == "glm") return "ZAI_API_KEY";
    if (provider == "kimi") return "MOONSHOT_API_KEY";
    if (provider == "huggingface" || provider == "hf") return "HF_TOKEN";
    return {};
}

void AuthManager::load_dotenv_once() {
    if (dotenv_loaded_) return;
    dotenv_loaded_ = true;
    if (ConfigStore::instance().is_packaged()) return;
    const auto p = ConfigStore::instance().repo_root() / ".env";
    std::ifstream ifs(p);
    if (!ifs) return;
    std::string line;
    while (std::getline(ifs, line)) {
        if (line.empty() || line[0] == '#') continue;
        auto eq = line.find('=');
        if (eq == std::string::npos) continue;
        auto k = line.substr(0, eq);
        auto v = line.substr(eq + 1);
        while (!v.empty() && (v.back() == '\r' || v.back() == '\n')) v.pop_back();
        if (v.size() >= 2 && ((v.front() == '"' && v.back() == '"') || (v.front() == '\'' && v.back() == '\''))) {
            v = v.substr(1, v.size() - 2);
        }
        dotenv_cache_[k] = v;
    }
}

std::string AuthManager::get_provider_key(std::string_view provider) {
    const auto store_path = ConfigStore::instance().data_root() / "secrets" / "llm-keys.json";
    if (std::ifstream ifs(store_path); ifs) {
        try {
            auto j = nlohmann::json::parse(ifs);
            if (j.is_object() && j.contains(std::string(provider))) {
                const auto& entry = j[std::string(provider)];
                std::string env_str = entry.is_string() ? entry.get<std::string>() : entry.value("sealed", "");
                if (!env_str.empty()) {
                    if (auto plain = unseal_secret(env_str); plain && !plain->empty()) {
                        return *plain;
                    }
                }
            }
        } catch (...) {}
    }
    const auto env_name = provider_env_var(provider);
    if (!env_name.empty()) {
        if (const char* ev = std::getenv(env_name.c_str()); ev && *ev) return std::string(ev);
        load_dotenv_once();
        if (auto it = dotenv_cache_.find(env_name); it != dotenv_cache_.end() && !it->second.empty()) {
            return it->second;
        }
    }
    return {};
}

bool AuthManager::set_provider_key(std::string_view provider, std::string_view key) {
    const auto store_path = ConfigStore::instance().data_root() / "secrets" / "llm-keys.json";
    nlohmann::json j = nlohmann::json::object();
    if (std::ifstream ifs(store_path); ifs) {
        try { j = nlohmann::json::parse(ifs); } catch (...) { j = nlohmann::json::object(); }
    }
    if (!j.is_object()) j = nlohmann::json::object();
    j[std::string(provider)] = {
        {"sealed", seal_secret(key)},
        {"updated_at", iso_utc_now()},
    };
    return atomic_write_file(store_path, j.dump(2) + "\n");
}

bool AuthManager::delete_provider_key(std::string_view provider) {
    const auto store_path = ConfigStore::instance().data_root() / "secrets" / "llm-keys.json";
    nlohmann::json j = nlohmann::json::object();
    if (std::ifstream ifs(store_path); ifs) {
        try { j = nlohmann::json::parse(ifs); } catch (...) { return true; }
    }
    if (j.is_object()) {
        j.erase(std::string(provider));
        return atomic_write_file(store_path, j.dump(2) + "\n");
    }
    return true;
}

nlohmann::json AuthManager::provider_key_status() {
    nlohmann::json out = nlohmann::json::object();
    for (const char* p : {"openai", "xai", "anthropic", "deepseek", "glm", "kimi", "huggingface"}) {
        auto k = get_provider_key(p);
        out[p] = {
            {"configured", !k.empty()},
            {"hint", k.size() > 8 ? (k.substr(0, 4) + "..." + k.substr(k.size() - 4)) : (k.empty() ? "" : "****")},
        };
    }
    return out;
}

std::string AuthManager::redact(std::string_view input) {
    std::string out(input);
    static const std::array<std::regex, 4> kPatterns = {
        std::regex(R"((sk-[A-Za-z0-9_\-]{12,}))"),
        std::regex(R"((xai-[A-Za-z0-9_\-]{12,}))"),
        std::regex(R"((hf_[A-Za-z0-9]{12,}))"),
        std::regex(R"((Bearer\s+[A-Za-z0-9._\-]{12,}))", std::regex::icase),
    };
    for (const auto& rx : kPatterns) {
        out = std::regex_replace(out, rx, "[REDACTED]");
    }
    return out;
}

} // namespace prometheus
