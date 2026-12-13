"""Prometheus orchestrator: decides whether to run subagents, which ones, and goals per step.

Routing should prefer the skill catalog (capability descriptions) over growing
hand-written heuristics. Heuristics here are a fast path / safety net; write
gates stay in execution_policy, not in prompt text.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

from agents.models import chat_completion_limit_kwargs, get_llm_client
from tools.shell_runner import is_shell_enabled

MAX_AGENTS_PER_PLAN = 10

_TOOL_SKILLS = {
    "desktop": "desktop-control",
    "coding": "code-task",
    "shell": "shell-task",
    "finance": "market-data",
    "google": "google-workspace",
    "browser": "browser-task",
    "mcp": "plugin-task",
}


def _browser_goal(low: str) -> bool:
    """A website or booking task uses the browser runtime, not the screen mouse."""
    if any(p in low for p in ("chess", "lichess", "my screen", "the screen", "screenshot")):
        return False
    return any(
        p in low
        for p in (
            "sandbox://",
            "https://",
            "http://",
            "book a flight",
            "book tickets",
            "in the browser",
            "web form",
            "fill out the form",
            "browse to",
        )
    )

_SUPERVISOR_SYSTEM = """You are Prometheus. You are the only orchestrator in this conversation. You do not assign a standing specialist. When a turn needs work, launch one or more subagents. A subagent can do the task because it reads a SKILL.md playbook. Adding a skill is what adds a kind of work. Route from the skill catalog descriptions below — there is no fixed list of agents.

Reply with ONLY a JSON object, no markdown. Launch more than one subagent only when those parts can finish independently:
{
  "run_agent": true,
  "agents": [
    { "skill": "code-task", "goal": "what this subagent should finish" },
    { "skill": "market-data", "goal": "what the other subagent should finish" }
  ],
  "web_search": false,
  "reasoning": "one sentence",
  "next_steps": "how you will combine their results"
}

One subagent:
{
  "run_agent": true,
  "agents": [ { "skill": "name-from-the-catalog", "goal": "one clear sentence" } ],
  "web_search": false,
  "reasoning": "...",
  "next_steps": "..."
}

When you can answer in conversation and no subagent is needed:
{
  "run_agent": false,
  "agents": [],
  "web_search": false,
  "reasoning": "...",
  "next_steps": ""
}

For a chat answer that needs live internet (current events, breaking news, "what's happening in…", prices/news that change fast, anything past your knowledge cutoff), set "web_search": true and usually leave agents empty. Example:
{
  "run_agent": false,
  "agents": [],
  "web_search": true,
  "reasoning": "Needs fresh open-web facts.",
  "next_steps": ""
}

Rules:
- `skill` is a SKILL.md name from the catalog below. Omit it only when no playbook matches. The subagent still reads the catalog and follows the playbook that fits.
- Do not invent agent types. Do not output desktop, coding, shell, finance, google, or browser as the step. Those words are tools a skill may declare, not agents you assign.
- One coding change, one bug, or one file stays one code-task step. Do not split that work across subagents.
- Use several subagents only when the parts are independent: disjoint files, different skills, or the user asked for parallel work. Do not give two steps the same goal and the same files. Ten is the maximum.
- Each goal names the files it owns and what done looks like. A later step that needs an earlier result says so.
- A website, form, or booking goal uses the browser-task skill. A screen, click, or chess goal uses desktop-control. Mail and calendar use google-workspace. A quote uses market-data. A command uses shell-task. Code, tests, and plots use code-task or swe-fix. An enabled personal plugin uses the plugin-task skill, and the goal names that plugin and the tool.
- Today's date and the current time are already known from this machine's clock. A question that only asks for the date or the time stays in chat. Do not use shell-task or desktop-control to read the clock.
- A greeting, thanks, ack, or short small-talk line stays in chat with run_agent false and an empty agents list. Do not invent a plan for "hi" or "thanks".
- `web_search` is a boolean. Set it true only when answering correctly requires live open-web evidence you do not already have (epistemic necessity / fast-changing facts). Do not set it for stable knowledge, pure coding, desktop clicks, or when a catalog skill already covers the data (e.g. market-data for tickers). Prefer web_search over browser-task for news and lookup questions.
- Be decisive. Output only valid JSON.

