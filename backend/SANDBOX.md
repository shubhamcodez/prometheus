# Coding sandbox

The coding agent runs model-generated code through one runner, `tools/code_exec.py`.

- **Python** (plots, numeric scripts, yfinance) still uses the restricted worker in `tools/sandbox_worker.py`: a child process, a timeout, restricted builtins, and an import allowlist. `run_sandboxed_python` is that path.
- **JavaScript** is written to a fresh directory and run with `node --permission` ([Node.js permission model](https://nodejs.org/api/permissions.html), stable since v22.13 / v23.5). Node allows filesystem read/write only in that directory. Network and child processes are left denied (`--allow-net` and `--allow-child-process` are not passed). Node's own docs describe this as a seatbelt for trusted code: malicious code can bypass it, including by following a relative symlink out of an allowed directory. It is not a kernel sandbox.
- Accepted language names are `python`, `py`, `javascript`, `js`, `node`, `mjs`, and `cjs`. Every other name is rejected, including `powershell`, `pwsh`, `cmd`, `bat`, `batch`, `bash`, `sh`, `exe`, `com`, `ruby`, `perl`, `php`, `go`, `lua`, `r`, `rscript`, `deno`, `bun`, and `dotnet`.

`node` must be on `PATH`. This workspace was checked with Node.js v25.9.0 at `C:\Program Files\nodejs\node.exe`. There is no Poetry dependency for Node, and no Docker dependency.

Workspace **Run** (`tools/workspace_run.py`) uses the same spawner. `.js` / `.mjs` / `.cjs` / `.ts` files use the Node permission model with the linked workspace as the jail. `.py` files run under the normal interpreter so project scripts can use the stdlib; that is separate from the restricted plot worker. PowerShell, Batch, and Bash file Run is a host process with a timeout and a working directory. It is not the Node permission model.

## Allowed Python packages (high level)

- **Stdlib:** `math`, `json`, `itertools`, `functools`, `collections`, `statistics`, `datetime`, `decimal`, `fractions`, `string`, `random`, `re`, `operator`, `copy`, `base64`, `csv`, `hashlib`, `bisect`, `heapq`, `weakref`, `types`, `typing`, `enum`, `warnings`, `textwrap`, `unicodedata`, `email`, `xml`, `xmlrpc`, `gzip`, `zlib`, `binascii`, `struct`, `select`, `hmac`.
- **Data / charts / market data:** `numpy`, `pandas`, `matplotlib`, `mpl_toolkits`, `pylab`, `yfinance`, `idna`, `certifi`, `charset_normalizer`, `dateutil`, `bs4`, `lxml`, `html5lib`, `webencodings`, `soupsieve`, `multitasking`, `platformdirs`, `pytz`, `tzdata`, `frozendict`, `peewee`, `curl_cffi`, `cffi`, `pycparser`, `_cffi_backend`, `typing_extensions`, `protobuf`, `google`, `websockets`, `kiwisolver`, `packaging`, `pyparsing`, `cycler`, `contourpy`, `fontTools`, `PIL`, `zoneinfo`. The Python child sets **`MPLBACKEND=Agg`**.

`requests`, `urllib3`, and `io` are not in that set. `import yfinance` and `import curl_cffi` are allowed. JavaScript is started without `--allow-net`.

## Charts in the chat UI

Print **one line per figure** from Python (no line breaks inside the base64):

```text
PROMETHEUS_IMAGE_PNG:<base64>
```

Example:

```python
import base64, io
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
buf = io.BytesIO()
plt.plot([1, 2, 3])
plt.savefig(buf, format="png")
print("PROMETHEUS_IMAGE_PNG:" + base64.b64encode(buf.getvalue()).decode())
```

The coding agent turns that into a Markdown image so the frontend renders it. A **single stdout line** that is raw PNG base64 (`iVBOR…`) is also detected. `io` is not in `ALLOWED_MODULES`, so the `import io` line in that example is rejected by the worker.

## HTML / SVG live previews

Print one line from Python (raw markup, or base64 of the markup):

```text
PROMETHEUS_PREVIEW_HTML:<div>hello</div>
PROMETHEUS_PREVIEW_SVG:<svg xmlns="http://www.w3.org/2000/svg" width="80" height="40"><rect width="80" height="40" fill="teal"/></svg>
PROMETHEUS_PREVIEW_MERMAID:graph TD; A[Start] --> B[Done]
```

The chat UI renders those fences in a sandboxed iframe (no scripts). You can also put ` ```html ` / ` ```svg ` / ` ```mermaid ` fences in a normal reply.

**Logs & tool cards:** `stdout` in `tool_used`, WebSocket step payloads, retry prompts, and `POST /tools/python-sandbox` responses use **redacted** stdout (chart lines replaced with `[chart image hidden]`) so JSON isn’t huge. The assistant **reply** still contains rendered images. The same endpoint accepts `language` (`python` by default, or `javascript`).

## Process lifetime

On Windows the child is placed in a Job Object with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`. When the job handle closes, the process tree ends. That stops orphaned children after a timeout. It does not hide files or block sockets.

The runner also rejects a script name that resolves outside the scratch directory (`..`, absolute paths).

## Timeouts

The coding agent uses a **45s** sandbox timeout by default (Python network fetches can be slow). The maximum for a snippet is 60s.

## Isolation gap versus Cursor

This runner is a subprocess with a timeout, an interpreter allowlist, a directory jail, and Node's permission model for JavaScript. It is not Cursor's agent sandbox and it is not a Windows AppContainer.

Cursor's desktop sandbox (docs: [Run Modes](https://cursor.com/docs/agent/security/run-modes), engineering note: [Implementing a secure sandbox for local agents](https://cursor.com/blog/agent-sandboxing)) confines the whole command tree:

- macOS: Seatbelt via `sandbox-exec` (files, network, and other process behavior).
- Linux: Landlock plus seccomp, with a Bubblewrap fallback reported by `CURSOR_SANDBOX_LANDLOCK_STATUS`.
- Windows: Cursor runs that Linux sandbox inside WSL2. The Run Modes page does not describe a native Windows sandbox. Network is blocked by default and then opened by an allowlist.

This machine is native Windows. The runner does not use WSL, bubblewrap, Landlock, or Seatbelt. It also does not implement Codex's native Windows sandbox (Microsoft Execution Containers, or the elevated restricted-token plus firewall mode). Those need OS setup this process does not perform.

What a snippet still has, compared with those sandboxes:

- Python user code cannot import `socket`, `requests`, or `urllib3`. `yfinance`, `curl_cffi`, and `websockets` are allowlisted, and those packages can open sockets after import. The confinement is that import list inside the worker, not a syscall filter.
- JavaScript cannot open sockets or spawn processes under Node's permission model, and cannot read or write outside its jail. That enforcement is Node's, not a kernel policy on every descendant if a future Node bug skips the permission check.
- The Job Object does not block file or registry access.
- There is no protected-path list for `.git/config`, no overlay filesystem, and no network domain allowlist.
- A JavaScript file run from the linked workspace may read and write that workspace. A Python file run the same way is a normal interpreter, not the restricted worker.
