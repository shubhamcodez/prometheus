#pragma once

#include <atomic>
#include <nlohmann/json.hpp>
#include <string>
#include <string_view>

namespace prometheus {

struct HttpResponseData {
    int status = 200;
    std::string content_type = "application/json; charset=utf-8";
    std::string body;
};

// Multi-threaded Boost.Beast HTTP/1.1 + SSE server for Prometheus v0.5.0 C++26 backend.
class HttpServer {
public:
    HttpServer(std::string host = "127.0.0.1", int port = 8000);
    ~HttpServer();

    // Pure dispatch function (directly unit-testable without sockets).
    static HttpResponseData dispatch(
        std::string_view method,
        std::string_view target,
        std::string_view body,
        std::string_view token_header);

    // Starts blocking server loop until stop() is called.
    void run();
    void stop();

private:
    std::string host_;
    int port_;
    std::atomic<bool> stopping_{false};
};

} // namespace prometheus
