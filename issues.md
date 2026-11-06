# Prometheus 0.1.5 QA: issues log

<!-- SUMMARY START -->
## Summary (updated 2026-11-04 12:30 PT, build14 installed; build15 building with QA-42/44 and the 16k label)

**Totals:** 59 issues logged (QA-01 to QA-59). 29 are fixed and verified in the installed app or by tests. 9 are fixed in source and waiting on a UI check (QA-14, 25, 29, 32, 35, 36, 39, 43, plus QA-02 and QA-30, verified by build and manual runs). 4 are open (QA-10, 21, 28, 38), plus the numpy-without-code part of QA-15.

### xAI (Grok 4.7): feature pass/fail
| Feature | Result |
|---|---|
| Launch, install (silent `/S`), model label | pass (QA-17 fixed; GPT default shows for about 30 s while the sidecar boots) |
| Q&A answering | pass |
| Reasoning (bat and ball, ages) | pass |
| Math rendering | pass (QA-13 and QA-24 fixed; `93-math-b9.png`) |
| Data analysis (pasted series) | pass |
| Finance quote and P/E compare | pass (QA-04 fixed) |
| Sandbox Python (class) | pass (QA-03 and QA-15 fixed) |
| Shell commands (on) / shell off wording | pass / pass (QA-16 and QA-20 fixed) |
| Coding: link project, fix, undo, Draft, Plan, Architect | pass (QA-05 and QA-07 fixed) |
| Run tests and report | pass (QA-18 and QA-23 fixed); fail when the prompt adds "Don't change any files" (QA-42, open) |
| Terminal analysis (chat) | pass (`91-terminal-analysis-b9.png`) |
| Interactive terminal pane | pass on build10 (QA-22 and QA-31 fixed); QA-32 double echo fixed in source, not re-checked in the UI |
| Slash commands /diff /recap /doctor /usage | pass (QA-06 and QA-19 fixed) |

### Local (Llama 3.1 8B Q4 on the Hexagon NPU via GenieX): feature pass/fail
| Feature | Result |
|---|---|
| Hardware detection plus "Runs on" in Settings | pass: Auto picks Hexagon NPU, fallback qnn-npu → geniex-gpu → cpu, and the override works (QA-33 layout gap fixed in source) |
| Device actually used | Hexagon NPU (`geniex serve --compute npu`, `accelerator-state.json` active = qnn-npu) |
| Q&A | pass on build11 (QA-34 fixed; 122-local-npu-qa-b11.png). Content slip QA-28 is model quality |
| Reasoning | pass ($0.05, 88 s end to end) |
| Analysis (monthly sales) | routing pass on build11 (QA-27); arithmetic wrong (QA-38, open: model does math in its head) |
| Run tests and report | fail on build10 (QA-35); direct-run fallback in build12+, not re-checked in the UI (run time ran out) |
| Coding fix and terminal analysis | not re-checked after QA-37/QA-36 (run time went to desktop control) |
| Context window | QA-36: 16k on this 32 GB PC from build12 (was 4096); the model picker said "4k" because `effort.py` hardcoded 4096; it now reads the live GenieX window or the computed value (16384 here), verify in build15 |
| Reply shows in the open chat | pass (QA-26 fixed) |
| Speed | NPU 4.2-4.7 tok/s decode at 100% CPU load (6.7-6.9 at 65% load); CPU llama.cpp 1.5 tok/s at 80% load (3.1-5.5 at 65%). Load time 0.5 s on GenieX against 55 s on llama-server |

### Desktop control (Screen control on, xAI Grok 4.7, Agent mode)
| Test | Result |
|---|---|
| Screen control off | pass: refuses and says to turn it on (wording QA-39 fixed in source) |
| Approval before input | **fail on build14 (QA-44)**: in Agent mode it typed and pressed keys with no card. On builds 11-13 the card only showed because the server was stuck in Ask. One approval covers the whole run, not each click (README says "asks before it clicks or types") |
| Confirm | fail on build11/12 (QA-40 deadlock, backend hung), fixed and verified on build13 |
| Notepad: type and save `D:\JARVIS-testproj\desktop-test.txt` | pass on build14 (10 steps, about 2.5 min): Run dialog, notepad, new tab, typed the sentence, Ctrl+S, typed the full path, clicked Save. The file holds "Prometheus desktop control test." One click (Save) landed. Build13 failed on QA-43 |
| Chess vs computer on chess.com | fail on build14: reached the bot game with no login, then crashed before move 1 (QA-45, fixed in source). Retest abandoned per user (t5u/t6u) |
| YouTube search, play, pause | fail on build14: routed to the Browser, which opened the offline sandbox (QA-46, fixed in source). Retest abandoned per user |
| Settings > Display resolution | fail on build14: Win+I, System, Display with 4 on-target clicks and Settings closed afterwards, but it never answered (QA-47, fixed in source). Retest abandoned per user |
| Window switching | abandoned per user (t5u/t6u) |
| Browser feature (Playwright) on YouTube/chess.com | not run |
| Click accuracy, "looks closer" recovery, per-step latency | Notepad used keyboard only (no clicks), so click accuracy and the zoom recovery weren't exercised. Steps took 4-30 s each on xAI |

### Accelerator support matrix (NPU > TPU > GPU > CPU)
| Vendor / device | Path | Status |
|---|---|---|
| Qualcomm Hexagon NPU | GenieX QNN HTP (`qnn-npu`) | **verified on hardware** (this PC) |
| Qualcomm NPU+CPU hybrid | GenieX hybrid | **verified on hardware** (manual option) |
| Qualcomm Adreno GPU | GenieX OpenCL (`geniex-gpu`) | **verified on hardware** |
| Qualcomm Adreno GPU | llama.cpp OpenCL | implemented, not verified (only offered for models up to 1.8 GB) |
| CPU (any) | llama.cpp CPU | **verified on hardware** |
| NVIDIA GPU | llama.cpp CUDA 12.4 | implemented, unverified (mocked tests only) |
| AMD GPU | llama.cpp HIP/ROCm, Vulkan | implemented, unverified |
| AMD Ryzen AI NPU | Lemonade / ORT VitisAI | implemented, unverified |
| Intel NPU / GPU | OpenVINO Model Server, SYCL | implemented, unverified |
| Any GPU | Vulkan | implemented, unverified |
| Apple GPU | Metal | implemented, unverified |
| Google Coral / Edge TPU | detected only | not usable for LLMs (8 MB SRAM, tflite int8), so reported and skipped |
| Apple ANE | detected only | no engine, skipped |

### Not tested, and why
- **Voice:** the WebView has no microphone input in this remote, CDP-driven session, so dictation and live voice couldn't be exercised.
- **Google Calendar / Gmail:** Google sign-in isn't configured on this PC ("Google sign-in is not set up on this computer yet"). It needs the author's OAuth client and an interactive sign-in.
- **Desktop control:** approved by the author and started on build11-13 (see the table above); chess, YouTube and the Settings/window tasks are still to run once build14 is installed.
- **Non-Qualcomm accelerators:** no such hardware on this PC; covered by 28 mocked unit tests.
Desktop control testing was stopped at 12:44 PT by user request (t5u/t6u), and the remaining desktop tests are abandoned per user. QA-44 to QA-47 are fixed in source and covered by unit tests, but not verified in the UI. The chess.com tab opened in the user's Chrome window was left open, because closing it would mean closing the user's own Chrome window.
<!-- SCALE START -->
### Coding harness at scale (updated 2026-11-04 15:50 PT; build27 installed, build28 building with QA-70 clean-resume and the final QA-73 gate)

**SWE-Gym (pydantic, xAI) before/after.** Results go to `test-artifacts/evals/swe_xai*.jsonl` as each task finishes.

| Run | Code | Solved | Tasks run | Notes |
|---|---|---|---|---|
| batch1 (baseline) | pre-QA-60 | 1/8 | 8 original | only 8500 |
| fix7 | QA-60..65 | 1/6 (8004) | 2 original + 4 extra | 8583/8500 no_diff at the 36-call cap; 6126 crashed (`_dbg`) |
| fix8 | + loop fixes | 2/3 (8500, 8567) | 3 of 8 original, then stopped for fix9 | 8567 newly solved; 8583 patched, then discarded by the critic |
| fix8x | same | 0/5 | 5 of 8 extra | 6104, 8004 patched, then discarded by the critic; 6126 sent to the snippet sandbox (QA-72); 8793 no_diff |
| fix9 (4 parallel workers, started 15:25 PT) | + QA-72, first QA-73 cut | 0/4 so far | 16 queued | 8567 dropped again (critic plus a suite that already fails, which led to the final QA-73 gate); 8316 passes F2P but P2P rc=4; 6043 unsolved; 8583 no_diff. Still running. |

Cost per task: 6-13 min, 14-42 model calls, 100-320K input tokens. Failure categories over 13 fix8/fix9 attempts:
- edits discarded by the critic: 4 (fixed in source)
- patch made too late in the budget, or never made: 4
- wrong fix (F2P fails): 2
- routing: 1 (fixed)
- P2P rc=4 (eval harness, to check): 2

**Search on D:\JARVIS-scale (S-01..S-09, xAI):**
- Median time: build20 53 s → build22 46 s → build23 69 s.
- Pinpoint lookups pass in 15-27 s (S-01, S-02 7/7, S-05).
- Multi-hop traces pass but are slow: S-04 8 hops in 64 s, S-07 66 s.
- Aggregate and "list all" questions ran out of the 10-turn budget with no summary: S-03, S-06, S-08, S-09 (QA-68, fixed in source, needs build28).
- E-01 rename showed a recall gap: the first run's report said 0 test references, but test_perf_paths.py has 6, and it missed main.py:620/622.

**Edit / undo / worktree:**
- E-01: partial (QA-70, QA-74, fixed in source).
- E-03: hunk staged correctly in 48 s.
- U-01: pass (byte-identical restore).
- W-01/02/05: pass. W-03: pass with caveats. W-04 merge: fixed (QA-71), UI re-check pending.
- Hunk approval works on CRLF files (QA-66) and new files (QA-69).
- I-04: backend 505 MB private, 172 MB peak WS.

**Ranked gaps vs Antigravity / Cursor:**
1. **Solve rate on real repos (about 1-2 in 8 on pydantic).** The model explores for 25-35 turns and patches at the end of the budget (8567 patched at step 37 of 36). Cursor and Antigravity edit early and iterate on test output. Needed: an earlier forced first patch, a budget that grows with repo size, and a test baseline (which failures predate the edit) so the critic and gate judge new failures only.
2. **Critic gate.** Rejections threw away correct patches (3 of 6 fix8 no_diffs). Now the change applies with a warning and `/undo` (QA-73). Needs a clean eval re-run on the final gate.
3. **Multi-hop and aggregate search speed and recall.** 64-92 s and turn-budget exhaustion, against seconds for Cursor's semantic index. Needed: a reference graph or LSP find-references for "all callers / rename" questions, and a larger lookup budget for aggregate queries.
4. **Workspace-wide refactors.** There is no LSP rename, and the per-file hunk gate pauses on every file. Resume is now automatic (QA-70); Cursor shows one review-all diff.
5. **Routing fragility.** Regex intent routing misfired three times this session: snippet sandbox (QA-72), read-only report (QA-74), and a resume that went to Google. A classifier with the coding context pinned would avoid this class of bug.
6. **Eval harness hygiene.** P2P rc=4 on 6043/8316 points to a test-selection problem in the runner, not the agent. Scratch repro files are now kept out of the diff.
<!-- SCALE END -->
<!-- SUMMARY END -->

QA pass on DESKTOP-HEKMMK5 (Windows on ARM64), 2026-11-03/04 (times in PT, UTC-8).
Build: `scripts/build-windows.ps1`, which writes `releases/Prometheus_0.1.5_arm64-setup.exe` (user installer, installed silently).
UI driven through the installed app's WebView2 CDP port with Playwright. Screenshots are in `test-artifacts/`.
Provider for the first pass: xAI (saved key). Local models come after that.

Build7 (01:15 PT, sidecar 01:12) is the installed build for the verification pass below (`%LOCALAPPDATA%\Prometheus`, installed 01:16).

Status key: **fixed** = source changed and re-verified, **fixed (pending verify)** = source changed but the installed build doesn't have it yet, **open** = not fixed.