"""


def _supervisor_system() -> str:
    from harness.store import route_system
    from tools.product_asks import with_decisions
    from tools.skills import catalog_text, discover_skills

    base = route_system("prometheus", _SUPERVISOR_SYSTEM, include_decisions=False)
    parts = [base]
    catalog = catalog_text(discover_skills())
    if catalog:
        parts.append(catalog)
    try:
        from plugins.store import plugin_prompt

        extra = plugin_prompt()
        if extra:
            parts.append(extra)
    except Exception:
        pass
    return with_decisions("\n\n".join(parts))


def _coerce_web_search(raw: object) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        return bool(raw)
    text = str(raw or "").strip().lower()
    return text in {"1", "true", "yes", "y"}


_FILE_TOKEN = re.compile(
    r"(?i)(?<![A-Za-z0-9_])((?:[A-Za-z0-9_.-]+[\\/])*[A-Za-z0-9_.-]+\.(?:py|pyi|js|jsx|mjs|cjs|ts|tsx|md|json|css|html|rs|go|java|yml|yaml|toml|sql))"
)
_PARALLEL_REQUEST = re.compile(
    r"\b(?:in parallel|separately|at the same time|meanwhile|independent(?:ly)?|side by side)\b",
    re.IGNORECASE,
)
_CODING_KINDS = frozenset({"coding", "code", "swe", "code-task", "swe-fix"})
_PLUGIN_KINDS = frozenset({"mcp", "plugin-task"})


def files_in_text(text: str) -> frozenset[str]:
    """File paths named in a goal or a result. Comparison is case-insensitive."""
    found: list[str] = []
    for match in _FILE_TOKEN.findall(text or ""):
        token = str(match).replace("\\", "/").lower()
        if token.startswith("./"):
            token = token[2:]
        if not token or len(token) > 180 or token in found:
            continue
        found.append(token)
    return frozenset(found)


def _goal_key(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _step_kind(step: dict) -> str:
    return str(step.get("tool") or step.get("agent") or step.get("skill") or "").strip().lower()


def _same_work_family(kinds: set[str]) -> bool:
    """True when every step is the same kind of work and can share one worker."""
    if not kinds or (kinds & _PLUGIN_KINDS):
        return False
    if len(kinds) == 1:
        return True
    return kinds <= _CODING_KINDS


def _disjoint_file_scopes(file_sets: list[frozenset[str]]) -> bool:
    named = [item for item in file_sets if item]
    for i, left in enumerate(named):
        for right in named[i + 1 :]:
            if not (left & right):
                return True
    return False


def shape_delegation_plan(agents: list, user_message: str = "") -> list[dict]:
    """Drop a repeated goal on the same files, and keep one worker for a single scope.

    Independent files stay split. A plugin step stays split because that runtime
    calls one tool. The ten-step cap is unchanged.
    """
    kept: list[dict] = []
    seen: set[tuple[str, frozenset[str]]] = set()
    for item in agents or []:
        if not isinstance(item, dict):
            continue
        goal = str(item.get("goal") or "").strip()
        if not goal:
            continue
        signature = (_goal_key(goal), files_in_text(goal))
        if signature in seen:
            continue
        seen.add(signature)
        kept.append(dict(item))
    collapsed = _collapse_single_scope(kept, user_message or "")[:MAX_AGENTS_PER_PLAN]
    if len(collapsed) > 1:
        try:
            from ontology.skills_dag import validate_and_repair_plan_dag

            collapsed = validate_and_repair_plan_dag(collapsed, user_message or "")
        except Exception:
            pass
    return collapsed


def _collapse_single_scope(agents: list[dict], user_message: str) -> list[dict]:
    if len(agents) <= 1:
        return agents
    blob = " ".join([user_message] + [str(item.get("goal") or "") for item in agents])
    if _PARALLEL_REQUEST.search(blob):
        return agents
    kinds = {_step_kind(item) for item in agents}
    if not _same_work_family(kinds):
        return agents
    if _disjoint_file_scopes([files_in_text(str(item.get("goal") or "")) for item in agents]):
        return agents
    first = dict(agents[0])
    base = str(first.get("goal") or "").strip()
    extras: list[str] = []
    for item in agents[1:]:
        goal = str(item.get("goal") or "").strip()
        if goal and goal not in base and goal not in extras:
            extras.append(goal[:400])
        if len(extras) >= 8:
            break
    if extras:
        first["goal"] = base + "\nAlso cover in this same step: " + "; ".join(extras)
    return [first]


def _decision_with_agents(
    agents: list[dict],
    reasoning: str = "",
    next_steps: str = "",
    *,
    web_search: bool = False,
    user_message: str = "",
) -> dict:
    cleaned: list[dict] = []
    for item in agents or []:
        if not isinstance(item, dict):
            continue
        ent = _sanitize_plan_entry(
            item.get("tool") or item.get("agent"),
            str(item.get("goal") or ""),
            str(item.get("goal") or ""),
            skill=item.get("skill"),
        )
        if not ent:
            continue
        if isinstance(item.get("index"), int):
            ent["index"] = item["index"]
        cleaned.append(ent)
    cleaned = shape_delegation_plan(cleaned, user_message)
    if not cleaned:
        out = {
            "run_agent": False,
            "agents": [],
            "agent": None,
            "goal": None,
            "reasoning": (reasoning or "").strip(),
            "next_steps": (next_steps or "").strip(),
        }
        if web_search:
            out["web_search"] = True
        return out
    first = cleaned[0]
    out = {
        "run_agent": True,
        "agents": cleaned,
        "agent": first.get("tool") or first.get("skill"),
        "goal": first.get("goal"),
        "reasoning": (reasoning or "").strip(),
        "next_steps": (next_steps or "").strip(),
    }
    if web_search:
        out["web_search"] = True
    return out


def _coding_override_for(low: str) -> bool:
    text = (low or "").replace("sandbox://", "")
    if any(
        k in text
        for k in (
            "factorial",
            "python script",
            "execute python",
            "run python",
            "run a script",
            "write a program",
            "write python",
            "coding task",
            "in python",
            "sandbox",
        )
    ):
        return True
    return ".py" in text and ("run" in text or "execute" in text)


def _shell_reroute_for(low: str) -> bool:
    return any(
        k in low
        for k in (
            "mkdir ",
            "rmdir ",
            "rm -",
            "bash",
            "powershell",
            "pwsh",
            "terminal",
            "wsl ",
            "diskpart",
            "git clone",
            "npm install",
            "pnpm ",
            "which drive",
            "list drives",
            "list disk",
            "get-psdrive",
            "shell command",
        )
    )


def _sanitize_plan_entry(
    agent: Optional[str],
    goal: str,
    signal_text: str,
    skill: Optional[str] = None,
) -> Optional[dict[str, str]]:
    """A step is a subagent goal plus a skill. A tool name is not required.

    Older plans still pass desktop, coding, shell, finance, or google. Those
    map to the skill that declares that tool. Mail and calendar goals use the
    Google skill even if a different tool was named.
    """
    g = (goal or "").strip()
    if not g:
        return None
    skill_name = str(skill or "").strip().lstrip("/")[:80]
    named = str(agent or "").strip().lower()
    if named not in {"desktop", "coding", "shell", "finance", "google", "browser", "mcp"}:
        named = ""
    low = (signal_text or g).lower()
    preserve_coding = False
    try:
        from ontology.skills_dag import should_preserve_coding_step

        preserve_coding = should_preserve_coding_step(named, skill_name, g)
    except Exception:
        preserve_coding = False
    if _google_reroute_for(low) and not preserve_coding:
        named = "google"
    elif named == "desktop" and _coding_override_for(low):
        named = "coding"
    elif named == "desktop" and is_shell_enabled() and _shell_reroute_for(low):
        named = "shell"
    elif named == "finance" and _finance_quant_coding_signals(low):
        named = "coding"
    if named in ("", "desktop") and _browser_goal(low):
        named = "browser"
        skill_name = _TOOL_SKILLS["browser"]
    if not named and skill_name:
        from agents.skill_subagent import tool_for_skill

        declared = tool_for_skill(skill_name)
        if not declared:
            # A shipped skill keeps its runtime even when its SKILL.md is not on disk.
            declared = next((t for t, s in _TOOL_SKILLS.items() if s == skill_name.lower()), "")
        if declared:
            named = declared
            try:
                from ontology.skills_dag import should_preserve_coding_step as _keep_code

                keep_decl = _keep_code(declared, skill_name, g)
            except Exception:
                keep_decl = False
            if _google_reroute_for(low) and not keep_decl:
                named = "google"
    if named == "finance" and not _market_data_signal(signal_text or g):
        # QA-27/QA-34: small local planners send plain Q&A or a pasted number series to
        # market-data. With no ticker, company or market words, answer in chat instead.
        return None
    if named == "shell" and not is_shell_enabled():
        return None
    if not named and not skill_name:
        return None
    if named and not skill_name:
        skill_name = _TOOL_SKILLS.get(named, "")
    if named == "google":
        skill_name = _TOOL_SKILLS["google"]
    out: dict[str, str] = {"goal": g}
    if skill_name:
        out["skill"] = skill_name
    if named:
        out["tool"] = named
        out["agent"] = named
    return out


def _finance_quant_coding_signals(low: str) -> bool:
    """
    True when the user wants scripted / quantitative / visual analysis on market data
    (coding agent), not a prose + yfinance summary (finance agent).
    """
    if any(
        k in low
        for k in (
            "matplotlib",
            "pyplot",
            "numpy",
            "pandas",
            "dataframe",
            "histogram",
            "scatter plot",
            "scatterplot",
            "regression",
            "correlation matrix",
            "linear regression",
            "logistic regression",
            "plot ",
            "chart ",
            "graph of",
            "rolling mean",
            "rolling average",
            "moving average",
            "bollinger",
            "backtest",
            "monte carlo",
            "sharpe",
            "drawdown",
            "simulate ",
            "simulation of",
            "covariance",
            "heatmap",
            "volatility of returns",
            "standard deviation of returns",
            "ARIMA",
            "cointegration",
        )
    ):
        return True
    if "correlation" in low and any(
        w in low for w in ("stock", "ticker", "equity", "return", "price", "portfolio", "spy", "etf", "nvda", "aapl", "msft")
    ):
        return True
    if "numpy" in low and any(
        w in low for w in ("stock", "ticker", "return", "price", "portfolio", "yfinance", "equity", "etf")
    ):
        return True
    if "pandas" in low and any(
        w in low
        for w in (
            "stock",
            "ticker",
            "return",
            "price",
            "portfolio",
            "yfinance",
            "equity",
            "etf",
            "aapl",
            "msft",
            "nvda",
            "tsla",
            "spy",
            "qqq",
        )
    ):
        return True
    analysis_phrases = (
        "run an analysis",
        "run analysis",
        "do an analysis",
        "code to analyze",
        "python to analyze",
        "analyze with python",
        "statistical analysis",
        "quantitative analysis",
    )
    if any(p in low for p in analysis_phrases) and any(
        w in low
        for w in (
            "stock",
            "ticker",
            "market",
            "return",
            "price",
            "equity",
            "portfolio",
            "etf",
            "spy",
            "yfinance",
            "aapl",
            "msft",
            "nvda",
            "tsla",
        )
    ):
        return True
    return False


_CODE_SIGNAL = re.compile(
    r"\b(?:this|the|our|my) (?:repo|repository|codebase|code|project|backend|frontend)\b|\bfile:line\b|"
    r"\b(?:function|method|class|symbol|call ?sites?|callers?|defined|definition|imports?|references?)\b|"
    r"\b[a-z]+_[a-z0-9_]+\b|\b[A-Z][a-z0-9]+[A-Z]\w*\b|\.(?:py|jsx?|tsx?|rs|go|java|json|toml)\b",
)


def _heuristic_code_lookup(message: str) -> Optional[dict]:
    """QA-65: code search questions in a linked repo go to the code-task lookup (symbol index), not the shell.

    The shell agent answered them with recursive PowerShell greps (31-110 s, junk follow-up commands).
    """
    m = (message or "").strip()
    if not m or len(m) > 400 or re.search(r"https?://", m):
        return None
    try:
        from config import get_workspace_root
        from tools.coding_harness import lookup_goal

        root = (get_workspace_root() or "").strip()
        if not root or not Path(root).is_dir():
            return None
        if not (lookup_goal(m) and _CODE_SIGNAL.search(m)):
            return None
    except Exception:
        return None
    return _decision_with_agents(
        [{"agent": "coding", "goal": m}],
        "Heuristic: code search question in the linked repo (symbol index lookup).",
        "1. Index search 2. Read the hits 3. Answer with file:line",
    )


def _heuristic_coding_task(message: str) -> Optional[dict]:
    m = (message or "").strip()
    if not m:
        return None
    low = m.lower()
    if re.search(r"https?://\S+", low):
        return None
    if "python.org" in low and "open" in low:
        return None

    if _finance_quant_coding_signals(low):
        return _decision_with_agents(
            [{"agent": "coding", "goal": m}],
            "Heuristic: quantitative or visualization analysis (sandbox), not finance prose-only fetch.",
            "1. Plan analysis 2. Python (numpy/pandas/matplotlib/yfinance) 3. Sandbox run",
        )

    signals: list[tuple[str, bool]] = [
        ("python script", True),
        ("execute a python", True),
        ("execute python", True),
        ("run a python", True),
        ("run python script", True),
        ("run the script", True),
        ("factorial", True),
        ("write python", True),
        ("python code", True),
        ("in the sandbox", True),
        ("coding agent", True),
        (".py", "run" in low or "execute" in low),
        ("calculate", "python" in low),
        ("compute", "python" in low),
    ]
    for phrase, ok in signals:
        if not ok:
            continue
        if phrase in low:
            return _decision_with_agents(
                [{"agent": "coding", "goal": m}],
                "Heuristic: task is code/computation (sandbox), not GUI desktop control.",
                "1. Generate Python for the goal 2. Run in sandbox 3. Return output",
            )
    return None


_SHELL_RUN_ASK = re.compile(
    r"\b(?:run|execute|exec)\b[^\n]{0,40}\b(?:shell|terminal|powershell|command|cmd|bash|script|python -c|pip|npm|git)\b"
    r"|\b(?:run|execute)\s+(?:`|\"|')",
    re.IGNORECASE,
)


def shell_off_note(message: str) -> str:
    """System note for chat when the user asked for a host command while shell is off (QA-20)."""
    if is_shell_enabled():
        return ""
    if not _SHELL_RUN_ASK.search(message or ""):
        return ""
    return (
        "Host commands are OFF in this app (Settings > Privacy & safety > Commands on this PC). "
        "You cannot run any command in this turn. Do not say you will run it or that you are running it. "
        "Say plainly that commands on this PC are turned off and how to turn them on. "
        "You may add what the command would most likely print, clearly labelled as a prediction."
    )


def _heuristic_shell_task(message: str) -> Optional[dict]:
    if not is_shell_enabled():
        return None
    m = (message or "").strip()
    if not m:
        return None
    low = m.lower()
    hints = [
        "bash ",
        " in bash",
        "run bash",
        "powershell",
        "pwsh ",
        "terminal",
        "shell command",
        "command line",
        "mkdir ",
        "rmdir ",
        "rm -rf",
        "rm -r ",
        "wsl ",
        "diskpart",
        "which drive",
        "list drives",
        "list disk",
        "get-psdrive",
        "git clone",
        "git pull",
        "npm install",
        "pnpm ",
        "brew install",
        "apt install",
        "run in terminal",
        "execute ls",
        "run ls",
        "run dir",
    ]
    for h in hints:
        if h in low:
            return _decision_with_agents(
                [{"agent": "shell", "goal": m}],
                "Heuristic: host terminal / filesystem / package command.",
                "1. Plan safe shell steps 2. Run commands in workdir 3. Summarize output",
            )
    return None


# Common company names so "Apple/Microsoft shares this year" hits finance without tickers.
_FINANCE_COMPANY_NAMES = (
    "apple",
    "microsoft",
    "google",
    "alphabet",
    "amazon",
    "nvidia",
    "tesla",
    "meta",
    "facebook",
    "netflix",
    "amd",
    "intel",
    "berkshire",
    "costco",
    "walmart",
    "disney",
    "nike",
    "coca-cola",
    "coca cola",
    "pepsi",
    "jpmorgan",
    "jp morgan",
    "visa",
    "mastercard",
    "adobe",
    "salesforce",
    "oracle",
    "ibm",
    "uber",
    "airbnb",
    "spotify",
    "paypal",
    "squareup",
    "block inc",
)

_FINANCE_SHARE_WORDS = (
    "share",
    "shares",
    "stock",
    "stocks",
    "ticker",
    "equity",
    "equities",
    "quote",
    "quotes",
)


def _heuristic_finance_task(message: str) -> Optional[dict]:
    m = (message or "").strip()
    if not m:
        return None
    low = m.lower()
    if _finance_quant_coding_signals(low):
        return None

    hints = [
        "yfinance",
        "yahoo finance",
        "stock price",
        "share price",
        "market cap",
        "p/e ratio",
        "pe ratio",
        "dividend yield",
        "ticker",
        "nasdaq",
        "nyse",
        "s&p 500",
        "s&p500",
        "etf ",
        " mutual fund",
        "earnings",
        "quarterly revenue",
        "ytd performance",
        " ytd",
        "ytd ",
        "year to date",
        "year-to-date",
        "52 week high",
        "52-week",
        "compare aapl",
        "btc-usd",
        "eth-usd",
        "how is nvda",
        "how is tsla",
        "quote for ",
        "price of ",
    ]
    if any(h in low for h in hints):
        return _decision_with_agents(
            [{"agent": "finance", "goal": m}],
            "Heuristic: market/stock data and analysis (yfinance).",
            "1. Resolve tickers 2. Fetch yfinance 3. Analyze",
        )
    if re.search(r"\b[A-Z]{2,5}\b", m) and any(
        w in low for w in ("stock", "stocks", "equity", "trading", "invest", "portfolio", "quote", "chart", "share", "shares", "ytd")
    ):
        return _decision_with_agents(
            [{"agent": "finance", "goal": m}],
            "Heuristic: ticker symbol + investment context.",
            "1. Resolve tickers 2. Fetch yfinance 3. Analyze",
        )
    company_hit = any(name in low for name in _FINANCE_COMPANY_NAMES if name.strip())
    if company_hit and any(w in low for w in _FINANCE_SHARE_WORDS):
        return _decision_with_agents(
            [{"agent": "finance", "goal": m}],
            "Heuristic: company name + shares/stocks.",
            "1. Resolve tickers 2. Fetch yfinance 3. Analyze",
        )
    return None


_MARKET_SIGNAL_WORDS = (
    "stock", "share price", "shares", "ticker", "equity", "equities", "etf", "mutual fund", "index fund",
    "invest", "portfolio", "dividend", "earnings", "p/e", "pe ratio", "valuation", "market cap",
    "stock market", "nasdaq", "nyse", "s&p", "dow jones", "yfinance", "yahoo finance", "crypto", "bitcoin",
    "ethereum", "btc", "forex", "exchange rate", "bond", "treasury", "yield", "quote", "trading",
    "options chain", "price of", "stock price", "52-week", "52 week", "ytd", "year to date", "year-to-date",
    "hedge", "short interest", "ipo", "-usd",
)
_NON_TICKER_ACRONYMS = frozenset(
    "A I QA AI API CPU GPU NPU TPU PC OK USA US UK EU UN URL PDF CSV JSON HTML SQL UI UX OS PM AM ID FAQ TL DR "
    "IT HR CEO CTO VS".split()
)


def _market_data_signal(text: str) -> bool:
    """True when the user's words point at market data (tickers, companies, prices)."""
    raw = text or ""
    low = raw.lower()
    if any(w in low for w in _MARKET_SIGNAL_WORDS):
        return True
    if _heuristic_finance_task(raw):
        return True
    if any(name in low for name in _FINANCE_COMPANY_NAMES if name.strip()):
        return True
    if re.search(r"\$[A-Za-z]{1,5}\b", raw):
        return True
    for tok in re.findall(r"\b[A-Z]{1,5}(?:\.[A-Z])?\b", raw):
        if tok not in _NON_TICKER_ACRONYMS:
            return True
    return False


