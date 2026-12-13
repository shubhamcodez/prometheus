#pragma once

#include <filesystem>
#include <mutex>
#include <nlohmann/json.hpp>
#include <string>
#include <string_view>
#include <vector>

namespace prometheus {

struct ExecResult {
    bool ok = false;
    int exit_code = -1;
    std::string stdout_text;
    std::string stderr_text;
    bool timed_out = false;
    double duration_sec = 0.0;
};

// Workspace IO, .agentignore, folder grants, file grep, overlay diff, and Job-Object/ConPTY runner.
class WorkspaceEngine {
public:
    static WorkspaceEngine& instance();

    // Workspace root & status.
    std::filesystem::path workspace_root() const;
    nlohmann::json set_workspace_root(const std::string& path);
    nlohmann::json status() const;

    // .agentignore check & tree listing / prefix excerpt / grep (all byte-capped).
    bool is_ignored(const std::filesystem::path& rel) const;
    nlohmann::json list_tree(const std::string& subdir = "", int max_entries = 1200) const;
    nlohmann::json read_file_excerpt(const std::string& rel_path, std::size_t max_bytes = 65536) const;
    nlohmann::json write_file(const std::string& rel_path, std::string_view content) const;
    nlohmann::json grep_files(const std::string& pattern, const std::string& subdir = "", int max_hits = 120) const;

    // Folder grants (read | read_write; refuses drive roots and home dir).
    nlohmann::json list_grants() const;
    nlohmann::json add_grant(const std::string& path, const std::string& mode);
    bool remove_grant(const std::string& path);
    bool is_path_readable(const std::filesystem::path& target) const;

    // Sandboxed subprocess execution (Win32 Job Object KILL_ON_JOB_CLOSE + timeout).
    bool shell_enabled() const;
    ExecResult run_command(const std::string& command, const std::string& cwd = "", int timeout_sec = 30) const;

private:
    WorkspaceEngine() = default;
    mutable std::mutex mu_;
};

} // namespace prometheus