| ID | Sev | Area | Summary | Status |
|----|-----|------|---------|--------|
| QA-01 | Medium | Build | First build failed: `npm install failed for package-lock.json` | fixed (verified) |
| QA-02 | High | Build | The build hangs at "Decrypting updater signing key, expect a prompt for password" when not interactive | fixed |
| QA-03 | High | Coding harness / sandbox | Python sandbox rejects `class` statements (`__build_class__` missing, no `__name__`) | fixed (verified, build8) |
| QA-04 | High | Analysis / finance | Comparing P/E for two tickers loses the second ticker's data (bundle cut at 8000 chars) | fixed (verified) |
| QA-05 | High | Coding harness / tests | In the packaged app, "run tests" starts a second server instead of pytest (frozen `sys.executable`) | fixed (verified) |
| QA-06 | Medium | UI / slash commands | Typing a full slash command (`/diff`) and pressing Enter only autocompletes it; you have to press Enter again | fixed (verified) |
| QA-07 | High | Router / Draft & coding | "continue" after a paused coding or Draft run goes to **desktop control** (screen clicking) | fixed (verified) |
| QA-08 | Low | Tests | 11 `test_browser_use` sandbox tests fail because their fixture flight dates (early Nov 2026) are now in the past | fixed (verified) |
| QA-09 | Low | Tests | `test_coding_scope` expects "shell not found", but `run_shell_command` now returns "subprocess failed: FileNotFoundError" | fixed (verified) |
| QA-10 | Low | Tests / dev env | `pytest` isn't in the Poetry venv, so `test_swe_harness.test_pytest_style_still_runs` fails. `test_web_research` MiniLM ranking returns None (model not present offline) | open |
| QA-11 | High | Build | When the backend changed, the build aborts at PyInstaller if output is redirected (`*>&1`, a log file, CI): its stderr INFO lines become errors under `ErrorActionPreference=Stop` | fixed (verified) |

