---
name: desktop-control
description: Control the screen with the mouse and keyboard. Use for clicks, visible apps, browser windows, and on-screen games such as chess.
tools: desktop
domain_concepts: screen, mouse, keyboard, gui, chess
inputs: UserPrompt
produces: ScreenActionReceipt
actions_used: desktop
requires_state: DesktopArmed
verifiers: screen_diff_verify
---

Look at the screen, act, then check the screen again. Stay on the user's computer. Do not edit the repo for this goal.