_DESKTOP_GOAL_RE = re.compile(r"Desktop task \(goal:\s*(.+?)\)\s*\.", re.S)
_CONTINUE_DESKTOP = (
    "try again",
    "keep going",
    "keep playing",
    "continue",
    "you were just",
    "you just did",
    "you just were",
    "do it again",
    "don't stop",
    "dont stop",
    "resume",
    "same thing",
    "do that again",
)
_DESKTOP_HINTS = (
    "chess.com",
    "lichess",
    "play chess",
    "win the game",
    "play online",
    "start playing",
    "click on",
    "click the",
    "on my screen",
    "on the screen",
    "desktop task",
    "use the mouse",
    "move the pieces",
)


def extract_desktop_goal(text: str) -> Optional[str]:
    m = _DESKTOP_GOAL_RE.search(text or "")
    if not m:
        return None
    return (m.group(1) or "").strip()[:800] or None


def _last_desktop_goal(recent_turns: Optional[list]) -> Optional[str]:
    for turn in reversed(recent_turns or []):
        if not isinstance(turn, dict):
            continue
        if (turn.get("role") or "") != "assistant":
            continue
        goal = extract_desktop_goal(str(turn.get("content") or ""))
        if goal:
            return goal
    return None


_NOT_CONTINUE = (
    "thanks",
    "thank you",
    "thx",
    "never mind",
    "nvm",
    "stop",
    "cancel",
    "what model",
    "who are you",
)


