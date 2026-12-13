#include "prometheus/auth.hpp"
#include "prometheus/config.hpp"
#include "prometheus/http_server.hpp"
#include "prometheus/inference.hpp"
#include "prometheus/memory.hpp"
#include "prometheus/observability.hpp"
#include "prometheus/ontology.hpp"

#include <cstdlib>
#include <curl/curl.h>
#include <iostream>
#include <string>

int main() {
    curl_global_init(CURL_GLOBAL_DEFAULT);

    // Initialize core singletons so token, ontology WAL, config, and hardware cache are warm before listening.
    auto& cfg = prometheus::ConfigStore::instance();
    auto& auth = prometheus::AuthManager::instance();
    (void)auth.local_token();
    prometheus::OntologyStore::instance().init_if_needed();
    prometheus::MemoryEngine::instance().reload();
    prometheus::ObservabilityHub::instance().sample_telemetry();
    (void)cfg;

    int port = 8000;
    if (const char* env_port = std::getenv("PORT"); env_port && *env_port) {
        try {
            int p = std::stoi(env_port);
            if (p >= 1 && p <= 65535) port = p;
        } catch (...) {}
    }

    prometheus::HttpServer server("127.0.0.1", port);
    server.run();

    curl_global_cleanup();
    return 0;
}
