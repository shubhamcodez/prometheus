---
name: shell-task
description: Run a command on this computer. Use for git, npm, mkdir, PowerShell, and bash.
tools: shell
domain_concepts: terminal, powershell, bash, git, npm, filesystem
inputs: UserPrompt
produces: CommandOutput
actions_used: shell
requires_state: ShellEnabled
verifiers: command_exit_code
---

Run the smallest command that does the goal. Do not use the shell when a skill says to edit files in the repo instead.