def looks_like_task_continuation(message: str) -> bool:
    low = (message or "").strip().lower()
    if not low or len(low) > 180:
        return False
    if any(p in low for p in _NOT_CONTINUE):
        return False
    if any(p in low for p in _CONTINUE_DESKTOP):
        return True
    if low in {"ok", "yes", "go", "again", "more", "continue", "resume", "please"}:
        return True
    return "again" in low or "keep" in low or "that" in low


def _heuristic_desktop_task(
    message: str,
    recent_turns: Optional[list] = None,
    thread: Optional[dict] = None,
) -> Optional[dict]:
    m = (message or "").strip()
    if not m:
        return None
    low = m.lower()
    if any(h in low for h in _DESKTOP_HINTS):
        return _decision_with_agents(
            [{"agent": "desktop", "goal": m}],
            "Heuristic: on-screen click / live game — desktop GUI, not chat.",
            "1. Look at the screen 2. Click the live UI 3. Continue until the goal is done",
        )
    # A thread goal only resumes GUI control when that goal was a desktop one;
    # "continue" after a paused coding run must not reach desktop-control.
    thread_desktop = (thread or {}).get("last_route") == "desktop"
    prior = ((thread or {}).get("last_goal") if thread_desktop else None) or _last_desktop_goal(recent_turns)
    unfinished_desktop = (thread or {}).get("last_route") == "desktop" and (thread or {}).get(
        "last_status"
    ) == "unfinished"
    if looks_like_task_continuation(m) or any(h in low for h in _CONTINUE_DESKTOP):
        if prior:
            return _decision_with_agents(
                [{"agent": "desktop", "goal": prior}],
                "Heuristic: continue the open desktop goal from thread context.",
                "1. Resume GUI control 2. Finish the same goal",
            )
        if unfinished_desktop:
            return _decision_with_agents(
                [{"agent": "desktop", "goal": m}],
                "Heuristic: user asked to continue desktop work.",
                "1. Resume GUI control 2. Finish the goal",
            )
    if unfinished_desktop and prior and looks_like_task_continuation(m):
        return _decision_with_agents(
            [{"agent": "desktop", "goal": prior}],
            "Heuristic: unfinished desktop goal + short follow-up.",
            "1. Resume GUI control 2. Finish the same goal",
        )
    return None


