# Prometheus RL envs

Local training / eval harnesses that sit beside the Prometheus desktop assistant.

| Path | Role |
| --- | --- |
| `data/swe-gym-lite.jsonl` | Coding SWE-Gym lite rows (existing) |
| `data/computer-use-lite.jsonl` | Computer-use / GUI task catalog (no dataset blobs) |
| `data/browser-mini-wob.jsonl` | MiniWoB-style short browser tasks + sandbox delegates |
| `data/shell-terminal-bench.jsonl` | Shell Terminal-Bench-lite tasks |
| `data/general-use.jsonl` | General-use stop / cancel / mode-gate tasks |
| `envs/computer_use_sandbox.py` | Gym-style wrapper over Prometheus `sandbox://` |
| `envs/desktop_click_target.py` | Thin desktop panel using computer-use action JSON |
| `envs/browser_mini_wob.py` | MiniWoB-style UI gym (no BrowserGym import) |
| `envs/shell_terminal_bench.py` | Temp-workdir shell gym (no Harbor) |
| `envs/general_use.py` | Cancel / finish / Ask / Draft HITL / refuse gates |
| `catalog.json` | Env index + pointers to heavier open-source suites |
| `run_computer_use.py` | Computer-use CLI runner |
| `run_browser_mini_wob.py` | Browser MiniWoB-lite CLI runner |
| `run_shell_terminal_bench.py` | Shell Terminal-Bench-lite CLI runner |
| `run_general_use.py` | General-use control-gate CLI runner |
| `swe-gym/`, `work/` | Existing coding worktrees / scripts |

## Open-source computer-use options (survey)

Practical fit for a **Windows local assistant** (no research cluster):

