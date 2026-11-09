"""Memory: append-only chat log, one item index, retrieval."""
from .chat_log import (
    append_chat_log,
    clear_current_chat,
    get_current_chat_id,
    list_chats,
    read_chat_log,
    set_current_chat,
)
from .ingest import ingest_chat
from .prompt_assembly import assemble_turn_context, inject_memory_into_user_message
from .retrieval import run_retrieval_pipeline
from .task_brief import build_task_brief, render_task_brief
from .writeback import schedule_write_back, write_back_turn
from .schemas import Chunk, SearchResult, WorkingState
from .store import MemoryStore
from .facts import add_fact, list_facts, retrieve_facts
from .identity import format_identity_for_prompt, read_identity, write_identity
import threading

# Single in-memory store for retrieval; populate via ingest or write-back
_memory_store: MemoryStore | None = None
_STORE_LOCK = threading.Lock()


def get_memory_store() -> MemoryStore:
    """Return the global memory index (loads items.jsonl, or migrates the legacy files, once)."""
    global _memory_store
    if _memory_store is None:
        with _STORE_LOCK:
            if _memory_store is None:
                store = MemoryStore()
                try:
                    store.load()
                except Exception:
                    pass
                _memory_store = store
    return _memory_store


__all__ = [
    "add_fact",
    "append_chat_log",
    "assemble_turn_context",
    "build_task_brief",
    "render_task_brief",
    "Chunk",
    "clear_current_chat",
    "format_identity_for_prompt",
    "get_current_chat_id",
    "get_memory_store",
    "inject_memory_into_user_message",
    "ingest_chat",
    "list_chats",
    "list_facts",
    "read_chat_log",
    "read_identity",
    "retrieve_facts",
    "run_retrieval_pipeline",
    "schedule_write_back",
    "write_back_turn",
    "MemoryStore",
    "SearchResult",
    "set_current_chat",
    "WorkingState",
    "write_identity",
]