_GOOGLE_HINTS = (
    "google calendar",
    "my calendar",
    "gcal",
    "calendar event",
    "add event to calendar",
    "create event ",
    "schedule a meeting",
    "schedule meeting",
    "delete event ",
    "cancel event ",
    "reschedule ",
    "what's on my calendar",
    "whats on my calendar",
    "upcoming events",
    "gmail",
    "my gmail",
    "my inbox",
    "unread email",
    "unread mail",
    "send an email",
    "send email to",
    "email to ",
    "compose email",
    "draft an email",
    "mark as read",
    "trash email",
    "archive email",
    "label in gmail",
)


def _google_reroute_for(low: str) -> bool:
    """Calendar and mail sub-goals belong on the Google specialist."""
    return any(h in (low or "") for h in _GOOGLE_HINTS)


def _heuristic_google_task(message: str) -> Optional[dict]:
    m = (message or "").strip()
    if not m:
        return None
    low = m.lower()
    if _google_reroute_for(low):
        return _decision_with_agents(
            [{"agent": "google", "goal": m}],
            "Heuristic: Google Calendar or Gmail (API via user sign-in).",
            "1. Plan Calendar/Gmail operations 2. Execute with OAuth 3. Summarize for user",
        )
    return None


def _parse_agents_array(out: dict[str, Any], user_message: str) -> list[dict[str, str]]:
    raw = out.get("agents")
    if not isinstance(raw, list):
        return []
    seen: list[dict[str, str]] = []
    for item in raw[:MAX_AGENTS_PER_PLAN]:
        if not isinstance(item, dict):
            continue
        a = item.get("tool") or item.get("agent")
        skill = item.get("skill")
        g = (item.get("goal") or "").strip() or user_message
        ent = _sanitize_plan_entry(a, g, g, skill=skill)
        if ent:
            if isinstance(item.get("index"), int):
                ent["index"] = item["index"]
            seen.append(ent)
    return seen