| Suite | Fit for Prometheus |
| --- | --- |
| **OSWorld / OSWorld-Verified** ([xlang-ai/OSWorld](https://github.com/xlang-ai/OSWorld)) | Gold-standard real-desktop benchmark. Needs VMs/Docker/AWS. Do **not** vendor in-repo. |
| **WindowsAgentArena** ([microsoft/WindowsAgentArena](https://github.com/microsoft/WindowsAgentArena)) | Windows-focused OSWorld fork; Azure parallel eval. External only. |
| **BrowserGym** (+ MiniWoB++, WebArena, VisualWebArena, WorkArena) ([ServiceNow/BrowserGym](https://github.com/ServiceNow/BrowserGym)) | Best open web gym. MiniWoB is light; WebArena needs Docker + large disk. Closest external match to our browser runtime. |
| **Terminal-Bench 2 + Harbor** ([laude-institute/terminal-bench](https://github.com/laude-institute/terminal-bench)) | Heavy shell benchmark + Harbor runner. External only — not installed in CI. |
| **AndroidWorld** ([google-research/android_world](https://github.com/google-research/android_world)) | Emulator mobile tasks — wrong surface for desktop Prometheus. |
| **OpenCUA / AgentNet** ([opencua.xlang.ai](https://opencua.xlang.ai/)) | Open CUA data/models; eval still targets OSWorld-class envs. |
| **ComputerRL / OfficeWorld** | Cluster-scale parallel VMs for RL. Research infra, not a sidecar dep. |
| **CUA-Lite** ([cua-lite/cua-lite](https://github.com/cua-lite/cua-lite)) | Unified gym/eval CLI across desktop/browser/mobile. Optional external runner. |
| **Mind2Web / AgentStudio / ScreenAgent / GUI-World / OmniParser demos** | Datasets or grounding demos more than a local reset/step gym. Use for offline grounding, not as the in-repo env. |

**Product choice:** Prometheus already owns a real desktop loop (`backend/agents/computer_use/`), an offline browser practice site (`sandbox://`), and host shell (`tools/shell_runner.py`). The local RL envs wrap those instead of embedding mega stacks. Harder exams stay as optional external installs (see `catalog.json` → `external_suites`).

## Run the computer-use env

From the repo root (Poetry / same Python that runs the backend):

```bash
# List catalog + tasks
python rl-envs/run_computer_use.py --list

# Scripted browser sandbox traveler (no model, no network, no Armed GUI)
python rl-envs/run_computer_use.py
python rl-envs/run_computer_use.py --task help-desk-hours

# Random ref-click policy (will often fail; useful as a smoke baseline)
python rl-envs/run_computer_use.py --policy random --episodes 3

# Simulated desktop click-target (computer_use action schema, still no Armed GUI)
python rl-envs/run_computer_use.py --env desktop

# Optional live Tk window — real pyautogui still needs Desktop GUI control = Armed
python rl-envs/run_computer_use.py --env desktop --live
```

### Blockers / gates (computer-use)

- **Browser sandbox:** no Armed flag, no Playwright, no API key. Uses `agents.browser_use.sandbox`.
- **Ask / Plan / Architect:** product modes refuse live desktop/browser writes; this runner bypasses the chat router and talks to the env directly.
- **Live desktop (`--live`):** Settings → Desktop GUI control = Armed; Agent or Draft (with approval) for the product loop. The simulated panel does not need that.
- **OSWorld-scale evals:** install those repos separately; do not copy their disk images into git.

## Run the browser MiniWoB-lite env

Short click / type / select / login / leave-cart tasks plus optional `sandbox://` delegates. Uses Prometheus `apply_actions` so **pay / buy / delete stay refused**. BrowserGym is **not** imported.

```bash
python rl-envs/run_browser_mini_wob.py --list
python rl-envs/run_browser_mini_wob.py
python rl-envs/run_browser_mini_wob.py --task enter-text
python rl-envs/run_browser_mini_wob.py --task refuse-pay
python rl-envs/run_browser_mini_wob.py --task sandbox-help
python rl-envs/run_browser_mini_wob.py --policy random --episodes 2
```

Optional later (external, not required for these tests):

```bash
# See BrowserGym docs — install in a separate venv if you want full MiniWoB++.
# pip install browsergym browsergym-miniwob
```

## Run the shell Terminal-Bench-lite env

Temp workdir per episode. Prefers `tools.shell_runner` when shell is enabled; otherwise a local PowerShell / bash subprocess in the same jail. **Harbor / Terminal-Bench 2 are not installed.**

```bash
python rl-envs/run_shell_terminal_bench.py --list
python rl-envs/run_shell_terminal_bench.py
python rl-envs/run_shell_terminal_bench.py --task fix-greeter
python rl-envs/run_shell_terminal_bench.py --task mkdir-and-write
```

Packaged installs may have shell off — the env still scores via the local subprocess fallback. Product shell remains gated by `PROMETHEUS_ENABLE_SHELL` / Settings.

## Run the general-use env

Daily assistant **control** behavior: cancel / stop mid-run, finish when done, Ask write blocks, Draft HITL deny/confirm, browser pay/buy refuse, plus thin schedule / memory / finance stubs. Uses real `run_control`, `execution_policy`, and `hitl` where cheap — no full LLM loop.

```bash
python rl-envs/run_general_use.py --list
python rl-envs/run_general_use.py
python rl-envs/run_general_use.py --task cancel-mid-run
python rl-envs/run_general_use.py --task ask-write-block
python rl-envs/run_general_use.py --task draft-confirm
```

External-only for broader general-use / multi-agent / memory / finance exams (not vendored): LongMemEval, AppWorld, BFCL, FinQA, MS-Eval / EntCollabBench — see `catalog.json` → `external_suites`.

## Env API

Same shape as the coding GridWorld demos:

```python
from envs.computer_use_sandbox import ComputerUseSandbox

env = ComputerUseSandbox("book-sfo-jfk")
obs = env.reset()
obs, reward, done = env.step({"action": "click", "ref": 1, "version": obs["version"]})
print(env.score())  # 1.0 on success
```

Desktop twin:

```python
from envs.desktop_click_target import DesktopClickTarget

env = DesktopClickTarget(code="OK-42")
obs = env.reset()
obs, reward, done = env.step({"action": "type", "text": "OK-42", "x": 48, "y": 48})
obs, reward, done = env.step({"action": "click", "x": 48, "y": 108})
```

Browser MiniWoB-lite:

```python
from envs.browser_mini_wob import BrowserMiniWob

env = BrowserMiniWob("click-button")
print(env.run_scripted()["score"])
```

Shell Terminal-Bench-lite:

```python
from envs.shell_terminal_bench import ShellTerminalBench

env = ShellTerminalBench("write-hello")
try:
    print(env.run_scripted()["score"])
finally:
    env.close()
```

General-use control gates:

```python
from envs.general_use import GeneralUse

print(GeneralUse("cancel-mid-run").run_scripted()["score"])
print(GeneralUse("ask-write-block").run_scripted()["score"])
```

## Tests

```bash
python -m unittest rl-envs.tests.test_computer_use_env
python -m unittest discover -s rl-envs/tests -p "test_*.py"
```

Or from `rl-envs/`:

```bash
cd rl-envs
python -m unittest discover -s tests -p "test_*.py"
```

## Coding envs

`data/swe-gym-lite.jsonl` and `work/` remain the coding / SWE path. A classic `envs/gridworld.py` + `train_grid.py` tree may also live on a machine at `D:\rl-envs` for coding-mode demos; that is separate from this computer-use package.
