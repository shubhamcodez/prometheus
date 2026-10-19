# Feature requests people are asking for now

Collected 2026-10-19 from product forums, GitHub issues, Reddit, X (via [FeedbackBench](https://www.feedbackbench.com/agents/devin.md)), and Google’s own Antigravity write-up. This replaces the older map. That older map (overlay worktrees, the localize-patch-test loop, slash commands, skills, fork/merge) is treated as settled. Rows below are the asks that showed up again in 2026 and are not already the point of that older list.

Billing, student verification, and “please add model X” threads are left out. They dominate the Cursor forum and Devin’s X replies, and they are not product behavior. The single highest Claude Code vote, [Bring Back Buddy](https://github.com/anthropics/claude-code/issues/45596) at 1,193 thumbs, is an April Fools pet. It is left out too.

Vote counts below are from [Prompt Receipts](https://www.promptreceipts.com/toolbox/projects/openai/codex) (Codex, checked 16 Oct 2026) and [Mods Code](https://modscode.com/claude-mods/ideas/) (Claude Code open enhancements, read 15 Oct 2026), unless a row names an issue.

| Ask | Where it showed up | Prometheus today |
| --- | --- | --- |
| A language server that detects the repo and installs itself | [Codex #8745](https://github.com/openai/codex/issues/8745), open, updated 15 Oct 2026. 503 thumbs, the most-wanted open Codex issue. The ask is diagnostics plus go-to-definition, not only a Python syntax check. | After a patch, diagnostics run if `jedi`, `pylsp`, or `pyright` is already on the machine. Nothing detects `Cargo.toml` or `go.mod` and installs that language server. |
| One undo that restores the chat and the files, then lets you edit that prompt | Codex “make /undo back”, 483 thumbs, second on the same ranking. [Codex #11626](https://github.com/openai/codex/issues/11626) is the open spec, updated 10 Oct 2026: rewind conversation and Codex-made edits together, preview the revert, leave unrelated dirty files alone, and allow a rewrite of the restored prompt. [Codex #2948](https://github.com/openai/codex/issues/2948) asks for the same edit-and-rerun, updated 14 Oct 2026. | `/rewind` drops the last reply. Restore checkpoint puts files back. Those are two gestures, and a shell command’s side effects are not part of either one. |
| A deny list the shell cannot bypass | [Codex #2847](https://github.com/openai/codex/issues/2847), 302 thumbs. Closed 29 Jun 2026 when a permissions beta shipped. A 24 Jul follow-up said the desktop app still read denied files. Commenters asked for a portable `.agentignore`, the way Cursor has `.cursorignore` and `.cursorban`. | Grep skips `.env`, `.pem`, and `.key`. A file read or a host shell command can still send them. There is no shareable deny file. |
| Several agents, each in its own pane | Claude Code agent-teams requests: Zellij split panes, 93 thumbs; Ghostty, 71; native Zellij, 70. Same ranking. | Subagents run inside one chat. No split view of parallel agents. |
| Don’t collapse a long paste | Claude Code, 146 thumbs, third on the Mods Code ranking. | A long paste is ordinary composer text. |
| Let each repo name its plan files | Claude Code, 121 thumbs. | `update_plan` writes `prometheus-artifacts/PLAN.md`. The name is fixed. |
| Hide the inline diff after an edit | Claude Code, 107 thumbs. | Proposed edits stay visible until apply or discard. There is no “hide the diff” switch. |
| Approve a diff in the editor before the model continues | Codex IDE diff approval, 236 thumbs on the 16 Oct ranking. | The batch bar applies or discards the whole proposed set. There is no per-hunk approval that blocks the next step. |
| One decision log every agent reads and appends to | [r/cursor](https://www.reddit.com/r/cursor/comments/1wh7ji6/cursor_claude_code_codex_people_how_do_you_keep/), 15 Sep 2026; [r/cursor](https://www.reddit.com/r/cursor/comments/1sxylgz/i_genuinely_love_cursor_but_i_wish_these_ai_tools/), 28 Apr 2026; [r/codex](https://www.reddit.com/r/codex/comments/1wlxztp/built_a_sharedmemory_mcp_server_for_claude/) | `AGENTS.md` and chat facts. No shared, append-only decision file that Cursor, Claude Code, and Codex all write. |
| Wait out the usage window, then resume the same task | [Claude Code #13354](https://github.com/anthropics/claude-code/issues/13354), open, still true on CLI 2.1.233 as of 16 Aug 2026. Mods Code counted 209 thumbs on 15 Oct 2026. | A spend cap stops a run. Nothing parks the task and continues it when the window resets. |
| Push-to-talk into the composer | Codex IDE voice transcription, 241 thumbs on the 16 Oct ranking; Claude Code `/voice` rollout, [r/ClaudeAI](https://www.reddit.com/r/ClaudeAI/comments/1rjkwqk/new_voice_mode_is_rolling_out_now_in_claude_code/); [Aider `/voice`](https://aider.chat/docs/usage/voice.html) | Typed composer only. |
| Drive a session from a phone | Cursor forum, [Android app](https://forum.cursor.com/c/ideas/feature-requests/5/l/top), 83 replies, active 12 Oct 2026; [r/DevinAI](https://www.reddit.com/r/DevinAI/comments/1wleb1x/please_create_android_app_or_browser_feature_to/), 20 Sep 2026; Devin FeedbackBench, “official mobile app”, 20 user-weeks | Desktop window only. |
| Hand the local workspace to a cloud agent and pull the branch back | Community Jules bridges ([Send2Jules](https://github.com/Germain-L/Send2Jules), [Jules for Antigravity](https://github.com/sajidmahamud835/antigravity-jules-integration)); Claude `/teleport` and `/remote-control` | Local sidecar only. No cloud handoff. |
| Several repos in one session | [OpenHands #7752](https://github.com/OpenHands/OpenHands/issues/7752), 16 thumbs, the top open enhancement in a 16 Oct 2026 survey; Claude `--add-dir` | One linked workspace. |
| Agents talking to agents over a shared protocol | [OpenHands software-agent-sdk #1060](https://github.com/OpenHands/software-agent-sdk/issues/1060), Google A2A, 26 thumbs, still open Mar 2026 | Subagents are in-process. No A2A or ACP server. |
| Clickable choices that become the next message | [Codex #41489](https://github.com/openai/codex/issues/41489), 29 Aug 2026. Explicitly not a permission prompt. | Approvals exist for shell, mail, and desktop actions. No choice cards. |
| A quiet progress strip, with tool dumps collapsed | [Codex #41601](https://github.com/openai/codex/issues/41601), 30 Aug 2026 | The transcript shows tool results. No persistent “step 5/8, tests passed” strip. |
| A workspace daemon that pushes events into the main thread | [Codex #18929](https://github.com/openai/codex/issues/18929), 22 Apr 2026 | The main run pulls tools. Nothing watches the repo and interrupts with a change. |
| Start a named agent from the command line | [Codex #22615](https://github.com/openai/codex/issues/22615), `codex --agent analyst`, 14 May 2026 | Custom agents exist in the app. No CLI flag to launch one. |
| Fan a task out across isolated worktrees | Claude Code `/batch` and `isolation: "worktree"`, discussed on [r/ClaudeAI](https://www.reddit.com/r/ClaudeAI/comments/1s7j9f2/15_new_claude_code_hidden_features_from_boris/) and the 2.1.50 notes | One overlay worktree per coding turn. No batch of parallel worktrees. |
| Wake on an event, not only on a clock | [OpenHands #12732](https://github.com/OpenHands/OpenHands/issues/12732), scheduled and webhook conversations; [OpenClaw #110950](https://github.com/openclaw/openclaw/issues/110950), one cron primitive for heartbeat, watchers, and streams | `/loop` and custom-agent schedules. Quiet hours hold them. No webhook or “when this CI fails” trigger. |
| Send overnight jobs through a batch API | [OpenClaw #49326](https://github.com/openclaw/openclaw/issues/49326), 18 Mar 2026 | Scheduled runs use the normal chat API. |
| Memory you can diff and revert | Devin FeedbackBench, “reviewable, auditable, revertible memory”, 9 user-weeks, window through 10 Oct 2026 | Facts and identity are written. No memory diff or undo. |
| A visible allowance, and a published cost per task | Cursor forum, rate-limit meter; Devin FeedbackBench, “published cost-per-task benchmark”, 8 user-weeks | `/usage` totals the last traces. No plan meter and no cost-per-finished-task. |
| The same review bot on GitLab, Bitbucket, and Azure DevOps | Cursor forum: Bitbucket 97 replies, Azure DevOps 56, GitLab 44, active Jul 2026 | GitHub via `gh` when the user names an issue. No other host. |
| Edit notebooks, including cell output as context | Cursor forum, Jupyter, 121 replies, active 3 Apr 2026 | No notebook editor. |
| A real terminal, not a one-shot command | Claude Code PTY request, 68 thumbs on the 15 Oct 2026 Mods Code snapshot | Host shell runs one command and returns. Packaged builds keep it off unless `PROMETHEUS_ENABLE_SHELL=1`. |
| Show which file a read is on, and refuse huge reads | Claude Code “which file for READ”, 186 thumbs; [Claude Code #68231](https://github.com/anthropics/claude-code/issues/68231), a partial read persisted and broke later turns | Reads are clipped in the SWE loop. The chat does not label the file on each read, and a huge read is not rejected up front. |
| Timestamps, and an outline of a long chat | Cursor forum, timestamps (21 replies) and a question outline; Claude Code timestamps, 94 thumbs | No per-message time and no outline. |
| Hooks that can rewrite a tool call and still ask the user | Claude Code 2.1.0, PreToolUse `updatedInput` plus an `ask` decision, [r/ClaudeAI](https://www.reddit.com/r/ClaudeAI/comments/1q6q9my/claudecode_v210_just_dropped/) | No user hook that sits in front of a tool. |
| Comments in the file that wake the agent | [Aider `--watch-files`](https://aider.chat/docs/usage/watch.html): `AI!` edits, `AI?` asks | The agent edits when you send a message. It does not watch the buffer. |
| Plan with one model, edit with another, and let the user stop between the two | [Aider #3634](https://github.com/Aider-AI/aider/issues/3634), still commented 3 Jul 2026. Aider’s architect mode already does the split; the open ask is a longer loop and a pause before the edit. | Plan mode refuses writes. It does not hand a proposal to a second model. |
| New chats open in Ask, not Agent | Cursor forum, 53 replies, active 5 May 2026 | Default run mode is Agent. Plan and Draft are switches. |
| A sound when a long run finishes | Cursor forum, 19 replies; Claude Code idle-prompt hooks | Background-tab browser notification (`/notify`). No sound. |
| Approve one MCP tool, not the whole server | [OpenHands #18446](https://github.com/OpenHands/OpenHands/issues/18446), 14 Oct 2026 | No per-tool MCP approval. |
| A queue for “fix all of these issues” | [OpenHands #18593](https://github.com/OpenHands/OpenHands/issues/18593), 17 Oct 2026 | One coding run at a time. `/tasks` lists them. |
| Switch accounts without logging out | [Claude Code](https://www.promptreceipts.com/toolbox/projects/anthropics/claude-code), checked 16 Oct 2026: 907 thumbs for multiple accounts in the desktop app, 758 for the mobile app. Cursor forum, seamless account switching, 121 replies, active 17 Oct 2026. | One local profile. |
| Let the agent set its own chat title and status | Cursor forum, 7 Oct 2026 | `/rename` is user-typed. Auto-title exists. The agent cannot set a live status such as “tests running”. |
| Encrypt the local chat database | Cursor forum privacy thread, Jan 2026 | Chats sit in `%APPDATA%\Prometheus\`. API keys are stored separately. The chat log itself is not encrypted. |

## What kept repeating

The strongest signals, by votes and by repetition:

1. **Undo and secrets, by raw votes.** Codex’s top open asks are a language server that installs itself (503) and an undo that puts the chat and the files back together (483). The secrets deny (302) was closed only after a beta, and people still want that deny in a file every tool reads.
2. **Memory that survives a tool switch.** Instructions files are solved (`AGENTS.md`). Decisions, rejected approaches, and “what the other agent just did” are not.
3. **A session you can leave.** Phone, cloud handoff, and “resume when the quota resets” are the same request: the run should not die because you closed the laptop or hit a window.
4. **Less transcript, more status.** Collapse tool output, name the file being read, show step N of M, timestamp the turn.
5. **More than one repo, more than one agent, with a protocol between them.** Multi-repo, A2A, named agents, and worktree fan-out.
6. **Automation with a bound.** Event triggers and overnight batch pricing, plus a memory change you can revert and a scheduler an agent cannot forge ([OpenClaw #71712](https://github.com/openclaw/openclaw/issues/71712)).

## Sources

- Cursor forum, top feature requests, read 19 Oct 2026: https://forum.cursor.com/c/ideas/feature-requests/5/l/top
- Claude Code issues #6235 (AGENTS.md, now shipped), #13354, #68231, and the Mods Code ranking of open enhancement titles as of 15 Oct 2026: https://modscode.com/claude-mods/ideas/
- OpenAI Codex issues #2847, #2948, #8745, #11626, #18929, #22615, #41489, #41601. Open-issue ranking checked 16 Oct 2026: https://www.promptreceipts.com/toolbox/projects/openai/codex
- Claude Code account-switching ranking, same day: https://www.promptreceipts.com/toolbox/projects/anthropics/claude-code
- OpenHands issues #7752, #12732, #18446, #18593, and software-agent-sdk #1060. Demand survey dated 2 Sep 2026: https://enyst.github.io/investigations/openhands-what-users-want.html
- OpenClaw issues #49326, #71712, #110950
- Aider voice, watch-files, and issue #3634
- Devin request ranking from X and labelled posts: https://www.feedbackbench.com/agents/devin.md
- Google, 19 May 2026, Gemini CLI folded into Antigravity CLI specifically for background multi-agent work: https://developers.googleblog.com/an-important-update-transitioning-gemini-cli-to-antigravity-cli/
