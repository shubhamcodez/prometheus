#include "prometheus/workspace.hpp"
#include "prometheus/config.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdlib>
#include <fstream>
#include <regex>
#include <set>
#include <sstream>

#ifdef _WIN32
#include <windows.h>
#endif

namespace prometheus {

namespace fs = std::filesystem;

static const std::set<std::string> kJunkDirs = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "target", "dist", "build", ".pytest_cache", ".ruff_cache"
};

WorkspaceEngine& WorkspaceEngine::instance() {
    static WorkspaceEngine eng;
    return eng;
}

fs::path WorkspaceEngine::workspace_root() const {
    auto root = ConfigStore::instance().get().workspace_root;
    if (!root.empty()) {
        std::error_code ec;
        fs::path p(root);
        if (fs::is_directory(p, ec)) return p;
    }
    return ConfigStore::instance().repo_root();
}

nlohmann::json WorkspaceEngine::set_workspace_root(const std::string& path) {
    std::error_code ec;
    fs::path p = fs::weakly_canonical(fs::path(path), ec);
    if (ec || !fs::is_directory(p, ec)) {
        return {{"ok", false}, {"error", "Directory does not exist."}};
    }
    ConfigStore::instance().update({{"workspace_root", p.generic_string()}});
    return status();
}

nlohmann::json WorkspaceEngine::status() const {
    auto root = workspace_root();
    return {
        {"ok", true},
        {"linked", true},
        {"root", root.generic_string()},
        {"name", root.filename().string()},
        {"shell_enabled", shell_enabled()},
    };
}

bool WorkspaceEngine::is_ignored(const fs::path& rel) const {
    for (const auto& part : rel) {
        const auto s = part.string();
        if (kJunkDirs.contains(s)) return true;
        if (s == ".env" || s == "llm-keys.json" || s == "prometheus-api-token") return true;
    }
    return false;
}

nlohmann::json WorkspaceEngine::list_tree(const std::string& subdir, int max_entries) const {
    std::error_code ec;
    const auto root = workspace_root();
    const auto base = subdir.empty() ? root : fs::weakly_canonical(root / subdir, ec);
    if (ec || !fs::is_directory(base, ec)) {
        return {{"ok", false}, {"entries", nlohmann::json::array()}, {"error", "Invalid directory"}};
    }

    nlohmann::json entries = nlohmann::json::array();
    int count = 0;
    bool truncated = false;
    auto opts = fs::directory_options::skip_permission_denied;
    for (fs::recursive_directory_iterator it(base, opts, ec), end; it != end && !ec; it.increment(ec)) {
        if (it->is_symlink(ec)) {
            it.disable_recursion_pending();
            continue;
        }
        auto rel = fs::relative(it->path(), root, ec);
        if (ec || is_ignored(rel)) {
            if (it->is_directory(ec)) it.disable_recursion_pending();
            continue;
        }
        if (count >= max_entries) {
            truncated = true;
            break;
        }
        entries.push_back({
            {"path", rel.generic_string()},
            {"name", it->path().filename().string()},
            {"kind", it->is_directory(ec) ? "dir" : "file"},
            {"size", it->is_regular_file(ec) ? static_cast<long long>(it->file_size(ec)) : 0LL},
        });
        ++count;
    }
    return {{"ok", true}, {"root", root.generic_string()}, {"entries", entries}, {"truncated", truncated}};
}

nlohmann::json WorkspaceEngine::read_file_excerpt(const std::string& rel_path, std::size_t max_bytes) const {
    std::error_code ec;
    const auto root = workspace_root();
    fs::path target = fs::path(rel_path).is_absolute() ? fs::path(rel_path) : (root / rel_path);
    target = fs::weakly_canonical(target, ec);
    if (ec || !fs::is_regular_file(target, ec) || !is_path_readable(target)) {
        return {{"ok", false}, {"error", "File not accessible or denied."}};
    }
    std::ifstream ifs(target, std::ios::binary);
    if (!ifs) return {{"ok", false}, {"error", "Cannot open file."}};
    std::string buf(max_bytes, '\0');
    ifs.read(buf.data(), static_cast<std::streamsize>(max_bytes));
    const auto got = static_cast<std::size_t>(ifs.gcount());
    buf.resize(got);
    const bool truncated = ifs.peek() != std::char_traits<char>::eof();
    return {
        {"ok", true},
        {"path", target.generic_string()},
        {"content", buf},
        {"bytes", got},
        {"truncated", truncated},
    };
}

nlohmann::json WorkspaceEngine::write_file(const std::string& rel_path, std::string_view content) const {
    std::error_code ec;
    const auto root = fs::weakly_canonical(workspace_root(), ec);
    const auto target = fs::weakly_canonical(root / rel_path, ec);
    const auto root_str = root.generic_string();
    const auto target_str = target.generic_string();
    if (target_str.rfind(root_str, 0) != 0) {
        return {{"ok", false}, {"error", "Write refused outside linked workspace."}};
    }
    if (!atomic_write_file(target, content)) {
        return {{"ok", false}, {"error", "Failed to write file atomically."}};
    }
    return {{"ok", true}, {"path", target_str}, {"bytes", content.size()}};
}

