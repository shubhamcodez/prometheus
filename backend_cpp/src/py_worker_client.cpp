#include "prometheus/py_worker_client.hpp"
#include "prometheus/config.hpp"

#include <chrono>
#include <cstdlib>
#include <curl/curl.h>
#include <thread>

#ifdef _WIN32
#include <windows.h>
#endif

namespace prometheus {

static std::size_t curl_write_str(char* ptr, std::size_t size, std::size_t nmemb, void* userdata) {
    auto* s = static_cast<std::string*>(userdata);
    s->append(ptr, size * nmemb);
    return size * nmemb;
}

PyWorkerClient& PyWorkerClient::instance() {
    static PyWorkerClient cli;
    return cli;
}

PyWorkerClient::PyWorkerClient() {
    if (const char* env = std::getenv("PROMETHEUS_PY_WORKER_PORT"); env && *env) {
        try { port_ = std::stoi(env); } catch (...) {}
    }
}

std::string PyWorkerClient::base_url() const {
    return "http://127.0.0.1:" + std::to_string(port_);
}

bool PyWorkerClient::is_healthy() const {
    CURL* curl = curl_easy_init();
    if (!curl) return false;
    std::string resp;
    const std::string url = base_url() + "/health";
    curl_easy_setopt(curl, CURLOPT_URL, url.c_str());
    curl_easy_setopt(curl, CURLOPT_TIMEOUT, 2L);
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, curl_write_str);
    curl_easy_setopt(curl, CURLOPT_WRITEDATA, &resp);
    CURLcode rc = curl_easy_perform(curl);
    long code = 0;
    curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &code);
    curl_easy_cleanup(curl);
    return rc == CURLE_OK && code == 200;
}

bool PyWorkerClient::ensure_running() {
    if (is_healthy()) return true;
    std::scoped_lock lock(mu_);
    if (is_healthy()) return true;
    if (spawn_attempted_) return false;
    spawn_attempted_ = true;

    const auto script = ConfigStore::instance().repo_root() / "backend" / "py_worker" / "server.py";
    if (!std::filesystem::is_regular_file(script)) return false;

#ifdef _WIN32
    std::string cmd = "python \"" + script.string() + "\"";
    std::vector<char> mutable_cmd(cmd.begin(), cmd.end());
    mutable_cmd.push_back('\0');
    STARTUPINFOA si{};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESHOWWINDOW;
    si.wShowWindow = SW_HIDE;
    PROCESS_INFORMATION pi{};
    if (CreateProcessA(nullptr, mutable_cmd.data(), nullptr, nullptr, FALSE, CREATE_NO_WINDOW | DETACHED_PROCESS, nullptr, nullptr, &si, &pi)) {
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
    }
#endif

    for (int i = 0; i < 20; ++i) {
        std::this_thread::sleep_for(std::chrono::milliseconds(150));
        if (is_healthy()) return true;
    }
    return false;
}

nlohmann::json PyWorkerClient::call(std::string_view method, const nlohmann::json& params, int timeout_sec) {
    if (!ensure_running()) {
        return {{"ok", false}, {"error", "Python leaf worker is unavailable. Ensure Python is installed."}};
    }
    CURL* curl = curl_easy_init();
    if (!curl) return {{"ok", false}, {"error", "libcurl init failed"}};

    std::string body = nlohmann::json({{"method", std::string(method)}, {"params", params}}).dump();
    std::string resp;
    struct curl_slist* hdrs = nullptr;
    hdrs = curl_slist_append(hdrs, "Content-Type: application/json");

    const std::string url = base_url() + "/rpc";
    curl_easy_setopt(curl, CURLOPT_URL, url.c_str());
    curl_easy_setopt(curl, CURLOPT_HTTPHEADER, hdrs);
    curl_easy_setopt(curl, CURLOPT_POSTFIELDS, body.c_str());
    curl_easy_setopt(curl, CURLOPT_POSTFIELDSIZE, static_cast<long>(body.size()));
    curl_easy_setopt(curl, CURLOPT_TIMEOUT, static_cast<long>(timeout_sec));
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, curl_write_str);
    curl_easy_setopt(curl, CURLOPT_WRITEDATA, &resp);

    CURLcode rc = curl_easy_perform(curl);
    curl_slist_free_all(hdrs);
    curl_easy_cleanup(curl);

    if (rc != CURLE_OK) {
        return {{"ok", false}, {"error", std::string("py_worker RPC failed: ") + curl_easy_strerror(rc)}};
    }
    try {
        return nlohmann::json::parse(resp);
    } catch (...) {
        return {{"ok", false}, {"error", "Invalid JSON from py_worker"}};
    }
}

} // namespace prometheus