def _clock_chat_decision(message: str, recent_turns: Optional[list] = None) -> Optional[dict]:
    from agents.host_queries import host_commands

    if not host_commands(message, recent_turns):
        return None
    return _decision_with_agents([], "This machine is read with a shell command.", "")


# Greetings / acks that never need a subagent plan. Keep narrow; escalate on doubt.
_CHAT_FAST_PATH = re.compile(
    r"^(?:"
    r"(?:hi|hello|hey|howdy|yo|hiya|hola|sup)(?:\s+\w+){0,3}|"
    r"good\s*(?:morning|afternoon|evening|night)(?:\s+\w+){0,2}|"
    r"(?:thanks?(?:\s+you)?|thank\s+you|thx|ty|cheers|appreciate(?:\s+it)?)(?:\s+\w+){0,3}|"
    r"(?:ok(?:ay)?|sure|got\s*it|sounds\s+good|makes\s+sense|cool|nice|great|"
    r"awesome|perfect|noted|understood|alright|all\s+good)|"
    r"(?:bye|goodbye|see\s+ya|later|good\s+night)(?:\s+\w+){0,2}|"
    r"(?:how\s+are\s+you(?:\s+doing)?|how'?s\s+it\s+going|what'?s\s+up|"
    r"who\s+are\s+you|what\s+can\s+you\s+do)(?:\s*\??)|"
    r"(?:help|test|ping)"
    r")\s*[!.?]*$",
    re.IGNORECASE,
)

