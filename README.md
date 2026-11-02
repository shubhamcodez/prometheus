# Prometheus

Prometheus is a local desktop assistant. You chat with it in a window on your computer. It can help with everyday questions, coding in a linked project, market quotes, and (after you sign in) Google Calendar and Gmail.

This guide is for **version 0.1.5**. You do not need Python, Node, or Rust to use the installer.

## Run the installer

1. Run one installer for this computer. Windows Intel user installer is `Prometheus_0.1.5_x64-setup.exe`. Windows Intel admin installer is `Prometheus_0.1.5_x64-setup-admin.exe`. Windows ARM uses the same two names with `arm64` in place of `x64`. Linux is the `.deb` or `.AppImage` for amd64 or arm64. macOS is the `.dmg` for Apple silicon or Intel. Windows SmartScreen may say the publisher is unknown because this build is not code-signed. Choose **More info**, then **Run anyway**.
2. The user installer is for the current Windows account and does not need administrator rights. The admin installer asks for administrator approval and installs for every account on the PC. Use one of them. Installing both leaves two copies on the machine. In-app updates use the user installer; an admin install is updated by running the next admin installer.
3. If Windows asks to install the **WebView2** runtime, allow it. Prometheus uses it to draw the window.
4. When setup finishes, open **Prometheus** from the Start menu.

If Prometheus is already installed, setup updates that copy in the same folder. It does not add a second app. Close Prometheus before you install an update. Setup stops the app so it can replace its files. If a file is still locked, restart Windows and run the installer again.

### First launch

1. Open **Settings**.
2. Paste an **OpenAI** key, an **xAI** key, or both, then choose **Save keys**.
3. Keys stay in the encrypted store on this PC (`%APPDATA%\Prometheus\secrets`). They are not inside the installer, and the installed app does not use a `.env` file.
4. Go back to chat and send a message.

Without a key, chat cannot reach a cloud model. You can also download a suggested local model from Settings if you want replies to stay on this machine.

### If something looks wrong

- **SmartScreen or antivirus warning.** Unsigned builds and the bundled assistant runtime are often flagged. You can continue if you trust the file you downloaded.
- **Window opens, then nothing answers.** Open Settings and confirm a key is saved, or that a local model finished downloading.
- **“Host shell” tasks do nothing.** In the installed app, terminal commands stay off unless `PROMETHEUS_ENABLE_SHELL=1` is set in the environment before Prometheus starts. Leave this off unless you want Prometheus to run commands on your PC.
- **Google sign-in fails.** In Google Cloud, add the redirect `http://127.0.0.1:8000/auth/google/callback` and the JavaScript origin `https://tauri.localhost`.

## Version 0.1.5

| | |
| --- | --- |
| Version | 0.1.5 |
| Platform | Windows 64-bit |
| Installer | `Prometheus_0.1.5_x64-setup.exe` (current user) or `Prometheus_0.1.5_x64-setup-admin.exe` (all users) |
| Needs | Windows 10 or later, WebView2, and an API key or a downloaded local model |

## Features

- **Chat.** Start a new conversation, search older ones, and keep going later. Say `remember …` to store a fact Prometheus can use again.
- **Voice.** With an xAI key saved, the waveform button on an empty message box starts a spoken conversation in the same chat. Prometheus keeps the thread and your saved memory, and writes each spoken turn back so the next message still knows what you said. Use headphones. The microphone icon only dictates into the box.
- **Ask, Agent, Plan, Architect, and Draft.** Next to the message box: **Ask** answers without editing, **Agent** follows your autonomy setting, **Plan** will not run shell commands, write files, send email, drive the screen, or drive a website, **Architect** writes a proposal and does not copy it onto the project, and **Draft** asks before those actions.
- **Autonomy and spend.** Settings control how much Prometheus may do on its own. A token cap stops a single run that grows too large. Quiet hours hold scheduled routines until the window ends.
- **Coding.** Turn coding mode on in Settings, link a project, and review proposed edits before you apply or discard them. Tests can run for Python, npm, Cargo, and Go projects. Short scripts can run as Python or JavaScript.
- **Office files.** A coding run can build a PowerPoint, Word, or Excel file. A failed layout or formula check means the run is not finished.
- **Custom agents.** A person creates one with a job. Until the scope is clear, it asks what to produce, what it must not do without asking, and whether any of it is scheduled. After that, “Ask <name> to …” runs that other agent and brings the report back. Each agent keeps an Open list of what it still remembers to do.
- **Subagents.** The orchestrator can launch temporary subagents for one goal. Each one reads a `SKILL.md`. They are not saved as custom agents.
- **Finance.** Ask for a quote, a P/E, or a short comparison. Charts and heavier number work run in a local Python sandbox.
- **Google.** After you connect an account, Prometheus can list and edit Calendar events and read or send Gmail. Sending and deleting still wait for your confirmation.
- **Desktop help.** Prometheus can walk through on-screen steps. It asks before it clicks or types for you. If a click does not change the screen, it looks closer at that spot.
- **Browser.** A website, form, or booking is driven from the page’s controls, not your mouse. Pay, buy, and delete are refused. A real page needs Playwright installed on this computer. The built-in practice site does not.
- **Extra folders.** Settings can grant a folder besides the linked project, as read-only or read-write.
- **Plugins.** Enable a connector in Settings. A request that names it calls one tool you have already approved.
- **Web lookup.** A search reads a few of the result pages and cites the URL. If a page cannot be read, the short snippet is used instead.
- **Local model.** Settings can detect your GPU or NPU and download a suggested model so chat does not have to use the cloud. Cloud defaults are OpenAI `gpt-5.4`, xAI `grok-4.7`, Anthropic `claude-opus-5-5`, DeepSeek `deepseek-flash`, GLM `glm-5.3`, and Kimi `kimi-k3.1-pro` (`backend/MODELS.md`).

Useful chat commands:

| Command | What it does |
| --- | --- |
| `/plan` | Switch to Plan for the next task |
| `/recap` | Short summary of the current task |
| `/diff` | Show git status and the current diff |
| `/undo` | Drop the last unapplied workbench change |
| `/doctor` | Check keys, workspace, and git without printing secrets |
| `/usage` | Token totals for recent runs |

## Changelog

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

## Contribution guidelines

Issues and pull requests are welcome. Please keep each change small and easy to review.

1. Do not commit secrets. That includes `.env`, API keys, and OAuth client secrets.
2. Do not edit the checked-in tests under `backend/benchmarks/fixtures/*/tests`. Those files are the benchmark, not the product.
3. Describe what you changed and how you checked it. A short note in the pull request is enough.
4. Match the style of the file you touch. Prefer a small patch over rewriting a whole file.

### Build and test (developers)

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

Browser-only (no desktop window): `npm run dev:all`, then open http://localhost:5173.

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

More detail on the desktop build is in [DESKTOP.md](DESKTOP.md). Agent and coding-harness notes are in [AGENTS.md](AGENTS.md).