nlohmann::json WorkspaceEngine::grep_files(const std::string& pattern, const std::string& subdir, int max_hits) const {
    if (pattern.empty()) return {{"ok", false}, {"hits", nlohmann::json::array()}, {"error", "Empty pattern"}};
    std::regex rx;
    bool use_regex = true;
    try {
        rx = std::regex(pattern, std::regex::ECMAScript | std::regex::icase);
    } catch (...) {
        use_regex = false;
    }

    std::error_code ec;
    const auto root = workspace_root();
    const auto base = subdir.empty() ? root : (root / subdir);
    nlohmann::json hits = nlohmann::json::array();
    std::size_t bytes_scanned = 0;
    constexpr std::size_t kByteCap = 16 * 1024 * 1024;

    for (fs::recursive_directory_iterator it(base, fs::directory_options::skip_permission_denied, ec), end; it != end && !ec; it.increment(ec)) {
        if (static_cast<int>(hits.size()) >= max_hits || bytes_scanned >= kByteCap) break;
        if (it->is_symlink(ec)) { it.disable_recursion_pending(); continue; }
        auto rel = fs::relative(it->path(), root, ec);
        if (ec || is_ignored(rel)) {
            if (it->is_directory(ec)) it.disable_recursion_pending();
            continue;
        }
        if (!it->is_regular_file(ec)) continue;
        const auto sz = it->file_size(ec);
        if (ec || sz > 512 * 1024) continue;
        bytes_scanned += static_cast<std::size_t>(sz);

        std::ifstream ifs(it->path());
        std::string line;
        int line_no = 0;
        while (std::getline(ifs, line)) {
            ++line_no;
            const bool matched = use_regex ? std::regex_search(line, rx) : (line.find(pattern) != std::string::npos);
            if (matched) {
                hits.push_back({
                    {"path", rel.generic_string()},
                    {"line", line_no},
                    {"text", line.substr(0, 240)},
                });
                if (static_cast<int>(hits.size()) >= max_hits) break;
            }
        }
    }
    return {{"ok", true}, {"hits", hits}, {"bytes_scanned", bytes_scanned}};
}

static bool is_forbidden_grant_path(const fs::path& p) {
    std::error_code ec;
    auto canon = fs::weakly_canonical(p, ec);
    if (ec) return true;
    // Refuse drive roots (e.g. C:\, D:\, /).
    if (canon == canon.root_path()) return true;
    // Refuse user home folder itself.
#ifdef _WIN32
    const char* home = std::getenv("USERPROFILE");
#else
    const char* home = std::getenv("HOME");
#endif
    if (home && *home) {
        auto hp = fs::weakly_canonical(fs::path(home), ec);
        if (!ec && canon == hp) return true;
    }
    return false;
}

nlohmann::json WorkspaceEngine::list_grants() const {
    const auto p = ConfigStore::instance().data_root() / "folder-grants.json";
    if (std::ifstream ifs(p); ifs) {
        try {
            auto j = nlohmann::json::parse(ifs);
            if (j.is_array()) return j;
        } catch (...) {}
    }
    return nlohmann::json::array();
}

nlohmann::json WorkspaceEngine::add_grant(const std::string& path, const std::string& mode) {
    if (mode != "read" && mode != "read_write") {
        return {{"ok", false}, {"error", "Mode must be 'read' or 'read_write'."}};
    }
    std::error_code ec;
    fs::path p = fs::weakly_canonical(fs::path(path), ec);
    if (ec || !fs::is_directory(p, ec)) {
        return {{"ok", false}, {"error", "Folder does not exist."}};
    }
    if (is_forbidden_grant_path(p)) {
        return {{"ok", false}, {"error", "Drive roots and the user home folder are refused."}};
    }
    auto grants = list_grants();
    const auto norm = p.generic_string();
    nlohmann::json next = nlohmann::json::array();
    for (const auto& g : grants) {
        if (g.value("path", "") != norm) next.push_back(g);
    }
    next.push_back({{"path", norm}, {"mode", mode}, {"added_at", iso_utc_now()}});
    atomic_write_file(ConfigStore::instance().data_root() / "folder-grants.json", next.dump(2) + "\n");
    return {{"ok", true}, {"grants", next}};
}

bool WorkspaceEngine::remove_grant(const std::string& path) {
    auto grants = list_grants();
    nlohmann::json next = nlohmann::json::array();
    bool removed = false;
    for (const auto& g : grants) {
        if (g.value("path", "") == path) removed = true;
        else next.push_back(g);
    }
    if (removed) {
        atomic_write_file(ConfigStore::instance().data_root() / "folder-grants.json", next.dump(2) + "\n");
    }
    return removed;
}

bool WorkspaceEngine::is_path_readable(const fs::path& target) const {
    std::error_code ec;
    const auto norm_t = fs::weakly_canonical(target, ec).generic_string();
    if (ec) return false;
    const auto norm_w = fs::weakly_canonical(workspace_root(), ec).generic_string();
    if (!ec && norm_t.rfind(norm_w, 0) == 0) {
        auto rel = fs::relative(target, workspace_root(), ec);
        return !ec && !is_ignored(rel);
    }
    for (const auto& g : list_grants()) {
        const std::string gp = g.value("path", "");
        if (!gp.empty() && norm_t.rfind(gp, 0) == 0) return true;
    }
    return false;
}

