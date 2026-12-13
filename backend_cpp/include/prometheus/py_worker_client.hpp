#pragma once

#include <mutex>
#include <nlohmann/json.hpp>
#include <string>
#include <string_view>

namespace prometheus {

// Lazy loopback JSON-RPC client to backend/py_worker/server.py.
// Spawned ONLY on demand for irreducibly Python ML/tool ecosystems (PyTorch/TRL/Lighteval/UMAP/Playwright/Office/yfinance/sandbox).
class PyWorkerClient {
public:
    static PyWorkerClient& instance();

    bool ensure_running();
    bool is_healthy() const;
    nlohmann::json call(std::string_view method, const nlohmann::json& params = nlohmann::json::object(), int timeout_sec = 60);

private:
    PyWorkerClient();
    std::string base_url() const;

    mutable std::mutex mu_;
    int port_ = 8011;
    bool spawn_attempted_ = false;
};

} // namespace prometheus
