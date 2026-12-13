cmake_minimum_required(VERSION 3.28)
project(prometheus_backend VERSION 0.5.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 26)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(MSVC)
    add_compile_options(/std:c++latest /W4 /permissive- /EHsc /utf-8 /bigobj)
    add_compile_definitions(_WIN32_WINNT=0x0A00 WIN32_LEAN_AND_MEAN NOMINMAX)
else()
    add_compile_options(-std=c++26 -Wall -Wextra -Wno-unused-parameter)
    if(WIN32)
        add_compile_definitions(_WIN32_WINNT=0x0A00 WIN32_LEAN_AND_MEAN NOMINMAX)
    endif()
endif()

find_package(Threads REQUIRED)
find_package(OpenSSL REQUIRED)
find_package(CURL REQUIRED)

# Locate SQLite3 (works with both MSYS2 clangarm64/ucrt64 and vcpkg)
find_path(SQLITE3_INCLUDE_DIR sqlite3.h)
find_library(SQLITE3_LIBRARY NAMES sqlite3 libsqlite3)
if(NOT SQLITE3_INCLUDE_DIR OR NOT SQLITE3_LIBRARY)
    message(FATAL_ERROR "sqlite3 not found")
endif()

# Locate Boost headers (header-only Boost.Beast + Boost.Asio)
find_path(BOOST_INCLUDE_DIR boost/beast.hpp)
if(NOT BOOST_INCLUDE_DIR)
    message(FATAL_ERROR "Boost.Beast headers not found")
endif()

# Locate nlohmann/json
find_path(NLOHMANN_JSON_INCLUDE_DIR nlohmann/json.hpp)
if(NOT NLOHMANN_JSON_INCLUDE_DIR)
    message(FATAL_ERROR "nlohmann/json.hpp not found")
endif()

add_library(prometheus_core STATIC
    src/config.cpp
    src/auth.cpp
    src/ontology.cpp
    src/memory.cpp
    src/workspace.cpp
    src/inference.cpp
    src/observability.cpp
    src/py_worker_client.cpp
    src/agents.cpp
    src/http_server.cpp
)

target_include_directories(prometheus_core PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}/include
    ${BOOST_INCLUDE_DIR}
    ${NLOHMANN_JSON_INCLUDE_DIR}
    ${SQLITE3_INCLUDE_DIR}
)

target_link_libraries(prometheus_core PUBLIC
    Threads::Threads
    OpenSSL::SSL
    OpenSSL::Crypto
    CURL::libcurl
    ${SQLITE3_LIBRARY}
)

if(WIN32)
    target_link_libraries(prometheus_core PUBLIC
        ws2_32
        mswsock
        crypt32
        pdh
        psapi
        gdi32
        user32
        advapi32
        bcrypt
    )
endif()

add_executable(prometheus-server src/main.cpp)
target_link_libraries(prometheus-server PRIVATE prometheus_core)

enable_testing()
add_executable(prometheus_tests tests/test_all.cpp)
target_link_libraries(prometheus_tests PRIVATE prometheus_core)
add_test(NAME prometheus_unit_tests COMMAND prometheus_tests)
