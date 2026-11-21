# Prometheus — Your assistant, on your computer

<p align="center">
  <img src="src-tauri/icons/icon.png" alt="Prometheus" width="128">
</p>

Prometheus is a desktop AI assistant that runs on your own computer. You talk to it in a window on Windows, macOS, or Linux. It answers everyday questions, codes in a linked project, looks up markets, and — after you sign in — works with Google Calendar and Gmail. The same app can speak, drive a website, and, when you arm it, use the mouse and keyboard.

**On this computer.** Chats, memory, settings, and API keys are stored on this machine. A cloud model receives a prompt when you choose that provider. A downloaded local model answers on the PC. Installed copies keep keys in an encrypted store under the app data folder. A checkout `.env` is for local development and stays out of the installer.

The harness is free. Using Prometheus still allows Quantitative Super Intelligence Labs to use your prompts, chats, files, and other product data to train models. API keys stay out of that training data. The full clause is in the [terms](src-tauri/windows/license.txt).

[Desktop](DESKTOP.md) · [Agents](AGENTS.md) · [Models](backend/MODELS.md) · [Sandbox](backend/SANDBOX.md) · [State machines](docs/state-machines.md)

## Install

This guide is for **version 0.2.0**. The installer includes the assistant runtime. Python, Node, and Rust are for building from source.

| Computer | File |
| --- | --- |
| Windows Intel, current user | `Prometheus_0.2.0_x64-setup.exe` |
| Windows Intel, every account | `Prometheus_0.2.0_x64-setup-admin.exe` |
| Windows ARM | The same two names with `arm64` in place of `x64` |
| Linux | The `.deb` or `.AppImage` for amd64 or arm64 |
| macOS | The `.dmg` for Apple silicon or Intel |

Run one installer. The user installer is for the current Windows account and runs without administrator rights. The admin installer asks for administrator approval and installs for every account on the PC. In-app updates use the user installer. An admin install is updated by running the next admin installer.

Windows SmartScreen may say the publisher is unknown because this build is unsigned. Choose **More info**, then **Run anyway**. If Windows asks to install the **WebView2** runtime, allow it. Prometheus uses it to draw the window.

When Prometheus is already installed, setup replaces that copy in the same folder. Close the app before you install an update. Setup stops the app so it can replace its files. If a file is still locked, restart Windows and run the installer again.

| | |
| --- | --- |
| Version | 0.2.0 |
| Windows | Windows 10 or later, plus WebView2 |
| Needs | An API key, or a local model downloaded from Settings |

## Quick start

1. Open **Prometheus**.
2. Open **Settings**.
3. Paste a key for OpenAI, xAI, Anthropic, DeepSeek, GLM, Kimi, or any combination, then choose **Save keys**.
4. Return to chat and send a message.

Keys stay in the encrypted store on this PC (`secrets/llm-keys.json`). On Windows that folder is `%APPDATA%\Prometheus`. On macOS it is `~/Library/Application Support/Prometheus`. On Linux it is `~/.local/share/Prometheus`, or `$XDG_DATA_HOME/Prometheus`.

Settings can detect the GPU or NPU and download a suggested local model so chat stays on this machine. Cloud defaults are OpenAI `gpt-5.4`, xAI `grok-4.7`, Anthropic `claude-opus-5-5`, DeepSeek `deepseek-flash`, GLM `glm-5.3`, and Kimi `kimi-k3.1-pro`. Model notes are in [backend/MODELS.md](backend/MODELS.md).

If the window opens and nothing answers, confirm a key is saved or that a local model finished downloading. If Google sign-in fails, add the redirect `http://127.0.0.1:8000/auth/google/callback` and the JavaScript origin `https://tauri.localhost` in Google Cloud.

## How it fits together

- The **window** is a Tauri shell around the React UI. The navbar is Chats, Activity, and Settings.
- The **sidecar** is the Python agent runtime on `127.0.0.1:8000`. The desktop app starts it and sends a loopback API token.
- The **orchestrator** plans at most ten steps. Each step is a goal plus a skill. A skill may declare desktop, coding, shell, finance, Google, browser, or an approved plugin tool.
- The **composer** is Ask, Agent, Plan, Architect, or Draft. Ask and Plan answer and keep read-only market data. Agent follows your autonomy setting. Architect writes `.prometheus/architect-proposal.md` and leaves the project tree unchanged. Draft asks before writes.
- **Memory** is on for every turn: chat history, facts, identity files, and a local index. Say `remember …` to store a fact. Retrieved memory is context for the model, and the runtime treats it as untrusted.
- **Custom agents** are profiles you create. Until the job, the boundary, and the cadence are clear, the agent asks. After that, “ask &lt;name&gt; to …” runs that agent and brings the report back. Subagents launched for one goal are temporary and are separate from those profiles.

