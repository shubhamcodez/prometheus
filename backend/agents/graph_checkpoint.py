"""LangGraph checkpointer helpers (S1 foundations).

Thread-id + durable checkpointer factories for optional graph persistence.
``create_router_graph()`` stays uncheckpointed for direct / legacy callers.
Product surfaces call ``ainvoke_with_config`` so a ``thread_id`` /
RunnableConfig is always passed, and obtain the process graph via
``get_product_router_graph()`` (respects ``PROMETHEUS_GRAPH_CHECKPOINT``).

Light helpers (``thread_id_for``, ``invoke_config``, ``ainvoke_with_config``,
``graph_checkpoint_enabled``) do **not** import LangGraph / langchain_core.
The SQLite saver is loaded lazily when a checkpointer is opened.

Does **not** claim S1 Go or full store migration. Auto-replan *execution*
foundations live in ``control_loop`` / ``task_machine.admit_replan`` / router.
"""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any, Optional

ENV_GRAPH_CHECKPOINT = "PROMETHEUS_GRAPH_CHECKPOINT"

_PRODUCT_LOCK = threading.Lock()
_product_graph: Any = None
_product_mode: Optional[bool] = None  # None = unset; True = checkpointed; False = plain
_product_db_key: str = ""


def thread_id_for(
    *,
    thread_id: str = "",
    task_id: str = "",
    run_id: str = "",
    chat_id: str = "",
    conversation_id: str = "",
) -> str:
    """Stable LangGraph ``thread_id`` from the strongest available durable key."""
    for raw in (thread_id, task_id, run_id, chat_id, conversation_id):
        value = str(raw or "").strip()
        if value:
            return value
    raise ValueError(
        "thread_id_for requires thread_id, task_id, run_id, chat_id, or conversation_id"
    )


def invoke_config(
    *,
    thread_id: str = "",
    task_id: str = "",
    run_id: str = "",
    chat_id: str = "",
    conversation_id: str = "",
    checkpoint_ns: str = "",
    checkpoint_id: str = "",
) -> dict[str, Any]:
    """Build a LangGraph RunnableConfig for a checkpointed invoke/resume."""
    tid = thread_id_for(
        thread_id=thread_id,
        task_id=task_id,
        run_id=run_id,
        chat_id=chat_id,
        conversation_id=conversation_id,
    )
    configurable: dict[str, Any] = {
        "thread_id": tid,
        "checkpoint_ns": str(checkpoint_ns or ""),
    }
    cid = str(checkpoint_id or "").strip()
    if cid:
        configurable["checkpoint_id"] = cid
    return {"configurable": configurable}


def invoke_config_from_state(state: Optional[dict[str, Any]] = None, **extra: Any) -> dict[str, Any]:
    """Derive invoke config from a router / task state dict."""
    data = dict(state or {})
    return invoke_config(
        thread_id=str(extra.get("thread_id") or data.get("thread_id") or ""),
        task_id=str(extra.get("task_id") or data.get("task_id") or ""),
        run_id=str(extra.get("run_id") or data.get("run_id") or ""),
        chat_id=str(
            extra.get("chat_id")
            or data.get("chat_id")
            or data.get("conversation_id")
            or ""
        ),
        conversation_id=str(
            extra.get("conversation_id") or data.get("conversation_id") or ""
        ),
        checkpoint_ns=str(extra.get("checkpoint_ns") or data.get("checkpoint_ns") or ""),
        checkpoint_id=str(extra.get("checkpoint_id") or data.get("checkpoint_id") or ""),
    )


def stamp_thread_id(state: Optional[dict[str, Any]] = None, **extra: Any) -> dict[str, Any]:
    """Copy ``state`` and set ``thread_id`` from the durable invoke key."""
    cfg = invoke_config_from_state(state, **extra)
    out = dict(state or {})
    out["thread_id"] = str(cfg["configurable"]["thread_id"])
    return out


async def ainvoke_with_config(graph: Any, state: Optional[dict[str, Any]] = None, **extra: Any):
    """Product ``ainvoke``: stamp ``thread_id`` and pass RunnableConfig.

    Works on uncheckpointed graphs (config is ignored by LangGraph when no
    checkpointer is compiled) and on checkpointed graphs (config is required).
    """
    stamped = stamp_thread_id(state, **extra)
    cfg = invoke_config_from_state(stamped, **extra)
    return await graph.ainvoke(stamped, config=cfg)