# Any of these means the turn may need tools/planning — do not fast-path.
_NEEDS_PLAN = re.compile(
    r"\b(?:"
    r"run|execute|build|compile|deploy|install|launch|"
    r"fix|edit|change|update|rewrite|implement|refactor|delete|remove|create|write|save|"
    r"search|google|browse|fetch|scrape|click|screenshot|"
    r"open\s+(?:app|browser|chrome|file|folder|settings|the)|"
    r"send|email|gmail|calendar|schedule|remind|meeting|"
    r"git|commit|push|pull|branch|merge|npm|pip|poetry|shell|terminal|powershell|"
    r"bug|patch|diff|pull\s+request|\brepo\b|codebase|"
    r"plot|chart|ticker|stock|quote|yfinance|"
    r"then|after\s+that|step\s+by\s+step|every\s+(?:day|morning|hour)|"
    r"in\s+\d+\s*(?:min|minutes|hours?|days?)"
    r")\b|"
    r"https?://|"
    r"[\w.-]+\.(?:py|js|jsx|ts|tsx|mjs|cjs|rs|go|java|md|json|csv|xlsx|docx|pptx|html|css)\b",
    re.IGNORECASE,
)


def _heuristic_simple_chat(message: str) -> Optional[dict]:
    """Skip the supervisor LLM for greetings and short small-talk.

    Prefer false negatives (call the planner) over false positives (skip a real task).
    Task heuristics still run first; this only short-circuits the model call.
    """
    m = (message or "").strip()
    if not m:
        return _decision_with_agents([], "", "")
    if len(m) > 160:
        return None
    if "\n" in m:
        return None
    if _NEEDS_PLAN.search(m):
        return None
    compact = re.sub(r"\s+", " ", m).strip()
    if not _CHAT_FAST_PATH.match(compact):
        return None
    return _decision_with_agents(
        [],
        "Fast path: simple chat; no subagent plan.",
        "",
    )