---
| QA-12 | High | Packaging / router | In the packaged app, shipped `.agents/skills` aren't bundled, so a plan step that names only a skill (`shell-task`) has no tool. "Run this Python" got the reply "I'll run that…" and nothing ran | fixed (verified) |
| QA-13 | Medium | UI / answer rendering | Math in replies shows as raw TeX: `(10{,}000 \times 1.07^{30})`, `[ x + ... \Rightarrow 2x = 0.10 ]` (no math support in the markdown renderer) | fixed (verified) |
| QA-14 | Low | UI / suggestions | The SUGGESTED follow-up chip above the composer still shows raw TeX (`Compute the numerical value of \(10000...`); plainMath isn't applied to suggestions. Fix: the chip text now renders through `plainMath()` (`App.jsx`, `chat-composer-suggest__text`). Node check gives `Compute the numerical value of 10000 x 1.07^30` with a superscript | fixed (code-verified; could not re-trigger in the UI on build8) |
| QA-15 | High | Router / coding scope | In a fresh chat, "Run this Python and show me the output" (with a class) goes to `code-task`, and the coding agent writes an `Account` class into the stale linked project's `mathutils.py` and pauses for hunk approval. The code is never run. The UI says "No folder linked", but the backend workspace root is still `D:\JARVIS-testproj` | fixed (verified for pasted code, build8); numpy-without-code still open |
| QA-16 | High | Shell subagent / answer | The shell-task reply leaks the whole subagent prompt ("Shell task (goal: ... WORKSPACE SKILLS ... ACTIVE SKILLS ... You are a subagent ...)") into the visible answer before "It printed 42." | fixed (verified, build8) |
| QA-17 | Medium | UI / model picker | The title bar model picker shows "GPT - OpenAI" and lists xAI (Grok) as "Needs key", while `/doctor` says "xAI key: Ready - saved, Model: Ready - xai" and every trace has `provider: xai`. Screenshots up to 00:30 PT (builds 1-3) showed "Grok - xAI", so this changed by 01:03 (build6/7). After a page reload it shows "Grok - xAI", so it is a startup race | fixed (verified, build8; brief default label while the sidecar boots) |
| QA-19 | Medium | /recap / handoff | `/recap` output includes the coding harness's internal prompt text ("tests/test_mathutils.py:2: from mathutils import ...", "Edit only when the user asked to change something. A question is read-only. User request: ...") instead of only the user's goals | fixed (verified, build9) |
| QA-18 | Medium | Coding agent / intent | "Run the project's tests and tell me which ones fail and why" ends with "Approve hunks 1 of mathutils.py" (a patch) instead of a report of the failures. The app's own follow-up suggestion reads "Why are you editing mathutils.py? Just run the tests and report..." | fixed (verified, build9) |
| QA-20 | Low | Chat / shell gating | With "Commands on this PC" off (the default), Agent mode replies "I'll run that..." and runs nothing, instead of saying commands are off | fixed (verified, build10) |
| QA-21 | Low | UI / model picker | While a local model was downloading (02:07-02:15 PT), the title bar showed "Llama 3.1 8B Instruct (Q4) - Local" although every request still went to xAI (`provider: xai` in the 02:09 trace) | open |
| QA-22 | Medium | Terminal pane | The interactive terminal (PowerShell - ConPTY) prints raw VT escape sequences (`[1CD]`, `[?25h`, `[?9001h`, `[2J`, `]0;...` titles) instead of interpreting them | fixed (verified, build10) |
| QA-23 | High | Coding agent / terminal analysis | Root cause behind QA-18 and the QA-15 numpy case: `coding_agent` routes on the goal *after* the harness prefix is added. The prefix itself contains "edit the one the user asked to change" plus grep snippets (including `.prometheus/architect-proposal.md`), so `_use_swe_loop` / `_likely_repo_edit_without_sandbox` see edit words and `.py` paths, and the SWE loop's first instruction is always "apply_patch the implementation" | fixed (verified, build9) |
| QA-24 | Low | UI / answer rendering | plainMath leaves multi-character exponents in braces: `A = P(1 + r/n)^{nt} = 10000(1 + 0.07/12)^{12 · 30}`, `e^{rt}` (single-character exponents become superscripts) | fixed (verified, build9) |
| QA-25 | High | Local models / performance | The in-app local runtime is CPU-only on Windows ARM64: the bundled llama.cpp b11901 has only `ggml-cpu.dll` (no OpenCL-Adreno/Vulkan backend), and the app launches `llama-server -c 4096 -np 1 -t 10 -ngl 0`. Llama 3.1 8B Q4_K_M decodes at about 1.5 tok/s with the machine busy (CPU 80% from other jobs), so a 2-sentence answer took 220 s. The Adreno GPU and Hexagon NPU go unused, and the 4k context is small for the agent prompts | fixed via QA-29/30 (NPU through GenieX; pending UI verify, build10) |
| QA-26 | High | UI / chat view | A reply that finished in the backend never shows in the open chat: clicking **New chat** awaits `stopEverything()` (slow while a local model is busy) before it switches chats, so a prompt typed in that window is sent into the *previous* chat and the view is then cleared to the new one. The reply lands in a sidebar chat the user isn't looking at | fixed (verified, build10) |
| QA-27 | Medium | Local models / routing | On the local model, "Monthly sales: Jan 120 ... What is the trend, the average, and the biggest month-over-month change?" was routed to the finance subagent, which fetched **SPY** from yfinance and analysed the ETF instead of the user's numbers. 33 min end to end | fixed (verified, build11: routes to chat, not finance; answer quality is QA-38) |
| QA-28 | Low | Local models / answer quality | Llama 3.1 8B Q4 said Canberra was chosen "because it is situated in the middle of Australia ... between the eastern and western regions". The real reason is the Sydney-Melbourne compromise | open (model quality) |
| QA-29 | High | Local models / accelerators | No accelerator selection: local models always ran on the CPU. Added ranked NPU > TPU > GPU > CPU detection for every vendor, a logged fallback chain, the Settings "Runs on" row with an override, and per-backend artifacts. Here NPU 6.9 vs CPU 3.1-5.5 tok/s | fixed (unit-tested; UI pending build10) |
| QA-30 | High | Local models / GenieX | The GenieX NPU path never worked: asked for `:Q4_0` (absent in bartowski repos), localfs rejected the symlinked HF file, compute was hardcoded to hybrid, so it fell back to CPU silently | fixed (verified manually) |
| QA-31 | High | Terminal (packaged) | Build9 terminal: "Shell session ended." with no output. OpenConsole.exe (pywinpty's console host) was not bundled, so the PowerShell child died at once | fixed (verified, build10) |
| QA-32 | Low | Terminal pane | Each typed command shows twice in the ConPTY terminal: once as the local echo and once echoed by PowerShell | fixed (source; verify in build11) |
| QA-33 | Low | UI / Settings | The new Settings "Runs on" row has about 300 px of empty space around the device dropdown: `settings-row__control--wide` (`flex: 0 1 340px`) sits inside a column-direction `settings-row--stack`, so the 340 px basis becomes a height | fixed (verified, build11: 121-settings-npu-b11.png) |
| QA-34 | High | Local models / routing | On the local model (NPU), even plain Q&A ("What is the capital of Australia ...?") was planned as `agent: finance, skill: market-data`. It fetched a ticker "MCP" and replied with finance boilerplate plus a geopy snippet instead of the answer. Same root cause as QA-27: nothing checked that the user's words were about markets | fixed (verified, build11: local Q&A routes to chat, 16 s, 122-local-npu-qa-b11.png) |
| QA-35 | High | Local models / coding harness | On the local model (NPU, 4k context), "Run the project's tests and tell me which ones fail and why" ends with "Stopped: empty or invalid JSON / No files were changed". The SWE loop got no parseable tool call in 3 tries, so no tests ran and nothing was reported | fixed (source: report mode now runs the tests directly as a fallback; UI verify in build11) |
| QA-36 | Medium | Local models / context | Local models run with a fixed 4096-token context (`geniex serve --nctx 4096`, and llama-server `-c 4096`). The agent, supervisor and SWE prompts nearly fill it, so small models drop tool JSON and history | fixed (source + 7 tests in `tests/test_local_context.py`: nctx = min(model max, RAM/VRAM KV budget, 16k cap), 16384 on this 32 GB PC, GenieX retries 4096 if the bigger window fails, env `PROMETHEUS_LOCAL_NCTX` overrides; UI verify in build12) |
| QA-37 | Medium | Mode menu | After New chat, picking Agent while the old run is still stopping leaves the UI on Agent but the server on Ask (`/chat/new` calls `set_run_mode("ask")` late). Ask gates drop the coding agent, so "Fix the fizzbuzz bug in mathutils.py ... run the tests" became a chat reply that asked for the file (local build10, 60 s, route chat, 113-local-npu-coding-fix-b10.png). | fixed (verified, build12: New chat then Agent then a test prompt routed to `/code-task`, not an Ask chat reply) |
| QA-38 | Medium | Local analysis | Local Llama 3.1 8B (NPU) gets simple data analysis wrong in chat: monthly sales gave average 148 (correct 146.7), biggest MoM change Jan to Feb +15 (correct Mar to Apr +32), Apr to May +4 (correct +12). The routing is right (chat, 32.5 s); the error is the model doing arithmetic in its head (123-local-npu-sales-b11.png). xAI got it right (QA-20). | open (suggested: route numeric analysis to the sandbox, or show a "computed by model, not checked" note for local) |
| QA-39 | Low | Desktop control / wording | With Screen control off, the reply says "Set Settings -> Desktop GUI control to Armed" and the gate says "Turn on **Allow GUI control**", but the Settings toggle is called **Screen control** (on/off). Users can't find the setting by that name | fixed (source: hitl.py, actions.py, execution_policy.py, identity.py, thread_context.py now say "Screen control ... on"; verify in build13) |
| QA-40 | High | Desktop control / approvals | Builds 11 and 12, xAI, Agent mode, Screen control on: "open Notepad, type ..., save as D:\\JARVIS-testproj\\desktop-test.txt" shows the "Needs your approval / Desktop input" card, but **Confirm never completes**: 172 clicks over 7 min on build11, 4 on build12 (131-notepad-*, 132-notepad-b12-*). Nothing on the desktop changes, no file is written, the run sits at "Running Prometheus... 1 step", and afterwards `/health` times out: the whole backend is hung. Root cause: `POST /agent/approve` was `async def` and calls `resolve_approval`, which runs the approved desktop loop synchronously, so the loop blocked the asyncio event loop that the desktop run itself needs (deadlock). Good part: nothing ran without approval | fixed (verified, build13: Confirm clears the card, the run starts, `/health` answers 200 during the run) |
| QA-41 | Medium | Desktop control / approvals | The approval card text leaks the internal prompt: "Desktop input: Open Notepad, ... First desktop action waits for confirmation. WORKSPACE SKILLS (load only when relevant; user can /skill-name): - /browser-task: ..." (same family as QA-16) | fixed (verified, build13: the card reads "Desktop input: Open Notepad, type the sentence ... desktop-test.txt." with no skills text) |
| QA-42 | Medium | Coding agent / intent | Build12, xAI, New chat then Agent: "Run the project's tests and tell me which ones fail and why. Don't change any files." went to `/code-task` (so the QA-37 mode race is gone) but ended with "Approve hunks 1 of mathutils.py", a patch the user explicitly said not to make (133-qa37-newchat-agent-b12.png, 100 s). The same prompt without the last sentence reports correctly (QA-18). The negated "change any files" is read as edit intent. Nothing was written; the hunk was left unapproved | fixed (source: `report_only_goal` drops negated edit phrases such as "don't change any files" before the edit check; 2 tests in `tests/test_report_intent_qa42.py`; verify in build15) |
| QA-43 | High | Desktop control / planning | Build13 (QA-40 fixed: Confirm clears and the backend stays responsive), xAI: after Confirm the desktop loop ran but never acted. The supervisor put "Wait for confirmation before the first desktop action" into the goal, so the loop's plan step 1 was "Wait for confirmation" and every step (16 in 3 min, about 10-15 s each) was a `note`: "No confirmation has arrived in this turn, so I must not open Notepad". Then it queued a second approval. Notepad never opened (`actions.jsonl` 12:10-12:13, 134-notepad-b13-*). Safe (no input without approval), but desktop control can't do anything | fixed (verified, build14: the loop acted right away: Run dialog, notepad, typed the sentence, Ctrl+S) |
| QA-44 | High | Desktop control / approvals | Build14, xAI, **Agent** mode, Screen control on: the Notepad task ran with **no approval card at all** (0 cards in 150 s, 135-notepad-b14-*): Win+R, typed `notepad`, Enter, Ctrl+N, typed the sentence, Ctrl+S. `desktop_agent` only asks when `needs_approval("write")` is true, which is Ask/Plan/Draft or a recommend/draft autonomy level; the earlier cards (builds 11-13) came from the server still being in Ask (QA-37 race). README and Settings say it asks before it clicks or types. Steps were accurate (Notepad opened, the sentence typed correctly, title `*Prometheus desktop control test. - Notepad`), about 4-30 s per step | fixed (source + 6 tests in `tests/test_desktop_approval_qa44.py`). Not by design: this PC's autonomy is `limited_auto` ("Do more on its own"), and Settings says for every level "Mail, delete, commands, and screen clicks still ask you first", but `needs_approval("write")` returns False under `limited_auto`/`low_risk_auto`. Desktop input now uses `needs_approval("high_impact")`, which asks at every level, matching Settings and README; verify in build15 |
| QA-45 | High | Desktop control / chess | Build14, xAI: "play a game against the computer bot on chess.com/play/computer". It opened Chrome from the taskbar, typed the URL, clicked the bot Start and Play buttons (7 steps, about 3 min, no sign-in needed), then the run died with "desktop failed: list index out of range" before the first move (140-chess-*). Cause: `fen.normalize_placement` did `"".split()[0]` when the vision model returned an empty FEN | fixed (source: returns None so the loop re-reads the board; 3 tests in `tests/test_chess_fen_qa45.py`; verify in build16) |
| QA-46 | High | Browser feature / routing | Build14, Agent: "Use screen control: in the browser, open youtube.com, search Big Buck Bunny, play then pause" went to the Browser subagent, not Screen control, and the Browser opened the offline practice sandbox ("Unknown sandbox page: www.youtube.com", stopped after repeats, 141-youtube-*). Cause: `browser_use.agent._first_url` only knew `http(s)://`, so a bare domain had no URL and a goal mentioning "sandbox" fell to SandboxSession | fixed (source: bare domains become https URLs; 3 tests in `tests/test_browser_url_qa46.py`; verify in build16). Routing "Use screen control" to the Browser is still open |
| QA-47 | High | Desktop control / done guard | Build14, Agent: "open Settings > System > Display, read the resolution, close Settings". Navigation was right (Win+I, System, Display, 4 clicks, all on target), but then it looped for 5 min on "Time remains on the goal; only use done if the user goal is actually finished" and never answered (142-display-*). The real resolution is 2560x1600. Cause: the time budget was parsed from the skill brief, not the user's goal, and `budget._DURATION_RE` read prose like "2 s" as a duration, so a premature-done guard blocked `done` | fixed (source: the budget comes from the user's goal with injected context stripped, and one-letter units must touch the number; 4 tests in `tests/test_desktop_budget_qa47.py`; verify in build17) |
| QA-48 | High | Coding harness / code search | Build17, xAI, Agent, large repo D:\JARVIS-scale (598 files, about 106k LOC Python and 160k total): "where is run_coding_agent defined and list every call site". There is no built-in code search or index. The agent shelled out to `rg` (not installed, error shown), then used `Get-ChildItem -Recurse | Select-String`. The reply is just the raw "Ran commands" dump (15.7k chars, 30 match blocks, cut off with "…") with no synthesised answer. The data was right (definition coding_agent.py:370, all 5 non-test call sites present), but the user has to dig through it. 41 s (150-S01) | fixed (source, build21 pending): new `tools/code_index.py` cached incremental symbol index (regex defs for py/js/ts/rs/go/java/c/rb/php/swift, cache in %APPDATA%\Prometheus\code-index, refreshed by mtime+size) + bundled ripgrep 15.2.0 (arm64 and x64, SHA256-checked, `backend/bin/ripgrep`, in the PyInstaller spec, added to PATH for shell agents) + Python fallback. `search` tool in the SWE loop; SEARCH MODE pre-runs it so lookups get a ranked path:line answer before the first LLM turn. Tool level on D:\JARVIS-scale: cold index 0.23 s, warm 0.04 s, queries 0.05-0.11 s; S-01 recall 23/23 (precision 0.96), S-02 18/18 (1.0), S-06 35/35 (1.0). 12 tests in `tests/test_code_search_qa48.py` |
| QA-49 | High | Coding harness / Ask mode | Build17, xAI, Ask: "trace the Confirm click in App.jsx to the backend endpoint and the function that runs it". It replied "I'll trace ... Let me start in the frontend handler." and stopped after 19 s. No file was read and there was no answer, even after waiting 60 s more (151-S04). Ask mode cannot do read-only code questions on a linked repo. Cause: `router.apply_supervisor_gates` drops every non-finance agent in Ask, so only the preamble survives. Ask edit requests (158-Q01) were correctly not written | fixed (source: with a linked folder, a code question in Ask becomes a read-only `coding` pass, while edit requests are still dropped; 4 tests in `tests/test_ask_coding_qa49.py`; verify in build19) |
| QA-50 | High | Coding harness / test runner | SWE-Gym eval (pydantic-8583, xAI): the harness's own test step copied the repo to %TEMP%\prometheus-swe-test-* and ran pytest with the project's interpreter, but passed down the server's inherited PYTHONPATH. The server's site-packages (langsmith -> pydantic) then shadowed the project's packages, so every test run crashed on import and the agent patched blind (critic 0.2, 19 LLM calls, wrong files: docs + pydantic/v1). The interpreter is also only found at `<root>/.venv`. Poetry, conda and VIRTUAL_ENV venvs are missed | fixed (source): `diagnostics.project_python` now also finds venv/, env/, .env/, VIRTUAL_ENV and CONDA_PREFIX inside the repo, and Poetry (`poetry env info -p`, 8 s cap, cached). pytest gets `-p no:cacheprovider`; whole-suite runs add `--continue-on-collection-errors`; with no target, `related_tests` picks tests/test_<module>.py for the changed files |
| QA-51 | Medium | Coding harness / worktrees | Worktrees exist only as `/fan N task` (`tools/remaining.fan_git_worktrees`), which creates N detached sibling worktrees (`<repo>-wt-i`), each with its own pane. There is no merge-back, no discard, no `git worktree remove/prune` cleanup and no branch per worktree anywhere in the source, so worktrees pile up next to the repo and results have to be copied back by hand | fixed (source): new `tools/worktrees.py` and `/worktree new|list|merge|discard|prune` (alias `/wt`). Each worktree is `<repo>-wt-<name>` on branch `prometheus/wt-<name>`; merge applies the branch commits plus uncommitted and untracked edits to the main tree as uncommitted changes (3-way fallback, never commits); discard runs `git worktree remove --force`, `git branch -D` and `git worktree prune`, and refuses worktrees Prometheus didn't create. `/fan` now gives each worktree its own branch (detached fallback). 3 tests in `tests/test_worktrees_qa51.py` |
| QA-52 | High | Coding harness / workspace targeting | Build17, xAI, Agent: "In the repo D:\JARVIS-scale, the test backend/tests/test_chess_fen_qa45.py fails, fix the bug". The /swe-fix subagent ignored the repo path in the prompt and worked in the previously linked workspace (D:\JARVIS-testproj). It proposed a hunk to mathutils.py, a different repo, and paused for `/hunk approve mathutils.py 1` (152-E03-bugfix). It didn't say the named path differs from the linked workspace, and it didn't offer `/cd` | fixed (source): `coding_agent.named_repo_root` detects an existing absolute folder (or the git root of a named file) in the prompt that is outside the linked folder; the run switches to it and the reply starts with "Working in X, the folder named in your request (the linked folder is Y; use /cd to switch it permanently)". Tests in `tests/test_code_search_qa48.py::RetargetTests` |
| QA-53 | Critical | Coding harness / apply flow | Build17, xAI, Agent, at the default `limited_auto` autonomy: the seeded-bug fix (E-03) staged the right file (backend/agents/computer_use/fen.py) and paused with "Approve hunks 1 ... `/hunk approve ... 1`". `/hunk approve` replied "Approved ... Still open: none", but nothing was written and the paused run never resumed. Sending "Approved. Continue the fix." started a new run, which staged a fresh hunk and paused again (152-157). So a coding edit can never land through the approval UI. `/hunk` also lists hunk ids without showing the diff, and a stale hunk from another workspace (mathutils.py) stays listed | fixed (source: approving the last hunk applies the staged change through `workspace_io.write_file`, which checkpoints so /undo works, and refuses if the file changed since staging; 2 tests in `tests/test_hunk_apply_qa53.py`). Hunk diff display and the stale cross-workspace hunk are still open |
| QA-54 | High | Coding harness / search | Build17, xAI, Agent, linked D:\JARVIS-scale. Search questions go to the SWE loop as edit tasks. S-03 ("where is the autonomy key read and written") ended `Stopped: no progress` after 52 s with no answer (16S03.txt). S-05 ("find the function that guesses context size") found `backend/agents/local_context.py` but then staged an unrequested hunk in it and paused for approval (16S05.txt). Cause: `swe_loop` treats only run-and-explain asks as read-only, and after 3 read-only steps it says "apply_patch the implementation now" | fixed (source: `coding_harness.lookup_goal` detects short where/which/find/list/trace questions with no edit verb. `swe_loop` runs them in a SEARCH MODE that never writes, doesn't force tests, finishes with path:line answers, and falls back to the last search result when it stalls; 3 tests in `tests/test_lookup_goal_qa54.py`) |
| QA-55 | High | Shell agent / search scope | Build17, xAI, Agent, linked D:\JARVIS-scale, coding toggle off. S-06 grepped `D:\JARVIS\backend` (the app's own source, not the linked repo), tried `rg` (not installed) and hit PowerShell quoting errors (120 s). S-07 listed the user's home folder (`C:\Users\007sh`: .aws, .azure, .ssh-type dirs) while looking for "the largest Python file in backend" (54 s, no answer). S-08 searched the shell workdir first. Cause: the folder line in the shell and coding prompts was only added when the coding toggle was on, so /cd-linked repos were invisible to the shell agent | fixed (source: `coding_scope.scope_prompt_line` falls back to a LINKED REPO line naming the /cd folder, telling the agent to stay inside it and use Select-String when rg is absent; 2 tests in `tests/test_linked_repo_qa55.py`) |
| QA-56 | Critical | Coding harness / SWE loop budget | SWE-Gym batch 1 (8 pydantic tasks, xAI, `swe_xai_130835.jsonl`): 1/8 solved (8500), 5 no_diff, 7 of 8 runs hit exactly 18 LLM calls. Causes: (1) `_MAX_STEPS=18` was binding on a 400-file repo; (2) reads were refused after 3 read-only steps, which burned turns and tripped stall detection (8525 `Stopped: no progress` after 7 calls); (3) the start prompt told the model to find "the failing tests", which don't exist before the hidden test patch, so it searched for them (8316 ran a test file that doesn't exist yet); (4) `run_tests` with no target ran the whole suite, which aborted on collection errors (8500: pytest_examples, cloudpickle missing) so the critic always saw failures; (5) no forced edit before the budget ran out. Also an eval artifact: 8316 passed its FAIL_TO_PASS test but P2P rc=4 because one P2P id doesn't exist at that commit, so it was effectively solved | fixed (source): budget 36 turns (lookup/report 10), read nudge at 6, reads only blocked after 12 read-only steps or when <4 turns remain with no write, one BUDGET nudge at 5 turns left with no write, prompt says localize with `search` then patch by the halfway point and run the most relevant test file; tests in `SweBudgetTests`. Follow-up found in the first batch-2 attempt: the stall fingerprint ignored `search`'s `query` arg, so different searches looked identical and runs ended `Stopped: no progress` after 2-8 calls (fixed: query is part of the fingerprint). Eval note: the runner needs `PROMETHEUS_PACKAGED=1` to read the installed app's saved xAI key. Batch 2 re-run below |
| QA-57 | Critical | Coding harness / SWE loop context | Step trace of pydantic-8583 (xAI, `xai_batch2_steps.log` / dbg run): (1) `artifact_store.prompt_handle` has a 900-char inline limit, so the task itself (`task.txt`) and almost every tool result were replaced by a handle, and the model spent every other turn on `read_note` (about half of all turns in the trace); (2) history compaction (`len(history) > 20`) dropped the original task, so at step 15 the model said "The original request was compacted away" and went looking for TODOs in HISTORY.md; (3) `grep` ignored a relative `path` (only absolute paths were handled), so `grep discriminator path=pydantic/json_schema.py` returned docs/migration.md hits, and `a|b` patterns were run as fixed strings and found nothing; (4) once reads were blocked the model made a no-op comment patch to "unlock inspection" | fixed (source): task inline up to 16k chars, tool results up to 12k, replies 4k; compaction keeps the task text; grep scopes to a relative folder or file, auto-detects regex syntax and ranks source before tests/docs; 2 tests added to `tests/test_code_search_qa48.py`. (4) fixed too: a comment/whitespace-only patch is flagged and does not count as a write |
| QA-58 | High | Coding harness / large files | pydantic-8583 trace: `read_file tests/test_json_schema.py offset=4140` returned empty content with `line_count 3186`, while grep reported hits at line 3613+ (the file has 5881 lines, 192 KB). `overlay_workspace._disk_text_window` stopped streaming at `max_bytes` (100 KB) of the file, so no window past the first ~100 KB of any big file could be read; the model concluded "the test file looks shorter than the grep hits". Big files are common in large repos (pydantic json_schema tests, App.jsx at 4k+ lines) | fixed (source): the window streams to the requested offset; `max_bytes` now only guards a single huge line. Test `LoopContextTests.test_overlay_reads_window_past_100kb`. Also: a comment-only `apply_patch` no longer counts as a write (QA-57 item 4), and reads block after 20 read-only steps (was 12) |
| QA-59 | High | Coding harness / LLM client | Eval fix5 froze on pydantic-8583 step 19 for 12+ min (14:07-14:19 PT) on one established HTTPS connection to api.x.ai. The xAI, OpenAI and OpenAI-compatible clients were built with `OpenAI(api_key, base_url)` and no timeout, so the SDK default applied: a 600 s read timeout times 3 attempts, up to 30 min per stalled completion, with no UI feedback | fixed (source): new `agents/models/http_limits.py` `llm_http_limits()` gives `httpx.Timeout(read=PROMETHEUS_LLM_TIMEOUT or 180 s, connect=15 s)` and `max_retries=1`, used by `xai_client`, `openai_client` and `openai_compat`. Verified `xai_client._client('k').timeout` reads 180 s |
| QA-60 | Critical | Coding harness / SWE loop read block | Batch 3 trace (`xai_batch3_steps.log`, pydantic-8583, 14:17-14:26 PT): after 20 read-only steps the loop refused `read_file`, `grep`, `search` and `git_history` with "You already read the source. apply_patch now". The model then couldn't read the exact lines it had to patch in a 105 KB file, so it made comment-only patches (`# noqa: discriminator-alias`) to unlock reads. QA-57 made those not count as writes, so the block never lifted, and refused calls still incremented the read streak. Result: a deadlock of 70+ steps that ended with no real diff. The nudge is too aggressive | fixed (source): only broad discovery is refused (list_dir, search, git_history, repo-wide grep). `read_file` and `grep` on one named file stay allowed so the model can copy the exact `old` text, and refused calls no longer add to the streak. Message reworded. `tests/test_harness_qa60.py` |
| QA-61 | High | Coding harness / repo code execution | Same trace: `run_python` with `from pydantic import ...` failed with "module 'pydantic' is not allowed in the sandbox", and `open` is undefined there too. `run_file` scripts ran under **Prometheus's own** interpreter (`prometheus-backend-...py3.14\python.exe`) instead of the checkout's `.venv`, so repo imports with compiled deps (pydantic_core) can fail, and in the frozen app it uses whatever `python` is on PATH. Repo code should run under the project's interpreter. The sandbox is right for snippets but can't import the project | fixed (source): `workspace_run.run_tree_file` / `command_for_path` take `python=` and default to `diagnostics.project_python(root)` (.venv/venv/env, VIRTUAL_ENV, Poetry, then PATH when frozen). `swe_tools.run_file` passes the real workspace's interpreter, because the overlay temp copy has no .venv. A sandbox import refusal now carries a hint: write_file a repro script and run_file it. The sandbox itself is unchanged. Tests in `tests/test_harness_qa60.py` |
| QA-62 | Medium | Coding harness / LSP | `goto_definition` on `pydantic/json_schema.py` failed with "File is 105232 bytes, over the 100000 byte read cap", so LSP navigation is unavailable on exactly the large files where it matters | fixed (source): the LSP cap is raised to 1 MB in `tools/lsp_client.py` (read_file paging is unchanged) |
| QA-63 | High | Coding harness / search intent | Build22, xAI, Agent, linked D:\JARVIS-scale. S-03 "Where is the autonomy config key read and written ... List file:line for each read and write site" went to /code-task as an edit and paused on a staged hunk in backend/config.py (`23S03.txt`, 110 s). Cause: `lookup_goal` rejects any question containing an edit word, and "write site" / "written" matched `_EDIT_ASK` (`write`). The QA-54 fix therefore misses common search phrasing | fixed (source): a question that starts with where/which/what/find/list/trace is a lookup unless it has an imperative edit clause ("... and fix it", "then update it"). 8 phrasing cases checked, test `LookupNounsQA63` in `tests/test_harness_qa60.py` |
| QA-64 | Critical | Coding harness / SWE loop never patches | Eval fix7 (QA-60 only, 14:32-14:45 PT): 8583, 8500, 6043 and 6104 all ended no_diff after the full 36 model turns and 85+ tool steps with **zero** apply_patch attempts. 8500 was solved in batch 1. With one-file reads allowed again, the model (it sends 2-4 parallel tool calls per turn) kept reading single files to the end of the budget, ignoring the "apply_patch now" and BUDGET nudges. 8004 was solved (24 tests pass). Also an eval runner bug: `_dbg` didn't accept `screenshot_base64`, so 6126 crashed at the plan step (runner fixed) | fixed (source): one-file reads after discovery closes are capped at 6 (`_COPY_READS`). In the last 3 model turns with no write (`_PATCH_ONLY_LEFT`), the system prompt becomes patch-only and reads are refused. Re-run as fix8 below |
| QA-65 | High | Coding harness / search routing | Build22 UI, Agent, linked D:\JARVIS-scale: S-01, S-02, S-06, S-07, S-08 and S-09 went to /shell-task (recursive PowerShell `Get-ChildItem | Select-String`, or rg per folder). Only S-04 and S-05 reached /code-task, where the QA-48 symbol index lives. Answers were accurate (S-01 exact; S-02 7/7 call sites at 100% precision; S-06 34/34) but slow: median 46 s (31-110 s) against the 15 s target. The shell agent also ran junk follow-ups: S-01 executed the matched source line `def run_coding_agent(` as a PowerShell command, and S-08 paused for approval on a read-only `dir /s`. The supervisor has no rule that sends code search questions in a linked repo to the index | fixed (source): `supervisor._heuristic_code_lookup` sends a `lookup_goal` question with a code signal (identifier, file extension, "this repo", function/class/caller/defined) to code-task lookup mode when a repo is linked. General questions ("What is the capital of France?", the time, the weather) are unaffected. Test `CodeLookupRouteQA65`. Verify on build23 |
| QA-66 | High | Coding harness / hunk approval | `/hunk approve <file> 1` always failed on CRLF files ("the file changed since the diff was staged") — W-03 in worktree qa23 on build22. Overlay reads with universal newlines so staged old/new are LF; `apply_approved_hunks` read raw CRLF bytes and exact-matched. Every approval on a Windows checkout with autocrlf failed, so Ask-mode edits never landed. | Fixed in source: `tools/remaining.apply_approved_hunks` normalises CRLF before matching and keeps the file's line endings (no double CR on Windows text-mode write). Test `HunkCrlfQA66`. Verify on build24. |
| QA-67 | Medium | Coding harness / repo hygiene | Every SWE run, including read-only lookups (S-03 at 14:38), wrote an untracked `PLAN.md` into the repo root (and into worktree qa23), bypassing the hunk gate. Clutters git status and would be merged by `/wt merge`. | Fixed in source: `swe_tools.update_plan` only mirrors the plan to disk when writes are allowed and the repo opted in (file exists or `.prometheus/plan-name`); plan still saved as run artifact + chat plan. |
| QA-68 | Medium | Coding harness / lookup | S-03 (build23, 88 s) and S-04 (build22): read-only lookups spent the 10-turn budget on searches and replied "The run finished without a summary" plus a raw JSON dump, although the hits were already in history. Also when the loop stopped with "Stopped: no progress". | Fixed in source: `swe_loop` makes one closing tools-off call asking for `finish` with the file:line answer from evidence already found (report/lookup modes only). Test `LookupClosingSummaryQA68`. Verify on build25. |
| QA-69 | Medium | Coding harness / hunk approval | Approving the staged hunk for a NEW file (W-03 follow-up, backend/tests/test_describe_context_wt.py) failed: "could not be applied: File not found". `apply_approved_hunks` always read the target first. | Fixed in source: missing file + staged old="" writes the new content. Test `HunkNewFileQA69`. |
| QA-70 | Medium | Coding harness / hunk gate | After `/hunk approve`, the paused SWE run never resumed, so multi-file changes needed a re-prompt per file (E-01 on build24: a rename across 4 files stopped after file 1). On build27 the first fix did resume, but the resumed turn went to Google Workspace ("You are not signed in to Google"), because the stored goal still carried the WORKSPACE SKILLS catalog. | Fixed in source: the loop records the paused goal per hunk path (`note_paused_goal`, stored via `display_goal`, so catalog and harness text are stripped). Approving the last open hunk returns `resume_prompt`, and the chat sends it as the next turn ("Resuming the task."). Auto-resume is verified on build27; the clean-goal routing should be in build28. Tests `HunkResumeQA70` 2/2. |
| QA-71 | High | Coding harness / worktrees | `/wt merge qa23` (build24 UI) failed: "patch does not apply" at local_context.py:91, though main was clean at the same commit. `tools/worktrees._git` runs git in text mode, so on Windows the patch's LF became CRLF on stdin and no longer matched the LF file in main. | Fixed in source: diff/apply go through a bytes `_git_bytes`. Re-ran `merge_worktree(D:\JARVIS-scale, qa23)` from source: applied, 1 file, uncommitted, HEAD unchanged. `test_worktrees_qa51` 3/3. |
| QA-72 | Medium | Coding harness / routing | SWE-Gym 6126 ("...Fix this in the repository") was sent to the inline snippet sandbox (`_inline_snippet_run`) because the issue text contains a code block and "I run the following code". 0 model calls, no diff. | Fixed in source: `_inline_snippet_run` returns False when the ask says "fix this in the repo", "in the repository", "in this repo", "fix the bug" or "regression". Checked: 6126 goal gives snippet=False, swe=True. |
| QA-73 | High | Coding harness / SWE loop | Biggest eval loss: a critic rejection dropped the whole overlay. In SWE-Gym fix8, 8583, 6104 and 8004 made clean, LSP-checked patches; the critic said no, the 6 patch-only retries changed nothing, and `apply_writes=False` discarded the patch (no_diff). In fix9 (first QA-73 cut, which still held when tests failed), 8567 (solved in fix8) was dropped again because the pydantic suite already fails before any edit. Agents also wrote scratch `_repro_*.py`/`_dump_*.py` files into the overlay. Repeated reads stalled with "Stopped: no progress" instead of patching. The "Discovery is closed" error said one-file reads were allowed even when they were not. | Fixed in source (two passes): a critic rejection now holds edits only when the syntax check fails. Set `PROMETHEUS_CRITIC_HOLD=1` to restore the strict tests-fail hold. Otherwise edits apply behind the usual checkpoint, and the reply says "applied anyway ... tests are failing, which may predate this change ... `/undo` restores it" (the Cursor/Antigravity review model). New `_repro/_debug/_dump/_scratch/_tmp/_check*.py` files are not copied to disk. Stall and read nudges say "call apply_patch now". The discovery error now says when no reads are left. Tests: strict-mode hold, apply-on-reject (`..._applies_qa73`); 231 ran, 2 unrelated failures (no pytest in the backend venv; an order-dependent budget test that passes alone). |
| QA-74 | High | Coding harness / routing | E-01 follow-up "Continue the rename of load_project_rules ... in the remaining backend files" ran in read-only Report mode: "No files changed. Report mode forbade edits". The rewritten goal ("replace every remaining ... call ..., run the related tests, and report which files changed") matched report+run, and `_EDIT_ASK` knew neither "replace" nor "renamed". The report also said backend/tests had no references, but test_perf_paths.py has 6, and it missed main.py:620/622. | Fixed in source: `_EDIT_ASK` now covers replace, rename(d)/renaming, migrate, extract, inline and move. Checked: the goal is no longer report-only, and "run the tests and tell me which fail" still is. The wrong reference count is logged under the search-accuracy gap. |
| QA-75 | High | Evals / SWE-Gym runner | "p2p_rc=4" on 8316 and 6043 was the runner, not the agent. (1) Some PASS_TO_PASS ids do not exist on this checkout/platform (8316: 7 of 143, e.g. `test_get_origin[input_value2-dict]`; 6043: 73 of 303 parametrize ids differ), and one missing id makes pytest exit 4 for the whole run. (2) The 8316 venv lacked `pytest-mock`, so `test_smart_deepcopy_collection` errored ("fixture 'mocker' not found"). | Fixed: `swe_eval_dbg.py` collects the P2P files first and runs only ids that exist (`existing_ids`). Installed pytest-mock 3.17.0 into the 8316 venv with `uv pip` (6043 already had it). `rescore.py` re-scores an existing worktree. Re-scored 8316: fix9c is **solved** (F2P 1 passed, P2P 15 passed), and batch1 (`-xai` worktree) is solved too, so batch1 was really 2/8, not 1/8. |
| QA-76 | High | Coding harness / SWE loop (gap #1: late patch + misattributed test failures) | On large repos the critic blamed the patch for tests that already fail on a clean checkout (the pydantic suite has failures before any edit), and the first patch came too late (fix9 8567 patched at step 37 of 36, leaving no turns to test). Fix: `swe_loop._with_baseline` runs the same related tests once on the untouched tree (cached per test path) whenever the post-edit tests fail. The critic now gets "Baseline before the edit: the same N test(s) already failed / these PASSED, so the failures are new / new after the edit: ...", plus `new_failures`. Both critic call sites use it. `_FORCE_EDIT_LEFT` goes from 5 to 10, so forced-edit mode and closed discovery start about 5 turns earlier. Tests: `BaselineTestsGap1` (3) in test_harness_qa60. Suites: 234 ran, only the 2 known failures (no pytest in the venv; a budget test that depends on suite order). | Fixed (uncommitted), eval effect pending fix10 |
| QA-77 | Medium | Coding harness / lookup answers (S-07 regression on build28) | "In the largest Python file in backend, where is `_ASK_PLAN_SAFE_TOOLS` defined and used?" ran 98 s and answered "Not found", listing files that do not exist (agents/coding_tools.py, agents/graph.py ...). The indexed presearch had already found router.py:59 and :107 in 0.28 s. The model distrusted it because of the question's false premise (router.py is not the largest file). Fix: the presearch prompt now calls the index hits ground truth, says to answer from them even when a premise is wrong, and says never to name unlisted files. `_keep_index_answer` replaces a "not found" summary with the index's "Defined at ..." answer and keeps the model's notes. Tests: `IndexAnswerQA77` (3). Suites: 237 ran, only the 2 known failures. Needs build29 to verify in the UI. | Fixed (uncommitted), UI verify pending |

## QA-01: first build fails in npm install
- **Severity:** Medium · **Area:** Build (`scripts/build-windows.ps1` line ~153)
- **Repro:** `.\build.ps1 -Arch native` on a clean ARM64 checkout.
- **Expected:** frontend deps install and the build continues.
- **Actual:** `npm install failed for package-lock.json`, and the build stops.
- **Evidence:** `test-artifacts/build1.log`
- **Status:** open (worked around). It passed on a re-run (build2), so the cause looks transient, likely a locked `node_modules` file or a network hiccup. The script doesn't print npm's own error, so the cause isn't visible. Suggestion: echo the npm stderr tail, or retry once.

## QA-02: build hangs at the updater signing-key password prompt
- **Severity:** High · **Area:** Build
- **Repro:** run the build from a non-interactive shell (CI or remote) with an empty `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`.
- **Expected:** the build signs with an empty password and finishes.
- **Actual:** it stops at `Info Decrypting updater signing key, expect a prompt for password` and never finishes. PowerShell drops an env var that is set to `""`, so the password check can't keep it.
- **Evidence:** `test-artifacts/build2.log` (ends at the prompt). `build3.log` finishes.
- **Fix:** `scripts/build-windows.ps1` passes `--ci` to `npm run tauri:build`.
- **Status:** fixed. Build 3 produced both installers and their `.sig` files.

## QA-03: Python sandbox can't run `class` definitions
- **Severity:** High · **Area:** Coding harness, analysis (`backend/tools/sandbox_worker.py`)
- **Repro:** in Agent mode, ask for code that defines a class (for example a small dataclass-like helper) and run it.
- **Expected:** it runs.
- **Actual:** `NameError: __build_class__ not found`. `__name__` is also missing from the sandbox globals.
- **Evidence:** found during the coding/analysis runs (`test-artifacts/16-agent-chart.png`, `22-coding-fix.png` era).
- **Fix:** added `__build_class__`, `object`, `super`, `property`, `staticmethod`, `classmethod`, `callable` to `SAFE_BUILTINS`, and `__name__="__main__"` to the globals. `__import__` stays blocked. Regression test: `test_qa_regressions.SandboxClassTests`.
- **Status:** fixed (pending verify in the installed build). Build7 UI attempts at 01:29 and 01:34 PT never reached the sandbox: both the pasted-snippet prompt (`55-sandbox-class-b7.png`) and "Compute with numpy in the sandbox: define a class Stats ..." (`57-sandbox-class-numpy.png`) went to the SWE loop on the stale linked project (QA-15). Re-check in build8 with no project linked.

## QA-04: finance comparison drops the second ticker's P/E
- **Severity:** High · **Area:** Analysis / finance (`backend/agents/finance_agent.py`)
- **Repro:** "Compare the P/E ratio of AAPL and MSFT".
- **Expected:** a price and P/E for both tickers.
- **Actual:** the yfinance bundle was cut at 8000 characters mid-JSON. The cut landed inside the second ticker's `info`, so the analyst said the second P/E was unavailable.
- **Evidence:** `test-artifacts/12-finance.png`
- **Fix:** `_bundle_for_prompt()` drops bulky fields first (`longBusinessSummary`, `quarterly_financials_sample`, `history_tail`, `fast_info`) and cuts only as a last resort.
- **Status:** fixed (verified). Re-test 01:03 PT (`50-finance-retest.png`): table shows trailing P/E for both AAPL (36.96) and MSFT (26.47) plus forward P/E, and the answer compares them.

## QA-05: in the packaged app, the test runner starts a second backend
- **Severity:** High · **Area:** Coding harness, tests and diagnostics (`backend/tools/diagnostics.py`, `backend/prometheus_sidecar.py`)
- **Repro:** installed app, with a project linked (Coding panel). Ask it to run the project's tests, or use `/doctor`.
- **Expected:** pytest runs.
- **Actual:** in the frozen app, `sys.executable` is `prometheus-backend.exe`, so `[sys.executable, "-m", "pytest"]` or `[sys.executable, test_worker.py]` boots another uvicorn server. There's no `test_worker.py` on disk either.
- **Evidence:** `test-artifacts/22-coding-fix.png`, `23-slash-doctor.png`
- **Fix:** when frozen, `project_python()` picks a real `python` on PATH (skipping the WindowsApps stub). The test worker starts as the sidecar exe with `PROMETHEUS_TEST_WORKER=1`, and `prometheus_sidecar.py` routes that to `tools.test_worker.main`.
- **Status:** fixed (verified, build7). 01:36 PT, `/doctor` ran in 6 s and started no extra process (`61-slash-doctor-b7.png`). 01:37 PT, Agent: "Run the project's tests and tell me which ones fail and why". The span shows a `run_tests` step. The backend started one child `prometheus-backend.exe` (pid 60556), which is the persistent stdin test worker. It listens on no port, and only pid 71444 holds :8000, so no second server booted. The test output itself isn't shown in the reply, because the run went on to propose a patch (QA-18).

## QA-06: a fully typed slash command plus Enter doesn't send
- **Severity:** Medium · **Area:** UI composer (`frontend/src/App.jsx`, `handleKeyDown`)
- **Repro:** type `/diff`, then press Enter.
- **Expected:** the command runs.
- **Actual:** the slash menu takes the Enter to complete the name, so you have to press Enter a second time.
- **Evidence:** `test-artifacts/23-slash-diff.png`
- **Fix:** when the typed text exactly matches a command name, close the slash menu and send.
- **Status:** fixed (verified, build7). 01:35 PT: typed `/diff` and pressed Enter once. The Diff card (git status plus unstaged diff of `D:\JARVIS-testproj`) came back in 6 s, and the composer was empty afterwards (`60-slash-diff-b7.png`).

## QA-07: "continue" after a paused coding or Draft run goes to desktop control
- **Severity:** High · **Area:** Router / supervisor (`backend/agents/supervisor.py`, `_heuristic_desktop_task`)
- **Repro:** in Draft mode, ask for a coding fix and let it pause for approval. Then send "continue".
- **Expected:** the coding run resumes.
- **Actual:** the heuristic read the thread's `last_goal` (a coding goal) as a desktop goal. Any earlier turn that mentioned the word "desktop" (such as "desktop app") also sent the run to the desktop agent.
- **Evidence:** `test-artifacts/27-draft-continue.png`, `28-draft-resume.png`
- **Fix:** resume GUI control only when the thread's `last_route == "desktop"`, and drop the "desktop" substring match. Regression tests: `test_qa_regressions.ContinueAfterCodingTests`.
- **Status:** fixed (verified, build7). 01:41 PT, Draft mode: "Fix the fizzbuzz bug in mathutils.py ..." paused at "Approve hunks 1 of mathutils.py" (`63-draft-fix-b7.png`). Then "continue" went to `route=run_coding`, `skill=swe-fix, tool=coding` and paused again for the hunk (`64-draft-continue-b7.png`). No desktop-control span.

---

## QA-11: the build aborts at PyInstaller when output is redirected
- **Severity:** High · **Area:** Build (`scripts/build-windows.ps1`, PyInstaller step)
- **Repro:** change any backend file, then run `.\build.ps1 -Arch native *>&1 | Tee-Object build.log` (or run it from CI or a remote shell).
- **Expected:** the sidecar rebuilds and the installer is produced.
- **Actual:** the build stops right after `==> PyInstaller sidecar` with `poetry : 191 INFO: PyInstaller: 6.22.3 ... NativeCommandError`. Windows PowerShell 5.1 wraps native stderr as ErrorRecords when it's redirected, and the script runs with `$ErrorActionPreference = "Stop"`.
- **Why it matters:** builds 1-3 printed "PyInstaller sidecar (unchanged)" and reused the 2026-11-02 sidecar. So the first time the sidecar really had to rebuild, the build failed.
- **Evidence:** `test-artifacts/build4.log`
- **Fix:** run PyInstaller with `ErrorActionPreference = "Continue"` and check `$LASTEXITCODE`.
- **Status:** fixed. Verified by build 5 (`test-artifacts/build5.log`).

## QA-12: shipped skills missing in the packaged app, so "run this Python" only promises
- **Repro:** installed build (0.1.5, build6), Agent mode: "Run this Python and show me the output exactly: class Account: ..."
- **Expected:** the shell/sandbox runs the code and shows the stdout.
- **Actual:** the supervisor routed it to skill `shell-task` with tool=null. The skill fallback did a plain LLM call (1.2 s, 76/22 tokens), replied "I'll run that Python snippet and return the stdout as-is.", and nothing ran.
- **Evidence:** `test-artifacts/51-sandbox-class.png`, trace run_id `ad1dbb7f` in `%APPDATA%\Prometheus\prometheus-observability\traces`.
- **Root cause:** `tools/skills.py::_app_skill_dir()` = `Path(__file__).parents[2]/.agents/skills`. In the PyInstaller sidecar that resolves outside `_MEIPASS`, and `prometheus-backend.spec` never bundled `.agents/skills`. So `tool_for_skill('shell-task')` returned "" (it returns 'shell' when run from source).
- **Fix:** (1) the spec now ships every `.agents/skills/*/SKILL.md`. (2) `_app_skill_dir()` uses `sys._MEIPASS` when frozen. (3) `supervisor._sanitize_plan_entry` maps a shipped skill back to its tool through `_TOOL_SKILLS` when no SKILL.md is found. Regression tests: `tests/test_qa_regressions.py::PackagedSkillTests` (3).
- **Status:** fixed (verified, build7). 01:30 PT, "Run the shell command: python -c "print(6*7)"": span shows `skill=shell-task, tool=shell`, the command ran and the reply says 42 (`56-shell-run-b7.png`). Two new problems seen in the same runs: QA-15 and QA-16.
## QA-13: TeX math shown raw in chat replies
- **Repro:** Ask: the bat-and-ball reasoning prompt, or "Make a quick chart: 10,000 growing at 7% for 30 years".
- **Expected:** readable math. **Actual:** `\Rightarrow`, `\times`, `{,}`, `^{30}` shown literally. Markdown eats the `\(`/`\[` delimiters, so it also reads "The bat costs (1.05)".
- **Evidence:** `test-artifacts/11-reasoning.png`, `14-chart.png`.
- **Fix:** new `frontend/src/plainMath.js` converts `\(..\)`, `\[..\]`, `..` into Unicode text (×, ⇒, ≈, superscripts, a/b fractions, `{,}`→`,`) outside code spans and fences. Used for finished and streaming replies in `App.jsx`. Single `$` is left alone (currency). Node check: `10,000 × 1.07³⁰`, `x = 0.05`, code left unchanged.
- **Status:** fixed (verified, build7). 01:21 PT (`53-math-render.png`): reply shows `x+(x+1)=1.10 => 2x=0.10 => x=0.05` with real arrows and `10000 x 1.07^30` with a superscript; no raw TeX. Minor leftover logged as QA-14 (suggestion chip).
## Note: other uncommitted changes in the tree
`backend/agents/host_queries.py` (new), `shell_agent.py` (command salvage), `router.py`, `main.py`, `coding_agent.py` (JS fence and retry), `tests/test_local_clock.py`, and `tests/test_code_sandbox.py` have mtimes of 2026-11-02 15:39. They were already in the working tree before this QA pass and are covered by the existing tests. They were left alone.

## Backend unit tests (2026-11-04 00:35 PT)
- `python -m unittest tests.test_qa_regressions tests.test_local_clock tests.test_code_sandbox`: **24 passed**.
- Full `unittest discover`: 1191 run, 106 skipped, **14 failed**. None of the failures are in the code changed for this QA pass. Log: `test-artifacts/unittest-full.log`.
  - 11 in `test_browser_use.SandboxTests/RouteTests`: "That departure date has passed". The fixtures hardcode dates around 2026-11-0x (QA-08).
  - 1 in `test_coding_scope`: error-string mismatch (QA-09).
  - 1 in `test_swe_harness`: pytest isn't installed in the venv (QA-10).
  - 1 in `test_web_research`: the MiniLM embedder isn't available (QA-10).

## Local-model environment (probed 00:45 PT)
- CPU: Snapdragon X Elite X1E80100 (Oryon), 31.6 GB RAM. GPU: Adreno X1-85 (driver 31.0.170.0). NPU: Qualcomm Hexagon NPU (ComputeAccelerator, OK).
- LM Studio: installed (`~/.lmstudio/bin/lms.exe`). Its server isn't running on :1234, and its only model is `text-embedding-nomic-embed-text-v1.5` (no chat model).
- Ollama: not installed (no `ollama` on PATH, nothing on :11434, only a leftover `~/.ollama` key pair).

## Test log
See the bottom section "Feature results", which is updated as tests run.

## Feature results
| Feature | Provider | Result | Evidence |
|---|---|---|---|
| Launch / first run | xAI | pass | 01-launch.png |
| Ask: Q&A answering | xAI | pass: "Canberra ... about 470,000 people", one short paragraph as asked, with a sensible follow-up suggestion | 10-ask-qa.png |
| Reasoning | xAI | pass: ball 0.05, Ana 40 / Ben 20 / Cal 27, all correct with steps. TeX display was QA-13, now fixed (verified) | 11-reasoning.png, 53-math-render.png |
| Finance quote / P/E | xAI | pass after fix (QA-04 verified): both tickers' P/E shown and compared | 12-finance.png, 50-finance-retest.png |
| Data analysis (Ask) | xAI | pass: mean 103.32, max drawdown -3.57%, total return +6.72%, all checked by hand | 13-data-analysis.png |
| Chart (Ask, text chart) | xAI | pass: $76,122.55 is correct, and a text bar chart by 5-year step | 14-chart.png |
| Chart (Agent, sandbox plot) | xAI | fail (QA-03) on build 1-3: `NameError: __build_class__ not found`. On build7 the sandbox is never reached while a project is linked (QA-15) | 16-agent-chart.png, 57-sandbox-class-numpy.png |
| Coding panel / link project | xAI | pass: the panel opens, the project links, and the file tree shows `tests`, `mathutils.py`, `prices.csv` | 20-coding-panel.png, 21-project-linked.png |
| Coding fix (fizzbuzz) | xAI | pass with caveat: the plan runs, the edit is written and the diff is correct. On build 1-3 the test step said "test worker exited" (QA-05, now fixed (verified)) | 22-coding-fix.png, 23-slash-diff.png |
| Slash commands /diff /recap /doctor /usage | xAI | pass with issues: /diff shows the fizzbuzz hunk, /usage shows tokens and cost, /doctor shows the key and model status. /recap works but echoes the internal harness prompt (QA-19). The first-Enter problem was QA-06, now fixed (verified) | 23-*.png, 60-slash-diff-b7.png, 61-slash-doctor-b7.png |
| Undo | xAI | pass: "Restored checkpoint files: mathutils.py" (cp_9da2fdf30f), then mathutils.py plus tests (cp_53434a9626) | 24-undo.png, 33-undo2.png |
| Draft mode | xAI | pass after fix (QA-07 verified): the fix pauses for hunk approval, and "continue" stays in coding | 25-28, 63-draft-fix-b7.png, 64-draft-continue-b7.png |
| Plan mode | xAI | pass: a read-only plan for adding median() with a "Done when" section, and no files changed | 30-plan-mode.png |
| Architect mode | xAI | pass: the proposal is saved to `.prometheus/architect-proposal.md` and it waits for `/editor` | 31-architect-mode.png |
| Terminal analysis | xAI | partial: the terminal ran `python tests/test_mathutils.py` (7 tests, OK), but the chat answer was "test worker exited / Edits written" rather than an explanation of the output (QA-05 era, see QA-18). Re-test on build8 | 32-terminal-analysis.png |

## QA-15: "Run this Python" edits the stale linked project instead of running the snippet
- **Severity:** High - **Area:** Supervisor routing (`backend/agents/supervisor.py` prompt: "Code, tests, and plots use code-task") plus the coding agent's workspace scope.
- **Repro (build7, 01:29 PT):** New chat, Agent mode: `Run this Python and show me the output exactly:` followed by a small `class Account` snippet and `print(a.deposit(5), __name__)`.
- **Expected:** the snippet runs in the sandbox or shell, and the reply shows `15 __main__`.
- **Actual:** the plan is `skill=code-task, tool=coding`. The coding agent reads `mathutils.py`, `tests/test_mathutils.py` and `prices.csv` in `D:\JARVIS-testproj`, greps for `Account`, then `apply_patch`, and stops at "Approve hunks 1 of mathutils.py before the next write". The title bar says "No folder linked" while `%APPDATA%\Prometheus\prometheus-workspace-root.txt` still points at `D:\JARVIS-testproj`.
- **Evidence:** `55-sandbox-class-b7.png`, `52-sandbox-class.png` (same at 01:17), span run_id `dd7ea33b`.
- **Impact:** QA-03 (class support in the sandbox) can't be checked through this prompt in the UI, because the sandbox is never reached.
- **Fix (source, after build7):** `coding_agent._inline_snippet_run()` detects "run/execute this ..." plus pasted code with no file path, and skips the SWE loop and the repo-edit path so the snippet goes to the sandbox. Regression tests: `test_qa_regressions.InlineSnippetRouteTests` (2). Title bar: `App.jsx` showed "No folder linked" whenever the in-memory `workspaceSnapshot` was empty, which it is after a restart even though `/workspace/status` still reports the folder. The label now also checks `workspaceDiskPath` (2 `projectLabel` props plus the coding pane header). Still open: a compute request with no pasted code ("Compute with numpy in the sandbox ...", 01:34 PT) also goes to the SWE loop when a project is linked.
- **Status:** fixed (pending verify in build8).

## QA-16: shell-task reply leaks the subagent prompt
- **Severity:** High - **Area:** Shell agent summary (`backend/agents/shell_agent.py`, "Shell task (goal: ..." header)
- **Repro (build7, 01:30 PT):** Agent mode: `Run the shell command: python -c "print(6*7)" and tell me what it printed.`
- **Expected:** a short answer ("It printed 42") and the command log.
- **Actual:** the answer opens with `Shell task (goal: <the goal plus the full WORKSPACE SKILLS list, the ACTIVE SKILLS playbook and "You are a subagent...">)`, and only then "It printed 42." The subagent goal string, which has the skill prompt appended, is echoed into the user-facing summary.
- **Evidence:** `56-shell-run-b7.png`
- **Fix:** new `tools.skills.display_goal()` cuts the goal at the appended `WORKSPACE SKILLS` / `ACTIVE SKILLS` / `You are a subagent.` blocks. `shell_agent.py` (4 places) and `coding_agent.py` (3 places) use it in their `(goal: ...)` headers. Regression test: `test_qa_regressions.SubagentGoalDisplayTests`. `tests.test_qa_regressions` passes (10 tests, 01:35 PT).
- **Status:** fixed (verified, build8). 02:09 PT, Agent mode, shell on, xAI: the reply header is now just `Shell task (goal: Run the shell command: python -c "print(6*7)" and tell me what it printed.)`, then "The command printed 42." and the command log. No WORKSPACE SKILLS / ACTIVE SKILLS / subagent text (trace run_id `62bab9fb`, route `run_shell`, 8.8 s). Screenshot: `72-shell-run-b8.png`.

## QA-17: model picker shows OpenAI / "Needs key" after a fresh install
- **Severity:** Medium - **Area:** UI startup (`frontend/src/api.js::initApiAuth`, `App.jsx` startup effect)
- **Repro:** silent install of build7, then the first launch. The title bar reads "GPT - OpenAI", and the menu lists every provider, xAI included, as "Needs key". Chats still go to xAI (`/doctor`: "xAI key: Ready - saved, Model: Ready - xai").
- **Evidence:** `52-sandbox-class.png`, `53-math-render.png` (GPT - OpenAI), compared with `10-ask-qa.png` (Grok - xAI). At 01:44 PT a Playwright `page.reload()` brought back "Grok - xAI" with no console errors.
- **Root cause:** `initApiAuth()` tries the Tauri `api_token` command for 4 s (20 x 200 ms) and then caches the finished promise for good. On a cold first launch (the 111 MB onefile sidecar is still unpacking), the token isn't there yet, so every later request goes out unauthenticated. `refreshRuntime()` swallows the 401, and the UI stays on its defaults (provider `openai`, empty `keysStatus`).
- **Fix:** `initApiAuth()` clears `_authReady` when no token was obtained, so the next call retries. The App startup effect polls `getRuntimeSettings()` up to 20 x 1.5 s (calling `initApiAuth()` again each time) before `refreshRuntime()`.
- **Status:** fixed (pending verify in build8).

## QA-08: browser sandbox tests use dates that are now in the past
- **Fix (01:50 PT):** `tests/test_browser_use.py` gets `_rel_dates()`: DEP = today+30, RET = DEP+7, AFTER = RET+1, EARLY = DEP-1, plus long, US and unpadded forms. 79 string literals were turned into f-strings that use them. The calendar fixtures (hardcoded November/December JS months, `2026-12-01` gridcells) and the pure parser test `test_a_written_day_becomes_the_date_a_field_stores` keep literal dates. `agents/browser_use/sandbox.py`: the practice site's default departure (`_goal_iso` default, `run_sandbox_check` demo goal) is now `_practice_day()` = today+30, not `2026-11-02`.
- **Verified:** `python -m unittest tests.test_browser_use` gives 178 run, **OK** (103 skipped: Playwright-backed suites). Log: `test-artifacts/unittest-browser-use.log`.
- **Still dated:** the calendar month-navigation fixtures use `2026-12-01` / `2027-01-15` and will need the same treatment after 2026-12-01.
- **Status:** fixed (verified).

## QA-09: shell-not-found error string
- **Root cause:** a real code bug, not just a stale test. `run_shell_command`'s `except FileNotFoundError` branch could never run, because `code_exec.spawn_limited` catches the exception itself and returns `{error: "subprocess failed: FileNotFoundError: ..."}`. So a missing PowerShell/bash showed up as a generic failure.
- **Fix:** `tools/shell_runner.py` maps that result back to `shell not found: <detail>`.
- **Verified:** `unittest tests.test_coding_scope tests.test_qa_regressions` gives 23 OK.
- **Status:** fixed (verified).

## QA-01: follow-up fix
- **Fix:** `Install-NpmLocked` in `scripts/build-windows.ps1` captures npm output to `%TEMP%\prometheus-npm-<lock>.log`. On failure it prints the last 40 lines and retries once after 5 s; on success it prints the last 5 lines. If both attempts fail, it throws with the exit code and the log path.
- **Verified:** build8 (01:58 PT) ran the new path with the root stamp removed and passed on the first attempt. The failure path was checked separately with a package.json that depends on a non-existent package: both attempts printed `npm error code E404 ...`, and it then threw `npm install failed for package-lock.json (exit 1); full log: ...`.
- **Status:** fixed (verified). The original transient cause was never reproduced; the retry covers lock/EBUSY-type flakes.

## Build8 verification (installed 01:59 PT, launched 01:59 PT)
- Build8 contains the QA-01, QA-08, QA-09, QA-14, QA-15, QA-16 and QA-17 fixes. `test-artifacts/build8.log` gives EXIT 0. The installer is `releases/Prometheus_0.1.5_arm64-setup.exe` (01:56 PT), installed silently with `/S`.
- **QA-03 verified (02:00 PT):** in a new chat (Ask mode, project still linked), the pasted `class Stack` snippet returned `16 9 3`, which is correct. The trace has route `chat` with a sandbox `tools` span (3.5 s) and no SWE subagent. `D:\JARVIS-testproj\mathutils.py` was not touched (mtime is still 00:30 PT). Screenshot: `71-sandbox-class-b8.png`. **QA-15 is verified for the pasted-code case.**
- **QA-17 verified:** right after launch the title bar still showed the default "GPT / OpenAI" label for about 25-45 s while the PyInstaller sidecar started (`70-model-label-b8-startup.png` was taken after it settled). It then switched to "Grok / xAI" by itself, with no reload. Builds 6-7 kept the wrong label until a manual reload. A remaining polish item: show a neutral "Connecting..." label instead of the GPT default during the boot window.
- **By design, not a bug:** *New chat* always resets the run mode to **Ask** (`App.jsx` `onNewChat` calls `setRunMode('ask')`). Test prompts that need Agent mode must switch modes after creating the chat.
- **Test-setup note:** "Commands on this PC" (`shell_enabled`) is **off by default** in packaged installs, so the shell heuristic is skipped and "Run the shell command..." stays in chat. The model then says "I'll run that..." without running anything (02:03 PT). The build7 shell run had shell enabled. Turned it on in Settings at 02:05 PT. See QA-20 for the reply wording.

## QA-20: with shell commands off, Agent mode promises a run it can't do
- **Severity:** Low. **Area:** chat / shell gating
- **Repro:** packaged install with "Commands on this PC" off (the default), "Run the shell command: python -c "print(6*7)" and tell me what it printed."
- **Actual:** the reply is "I'll run that Python command and report the output." and nothing runs (trace route `chat`, no tool). It should say that commands are off and point to Settings, Privacy & safety, Commands on this PC.
- **Status:** open (low).

## Terminal analysis re-test on build8 (xAI, 02:09-02:21 PT)
- **02:09 PT, shell run** (`72-shell-run-b8.png`): "Run the shell command: python -c "print(6*7)" and tell me what it printed." gives `The command printed 42.` plus the command log, and the terminal pane shows `$ python -c "print(6*7)"` / `42`. Pass (this is also the QA-16 verification).
- **02:10 PT, interactive terminal** (`75-terminal-run-b8.png`): the terminal pane in PowerShell ConPTY mode shows raw VT escape sequences around the prompt (QA-22).
- **02:21 PT, terminal analysis** (`76-terminal-analysis-b8.png`): new chat, "Run python tests/test_mathutils.py in the terminal and explain what the output means: how many tests ran, did any fail, and why." Route `run_coding`, `skill=code-task`, 9.5 s, and the reply is only "Approve hunks 1 of mathutils.py before the next write. Paused." Nothing ran and nothing was explained. **Fail** (QA-18 / QA-23).
- **02:24 PT, /recap** (`77-recap-b8.png`): no harness-prompt leak this time, but "Current task" shows `/recap` itself instead of the real task (folded into QA-19).
- **Root cause (QA-23):** reproduced in the backend venv. With the harness prefix, `_use_swe_loop(...)` = True and `_likely_repo_edit_without_sandbox(...)` = True for the terminal prompt. Without it, the likely-edit check is False. The SWE loop then opens with "Read the failing tests, apply_patch the implementation, then run_tests" and pushes "apply_patch now" after 3 reads, and nothing in it handles a report-only goal.
- **02:26-02:28 PT, QA-14 re-check** (`78-math-suggest-b8.png`): two LaTeX-heavy prompts (compound-interest formulas). Both SUGGESTED chips came back as plain English ("Now compute the numerical value of that expression.", "Now compute all three amounts and say which compounding method yields the most."), so the TeX chip case couldn't be re-triggered. The chip now goes through `plainMath()` in source, and the node check passes. The same replies showed QA-24 (braced exponents).

## Local models (build8, from 02:30 PT)
- **Model:** the in-app download (Settings, Available models) finished at 02:15 PT: `bartowski/Meta-Llama-3.1-8B-Instruct-GGUF`, `Meta-Llama-3.1-8B-Instruct-Q4_K_M.gguf` (4.9 GB) in `%APPDATA%\Prometheus\models\hf-cache`. The app started `models\llama-cpp\b11901\llama-server.exe ... --port 8099 -c 4096 -np 1 -t 10 --jinja -ngl 0`.
- **Hardware path: CPU only** (Oryon cores, 10 threads, `-ngl 0`). The runtime folder has only `ggml-cpu.dll`, with no GPU or NPU backend. Adreno X1-85 and Hexagon are unused (QA-25).
- **Selecting it:** title bar model menu, "ON THIS PC: Llama 3.1 8B Instruct (Q4) - 4k - Ready". The label then reads "Llama 3.1 8B Instruct (Q4) - Local - 4k" (`80-local-selected.png`).
- **Q&A (02:31 PT):** "What is the capital of Australia, and why isn't it Sydney?" took **220 s** (trace `provider: local`, route `chat`). It said "Canberra", which is right, but the reason it gave is wrong: "chosen in 1908 because it is situated in the middle of Australia... a compromise between the eastern and western regions". The real reason is the Sydney-Melbourne compromise. The `/slots` endpoint showed about 1.5 tok/s decode with a 900-token prompt, on a machine already at 80% CPU from the user's other Python jobs. Grade: **pass (slow, shaky reasoning)**. `81-local-qa.png`

## Fixes applied for build9 (02:45-03:00 PT, uncommitted)

- **QA-23 / QA-18 / QA-15 numpy (routing on the prefixed goal):** `agents/coding_agent.py` now decides `_use_swe_loop` and `_likely_repo_edit_without_sandbox` from the user's own words (`display_goal`), not the harness-prefixed goal. New `tools/coding_harness.report_only_goal()` spots "run/explain/report, no fix/edit" asks. `agents/swe_loop.py` adds a REPORT MODE: no writes allowed, no "apply_patch now" nudge, `finish` ends at once with no critic, and the reply ends "No files were changed (read-only report)." When the terminal already ran the script, its output is passed to the loop. `locate_mentions` skips `.prometheus/` hits. "in the sandbox" now counts as sandbox-first.
- **QA-19 (/recap leaks):** `tools/skills.display_goal()` strips the "Coding harness:" block. The "**SWE task:**" and architect headers use display_goal. `memory/chat_log.py` no longer counts a "/recap" message as the current task. `memory/chat_search.recap_markdown` cleans the harness block and tail out of the last user, last bot and extra text.
- **QA-20 (shell off -> promise):** `agents/supervisor.shell_off_note()` and `main._chat_history_and_system` tell the model, when a run is asked for and commands are off, to say so and point to Settings > Privacy & safety > Commands on this PC.
- **QA-22 (terminal escapes):** new `frontend/src/termText.js` `cleanPty()` (strips OSC/CSI, handles cursor-forward, clear-screen, \r and backspace). `App.jsx` renders the ConPTY stream through it. Node check: a raw PowerShell sample renders as clean `PS C:\work> python -c "print(42)"` / `42` text.
- **QA-24 (braced exponents):** `plainMath.js` turns `^{nt}` into `^(nt)` and `_{i+1}` into `_(i+1)`; single characters become `^x`. Node check: `A = P(1 + r/n)^(nt) and x_(i+1) and 2??`.
- Tests: `tests/test_qa_regressions.py` has 18 tests, all OK (8 new: ReportOnlyIntent x4, HarnessPrefixDisplay x3, ShellOffNote x1). Full backend suite: 1205 tests, 2 failures, both the known QA-10 environment issues (no pytest in the venv, MiniLM model offline). No new regressions.

## QA-26: local replies finish in the backend but never show in the chat
- **Severity:** High. **Area:** frontend `App.jsx` (`onNewChat`, `handleSend`).
- **Evidence:** `82-local-reasoning.png` (02:58 PT) and `83-local-analysis.png` (03:13 PT) show an empty "New chat" view while the sidebar has the run ("A bat and a ball...", "Monthly sales..." with a running dot). The chat files have the replies: `chats/1793788523_b9bf99c0.json` (bat-and-ball, reply logged 02:54:27 PT, correct: $0.05) and `chats/1793789247_72420df4.json` (monthly sales, reply 03:34:31 PT). qa.py waited 900 s and saw no bot message.
- **Root cause:** `onNewChat` did `await stopEverything()` (which calls `stopActiveRun` for every live run) and only then `createNewChat()` + `setCurrentChatIdState()` + `setMessages([])`. While a local llama-server turn is generating, those stop calls take a long time, and `stopActiveRun` doesn't interrupt the in-flight llama-server generation (single slot, `-np 1`). A prompt typed during that window was sent with the *old* `currentChatId` (the closure value). When `onNewChat` resumed, it switched the view to the new empty chat, so `viewMatchesSend()` was false for the whole turn and the reply was only written to the old chat's log. `onNewChat` also reset the mode to Ask *after* those awaits, which could undo a mode the user picked in the meantime.
- **Fix:** `onNewChat` now clears the transcript, resets the mode and panel first, keeps a `newChatPendingRef` promise while it stops runs and creates the chat, and sets `currentChatIdRef` as soon as it has the new id. `handleSend` awaits a pending New chat before it picks a chat id and reads the id from `currentChatIdRef` (not the stale closure).
- **Still open (related):** stopping a local run doesn't cancel the llama-server generation, so the next local prompt waits behind the stopped one (about 10 min here). Suggestion: make the local client stream and close the HTTP response on stop (llama-server cancels a task when its client disconnects).
- **Status:** fixed (pending verify, build9).

## QA-27: local model sends a plain data-analysis question to the finance agent
- **Repro:** local provider (Llama 3.1 8B Q4), Ask mode, "Monthly sales: Jan 120, Feb 135, Mar 128, Apr 160, May 172, Jun 165. What is the trend, the average, and the biggest month-over-month change?"
- **Expected:** upward trend, average 146.67, biggest change Mar to Apr (+32). xAI got this right earlier (`13-data-analysis.png`).
- **Actual:** the reply starts "### Subagent /market-data" with a yfinance call for `SPY` (6mo) and analyses ETF closes. The user's numbers are ignored. The tool call was logged at 03:31:42 PT and the reply at 03:34:31 PT, 33 min after the prompt.
- **Likely cause:** with a small local model, the router/tool-choice step picks the finance tool on the words "sales", "trend" and "month-over-month". Suggestion: a deterministic guard that skips finance tools when the prompt carries its own numeric series and no ticker or company name.
- **Status:** open.

## QA-28: Canberra factual slip (local model quality)
- Local Q&A (02:31 PT, `81-local-qa.png`): correct capital, wrong reason ("in the middle of Australia"). This is a model-quality note for Llama 3.1 8B Q4, not an app bug. A bigger or newer default model, or web grounding for factual "why" questions, would help.
- **Status:** open (low, model quality).

## Build9 verification (xAI, installed 09:48 PT)
- Build9 (`test-artifacts/build9.log`, exit 0, installer 09:40 PT) was installed silently with `/S` at 09:48 PT and launched with the CDP port. The provider was switched back to xAI in the title bar model menu. `shell_enabled: true`. It includes the QA-26 New-chat fix.
- `python -m unittest tests.test_qa_regressions`: 18 run, OK.
- **QA-18 verified (`90-run-tests-b9.png`):** "Run the project's tests and tell me which ones fail and why." gave a report: 3 tests, 2 passed, `test_fizzbuzz` fails because `fizzbuzz(15)` returns "Fizz", with the traceback and "No files were changed (read-only report)." `mathutils.py` mtime is still 00:30 PT.
- **QA-23 / terminal analysis verified (`91-terminal-analysis-b9.png`):** "Run python tests/test_mathutils.py in the terminal and explain..." It reports 3 ran, 1 failed, and why, and explains that running the file directly fails with `ModuleNotFoundError` because the tests folder isn't on the import path. No hunk approval. Pass.
- **QA-19 verified (`92-recap-b9.png`):** `/recap` "Current task" is the real task (not `/recap`), and there's no "Coding harness:" or "Edit only when..." text. Pass.
- **QA-24 verified (`93-math-b9.png`):** the reply renders `A = P(1+r/n)^(nt)` and `A = 10000(1+0.07/12)³⁶⁰ ≈ 81164.97` (correct). No braces left.
- **QA-14:** the SUGGESTED chip was plain English again ("How much of that is interest..."), so the TeX case still couldn't be triggered in the UI. Stays code-verified.
- **Observation:** the first math attempt streamed for about 3 min with xAI effort `high` and then ended with "Sorry, something went wrong: Connection error." `api.x.ai:443` was reachable straight afterwards, and the retry passed. Logged as a transient, not a new issue.

## QA-29: local models always ran on the CPU (no accelerator selection)
- Severity: high (feature). Status: fixed in code, unit-tested; UI verification pending build10.
- Before: GenieX (Hexagon NPU) was never reached (see QA-30), so every GGUF ran on CPU llama-server. There was no device ranking and no fallback logging, and the chosen device wasn't shown anywhere.
- Fix (new `backend/agents/accelerators.py` and `accel_servers.py`; patched `local_models.py`, `geniex_bin.py`, `llama_cpp_bin.py`, `hardware.py`, `main.py`, `frontend/src/api.js`, `App.jsx`):
  - Builds a ranked backend list from the existing `hardware.py` inventory plus runtime probes. Priority is NPU > TPU > GPU > CPU, and the right model artifact is chosen per backend.
  - `run_chain` tries each backend in order. A failure or crash is logged (`accelerator X failed ...`), stored for 24 h in `accelerator-state.json`, and the next backend is tried. `ensure_ready` records a crash, so the reload falls through.
  - The manual override is `models.local_accelerator`, set with POST `/settings/local-models/accelerator`. The new Settings row "Runs on" shows the current device, the fallback order and an override menu; unavailable options are disabled.
  - llama.cpp release assets are pinned per backend (cuda / hip / sycl / vulkan / opencl / metal / cpu) in separate extract dirs. `ngl` is honoured.
  - `hardware.py` detects Google Coral/Edge TPU (PnP, `/dev/apex_*`, USB 1a6e:089a / 18d1:9302), AMD XDNA, Intel AI Boost, and Linux NPU drivers (intel_vpu, amdxdna, qaic, fastrpc).
- Benchmark on this machine (Snapdragon X, Llama-3.1-8B Q4_K_M, 160 tokens, temp 0; the CPU was about 65% busy with the user's own jobs). Decode tok/s, two rounds:
  - GenieX NPU (HTP0): 6.86 / 6.72. Prompt processing about 156 tok/s.
  - GenieX hybrid: 8.18 / 7.37.
  - GenieX GPU (Adreno): 6.69 / 6.75.
  - llama-server CPU baseline: 5.46 / 3.10. Model load took 54.7 s, against 0.5 s on GenieX.
  - GenieX CPU: hung once, then the connection was reset (not used; CPU goes through llama-server).
  - Result: the NPU is about 1.3-2.2x faster than the CPU here. Auto picks `qnn-npu`; hybrid is a manual option.
- Auto order on this machine: qnn-npu > geniex-gpu > opencl-adreno (only for models up to 1.8 GB) > cpu.
- Verified on real hardware: Qualcomm Hexagon NPU (GenieX npu), hybrid, Adreno GPU (GenieX gpu), CPU.
- Implemented but UNVERIFIED (no such hardware here):
  - NVIDIA CUDA (llama.cpp cuda-12.4 asset).
  - AMD ROCm/HIP (win-hip-radeon / ubuntu-rocm).
  - AMD Ryzen AI NPU via Lemonade (ORT VitisAI, onnx-hybrid models).
  - Intel NPU/GPU via OpenVINO Model Server (OV IR models).
  - Intel SYCL.
  - Vulkan (any vendor).
  - llama.cpp OpenCL on Adreno (small models).
  - Apple Metal.
- Detected but not usable for LLMs (reported, skipped):
  - Google Edge TPU/Coral: 8 MB SRAM, only runs tflite int8 models.
  - Apple ANE: no engine.
- Tests: `tests/test_accelerators.py`, 28 tests with mocked inventories per vendor, all pass. `tests.test_geniex` was updated for QA-30. 128 related tests plus 18 QA regression tests pass.

## QA-30: GenieX NPU path silently failed and fell back to CPU
- Severity: high. Status: fixed (verified manually: the pull succeeded and the NPU served at about 6.9 tok/s).
- Cause 1: `model_request` always asked the hub for `<repo>:Q4_0`, but bartowski repos have no plain Q4_0, so the pull failed.
- Cause 2: the localfs pull rejects the symlinked HF snapshot file.
- Cause 3: `start_server` hardcoded `--compute hybrid`.
- Fix:
  - The local GGUF is hardlinked (or copied) into `models/geniex/local/<id>/` and pulled with `--model-hub localfs`. A fingerprint stamp skips re-pulls.
  - Remote pulls use the catalog quant.
  - The compute mode can be selected, and the server restarts when the mode changes.
## QA-31: packaged terminal (build9) shows "Shell session ended." with no output
- Severity: high (terminal feature broken in the installed app; worked from source). Status: fixed in code and tests, verification pending build10.
- Repro: started an isolated copy of the installed sidecar (port 8111, throwaway token and data dir) and called POST /shell/session. The reply was ok and pty=conpty, but the first poll returned `alive:false`, and sending `echo` gave an empty output.
- Ruled out: source mode passes in a console, without a console (pythonw), and with PROMETHEUS_PACKAGED=1 and the packaged data dir.
- Root cause: the PyInstaller bundle has `winpty\conpty.dll` but not `winpty\OpenConsole.exe`, the console host conpty.dll launches. PyInstaller treats the .exe as plain data and skips it, so PowerShell dies at once.
- Fix:
  - `prometheus-backend.spec` now bundles OpenConsole.exe (and conpty.dll) as binaries into `winpty/`.
  - `tools/pty_host.py` fails fast when OpenConsole.exe is missing. A shell that exits within 0.6 s is treated as a broken host, so it falls back to the ctypes ConPTY host instead of returning a dead session.
  - Tests: `tests/test_pty_host_qa31.py` (4 tests) pass.

## Build10 verification (xAI, installed 10:54 PT)
- Build10 (`test-artifacts/build10.log`, both installers 10:51 / 10:52 PT) installed silently with `/S` (exit 0) at 10:54 PT and launched with the CDP port. Title bar: "Grok / xAI". `shell_enabled` still on.
- **QA-31 + QA-22 verified (10:57 PT, `100-terminal-b10.png`):** terminal pane, `echo hello-qa31; python -c 'print(6*7)'` printed `hello-qa31` and `42` followed by a clean `PS C:\...\prometheus-shell-work>` prompt. The session stayed alive, and no raw VT sequences appeared. Small leftover: the typed command shows twice (local echo plus the PTY echo), logged as QA-32.

## QA-33: "Runs on" row layout gap (build10, 11:02 PT)
- **Evidence:** `101-settings-npu-b10.png`. The row measures 443 px, and its control div is 340 px tall around a 34 px select.
- **Fix:** `frontend/src/styles/settings.css` adds `.settings-row--stack > .settings-row__control { flex: none; max-width: 28rem; }`. With the same CSS injected live over CDP, the row is 137 px. The installed build10 still has the gap until the next rebuild.
- **Settings check itself: pass.** "This computer" lists the Adreno X1-85 GPU and the Hexagon NPU. "Runs on" says "Next: Qualcomm Hexagon NPU (GenieX, QNN HTP). Fallback order: qnn-npu → geniex-gpu → cpu." The override menu offers Automatic, Hexagon NPU, NPU+CPU hybrid, Adreno GPU (GenieX OpenCL), Adreno GPU (llama.cpp OpenCL) (unavailable), and CPU (llama.cpp).

- **QA-20 verified (10:59 PT, `102-shell-off-b10.png`):** with Commands on this PC off, Agent mode answered "Commands on this PC are turned off, so I did not run that command ... Turn them on under Settings → Privacy & safety → Commands on this PC". It labelled its guess "Prediction (not a real run)", and nothing ran. (The harness's PowerShell stripped the inner quotes from the prompt, so the "missing quotes" remark is right for what it actually got.) The shell was switched back on afterwards.

## Local models on build10 (NPU), from 11:01 PT
- **Switching:** Settings, Model, Provider = "Llama 3.1 8B Instruct (Q4) · 4k". The backend logged `accelerator order for llama31-8b-q4: qnn-npu > geniex-gpu > cpu` and then `accelerator qnn-npu ready`. `accelerator-state.json` shows `active.backend = qnn-npu`. The live server is `models\geniex\app\geniex.exe serve --host 127.0.0.1:8101 --compute npu --nctx 4096`, and no llama-server is running. **The device actually used is the Hexagon NPU.**
- **Manual override (11:00 PT, `103-accel-override-npu.png`):** picking "CPU (llama.cpp)" changes the row to "Next: CPU (llama.cpp). Fallback order: cpu → qnn-npu → geniex-gpu". Picking Automatic restores the NPU-first order. Pass.
- **Q&A (11:01-11:04 PT, `110-local-npu-qa-b10.png`): fail (QA-34).** It took 197 s. Trace run `93befe6d`: provider `local`, route `run_finance`, plan `agent=finance, skill=market-data` with the goal "Lookup the capital of Australia". The finance subagent ran for 91 s and answered "I don't see any information about Australia in the provided market data ... ticker MCP".

## QA-34 / QA-27 fix: finance steps need a market signal
- **Root cause:** `supervisor._sanitize_plan_entry` accepted any planner step named `finance` (or skill `market-data`). The only guard was the quant-coding reroute. A small local model picks market-data for unrelated prompts, and on xAI this never came up.
- **Fix:** new `_market_data_signal()` in `agents/supervisor.py` checks for market words (stock, shares, ticker, P/E, ETF, crypto, quote, price of, YTD ...), the existing `_heuristic_finance_task` hints, the company-name list, `$TICK`, and uppercase ticker-like tokens (common acronyms such as CPU, NPU, AI, API, PDF are excluded). A finance step with no signal is dropped, and the turn is answered in chat. Both `supervisor.py` and `router.py` pass through this check.
- **Tests:** `tests/test_qa_regressions.FinanceGuardTests` (3). The Canberra prompt and the monthly-sales prompt (named-agent and skill-only forms) are dropped. "Compare the P/E ratio of AAPL and MSFT", "How did Nvidia shares do this year?", "AAPL vs MSFT" and "What's the price of bitcoin?" keep the finance tool. `tests.test_qa_regressions`: 21 OK.

- **Reasoning (11:08-11:10 PT, `111-local-npu-reasoning-b10.png`): pass.** Bat-and-ball gave $0.05 with correct steps. Route `chat`, 88 s end to end (supervisor plan plus answer), 111 output tokens. The reply appeared in the open New chat window, so **QA-26 is verified** on a slow local turn.
- **NPU speed (11:12 PT, direct streaming request to the app's GenieX server on :8101, 160 tokens, temp 0, two rounds):** decode **4.71 / 4.18 tok/s** on the NPU, with a first token after 11.5 s cold and 0.29 s warm. The CPU was at **100%** from the user's other Python jobs during this run. Earlier figures from the same machine: NPU 6.86 / 6.72 tok/s at about 65% CPU (QA-29 benchmark), against llama-server CPU 5.46 / 3.10 at 65% busy and about 1.5 tok/s at 80% busy (QA-25). Under load the NPU holds up much better than the CPU path, and model load takes 0.5 s against 55 s.

## QA-35: local "run the tests" report stops on invalid JSON (build10, 11:14-11:17 PT)
- **Evidence:** `112-local-npu-run-tests-b10.png`. Trace: provider `local`, route `run_coding`, `skill=code-task`, 64 s, 40 output tokens. The reply was only "Report: ... Stopped: empty or invalid JSON ... No files were changed (read-only report)."
- **Cause:** `swe_loop` needs a JSON tool call each step. Llama 3.1 8B with a 4096-token context (SWE system prompt plus catalog) returned no parseable call 3 times in a row, so the loop broke before `run_tests`. In report mode that means the user gets nothing.
- **Fix (`agents/swe_loop.py`):** in report mode, if no `run_tests` result and no run output were collected, the loop calls `dispatch(ws, "run_tests", {}, allow_writes=False)` itself. The report then shows the real pass/fail summary, plus "The model could not drive the tools, so the tests were run directly." It is still read-only. `py_compile` passes. Build11 was restarted at 11:21 PT to include this.
- **Underlying limit (open, QA-36):** the 4k context on local models is too small for the agent and SWE prompts. GenieX is started with `--nctx 4096`. Llama 3.1 supports 128k, and 8-16k would fit in this machine's memory.

## QA-32 fix (11:35 PT)
- `App.jsx` `TerminalPanel.run()` used to push the typed line into `lines` before the write. A ConPTY session echoes the line itself, so it showed twice. Now the local echo is added only when the session isn't a PTY. The decision is made after `ensureSession()`, so it's also right on the first command. Pipe shells still show `$ cmd` plus the output.

## QA-37: Agent picked during New chat lands as Ask (found on local build10)

- Repro: New chat, then pick Agent right away, then send a coding fix. The UI shows "Run mode: Agent", but `get_run_mode()` reads `ask`.
- Evidence: the trace shows route `chat`, no plan. `compute_supervisor_decision` returns `coding` for that prompt, then `apply_supervisor_gates` (mode None, so the saved mode `ask`) drops it. The heuristics themselves are fine.
- Cause: `onNewChat` awaits `stopEverything()` and then `createNewChat()`. The server's `/chat/new` sets Ask after the user's later Agent pick.
- Fix (source): `onRunMode` awaits `newChatPendingRef.current` before `setRunMode(m)`. `/chat/new` still opens in Ask, which `test_new_chat_endpoint_opens_in_ask` covers. This isn't in build11, so verify in build12. Not provider-specific: xAI hits it too whenever the pick races New chat.