def graph_checkpoint_enabled() -> bool:
    """Safe opt-in for the product router checkpointer.

    Resolution:
    1. ``PROMETHEUS_GRAPH_CHECKPOINT`` env when set (``1``/``true``/``yes``/``on``
       → on; ``0``/``false``/``no``/``off`` → off).
    2. Settings ``graph_checkpoint`` when present (default **False**).
    3. Otherwise **False** — uncheckpointed product graph (dual-path safe).

    Does **not** change ``create_router_graph()`` itself.
    """
    raw = (os.environ.get(ENV_GRAPH_CHECKPOINT) or "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    try:
        from config import _merged_config

        return bool(_merged_config().get("graph_checkpoint", False))
    except Exception:
        return False


def open_graph_checkpointer(path: Optional[Path] = None, *, reuse: bool = True):
    """Open the process-local SQLite WAL LangGraph checkpointer (lazy import)."""
    from runtime.graph_checkpointer import open_checkpointer

    return open_checkpointer(path, reuse=reuse)


def create_checkpointed_router_graph(path: Optional[Path] = None):
    """Compile the product router with a durable SQLite WAL checkpointer.

    Callers must use ``ainvoke_with_config`` (or pass ``invoke_config``) on
    every ``invoke`` / ``ainvoke``. Prefer ``get_product_router_graph`` for the
    process singleton (flag-gated). ``create_router_graph()`` stays plain.
    """
    from agents.router import create_router_graph

    return create_router_graph(checkpointer=open_graph_checkpointer(path))


def _db_cache_key(path: Optional[Path]) -> str:
    if path is None:
        try:
            return str(default_db_path().resolve())
        except Exception:
            return ""
    resolved = Path(path)
    try:
        return str(resolved.resolve())
    except Exception:
        return str(resolved)


def get_product_router_graph(path: Optional[Path] = None):
    """Product router used by interactive / schedule / peer / routine.

    When ``graph_checkpoint_enabled()`` is true, compiles once with the SQLite
    WAL checkpointer (process singleton). When false (default), returns a fresh
    uncheckpointed ``create_router_graph()`` so legacy callers and unit-test
    patches on ``agents.router.create_router_graph`` keep working.

    Direct ``create_router_graph()`` callers are unchanged (always uncheckpointed
    unless they pass ``checkpointer=``).
    """
    global _product_graph, _product_mode, _product_db_key

    from agents.router import create_router_graph

    want_cp = bool(graph_checkpoint_enabled())
    if not want_cp:
        # Dual-path: no singleton when off (matches prior schedule/peer fresh compiles).
        return create_router_graph()

    db_key = _db_cache_key(path)
    with _PRODUCT_LOCK:
        if (
            _product_graph is not None
            and _product_mode is True
            and _product_db_key == db_key
        ):
            return _product_graph
        graph = create_router_graph(checkpointer=open_graph_checkpointer(path))
        _product_graph = graph
        _product_mode = True
        _product_db_key = db_key
        return graph


def product_router_is_checkpointed() -> bool:
    """True when the cached product graph was compiled with a checkpointer."""
    with _PRODUCT_LOCK:
        return bool(_product_mode) and _product_graph is not None


def reset_product_router_graph_for_tests() -> None:
    """Drop the process product-graph singleton (tests / flag flips)."""
    global _product_graph, _product_mode, _product_db_key
    with _PRODUCT_LOCK:
        _product_graph = None
        _product_mode = None
        _product_db_key = ""


def close_all_for_tests() -> None:
    """Test helper: reset product graph + close checkpointer handles."""
    reset_product_router_graph_for_tests()
    from runtime.graph_checkpointer import close_all_for_tests as _close

    _close()


def default_db_path():
    """Default on-disk path for the LangGraph checkpointer (lazy import)."""
    from runtime.graph_checkpointer import default_db_path as _default

    return _default()


def __getattr__(name: str):
    # Lazy re-export so ``from agents.graph_checkpoint import SqliteWalCheckpointer``
    # still works without forcing langchain_core on every product import.
    if name == "SqliteWalCheckpointer":
        from runtime.graph_checkpointer import SqliteWalCheckpointer

        return SqliteWalCheckpointer
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "ENV_GRAPH_CHECKPOINT",
    "SqliteWalCheckpointer",
    "ainvoke_with_config",
    "close_all_for_tests",
    "create_checkpointed_router_graph",
    "default_db_path",
    "get_product_router_graph",
    "graph_checkpoint_enabled",
    "invoke_config",
    "invoke_config_from_state",
    "open_graph_checkpointer",
    "product_router_is_checkpointed",
    "reset_product_router_graph_for_tests",
    "stamp_thread_id",
    "thread_id_for",
]