def supervisor_decision(
    api_key: str,
    provider: str,
    user_message: str,
    *,
    llm_user_content: Optional[str] = None,
    recent_turns: Optional[list] = None,
    thread: Optional[dict] = None,
    run_id: Optional[str] = None,
) -> dict:
    """
    Returns dict with:
      run_agent, agents (list of {agent, goal}), agent/goal (first step, backward compat),
      reasoning, next_steps.

    llm_user_content: optional longer prompt for the supervisor model (e.g. project snapshot);
    heuristics and goal fallbacks still use user_message.
    """
    user_message = (user_message or "").strip()
    if not user_message:
        return _decision_with_agents([], "", "")

    clock = _clock_chat_decision(user_message, recent_turns)
    if clock:
        return clock

    # Cheap chat-only gate before prompt assembly / LLM (task heuristics below still win
    # when a message also looks like work via _NEEDS_PLAN).
    early_simple = _heuristic_simple_chat(user_message)
    if early_simple:
        return early_simple

    if thread is None:
        from memory.thread_context import infer_thread_from_turns

        thread = infer_thread_from_turns(recent_turns)

    llm_body = (llm_user_content or user_message).strip()
    try:
        from agents.execution_policy import gui_policy_for_prompt

        llm_body = gui_policy_for_prompt() + "\n\n" + llm_body
    except Exception:
        pass
    if thread:
        from memory.thread_context import format_thread_context

        pinned = format_thread_context(thread)
        if pinned:
            llm_body = pinned + "\n\nCurrent user message:\n" + llm_body
    if recent_turns:
        bits = []
        for t in recent_turns[-6:]:
            if not isinstance(t, dict):
                continue
            role = (t.get("role") or "?")[:10]
            content = str(t.get("content") or "").replace("\n", " ")[:280]
            if content:
                bits.append(f"{role}: {content}")
        if bits:
            llm_body = "Recent turns:\n" + "\n".join(bits) + "\n\nCurrent user message:\n" + llm_body

    hinted_desk = _heuristic_desktop_task(user_message, recent_turns, thread)
    if hinted_desk:
        return hinted_desk

    hinted_lookup = _heuristic_code_lookup(user_message)
    if hinted_lookup:
        return hinted_lookup

    hinted = _heuristic_coding_task(user_message)
    if hinted:
        return hinted

    hinted_shell = _heuristic_shell_task(user_message)
    if hinted_shell:
        return hinted_shell

    hinted_finance = _heuristic_finance_task(user_message)
    if hinted_finance:
        return hinted_finance

    hinted_google = _heuristic_google_task(user_message)
    if hinted_google:
        return hinted_google

    from config import get_routing_model

    mod = get_llm_client(provider)
    client = mod._client(api_key)
    model = get_routing_model(provider) or getattr(mod, "CHAT_MODEL", "gpt-4o")
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": _supervisor_system()},
            {"role": "user", "content": llm_body},
        ],
        **chat_completion_limit_kwargs(provider, model, 500),
    )
    raw = (resp.choices[0].message.content or "").strip()
    if run_id:
        try:
            from agents.run_control import charge_model_call

            halt = charge_model_call(run_id, (llm_body or user_message)[:4000], raw or "")
            if halt:
                return _decision_with_agents([], halt, "")
        except Exception:
            pass
    raw = re.sub(r"^```(?:json)?\s*", "", raw)
    raw = re.sub(r"\s*```\s*$", "", raw)
    raw = raw.strip()
    try:
        out = json.loads(raw)
    except json.JSONDecodeError:
        return _decision_with_agents([], "Could not parse supervisor response.", "")

    reasoning = (out.get("reasoning") or "").strip()
    next_steps = (out.get("next_steps") or "").strip()
    want_web = _coerce_web_search(out.get("web_search"))

    agents_out = _parse_agents_array(out, user_message)

    if not agents_out:
        run_agent = bool(out.get("run_agent"))
        agent = out.get("agent")
        if agent == "browser":
            agent = None
            run_agent = False
        goal = (out.get("goal") or "").strip() or None
        skill = out.get("skill")
        if run_agent and (agent or skill):
            if not goal:
                goal = user_message
            ent = _sanitize_plan_entry(agent, goal, user_message, skill=skill)
            if ent:
                agents_out.append(ent)

    if not agents_out:
        if not bool(out.get("run_agent")):
            return _decision_with_agents([], reasoning, next_steps, web_search=want_web)
        extra = " (Planned agents were invalid or empty.)" if reasoning else "No valid agent plan."
        return _decision_with_agents([], (reasoning + extra).strip(), next_steps, web_search=want_web)

    return _decision_with_agents(
        agents_out, reasoning, next_steps, web_search=want_web, user_message=user_message
    )


def compute_supervisor_decision(
    api_key: str,
    provider: str,
    user_message: str,
    *,
    coding_mode: bool = False,
    coding_project_context: str = "",
    recent_turns: Optional[list] = None,
    thread: Optional[dict] = None,
    run_id: Optional[str] = None,
) -> dict:
    """
    Entry point for the router: optionally forces the coding agent (UI coding mode),
    otherwise delegates to supervisor_decision (optionally augmenting the LLM prompt
    when a project snapshot exists without forcing coding).
    """
    um = (user_message or "").strip()
    ctx = (coding_project_context or "").strip()
    clock = _clock_chat_decision(um, recent_turns)
    if clock:
        return clock
    if thread is None:
        from memory.thread_context import infer_thread_from_turns

        thread = infer_thread_from_turns(recent_turns)
    desk = _heuristic_desktop_task(um, recent_turns, thread)
    if desk:
        return desk
    simple = _heuristic_simple_chat(um)
    if simple:
        return simple
    if coding_mode and um:
        from tools.coding_harness import coding_mode_routes_to_agent
        from tools.workspace_read import workspace_read_kind

        if workspace_read_kind(um):
            return _decision_with_agents(
                [],
                "The open folder is read in chat. The file listing and requested text are attached.",
                "",
            )
        if not coding_mode_routes_to_agent(um):
            return _decision_with_agents(
                [],
                "Coding mode question stays in chat. The open editor file is attached when one is open.",
                "",
            )
        reasoning = "Coding mode: user routed to the coding harness (open file, grep, then edit)."
        next_s = (
            "1. Use the project snapshot (open folder) for paths and file bodies. "
            "2. Run Python in the sandbox when analysis, plots, or computation are needed; otherwise propose file updates directly. "
            "3. Emit full files as prometheus-file fences so the UI can diff and the user can apply changes locally."
        )
        if ctx:
            reasoning += " Project folder snapshot is attached for this turn."
        return _decision_with_agents(
            [{"agent": "coding", "goal": um}],
            reasoning,
            next_s,
        )
    return supervisor_decision(
        api_key, provider, um, recent_turns=recent_turns, thread=thread, run_id=run_id
    )
