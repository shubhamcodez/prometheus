"""File harness loaded by every route. An overlay redirects reads during a probe."""
from __future__ import annotations

import contextvars
import hashlib
import re
import shutil
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

_overlay: contextvars.ContextVar[Optional[Path]] = contextvars.ContextVar("harness_overlay", default=None)

# File body cache keyed by path. mtime and size miss when a harness file is edited.
_TEXT_CACHE: dict[str, tuple[int, int, str]] = {}
_TEXT_LOCK = threading.Lock()
_SHARED_READY: str | None = None
_HARNESS_TEXT_MAX = 64_000

# Version stamp written when a route prompt is seeded from a code constant.
# Lets route_system reject one-line stubs and detect stale pollution.
PROMPT_BUNDLE_VERSION = 1
_PROMPT_META_RE = re.compile(
    r"^<!--\s*prometheus-prompt:\s*v(?P<ver>\d+)\s+sha256=(?P<sha>[0-9a-fA-F]{64})\s*-->\s*\n?",
)
_MIN_PERSIST_CHARS = 24
_STUB_FALLBACK_RATIO = 10  # body must be at least ~10% of a long code fallback

ALWAYS_ON = ("guardrails.md", "memory.md", "tool_guidance.md")

_ALWAYS_SEED = {
    "guardrails.md": (
        "Standing rules for every task:\n"
        "- Do not invent tool results, file contents, or numbers.\n"
        "- A coding task is not done while tests, syntax, or LSP still fail.\n"
    ),
    "memory.md": "",
    "tool_guidance.md": (
        "Use the smallest tool that can do the step. Read a file before patching it. "
        "Run tests after code edits.\n"
    ),
}


def shared_root() -> Path:
    from config import data_root

    return data_root() / "harness"


def library_root() -> Path:
    from config import data_root

    return data_root() / "harness-library"


def active_root() -> Path:
    over = _overlay.get()
    return over if over is not None else shared_root()


@contextmanager
def overlay(path: Path) -> Iterator[None]:
    token = _overlay.set(Path(path))
    try:
        yield
    finally:
        _overlay.reset(token)


def ensure_shared() -> Path:
    """Create the shared harness folders once per data directory."""
    global _SHARED_READY
    root = shared_root()
    key = str(root)
    if _SHARED_READY == key:
        return root
    (root / "system").mkdir(parents=True, exist_ok=True)
    (root / "skills").mkdir(parents=True, exist_ok=True)
    (root / "subagents").mkdir(parents=True, exist_ok=True)
    (root / "scripts").mkdir(parents=True, exist_ok=True)
    (root / "hooks").mkdir(parents=True, exist_ok=True)
    for name, text in _ALWAYS_SEED.items():
        path = root / name
        if not path.exists():
            path.write_text(text, encoding="utf-8")
    _SHARED_READY = key
    return root


def _materialize(fallback: str, tokens: dict[str, str]) -> str:
    if not tokens:
        return fallback
    sentinels = {key: f"__{key.upper()}__" for key in tokens}
    try:
        return fallback.format(**sentinels)
    except (KeyError, ValueError, IndexError):
        return fallback


def _apply_tokens(text: str, tokens: dict[str, str]) -> str:
    for key, value in tokens.items():
        text = text.replace(f"__{key.upper()}__", value)
    return text


def fallback_sha256(fallback: str) -> str:
    """Hash of the code-backed route constant (pre-token materialization)."""
    return hashlib.sha256((fallback or "").encode("utf-8")).hexdigest()


def prompt_meta_line(fallback: str, version: int = PROMPT_BUNDLE_VERSION) -> str:
    return f"<!-- prometheus-prompt: v{int(version)} sha256={fallback_sha256(fallback)} -->\n"


def strip_prompt_meta(text: str) -> tuple[Optional[dict[str, str]], str]:
    """Return (meta, body) for a system prompt file. Meta is None when unversioned."""
    raw = text or ""
    match = _PROMPT_META_RE.match(raw)
    if not match:
        return None, raw
    meta = {"version": match.group("ver"), "sha256": match.group("sha").lower()}
    return meta, raw[match.end() :]


def is_pollution_stub(name: str, text: str) -> bool:
    """True for empty or `{name} agent` pollution written by fixture bugs."""
    body = (text or "").strip()
    if not body:
        return True
    if body.lower() == f"{(name or '').strip().lower()} agent":
        return True
    return False


def is_suspicious_override(name: str, text: str, fallback: str) -> bool:
    """True when an on-disk override should not replace the code prompt."""
    if is_pollution_stub(name, text):
        return True
    body = (text or "").strip()
    fb = (fallback or "").strip()
    # Only apply length heuristics when the code constant is a real prompt.
    if len(fb) >= 200 and len(body) < _MIN_PERSIST_CHARS:
        return True
    if len(fb) >= 200 and len(body) * _STUB_FALLBACK_RATIO < len(fb):
        return True
    return False


