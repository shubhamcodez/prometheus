"""Local RL / agent-eval environments for Prometheus.

Coding demos use GridWorld-style reset/step. Computer-use evals wrap the
in-process ``sandbox://`` browser site (and a thin desktop click target)
instead of vendoring OSWorld / WindowsAgentArena. Browser MiniWoB-lite,
shell Terminal-Bench-lite, and general-use control gates follow the same
reset/step/score shape.
"""

from .browser_mini_wob import BrowserMiniWob
from .browser_mini_wob import load_tasks as load_browser_tasks
from .computer_use_sandbox import ComputerUseSandbox, load_tasks
from .desktop_click_target import DesktopClickTarget
from .general_use import GeneralUse
from .general_use import load_tasks as load_general_tasks
from .shell_terminal_bench import ShellTerminalBench
from .shell_terminal_bench import load_tasks as load_shell_tasks

__all__ = [
    "BrowserMiniWob",
    "ComputerUseSandbox",
    "DesktopClickTarget",
    "GeneralUse",
    "ShellTerminalBench",
    "load_tasks",
    "load_browser_tasks",
    "load_general_tasks",
    "load_shell_tasks",
]