Voice uses an xAI key. The waveform on an empty composer starts a spoken conversation on the open chat and writes each exchange back into the thread. The microphone button only dictates into the box.

## Highlights

- **Coding.** Link a project, review proposed edits, then apply or discard them. Tests can run for Python, npm, Cargo, and Go. Short scripts run as Python or JavaScript in a local sandbox.
- **Office files.** A coding run can build a PowerPoint, Word, or Excel file. A failed layout or formula check keeps the run open.
- **Finance.** Ask for a quote, a P/E, or a short comparison. Charts stay in the sandbox.
- **Google.** After you connect an account, Prometheus can list and edit Calendar events and read or send Gmail. Sending and deleting wait for confirmation when Draft or your autonomy setting says so.
- **Desktop.** With Screen control set to Armed, Prometheus can click and type. A click that leaves the screen unchanged is followed by a closer look at that spot. Ask, Plan, and Architect refuse the loop before it starts.
- **Browser.** A website, form, or booking is driven from the page’s controls. Pay, buy, and delete are refused in code. A real page needs Playwright. The built-in practice site runs offline.
- **Plugins and folders.** An enabled connector is called by name after you approve the tool. Settings can grant another folder beside the linked project, read-only or read-write.
- **Runs.** Stop, Steer, and Resume stay on the run strip in chat, Activity, and Settings. A token cap stops a single run that grows too large. Quiet hours hold scheduled routines until the window ends.

## Security

Treat model context as untrusted input. Guardrails live in runtime code, including mode gates, path checks, and the browser refusals.

Host shell is **off** in a packaged install. Set `PROMETHEUS_ENABLE_SHELL=1` before Prometheus starts if you want it to run commands on the PC. `PROMETHEUS_ENABLE_SHELL=0` or `PROMETHEUS_DISABLE_SHELL=1` turns it off. In a dev checkout, shell is on. The shell work directory is a convenience path, and it is a weak boundary.

Ask, Plan, and Architect block shell, workspace writes, Google writes, desktop input, and browser actions. Draft, and any autonomy setting that requires a write, waits for approval. Desktop clicks also require Settings → Screen control = Armed.

Read [docs/audit/v0.1.5/SECURITY.md](docs/audit/v0.1.5/SECURITY.md) and [backend/SANDBOX.md](backend/SANDBOX.md) before you widen what a run is allowed to touch.

## Documentation

| Goal | Start here |
| --- | --- |
| Install or build the desktop app | [DESKTOP.md](DESKTOP.md) |
| See how a turn is routed | [AGENTS.md](AGENTS.md) |
| Pick a model or a local GGUF | [backend/MODELS.md](backend/MODELS.md) |
| Run Python or JavaScript safely | [backend/SANDBOX.md](backend/SANDBOX.md) |
| Follow a lifecycle | [docs/state-machines.md](docs/state-machines.md) |
| Read the 0.1.5 audit | [docs/audit/v0.1.5/AUDIT.md](docs/audit/v0.1.5/AUDIT.md) |

Useful chat commands. `/help` prints the manual, and `/commands` lists skills and file-based commands.

| Command | What it does |
| --- | --- |
| `/ask` `/plan` `/architect` | Switch mode for the next task |
| `/recap` | Task, last result, and next step |
| `/diff` | Git status and the current diff |
| `/undo` | Restore the last checkpoint, including reversible shell edits |
| `/doctor` | Check keys, workspace, and git. Secrets stay hidden |
| `/usage` | Token totals for recent runs |
| `/schedule` | Run a turn later, or list and cancel scheduled runs |
| `/model` | Show or switch provider |
| `/effort` | Spend cap: low, medium, or high |

## Development

You need Node 20+, Python 3.11+, Poetry, and Rust.

```powershell
cd backend
poetry install
poetry run uvicorn main:app --host 127.0.0.1 --port 8000 --reload
```

In a second terminal, from the repo root:

```powershell
npm install
npm run tauri:dev
```

Browser-only, with no desktop window: `npm run dev:all`, then open http://localhost:5173.