def may_persist_seed(name: str, materialized: str) -> bool:
    """Refuse to write test-style stub fallbacks into the live harness tree."""
    if is_pollution_stub(name, materialized):
        return False
    if len((materialized or "").strip()) < _MIN_PERSIST_CHARS:
        return False
    return True


def prompt_bundle_hash(route_bodies: dict[str, str]) -> str:
    """Stable fingerprint of route name → effective prompt body digests."""
    parts: list[str] = []
    for name in sorted(route_bodies):
        body = route_bodies[name] or ""
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
        parts.append(f"{name}:{digest}")
    blob = "\n".join(parts).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _drop_text_cache(path: Path) -> None:
    prefix = f"{path}|"
    with _TEXT_LOCK:
        for key in list(_TEXT_CACHE):
            if key.startswith(prefix):
                _TEXT_CACHE.pop(key, None)


def quarantine_system_prompt(path: Path) -> Optional[Path]:
    """Move a bad system prompt aside so the next read can re-seed from code."""
    path = Path(path)
    if not path.is_file():
        return None
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    dest = path.with_name(f"{path.name}.quarantined.{stamp}")
    n = 0
    while dest.exists() and n < 20:
        n += 1
        dest = path.with_name(f"{path.name}.quarantined.{stamp}.{n}")
    try:
        path.replace(dest)
    except OSError:
        return None
    _drop_text_cache(path)
    return dest


def _seed_system_prompt(path: Path, name: str, fallback: str, tokens: dict[str, str]) -> str:
    """Materialize a code fallback; persist only when it is a real prompt."""
    materialized = _materialize(fallback, tokens)
    if _overlay.get() is None and may_persist_seed(name, materialized):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(prompt_meta_line(fallback) + materialized, encoding="utf-8")
            _drop_text_cache(path)
        except OSError:
            pass
    return _apply_tokens(materialized, tokens)


def _load_system_prompt(path: Path, name: str, fallback: str, tokens: dict[str, str]) -> str:
    """Read a system override, quarantining stubs / tiny stand-ins for real prompts."""
    raw = _cached_text(path, limit=_HARNESS_TEXT_MAX) or ""
    meta, body = strip_prompt_meta(raw)
    if is_suspicious_override(name, body, fallback):
        if _overlay.get() is None:
            quarantine_system_prompt(path)
            return _seed_system_prompt(path, name, fallback, tokens)
        return _apply_tokens(_materialize(fallback, tokens), tokens)
    # Version meta is informational for bundle pinning. A substantive on-disk
    # override still wins after stub quarantine, even when the code constant
    # hash has moved (user or /improve edits).
    if meta is not None:
        try:
            file_ver = int(meta.get("version") or 0)
        except ValueError:
            file_ver = 0
        if file_ver > PROMPT_BUNDLE_VERSION:
            return _apply_tokens(body, tokens)
    return _apply_tokens(body, tokens)


def _cached_text(path: Path, limit: int | None = None) -> Optional[str]:
    """Read a harness file, reusing the body until mtime or size changes."""
    try:
        st = path.stat()
    except OSError:
        return None
    key = f"{path}|{int(limit or 0)}"
    with _TEXT_LOCK:
        hit = _TEXT_CACHE.get(key)
        if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            return hit[2]
    try:
        if limit:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                text = handle.read(int(limit))
        else:
            text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    with _TEXT_LOCK:
        _TEXT_CACHE[key] = (st.st_mtime_ns, st.st_size, text)
        while len(_TEXT_CACHE) > 64:
            _TEXT_CACHE.pop(next(iter(_TEXT_CACHE)))
    return text


def always_on_suffix(root: Optional[Path] = None) -> str:
    base = root or active_root()
    parts: list[str] = []
    labels = {
        "guardrails.md": "GUARDRAILS",
        "memory.md": "DURABLE MEMORY",
        "tool_guidance.md": "TOOL GUIDANCE",
    }
    for name in ALWAYS_ON:
        path = base / name
        if not path.is_file():
            continue
        text = (_cached_text(path, limit=_HARNESS_TEXT_MAX) or "").strip()
        if text:
            parts.append(f"{labels[name]}:\n{text}")
    return "\n\n".join(parts)