bool WorkspaceEngine::shell_enabled() const {
    if (const char* dis = std::getenv("PROMETHEUS_DISABLE_SHELL"); dis && std::string(dis) == "1") return false;
    if (const char* en = std::getenv("PROMETHEUS_ENABLE_SHELL"); en && *en) {
        return std::string(en) == "1";
    }
    if (ConfigStore::instance().get().dev.enable_shell_override && ConfigStore::instance().is_developer_mode()) {
        return true;
    }
    return !ConfigStore::instance().is_packaged();
}

ExecResult WorkspaceEngine::run_command(const std::string& command, const std::string& cwd, int timeout_sec) const {
    ExecResult res;
    if (!shell_enabled()) {
        res.stderr_text = "Shell execution is disabled.";
        return res;
    }
    const auto t0 = std::chrono::steady_clock::now();
    std::string workdir = cwd;
    if (workdir.empty()) {
        if (const char* env_wd = std::getenv("PROMETHEUS_SHELL_WORKDIR"); env_wd && *env_wd) {
            workdir = env_wd;
        } else {
            workdir = (ConfigStore::instance().data_root() / "prometheus-shell-work").string();
        }
    }

#ifdef _WIN32
    SECURITY_ATTRIBUTES sa{sizeof(SECURITY_ATTRIBUTES), nullptr, TRUE};
    HANDLE out_read = nullptr, out_write = nullptr;
    HANDLE err_read = nullptr, err_write = nullptr;
    if (!CreatePipe(&out_read, &out_write, &sa, 0) || !CreatePipe(&err_read, &err_write, &sa, 0)) {
        res.stderr_text = "Failed to create pipes.";
        return res;
    }
    SetHandleInformation(out_read, HANDLE_FLAG_INHERIT, 0);
    SetHandleInformation(err_read, HANDLE_FLAG_INHERIT, 0);

    STARTUPINFOA si{};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
    si.wShowWindow = SW_HIDE;
    si.hStdOutput = out_write;
    si.hStdError = err_write;
    si.hStdInput = GetStdHandle(STD_INPUT_HANDLE);

    PROCESS_INFORMATION pi{};
    std::string cmdline = "powershell.exe -NoProfile -NonInteractive -Command \"" + command + "\"";
    std::vector<char> mutable_cmd(cmdline.begin(), cmdline.end());
    mutable_cmd.push_back('\0');

    // Create suspended, assign to a Windows Job Object with KILL_ON_JOB_CLOSE so the entire tree is reaped.
    HANDLE job = CreateJobObjectA(nullptr, nullptr);
    if (job) {
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION jeli{};
        jeli.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        SetInformationJobObject(job, JobObjectExtendedLimitInformation, &jeli, sizeof(jeli));
    }

    const BOOL ok = CreateProcessA(
        nullptr, mutable_cmd.data(), nullptr, nullptr, TRUE,
        CREATE_NO_WINDOW | CREATE_SUSPENDED, nullptr, workdir.c_str(), &si, &pi);

    CloseHandle(out_write);
    CloseHandle(err_write);

    if (!ok) {
        CloseHandle(out_read);
        CloseHandle(err_read);
        if (job) CloseHandle(job);
        res.stderr_text = "CreateProcess failed.";
        return res;
    }

    if (job) AssignProcessToJobObject(job, pi.hProcess);
    ResumeThread(pi.hThread);

    auto read_pipe = [](HANDLE h, std::size_t cap) {
        std::string out;
        std::array<char, 4096> buf{};
        DWORD got = 0;
        while (ReadFile(h, buf.data(), static_cast<DWORD>(buf.size()), &got, nullptr) && got > 0) {
            if (out.size() < cap) out.append(buf.data(), std::min<std::size_t>(got, cap - out.size()));
        }
        return out;
    };

    const DWORD wait_rc = WaitForSingleObject(pi.hProcess, static_cast<DWORD>(std::clamp(timeout_sec, 1, 120) * 1000));
    if (wait_rc == WAIT_TIMEOUT) {
        res.timed_out = true;
        if (job) TerminateJobObject(job, 137);
        else TerminateProcess(pi.hProcess, 137);
    }
    DWORD exit_code = 1;
    GetExitCodeProcess(pi.hProcess, &exit_code);
    res.exit_code = static_cast<int>(exit_code);
    res.ok = (!res.timed_out && exit_code == 0);
    res.stdout_text = read_pipe(out_read, 256 * 1024);
    res.stderr_text = read_pipe(err_read, 128 * 1024);

    CloseHandle(out_read);
    CloseHandle(err_read);
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    if (job) CloseHandle(job);
#else
    (void)timeout_sec;
    res.stderr_text = "POSIX runner stub";
#endif
    res.duration_sec = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
    return res;
}

} // namespace prometheus