To produce the installer:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/build-windows.ps1
```

Windows installers are copied to `releases/`. On Linux or macOS, `bash scripts/build-desktop.sh` writes the `.deb`, `.AppImage`, or `.dmg` there. `.github/workflows/desktop-release.yml` builds Windows, Linux, and macOS for Intel and ARM.

Checks that should pass before you open a pull request:

```powershell
cd backend
python -m tests.test_swe_harness
python -m benchmarks.runner --suite gold
```

## Changelog

### 0.2.0

- Launch prep leap from 0.1.6: PR-00 baseline pin, callable surface and trigger registries, and the P0 containment / CI / memory-privacy slice tracked in [docs/release/v0.2.0-RELEASE-NOTES.md](docs/release/v0.2.0-RELEASE-NOTES.md). Runtime F01–F07 fixes land in follow-on PRs.

### 0.1.6

- A compacted chat keeps the last word of a long goal sentence when that sentence starts after the recent-tail cut. The 400-character and 180-character caps are unchanged.

### 0.1.5

- Usage shows local totals for today, 7 days, 30 days, 90 days, a year, and everything saved: requests, tokens, categories, difficulty, and languages.
- Browser, web, and file access stay inside public addresses and granted folders. A corrupt settings file is left on disk instead of being replaced with an empty one.
- Ask mode does not run a queued action. A coding run that the critic rejects does not copy its edits onto the project.

### 0.1.4

- Websites and forms are driven by the controls on the page. Pay, buy, and delete are refused in the app, not only in the prompt.
- Settings can grant an extra folder, read-only or read-write, besides the linked project.
- Web search reads result pages when it can, and falls back to snippets.
- An enabled personal plugin can be called by name after you approve the tool.
- Desktop control looks closer when a click does not change the screen.
- Chats, settings, and repeated lookups stay in memory so a turn does not reload whole files.

### 0.1.3

- A Word, PowerPoint, Excel, or PDF attachment is read as the document’s text. A pasted file path shows as a file in the chat.
- Installing a newer setup replaces the Prometheus already on this PC. It does not add a second copy.

### 0.1.2

- UI polish: Sage Daylight default, logo reduced to the flame on the dark background.

### 0.1.0

New capabilities since the first installer. The surface is still changing, so this stays below 1.0.0.

- Ask and Architect sit beside Agent, Plan, and Draft. Ask answers without edits. Architect writes a proposal and does not copy it onto the project.
- The coding sandbox can run a short JavaScript snippet as well as Python.
- A coding run can build PowerPoint, Word, and Excel files. A failed layout or formula check keeps the run open.
- Settings includes a memory map of stored embeddings.
- Stop, Steer, and Resume stay on the run strip in chat, Activity, and Settings.
- A custom agent asks until its scope is clear, keeps a standing to-do memory, and can ask another custom agent to do a task and report back.
- The orchestrator launches temporary subagents that read `SKILL.md`. Chat defaults are OpenAI `gpt-5.4`, xAI `grok-4.7`, Anthropic `claude-opus-5-5`, DeepSeek `deepseek-flash`, GLM `glm-5.3`, and Kimi `kimi-k3.1-pro`.

### 0.0.2

First desktop installer for everyday use.

- Windows setup file that installs Prometheus for the current user, including the local assistant runtime. Python and Node are not required.
- Settings page for API keys, autonomy, spend cap, quiet hours, identity, and an optional local model download.
- Chat with searchable history, facts memory, and Agent / Plan / Draft.
- Linked-project coding with review before apply, plus finance, Google Calendar and Gmail, and desktop help.
- Packaged installs keep host shell commands off unless you opt in.

## Contributing

Issues and pull requests are welcome. Please keep each change small and easy to review.

1. Leave secrets out of the repo. That includes `.env`, API keys, and OAuth client secrets.
2. Leave the checked-in tests under `backend/benchmarks/fixtures/*/tests` unchanged. Those files are the benchmark.
3. Describe what you changed and how you checked it. A short note in the pull request is enough.
4. Match the style of the file you touch. Prefer a small patch over rewriting a whole file.

## License

Prometheus is published by [Quantitative Super Intelligence Labs](https://www.quantitativesuperintelligencelabs.com). Installing the app means you accept the terms in [src-tauri/windows/license.txt](src-tauri/windows/license.txt).

The harness is free. The same terms give QSI Labs permission to use your data to train, evaluate, and improve models. That can include prompts, chats, files the assistant reads or writes, tool results, voice transcripts, memory, and feedback, including after you uninstall. API keys and other credentials are left out. Questions: quantsuperintelligencelabs@gmail.com.
