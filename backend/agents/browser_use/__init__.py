"""Browser control by element reference. The desktop loop still owns the screen."""

from .agent import run_browser_agent
from .sandbox import run_sandbox_check
from .session import BrowserSandbox, SandboxPolicy

__all__ = ["BrowserSandbox", "SandboxPolicy", "run_browser_agent", "run_sandbox_check"]