def route_system(name: str, fallback: str, include_decisions: bool = True, **tokens: str) -> str:
    """Route prompt from the active harness, seeded once from the code constant.

    On-disk overrides must look like real prompts. One-line stubs (and other
    pollution shorter than ~10% of a long code fallback) are quarantined and
    the code constant is used instead. Seeds are stamped with a prompt-bundle
    version and fallback sha256 so silent stub replacement is detectable.

    The decision log is appended last so an edit there does not change the
    bytes of the harness files in front of it. Chat assembly passes
    include_decisions=False and places that log after the cacheable prefix.
    """
    try:
        root = active_root()
        path = root / "system" / f"{name}.md"
        if _overlay.get() is None:
            ensure_shared()
            path = shared_root() / "system" / f"{name}.md"
            root = shared_root()
        if not path.is_file():
            body = _seed_system_prompt(path, name, fallback, tokens)
        else:
            body = _load_system_prompt(path, name, fallback, tokens)
        suffix = always_on_suffix(root)
        text = (body.strip() + ("\n\n" + suffix if suffix else "")).strip()
        if include_decisions:
            from tools.product_asks import with_decisions

            text = with_decisions(text)
        return text
    except Exception:
        try:
            text = fallback.format(**tokens) if tokens else fallback
        except Exception:
            return fallback
        if not include_decisions:
            return text
        try:
            from tools.product_asks import with_decisions

            return with_decisions(text)
        except Exception:
            return text


def safe_join(root: Path, rel: str) -> Path:
    text = (rel or "").replace("\\", "/").strip().lstrip("/")
    if not text or text.startswith("/") or ":" in text:
        raise ValueError(f"unsafe path: {rel}")
    parts = Path(text).parts
    if ".." in parts:
        raise ValueError(f"unsafe path: {rel}")
    dest = (root / text).resolve()
    base = root.resolve()
    if dest != base and base not in dest.parents:
        raise ValueError(f"unsafe path: {rel}")
    return dest


def copy_tree(src: Path, dest: Path) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)
    if not src.is_dir():
        return
    for path in src.rglob("*"):
        if not path.is_file():
            continue
        if "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        rel = path.relative_to(src)
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)


def list_rel_files(root: Path) -> list[str]:
    if not root.is_dir():
        return []
    out: list[str] = []
    for path in root.rglob("*"):
        if path.is_file() and "__pycache__" not in path.parts:
            out.append(path.relative_to(root).as_posix())
    return sorted(out)


_SKILL_LISTS: dict[str, tuple[tuple[int, int], list[dict[str, str]]]] = {}


def _skill_tree_stamp(root: Path) -> tuple[int, int]:
    """Count and mix of each SKILL.md. A changed file misses the catalog cache."""
    if not root.is_dir():
        return (0, 0)
    mix = 0
    count = 0
    try:
        paths = root.glob("*/SKILL.md")
    except OSError:
        return (0, 0)
    for path in paths:
        try:
            st = path.stat()
        except OSError:
            continue
        count += 1
        mix ^= hash((path.parent.name, int(st.st_mtime_ns), int(st.st_size)))
    return (count, mix)


def harness_skill_records() -> list[dict[str, str]]:
    """On-demand skills shipped in the shared harness."""
    import os
    import re

    root = active_root() / "skills"
    cache_key = os.path.normcase(str(root))
    stamp = _skill_tree_stamp(root)
    with _TEXT_LOCK:
        hit = _SKILL_LISTS.get(cache_key)
        if hit is not None and hit[0] == stamp:
            return [dict(item) for item in hit[1]]
    if not root.is_dir():
        found: list[dict[str, str]] = []
    else:
        front = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
        found = []
        for path in sorted(root.glob("*/SKILL.md")):
            text = _cached_text(path, limit=16_000)
            if text is None:
                continue
            meta: dict[str, str] = {}
            body = text
            match = front.match(text)
            if match:
                for line in match.group(1).splitlines():
                    if ":" not in line:
                        continue
                    key, value = line.split(":", 1)
                    meta[key.strip().lower()] = value.strip().strip('"').strip("'")
                body = text[match.end() :]
            name = meta.get("name") or path.parent.name
            found.append(
                {
                    "name": name,
                    "description": meta.get("description") or name,
                    "path": path.relative_to(active_root()).as_posix(),
                    "body": body.strip(),
                }
            )
    with _TEXT_LOCK:
        _SKILL_LISTS[cache_key] = (stamp, found)
        while len(_SKILL_LISTS) > 8:
            _SKILL_LISTS.pop(next(iter(_SKILL_LISTS)))
    return [dict(item) for item in found]


def subagent_bodies(goal: str) -> str:
    root = active_root() / "subagents"
    if not root.is_dir():
        return ""
    goal_l = (goal or "").lower()
    blocks: list[str] = []
    for path in sorted(root.glob("*/AGENT.md")):
        name = path.parent.name
        if name.lower() not in goal_l and name.lower() != "explore":
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if text and (name.lower() in goal_l or name.lower() == "explore"):
            if name.lower() == "explore" and "explore" not in goal_l:
                continue
            blocks.append(f"### subagent {name}\n{text[:2500]}")
    return "\n\n".join(blocks)
