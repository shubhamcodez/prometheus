"""FastAPI backend: chat, send_message (classify + agent/chat), chat log, storage, WebSocket for agent steps."""
from __future__ import annotations

import asyncio
import contextvars
import queue
import sys
import threading
import time
import warnings
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

# Windows: Proactor is required for asyncio subprocesses (e.g. shell tools). Without it,
# SelectorEventLoop is used and create_subprocess_exec raises NotImplementedError.
# We set the policy on all Windows versions we support; ignore if the API is removed later.
# The policy helpers are deprecated in 3.14+; keep them until a replacement is required.
if sys.platform == "win32":
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    except AttributeError:
        pass

try:
    from observability.debug_log import guard_stdio

    guard_stdio()
except Exception:
    pass

# LangChain still imports Pydantic v1 shims; noisy on 3.14 until upstream finishes the migration.
warnings.filterwarnings(
    "ignore",
    message=r"Core Pydantic V1 functionality isn't compatible with Python 3\.14 or greater\.",
    category=UserWarning,
    module=r"langchain_core\._api\.deprecation",
)

import json

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from config import (
    acknowledge_settings_repair,
    api_keys_status,
    get_autonomy_level,
    get_chat_history_limit,
    get_grep_root,
    get_llm_api_key,
    get_llm_provider,
    get_local_model_id,
    get_composer_predictions,
    get_dreaming_settings,
    get_quiet_hours,
    get_quiet_progress,
    get_settings_repair,
    in_quiet_hours,
    get_assistance_mode,
    get_run_mode,
    get_spend_limits,
    set_local_model_id,
    get_openai_api_key,
    is_desktop_armed,
    is_packaged,
    set_autonomy_level,
    set_composer_predictions,
    set_dreaming_settings,
    set_llm_provider,
    set_quiet_progress,
    set_quiet_hours,
    set_run_mode,
    set_spend_limits,
    write_api_keys,
)
from agents.models import get_llm_client
from agents.supervisor import compute_supervisor_decision
from memory import get_memory_store, ingest_chat, run_retrieval_pipeline, schedule_write_back
from memory.user_profile_io import read_user_profile, write_user_profile
from memory.chat_log import (
    InvalidChatId,
    append_chat_log,
    chat_exists,
    commit_chat_message,
    create_new_chat,
    delete_chat,
    get_current_chat_id,
    is_valid_chat_id,
    list_chats,
    messages_after_seq,
    read_chat_log,
    recent_chat_turns,
    set_current_chat,
)
from storage import get_chats_storage_path, set_chats_storage_path
from observability.trace import trace_log, list_traces
from observability.auto_loop import schedule_post_turn_observability
from observability.feedback_assess import (
    format_feedback_assessment_markdown,
    is_feedback_complaint,
    run_feedback_assessment,
)
from observability.eval_gen import generate_evals_from_logs
from observability.eval_runner import run_evals_for_all_models, pass_at_k
from observability.evals import load_eval_cases, load_eval_runs
from observability.optimize import run_optimization_step, get_latest_optimization_stats
from observability.human_eval import run_human_eval_benchmark
from tools import try_weather_tool
from tools.weather import weather_at, weather_lookup
from tools.code_exec import run_sandboxed_code
from tools.sandbox_markdown import redact_sandbox_result_dict
from tools.file_grep import grep_files
from tools.shell_runner import is_shell_enabled, run_shell_command
from tools.workspace_file_edits import extract_workspace_file_edits
from auth.google_oauth import (
    callback_error_redirect,
    callback_success_redirect,
    cookie_secure,
    create_login_url,
    disconnect_session,
    exchange_code_and_create_session,
    get_valid_access_token_for_session,
    google_status_by_session,
    logout_session,
    oauth_client_id_hint,
    oauth_missing_config_fields,
    oauth_redirect_uri,
    oauth_suggested_javascript_origin,
)
from integrations.gmail_client import fetch_gmail_profile
from custom_agents.api import router as custom_agents_router
from custom_agents.context import build_agent_system_prompt
from custom_agents.runtime import remember_note_from_message
from custom_agents.store import append_memory_note, resolve_agent

_GOOGLE_SID_COOKIE = "prometheus_google_sid"
_LEGACY_GOOGLE_SID_COOKIE = "prometheus_google_sid"


def _google_session_cookie(request: Request) -> str | None:
    sid = request.cookies.get(_GOOGLE_SID_COOKIE) or request.cookies.get(
        _LEGACY_GOOGLE_SID_COOKIE
    )
    return sid if sid else None


def _clear_google_sid_cookies(response: JSONResponse | RedirectResponse) -> None:
    response.delete_cookie(_GOOGLE_SID_COOKIE, path="/")
    response.delete_cookie(_LEGACY_GOOGLE_SID_COOKIE, path="/")


def _boot_hardware_and_runtime() -> None:
    """First-launch probe so any packaged install sizes a local model for this machine."""
    try:
        from agents.hardware import detect_hardware

        detect_hardware(force=True)
        from agents.local_models import public_status
        from config import get_local_model_id, set_local_model_id

        if not get_local_model_id():
            sid = (public_status() or {}).get("suggested_model_id")
            if sid:
                set_local_model_id(sid)
    except Exception:
        return
    try:
        from agents.llama_cpp_bin import ensure_binary

        ensure_binary()
    except Exception:
        pass
    try:
        from agents.geniex_bin import ensure_binary as ensure_geniex
        from agents.geniex_bin import wants_geniex

        if wants_geniex():
            ensure_geniex()
    except Exception:
        pass


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    from custom_agents.scheduler import scheduler_loop

    threading.Thread(target=_boot_hardware_and_runtime, daemon=True).start()
    try:
        from agents.tasks import pause_inflight

        pause_inflight()
    except Exception:
        pass
    try:
        from observability.debug_log import install as install_debug_terminal
        from observability.struct_log import configure_struct_logging

        configure_struct_logging()
        install_debug_terminal()
    except Exception:
        pass
    try:
        from auth.local_token import get_or_create_token

        get_or_create_token()
    except Exception:
        pass
    try:
        get_memory_store()
    except Exception:
        pass
    try:
        from observability.metrics import flush as flush_metrics

        flush_metrics(force=True)
    except Exception:
        pass
    sched = asyncio.create_task(scheduler_loop())
    try:
        yield
    finally:
        try:
            from observability.metrics import flush as flush_metrics

            flush_metrics(force=True)
        except Exception:
            pass
        sched.cancel()
        try:
            await sched
        except asyncio.CancelledError:
            pass


from auth.local_token import ALLOWED_LOOPBACK_ORIGINS

_CORS_ORIGINS = tuple(sorted(ALLOWED_LOOPBACK_ORIGINS))
app = FastAPI(
    title="Prometheus API",
    lifespan=_lifespan,
    docs_url=None if is_packaged() else "/docs",
    redoc_url=None if is_packaged() else "/redoc",
    openapi_url=None if is_packaged() else "/openapi.json",
)
app.include_router(custom_agents_router)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(_CORS_ORIGINS),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def _require_local_api_token(request: Request, call_next):
    if request.method == "OPTIONS":
        return await call_next(request)
    path = request.url.path
    from tools.product_asks import route_skips_api_token

    if route_skips_api_token(path, request.method):
        return await call_next(request)
    from auth.local_token import (
        origin_allowed,
        query_token_allowed,
        remote_cookie_ok,
        request_has_valid_token,
    )

    origin = (request.headers.get("origin") or "").strip()
    headers = {}
    if origin in ALLOWED_LOOPBACK_ORIGINS:
        headers["Access-Control-Allow-Origin"] = origin
        headers["Access-Control-Allow-Credentials"] = "true"
        headers["Vary"] = "Origin"
    # Present-but-foreign Origin fails closed even when a stolen token is attached.
    if not origin_allowed(origin):
        return JSONResponse({"detail": "Forbidden origin"}, status_code=403, headers=headers)

    if request_has_valid_token(request, allow_query=query_token_allowed(request.method, path)):
        return await call_next(request)
    if remote_cookie_ok(request, path):
        return await call_next(request)
    return JSONResponse({"detail": "Unauthorized"}, status_code=401, headers=headers)


class _DebugAccessMiddleware:
    """Pure ASGI access log — does not buffer streaming chat responses."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        status_holder = {"code": 0}

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status_holder["code"] = int(message.get("status") or 0)
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            try:
                from config import get_debug_enabled
                from observability.debug_log import record_access

                if get_debug_enabled():
                    method = scope.get("method") or "?"
                    path = scope.get("path") or "/"
                    client = ""
                    peer = scope.get("client")
                    if peer and len(peer) >= 2:
                        client = f"{peer[0]}:{peer[1]}"
                    record_access(
                        method,
                        path,
                        status_holder["code"],
                        (time.perf_counter() - started) * 1000.0,
                        client=client,
                    )
            except Exception:
                pass


app.add_middleware(_DebugAccessMiddleware)


# WebSocket connections for desktop-agent-step broadcasts
_ws_connections: list[WebSocket] = []
_ws_lock = asyncio.Lock()
_SENTINEL = object()
_UPLOAD_ROOT = Path(__import__("tempfile").gettempdir()) / "prometheus-uploads"
_ATTACHMENT_MAX = 10 * 1024 * 1024


def _jail_attachment_paths(paths: Optional[list[str]]) -> list[str]:
    """Only allow files under the upload temp dir; cap count and size."""
    if not paths:
        return []
    root = _UPLOAD_ROOT.resolve()
    out: list[str] = []
    for raw in paths[:8]:
        try:
            p = Path(raw).expanduser().resolve()
            p.relative_to(root)
        except (OSError, ValueError):
            continue
        if not p.is_file():
            continue
        try:
            if p.stat().st_size > _ATTACHMENT_MAX:
                continue
        except OSError:
            continue
        out.append(str(p))
    return out


def _history_with_current(hist: Optional[list], message: str) -> Optional[list]:
    """Ensure the current user turn is the last history item sent to the model."""
    msg = (message or "").strip()
    rows = list(hist or [])
    if not msg:
        return rows or None
    if rows:
        last = rows[-1]
        if last.get("role") == "user" and (last.get("content") or "").strip() == msg:
            return rows
    rows.append({"role": "user", "content": msg})
    return rows


def _persist_agent_step(step, thought, action, description, result, done) -> None:
    try:
        from observability.actions import log_agent_action

        log_agent_action(
            step=step,
            action=action or "",
            description=description or "",
            thought=thought or "",
            result=result,
            done=bool(done),
        )
    except Exception:
        pass


def _model_key() -> str:
    """Key for the selected provider, or a plain 503 when chat is not set up yet."""
    try:
        return get_llm_api_key()
    except ValueError as exc:
        raise HTTPException(
            status_code=503,
            detail="Add an API key in Settings, download a local model, or connect a localhost server, before chatting.",
        ) from exc


def _require_chat_id(chat_id: str) -> str:
    try:
        if not is_valid_chat_id(chat_id):
            raise InvalidChatId("invalid chat id")
        return chat_id
    except InvalidChatId as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _sse_data(obj: dict) -> str:
    """One SSE event line (JSON payload)."""
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"


def _sse_status(
    phase: object,
    message: str = "",
    *,
    track: dict | None = None,
    **extra: object,
) -> str:
    """SSE status event with a named stream phase.

    Pass a mutable ``track`` dict (with optional ``phase``) so successive
    events advance through ``set_stream_phase``. Without ``track``, parse only.
    """
    from agents.lifecycles.stream import StreamPhase, parse_stream_phase, set_stream_phase

    if track is None:
        resolved = parse_stream_phase(phase)
    else:
        resolved = set_stream_phase(
            track.get("phase", StreamPhase.CONTEXT),
            phase,
            strict=False,
        )
        track["phase"] = resolved
    payload = {"type": "status", "phase": resolved.value, "message": message}
    payload.update(extra)
    return _sse_data(payload)


def _strip_workspace_edits_from_reply(reply: str) -> tuple[str, list | None]:
    """Remove ```prometheus-file:...``` blocks from visible reply; return pending edits for UI."""
    clean, edits = extract_workspace_file_edits(reply or "")
    return clean, edits if edits else None


def _reply_counts_as_success(reply: str) -> bool:
    """Empty / placeholder replies are failures for observability (Usage success rate)."""
    text = (reply or "").strip()
    if not text:
        return False
    low = text.lower()
    return low not in {"no response.", "no response", "stopped."}


def _maybe_append_goal_critic(chat_id: Optional[str], message: str, reply: str, tool_used) -> str:
    """When `/goal` is set, run the critic once against that condition after the turn."""
    if not chat_id or not (reply or "").strip():
        return reply
    try:
        from memory.chat_log import get_chat_meta

        cond = (get_chat_meta(chat_id).get("goal_condition") or "").strip()
        if not cond:
            return reply
        from agents.swe_loop import critic_evaluate
        from config import get_llm_api_key, get_llm_provider

        tests = None
        changed: list = []
        tu = tool_used if isinstance(tool_used, dict) else {}
        raw = tu.get("result")
        parsed = raw
        if isinstance(raw, str):
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                parsed = {}
        if isinstance(parsed, dict):
            t = parsed.get("tests")
            tests = t if isinstance(t, dict) else None
            changed = list(parsed.get("changed") or [])
        critic = critic_evaluate(
            get_llm_api_key(),
            get_llm_provider(),
            cond,
            changed,
            tests,
            None,
            f"User: {(message or '')[:400]}\nReply: {(reply or '')[:1500]}",
        )
        line = f"\n\n**Goal check** (`{cond}`): passed={critic.get('passed')} score={critic.get('score')}"
        issues = critic.get("issues") or []
        if issues:
            line += " — " + "; ".join(str(x) for x in issues[:3])
        retry = (critic.get("retry_instructions") or "").strip()
        if retry and not critic.get("passed"):
            line += f"\n_{retry[:400]}_"
        return reply + line
    except Exception:
        return reply


def _agent_step_for_sse(payload: dict) -> dict:
    """Quiet progress event: short label + clipped dump. Screenshots stay on the WebSocket."""
    from agents.progress_strip import progress_payload_for_sse

    body = progress_payload_for_sse(
        step=payload.get("step"),
        thought=payload.get("thought") or "",
        action=payload.get("action") or "",
        description=payload.get("description") or "",
        result=payload.get("result"),
        done=bool(payload.get("done")),
    )
    try:
        from agents.run_control import current_run_id, set_live_status

        label = str(body.get("label") or "").strip()
        if label:
            set_live_status(current_run_id(), label)
    except Exception:
        pass
    return body


# Lazy-compiled router graph (LangGraph). Product path goes through
# ``get_product_router_graph`` so ``PROMETHEUS_GRAPH_CHECKPOINT=1`` can opt into
# the SQLite WAL checkpointer without changing bare ``create_router_graph()``.
_router_graph = None


def _get_router_graph():
    global _router_graph
    from agents.graph_checkpoint import get_product_router_graph, graph_checkpoint_enabled

    if graph_checkpoint_enabled():
        # Checkpointed singleton lives in graph_checkpoint; avoid dual caches.
        _router_graph = None
        return get_product_router_graph()
    if _router_graph is None:
        _router_graph = get_product_router_graph()
    return _router_graph


def _ws_step_payload(
    step: int,
    screenshot: Optional[str],
    chat_id: Optional[str] = None,
    run_id: Optional[str] = None,
) -> Optional[dict]:
    """Websocket carries the screenshot only. The text arrives on the SSE stream."""
    if not screenshot:
        return None
    payload: dict = {"step": step, "screenshot": screenshot}
    if chat_id:
        payload["chat_id"] = chat_id
    if run_id:
        payload["run_id"] = run_id
    return payload


async def _emit_agent_step(
    step: int,
    thought: str,
    action: str,
    description: str,
    result: Optional[str],
    done: bool,
    screenshot: Optional[str] = None,
):
    try:
        from agents.run_control import current_chat_id, current_run_id

        chat_id = current_chat_id()
        run_id = current_run_id()
    except Exception:
        chat_id = None
        run_id = None
    payload = _ws_step_payload(step, screenshot, chat_id, run_id)
    if payload is None:
        return
    async with _ws_lock:
        conns = list(_ws_connections)
    dead: list[WebSocket] = []
    for ws in conns:
        try:
            await asyncio.wait_for(ws.send_json(payload), timeout=2.0)
        except Exception:
            dead.append(ws)
    if dead:
        async with _ws_lock:
            for ws in dead:
                if ws in _ws_connections:
                    _ws_connections.remove(ws)


# --- Pydantic models ---
class SendMessageRequest(BaseModel):
    message: str = ""
    attachment_paths: Optional[list[str]] = None
    chat_id: Optional[str] = None
    web_search_query: Optional[str] = None
    coding_mode: bool = False
    coding_project_snapshot: Optional[str] = None  # browser-built index from open folder
    active_file: Optional[dict] = None  # file open in the coding editor
    custom_agent_id: Optional[str] = None
    resume_task_id: Optional[str] = None


class ChatbotResponseRequest(BaseModel):
    message: str = ""
    attachment_paths: Optional[list[str]] = None
    web_search_query: Optional[str] = None


def _normalize_turn_file(raw):
    try:
        from tools.coding_harness import normalize_active_file

        return normalize_active_file(raw)
    except Exception:
        return None


def _form_str(raw) -> str:
    """Plain string from a Form field. Direct unit-test calls may pass Form() itself."""
    if isinstance(raw, str):
        return raw.strip()
    if raw is None:
        return ""
    default = getattr(raw, "default", None)
    if isinstance(default, str):
        return default.strip()
    return ""


def _active_file_form(raw):
    text = _form_str(raw)
    if not text:
        return None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None
    return _normalize_turn_file(parsed)


def _prepare_coding_project_context(coding_mode: bool, snapshot: Optional[str] = None) -> str:
    from tools.project_rules import load_project_rules

    rules = load_project_rules()
    text = ""
    if coding_mode:
        text = (snapshot or "").strip()
        if not text:
            try:
                from tools.workspace_io import snapshot as ws_snapshot

                built = ws_snapshot()
                if built.get("ok"):
                    text = (built.get("snapshot") or "").strip()
            except Exception:
                pass
    if rules and text:
        return rules + "\n\n" + text
    return rules or text


def _custom_agent_for_turn(custom_agent_id: Optional[str], chat_id: Optional[str], message: str):
    """Load a custom agent (if any) and optionally capture an explicit remember note."""
    profile = resolve_agent(custom_agent_id, chat_id)
    if not profile and not (custom_agent_id or "").strip():
        try:
            from custom_agents.launch import launched_agent_id

            launched = launched_agent_id()
            if launched:
                profile = resolve_agent(launched, None)
        except Exception:
            profile = None
    if not profile:
        return None
    note = remember_note_from_message(message or "")
    if note:
        try:
            append_memory_note(profile["id"], note)
        except Exception:
            pass
        try:
            from custom_agents.runtime import store_remembered_note

            store_remembered_note(note)
        except Exception:
            pass
    return profile


def _schedule_turn_writeback(chat_id: Optional[str], message: str, reply: str = "") -> None:
    try:
        from agents.run_control import current_run_id, is_cancelled

        rid = current_run_id()
        if rid and is_cancelled(rid):
            return
    except Exception:
        pass
    try:
        schedule_write_back(
            chat_id=chat_id or "",
            user_message=message or "",
            assistant_reply=reply or "",
        )
    except Exception:
        pass
    if chat_id:
        try:
            from custom_agents.memory_log import update_for_chat

            update_for_chat(chat_id, message or "", reply or "")
        except Exception:
            pass


def _merge_custom_agent_system(sys_content: Optional[str], profile: Optional[dict], message: str) -> Optional[str]:
    if not profile:
        return sys_content
    agent_sys = build_agent_system_prompt(profile, message or "")
    if agent_sys and sys_content:
        return agent_sys + "\n\n" + sys_content
    return agent_sys or sys_content


def _commit_meta_public(meta: Optional[dict]) -> Optional[dict]:
    if not isinstance(meta, dict):
        return None
    msg = meta.get("message") if isinstance(meta.get("message"), dict) else {}
    return {
        "id": meta.get("id") or msg.get("id"),
        "seq": meta.get("seq") if meta.get("seq") is not None else msg.get("seq"),
        "role": msg.get("role"),
        "deduped": bool(meta.get("deduped")),
    }


def _server_commit_user(
    chat_id: Optional[str],
    content: str,
    *,
    run_id: str,
    files: Optional[list] = None,
) -> dict:
    """Durable user line before generation so disconnect cannot drop the prompt (F09)."""
    if not (content or "").strip() and not files:
        return {"chat_id": chat_id or "", "server_committed": False}
    try:
        meta = commit_chat_message(
            "user",
            content or "",
            chat_id=chat_id,
            files=files,
            idempotency_key=f"run:{(run_id or '').strip()}:user",
        )
        return {
            "chat_id": meta.get("chat_id") or chat_id or "",
            "user": meta,
            "server_committed": True,
        }
    except Exception:
        return {"chat_id": chat_id or "", "server_committed": False}


def _server_commit_assistant(
    chat_id: Optional[str],
    content: str,
    *,
    run_id: str,
) -> dict:
    """Durable assistant line even when the SSE client already hung up (F09)."""
    if not chat_id:
        return {"server_committed": False}
    try:
        meta = commit_chat_message(
            "assistant",
            content if content is not None else "",
            chat_id=chat_id,
            idempotency_key=f"run:{(run_id or '').strip()}:assistant",
        )
        return {
            "chat_id": meta.get("chat_id") or chat_id,
            "assistant": meta,
            "server_committed": True,
        }
    except Exception:
        return {"chat_id": chat_id, "server_committed": False}


def _attach_commit_fields(payload: dict, commit: Optional[dict]) -> dict:
    if not isinstance(payload, dict):
        payload = {}
    if not isinstance(commit, dict) or not commit.get("server_committed"):
        return payload
    payload["server_committed"] = True
    if commit.get("chat_id"):
        payload["chat_id"] = commit.get("chat_id")
    user = _commit_meta_public(commit.get("user"))
    assistant = _commit_meta_public(commit.get("assistant"))
    if user:
        payload["user_message"] = user
    if assistant:
        payload["assistant_message"] = assistant
    return payload


class AppendChatLogRequest(BaseModel):
    role: str
    content: str
    chat_id: Optional[str] = None
    files: Optional[list[str]] = None


class VoiceSessionRequest(BaseModel):
    chat_id: Optional[str] = None
    custom_agent_id: Optional[str] = None
    web_search: bool = False
    session_id: str = ""


class VoiceTurnRequest(BaseModel):
    chat_id: Optional[str] = None
    user_text: str = ""
    assistant_text: str = ""


class VoiceRecallRequest(BaseModel):
    chat_id: Optional[str] = None
    query: str = ""


class VoiceRememberRequest(BaseModel):
    fact: str = ""


class VoiceProposeActionRequest(BaseModel):
    intent: str = ""
    kind: str = ""
    chat_id: Optional[str] = None
    session_id: str = ""
    turn_id: str = ""
    readback: Optional[dict] = None
    args: Optional[dict] = None
    partial: bool = False


class VoiceConfirmActionRequest(BaseModel):
    proposal_id: str = ""
    acknowledged: bool = False
    ack_text: str = ""


class VoiceActionOutcomeRequest(BaseModel):
    proposal_id: str = ""
    status: str = "unknown"
    detail: str = ""
    receipt: Optional[dict] = None


class VoiceBargeInRequest(BaseModel):
    phase: str = ""
    turn_id: str = ""
    cancel_proposal_id: str = ""


class VoiceReconnectRequest(BaseModel):
    phase: str = ""
    turn_id: str = ""
    session_id: str = ""


class ImprovePromoteRequest(BaseModel):
    candidate_id: str = ""
    approved_by: str = ""


class ImproveRejectRequest(BaseModel):
    candidate_id: str = ""
    rejected_by: str = ""
    reason: str = ""


class SetCurrentChatRequest(BaseModel):
    chat_id: str


class FeedbackAssessRequest(BaseModel):
    chat_id: str


class SetStoragePathRequest(BaseModel):
    path: str


class SetModelRequest(BaseModel):
    provider: Optional[str] = None  # openai, xai, anthropic, deepseek, glm, kimi, or local
    local_model_id: Optional[str] = None
    effort: Optional[str] = None
    fast: Optional[bool] = None


class SwitchModelRequest(BaseModel):
    """Mid-conversation provider switch with text/artifact handoff (no KV reuse)."""

    provider: str
    chat_id: Optional[str] = None
    run_id: Optional[str] = None
    local_model_id: Optional[str] = None
    force: bool = False


class LocalModelRequest(BaseModel):
    model_id: str


class LocalEndpointRequest(BaseModel):
    endpoint: str = ""
    model: Optional[str] = None


class SetAutonomyRequest(BaseModel):
    autonomy: str


class SetDesktopArmedRequest(BaseModel):
    armed: bool


class SetApiKeysRequest(BaseModel):
    openai_api_key: Optional[str] = None
    xai_api_key: Optional[str] = None
    anthropic_api_key: Optional[str] = None
    deepseek_api_key: Optional[str] = None
    glm_api_key: Optional[str] = None
    kimi_api_key: Optional[str] = None


class WorkspaceLinkRequest(BaseModel):
    path: str


class FolderGrantRequest(BaseModel):
    path: str
    mode: str = "read"


class WorkspaceWriteRequest(BaseModel):
    rel_path: str
    content: str = ""


class WorkspaceRunRequest(BaseModel):
    """Run one file under the linked workspace (VS Code–style Run; does not require host shell)."""

    rel_path: str
    timeout_sec: float | None = None


class CodingCompleteRequest(BaseModel):
    path: Optional[str] = None
    prefix: str = ""
    suffix: str = ""
    language: Optional[str] = None


class AgentApproveRequest(BaseModel):
    approval_id: str
    approve: bool = True
    chat_id: Optional[str] = None


def _trace_extra(result: dict | None) -> dict:
    result = result or {}
    extra = {}
    if result.get("run_id"):
        extra["run_id"] = result.get("run_id")
    if result.get("failure_class"):
        extra["failure_class"] = result.get("failure_class")
    spec = result.get("task_spec") or (result.get("agent_state") or {}).get("task_spec")
    if spec:
        extra["task_spec"] = {
            "goal": spec.get("goal"),
            "risk": spec.get("risk"),
            "success_criteria": spec.get("success_criteria"),
        }
    plan = (result.get("agent_state") or {}).get("plan")
    if plan:
        extra["plan"] = plan
    return extra


class PythonSandboxRequest(BaseModel):
    """Run code in the coding sandbox (see tools/code_exec.py, SANDBOX.md). language defaults to python."""

    code: str
    timeout_sec: float = 15.0
    language: str = "python"


class ShellRunRequest(BaseModel):
    """Run one host shell command on the host (see tools/shell_runner.py; disable with PROMETHEUS_ENABLE_SHELL=0)."""

    command: str
    timeout_sec: float | None = None


class WebSearchRequest(BaseModel):
    query: str


# --- Chat ---
@app.post("/chat/response")
async def chatbot_response(body: ChatbotResponseRequest):
    """Chat only (no classification)."""
    provider = get_llm_provider()
    api_key = _model_key()
    client = get_llm_client(provider)
    msg = (body.message or "").strip()
    paths = _jail_attachment_paths(list(body.attachment_paths or []))
    ws_q = (body.web_search_query or "").strip() or None
    if not msg and paths:
        msg = "Please summarize or answer based on the attached documents."
    if not msg and ws_q:
        msg = f"Summarize and answer based on a web search about: {ws_q}"
    trace_msg = msg
    reply = ""
    tool_used = None
    t0 = time.perf_counter()
    from agents.run_control import charge_model_call, finish_run, set_current_ids, start_run, stop_reason

    cr = start_run(chat_id="", task_id="")
    cr_id = cr.get("run_id")
    set_current_ids(run_id=cr_id)
    try:
        from tools.runner import run_tools_for_turn
        from memory.prompt_assembly import assemble_turn_context
        from memory.task_brief import brief_chars_for_provider
        from observability.spans import span

        with span("turn", route="chat", provider=provider):
            halt = stop_reason(cr_id)
            if halt:
                reply = halt
            else:
                tool_sys, tool_used = await asyncio.to_thread(
                    run_tools_for_turn, msg, None, ws_q, None, provider, api_key
                )
                pack = assemble_turn_context(
                    user_message=msg,
                    tool_system=tool_sys or "",
                    untrusted_tools=bool(ws_q),
                    provider=provider,
                    task_brief_chars=brief_chars_for_provider(provider),
                )
                halt = stop_reason(cr_id)
                if halt:
                    reply = halt
                else:
                    asked = pack.user_message or msg
                    reply = await asyncio.to_thread(
                        client.chat,
                        api_key,
                        asked,
                        paths if paths else None,
                        pack.history or None,
                        pack.system or None,
                    )
                    billed = charge_model_call(cr_id, (asked or "")[:4000], reply or "")
                    if billed:
                        reply = billed
        trace_log(
            provider=provider,
            route="chat",
            message=trace_msg,
            reply=reply,
            success=True,
            duration_sec=time.perf_counter() - t0,
        )
        schedule_post_turn_observability()
        _schedule_turn_writeback(None, msg, reply)
        finish_run(cr_id, tool_used=tool_used)
    except Exception as e:
        finish_run(cr_id, "error")
        trace_log(
            provider=provider,
            route="chat",
            message=trace_msg,
            reply="",
            success=False,
            error=str(e),
            duration_sec=time.perf_counter() - t0,
        )
        raise
    out: dict = {"reply": reply, "run_id": cr_id}
    if tool_used:
        out["tool_used"] = tool_used
    return out


@app.post("/chat/send-message")
async def send_message(body: SendMessageRequest, request: Request):
    """
    Main entry: LangGraph router classifies then routes to chat, desktop, coding (sandbox: numpy/pandas/matplotlib/yfinance), shell (opt-in), finance (yfetch + prose), or google (Calendar/Gmail API).
    """
    provider = get_llm_provider()
    api_key = _model_key()
    message = (body.message or "").strip()
    attachment_paths = _jail_attachment_paths(body.attachment_paths)
    ws_q = (body.web_search_query or "").strip()
    if not message and ws_q:
        message = f"Summarize and answer based on a web search about: {ws_q}"
    if (
        not message
        and body.coding_mode
        and (body.coding_project_snapshot or "").strip()
    ):
        message = (
            "Give a concise overview of this imported project: structure, main technologies, and entry points."
        )
    chat_id = body.chat_id

    if chat_id and is_feedback_complaint(message):
        from agents.run_control import finish_run, start_run

        fb_run = start_run(chat_id=chat_id or "", task_id="")
        fb_id = fb_run.get("run_id")
        user_commit = _server_commit_user(chat_id, message, run_id=fb_id)
        if user_commit.get("chat_id"):
            chat_id = user_commit["chat_id"]
        t_fb = time.perf_counter()
        reply = ""
        try:
            result = await asyncio.to_thread(run_feedback_assessment, chat_id, provider)
            reply = format_feedback_assessment_markdown(result)
            trace_log(
                provider=provider,
                route="feedback_assess",
                message=message,
                reply=reply[:4000],
                success=bool(result.get("ok")),
                error=result.get("error") if not result.get("ok") else None,
                duration_sec=time.perf_counter() - t_fb,
            )
            schedule_post_turn_observability()
            finish_run(fb_id)
        except Exception as e:
            finish_run(fb_id, "error")
            trace_log(
                provider=provider,
                route="feedback_assess",
                message=message,
                reply="",
                success=False,
                error=str(e),
                duration_sec=time.perf_counter() - t_fb,
            )
            raise
        finally:
            asst = (
                _server_commit_assistant(chat_id, reply, run_id=fb_id)
                if reply
                else {"server_committed": False}
            )
        return _attach_commit_fields(
            {"reply": reply, "tool_used": None, "run_id": fb_id, "route": "feedback_assess"},
            {
                "server_committed": bool(user_commit.get("server_committed") or asst.get("server_committed")),
                "chat_id": chat_id,
                "user": user_commit.get("user"),
                "assistant": asst.get("assistant"),
            },
        )

    step_queue: queue.Queue = queue.Queue()

    def on_step(step, thought, action, description, result, done, screenshot_base64=None):
        _persist_agent_step(step, thought, action, description, result, done)
        step_queue.put({
            "step": step, "thought": thought or "", "action": action or "",
            "description": description or "", "result": result, "done": done,
            "screenshot": screenshot_base64,
        })

    async def drain_steps():
        loop = asyncio.get_running_loop()
        while True:
            try:
                payload = await loop.run_in_executor(None, step_queue.get)
            except Exception:
                break
            if payload is _SENTINEL:
                break
            await _emit_agent_step(
                payload["step"], payload["thought"], payload["action"],
                payload["description"], payload.get("result"), payload.get("done", False),
                payload.get("screenshot"),
            )

    if body.coding_mode and (body.coding_project_snapshot or "").strip():
        coding_ctx = await asyncio.to_thread(
            _prepare_coding_project_context,
            body.coding_mode,
            body.coding_project_snapshot,
        )
    else:
        coding_ctx = ""
    custom_profile = _custom_agent_for_turn(body.custom_agent_id, chat_id, message)
    custom_sys = (
        build_agent_system_prompt(custom_profile, message) if custom_profile else None
    )
    from agents.run_control import cancel_run, finish_run, is_cancelled, start_run, set_current_ids

    ns_run = start_run(chat_id=chat_id or "", task_id="")
    ns_run_id = ns_run.get("run_id")
    user_commit = _server_commit_user(chat_id, message, run_id=ns_run_id)
    if user_commit.get("chat_id"):
        chat_id = user_commit["chat_id"]
    from agents.admission import admit_turn_preamble

    admitted = admit_turn_preamble(
        message=message,
        chat_id=chat_id or "",
        custom_profile=custom_profile,
        api_key=api_key,
        provider=provider,
        transport="non_stream",
        coding_mode=bool(body.coding_mode),
        custom_agent_tools=list(custom_profile.get("tools") or []) if custom_profile else None,
        google_session_id=_google_session_cookie(request) or "",
        resume_task_id=(body.resume_task_id or ""),
        has_attachments=bool(attachment_paths),
    )
    if admitted.action in ("scheduled", "dialogue"):
        early = admitted.reply or ("Scheduled." if admitted.action == "scheduled" else "")
        trace_log(
            provider=provider,
            route=admitted.route or admitted.action,
            message=message,
            reply=early,
            success=True,
            duration_sec=0,
        )
        if admitted.action == "scheduled":
            schedule_post_turn_observability()
        _schedule_turn_writeback(chat_id, message, early)
        asst = _server_commit_assistant(chat_id, early, run_id=ns_run_id)
        finish_run(ns_run_id)
        out_early = {
            "reply": early,
            "tool_used": None,
            "run_id": ns_run_id,
            "route": admitted.route or admitted.action,
        }
        return _attach_commit_fields(
            out_early,
            {
                "server_committed": True,
                "chat_id": chat_id,
                "user": user_commit.get("user"),
                "assistant": asst.get("assistant"),
            },
        )
    initial_state = {
        "message": message,
        "attachment_paths": attachment_paths,
        "chat_id": chat_id,
        "api_key": api_key,
        "provider": provider,
        "on_step": on_step,
        "web_search_query": ws_q or None,
        "google_session_id": _google_session_cookie(request),
        "coding_mode": bool(body.coding_mode),
        "coding_project_context": coding_ctx,
        "active_file": _normalize_turn_file(getattr(body, "active_file", None)),
        "custom_agent_id": custom_profile["id"] if custom_profile else None,
        "custom_agent_system": custom_sys,
        "custom_agent_tools": list(custom_profile.get("tools") or []) if custom_profile else None,
        "resume_task_id": body.resume_task_id,
        "run_id": ns_run_id,
    }
    graph = _get_router_graph()
    drain_task = asyncio.create_task(drain_steps())
    start = time.perf_counter()
    file_edits = None
    result = None
    reply = ""
    tool_used = None
    cancelled = False
    asst_commit: dict = {"server_committed": False}
    from observability.spans import span

    set_current_ids(run_id=ns_run_id, chat_id=chat_id or "")

    async def _watch_disconnect():
        while True:
            if await request.is_disconnected():
                cancel_run(ns_run_id, "client_disconnect")
                return
            await asyncio.sleep(1.0)

    watch = asyncio.create_task(_watch_disconnect())
    try:
        with span("turn", route="send-message", chat_id=chat_id or "", provider=provider):
            from agents.graph_checkpoint import ainvoke_with_config

            result = await ainvoke_with_config(graph, initial_state)
        cancelled = is_cancelled(ns_run_id)
        if cancelled:
            finish_run(ns_run_id, "cancelled")
            reply = (result or {}).get("reply") or "Stopped."
        else:
            reply, file_edits = _strip_workspace_edits_from_reply(result.get("reply") or "No response.")
            route = result.get("route") or "chat"
            tool_used = result.get("tool_used")
            reply = _maybe_append_goal_critic(chat_id, message, reply, tool_used)
            if (result.get("route") or "chat") != "scheduled":
                from agents.orchestrator_schedule import attach_schedule_offer

                reply = attach_schedule_offer(
                    message,
                    reply,
                    chat_id=chat_id or "",
                    coding_mode=bool(body.coding_mode),
                    custom_agent_id=custom_profile["id"] if custom_profile else "",
                    custom_agent_tools=list(custom_profile.get("tools") or []) if custom_profile else None,
                    google_session_id=_google_session_cookie(request) or "",
                )
            if tool_used and chat_id:
                set_current_chat(chat_id)
                append_chat_log("tool", json.dumps(tool_used), chat_id=chat_id)
            extra = _trace_extra(result)
            extra["step_count"] = len((result.get("agent_state") or {}).get("plan") or [])
            ok = _reply_counts_as_success(reply)
            trace_log(
                provider=provider,
                route=route,
                message=message,
                reply=reply,
                success=ok,
                error=None if ok else "empty_or_placeholder_reply",
                duration_sec=time.perf_counter() - start,
                extra=extra,
            )
            schedule_post_turn_observability()
            _schedule_turn_writeback(chat_id, message, reply)
            finish_run(ns_run_id, tool_used=tool_used)
    except asyncio.CancelledError:
        cancelled = True
        try:
            cancel_run(ns_run_id, "client_disconnect")
        except Exception:
            pass
        raise
    except Exception as e:
        finish_run(ns_run_id, "error")
        trace_log(
            provider=provider,
            route="chat",
            message=message,
            reply="",
            success=False,
            error=str(e),
            duration_sec=time.perf_counter() - start,
            extra={"failure_class": "infrastructure"},
        )
        raise
    finally:
        watch.cancel()
        try:
            await watch
        except (asyncio.CancelledError, Exception):
            pass
        step_queue.put(_SENTINEL)
        await drain_task
        try:
            from agents.lifecycles.run import RunStatus, parse_run_status
            from agents.run_control import get_run

            rec = get_run(ns_run_id)
            if rec and parse_run_status(rec.get("status")) == RunStatus.RUNNING:
                finish_run(
                    ns_run_id,
                    "cancelled" if cancelled else "complete",
                    tool_used=tool_used,
                )
        except Exception:
            pass
        # Durable assistant commit in finally so CancelledError/disconnect cannot
        # skip the post-try block and lose the turn (F09).
        final_text = reply or ("Stopped." if cancelled else "")
        if final_text or cancelled:
            asst_commit = _server_commit_assistant(chat_id, final_text, run_id=ns_run_id)
    out = {"reply": reply or ("Stopped." if cancelled else ""), "run_id": ns_run_id}
    if file_edits:
        out["file_edits"] = file_edits
    if isinstance(result, dict) and result.get("tool_used"):
        out["tool_used"] = result["tool_used"]
    if isinstance(result, dict) and result.get("pending_approvals"):
        out["pending_approvals"] = result["pending_approvals"]
    return _attach_commit_fields(
        out,
        {
            "server_committed": True,
            "chat_id": chat_id,
            "user": user_commit.get("user"),
            "assistant": asst_commit.get("assistant"),
        },
    )


@app.post("/chat/send-message/stream")
async def send_message_stream(body: SendMessageRequest, request: Request):
    """
    Streaming variant: classify first; if chat, stream SSE chunks; else run agent and send one final SSE event.
    """
    google_session_id = _google_session_cookie(request)
    provider = get_llm_provider()
    api_key = _model_key()
    message = (body.message or "").strip()
    attachment_paths = _jail_attachment_paths(body.attachment_paths)
    ws_q = (body.web_search_query or "").strip()
    if not message and ws_q:
        message = f"Summarize and answer based on a web search about: {ws_q}"
    if (
        not message
        and body.coding_mode
        and (body.coding_project_snapshot or "").strip()
    ):
        message = (
            "Give a concise overview of this imported project: structure, main technologies, and entry points."
        )
    chat_id = body.chat_id
    has_attachments = len(attachment_paths) > 0
    client = get_llm_client(provider)
    if body.coding_mode and (body.coding_project_snapshot or "").strip():
        coding_ctx = await asyncio.to_thread(
            _prepare_coding_project_context,
            body.coding_mode,
            body.coding_project_snapshot,
        )
    else:
        coding_ctx = ""
    custom_profile = _custom_agent_for_turn(body.custom_agent_id, chat_id, message)
    if not custom_profile:
        note = remember_note_from_message(message or "")
        if note:
            try:
                from custom_agents.runtime import store_remembered_note

                store_remembered_note(note)
            except Exception:
                pass
    from agents.run_control import finish_run, start_run

    stream_run = start_run(chat_id=chat_id or "", task_id="")
    stream_run_id = stream_run.get("run_id")
    stream_commit = {
        "user": None,
        "assistant": None,
        "chat_id": chat_id,
        "server_committed": False,
    }
    user_commit = _server_commit_user(chat_id, message, run_id=stream_run_id)
    if user_commit.get("chat_id"):
        chat_id = user_commit["chat_id"]
        stream_commit["chat_id"] = chat_id
    if user_commit.get("server_committed"):
        stream_commit["user"] = user_commit.get("user")
        stream_commit["server_committed"] = True

    async def _stream_chat_reply(
        api_key_,
        msg_,
        paths_,
        history_=None,
        system_content_=None,
        tool_used_=None,
        chat_id_=None,
        provider_=None,
        trace_user_message_=None,
        run_id_=None,
    ):
        """Run sync chat_stream in executor and yield SSE as chunks arrive. Optional tool_used for final event."""
        chunk_queue = queue.Queue()
        loop = asyncio.get_running_loop()
        t0 = time.perf_counter()
        reply = ""
        file_edits = None
        tool_used_local = tool_used_
        cancelled = False

        pre_halt = None
        if run_id_:
            try:
                from agents.run_control import stop_reason as _pre_stop

                pre_halt = _pre_stop(run_id_)
            except Exception:
                pre_halt = None

        def producer():
            try:
                if run_id_:
                    from agents.run_control import set_current_ids

                    set_current_ids(run_id=run_id_)
                if pre_halt:
                    return
                for c in client.chat_stream(
                    api_key_, msg_, paths_, history=history_, system_content=system_content_
                ):
                    chunk_queue.put(c)
            except Exception as e:
                chunk_queue.put(e)
            finally:
                chunk_queue.put(None)

        def run_producer():
            # run_in_executor does not copy context. A fresh context keeps the
            # run id on this generation and off the next job on the pool thread.
            contextvars.Context().run(producer)

        full = []
        try:
            if pre_halt:
                full.append(pre_halt)
            else:
                asyncio.ensure_future(loop.run_in_executor(None, run_producer))
                from agents.run_control import add_tokens, estimate_tokens, is_cancelled

                add_tokens(run_id_, estimate_tokens(msg_ or ""), 0)
                emitted = 0
                while True:
                    if run_id_ and is_cancelled(run_id_):
                        break
                    from agents.run_control import halt_if_over_budget

                    capped = halt_if_over_budget(run_id_)
                    if capped:
                        yield _sse_data({"type": "usage", **capped})
                        break
                    chunk = await loop.run_in_executor(None, chunk_queue.get)
                    if chunk is None:
                        break
                    if isinstance(chunk, Exception):
                        if provider_ is not None and trace_user_message_ is not None:
                            trace_log(
                                provider=provider_,
                                route="chat",
                                message=trace_user_message_,
                                reply="",
                                success=False,
                                error=str(chunk),
                                duration_sec=time.perf_counter() - t0,
                            )
                        raise chunk
                    full.append(chunk)
                    usage = add_tokens(run_id_, 0, estimate_tokens(chunk))
                    yield f"data: {json.dumps({'delta': chunk})}\n\n"
                    emitted += 1
                    if usage and emitted % 8 == 0:
                        yield _sse_data({"type": "usage", **usage})
            reply, file_edits = _strip_workspace_edits_from_reply("".join(full))
            cancelled = bool(run_id_ and is_cancelled(run_id_))
            if not cancelled:
                from agents.orchestrator_schedule import attach_schedule_offer

                reply = attach_schedule_offer(
                    trace_user_message_ or msg_ or "",
                    reply,
                    chat_id=chat_id_ or "",
                    coding_mode=bool(body.coding_mode),
                    custom_agent_id=custom_profile["id"] if custom_profile else "",
                    custom_agent_tools=list(custom_profile.get("tools") or []) if custom_profile else None,
                    google_session_id=google_session_id or "",
                )
            if provider_ is not None and trace_user_message_ is not None:
                ok = (not cancelled) and _reply_counts_as_success(reply)
                trace_log(
                    provider=provider_,
                    route="chat",
                    message=trace_user_message_,
                    reply=reply,
                    success=ok,
                    error=(
                        "cancelled"
                        if cancelled
                        else (None if ok else "empty_or_placeholder_reply")
                    ),
                    duration_sec=time.perf_counter() - t0,
                    extra={"cancelled": True} if cancelled else None,
                )
                if not cancelled:
                    schedule_post_turn_observability()
                    _schedule_turn_writeback(chat_id_, trace_user_message_ or msg_, reply)
            if tool_used_local and chat_id_:
                append_chat_log("tool", json.dumps(tool_used_local), chat_id=chat_id_)
        finally:
            # Durable commit must run even when the SSE consumer hung up (F09).
            # Do not yield here: aclose() injects GeneratorExit and yielding in
            # finally would raise RuntimeError.
            from agents.run_control import is_cancelled as _is_cancelled_final

            if run_id_ and _is_cancelled_final(run_id_):
                cancelled = True
            if not reply:
                reply = ("Stopped." if cancelled else "".join(full))
            asst = _server_commit_assistant(
                chat_id_ or chat_id, reply, run_id=run_id_ or stream_run_id
            )
            if asst.get("server_committed"):
                stream_commit["assistant"] = asst.get("assistant")
                stream_commit["server_committed"] = True
                if asst.get("chat_id"):
                    stream_commit["chat_id"] = asst["chat_id"]
        payload = {"done": True, "reply": reply}
        if file_edits:
            payload["file_edits"] = file_edits
        if tool_used_local:
            payload["tool_used"] = tool_used_local
        if run_id_:
            payload["run_id"] = run_id_
        if cancelled:
            payload["cancelled"] = True
        _attach_commit_fields(payload, stream_commit)
        yield f"data: {json.dumps(payload)}\n\n"

    def _chat_history_and_system():
        """Load history, retrieve memory, run tools, assemble a token-budgeted system pack."""
        from config import get_openai_api_key
        from memory.prompt_assembly import assemble_turn_context, fit_chat_appends
        from memory.task_brief import brief_chars_for_provider
        from observability.metrics import incr, observe
        from observability.spans import span
        from tools.runner import run_tools_for_turn

        _lim = get_chat_history_limit()
        from memory.chat_log import prompt_history

        if chat_id:
            raw_hist, history_checkpoint, history_offset = prompt_history(chat_id, _lim)
        else:
            raw_hist, history_checkpoint, history_offset = [], None, 0
        recent_for_tools = _history_with_current(raw_hist, message) or []
        if custom_profile:
            from custom_agents.capabilities import admitted_chat_tools

            allowed = admitted_chat_tools(custom_profile.get("tools") or [])
        else:
            allowed = None

        def _retrieve() -> str:
            memory_context = ""
            with span("retrieval", chat_id=chat_id or "", route="chat") as sp:
                try:
                    store = get_memory_store()
                    if len(store) > 0:
                        try:
                            key = get_openai_api_key()
                        except ValueError:
                            key = get_llm_api_key()
                        from agents.agent_state import load_state as _load_ast
                        from memory.thread_context import infer_thread_from_turns, merge_thread, thread_from_state

                        _th = merge_thread(
                            thread_from_state(_load_ast(chat_id)),
                            infer_thread_from_turns(recent_for_tools),
                        )
                        memory_context, hits = run_retrieval_pipeline(
                            store,
                            key,
                            current_message=message,
                            recent_turns=recent_for_tools,
                            task_state={
                                "route": _th.get("last_route") or "chat",
                                "goal": _th.get("last_goal") or message,
                            },
                            top_k=8,
                            include_raw_top_n=3,
                            max_memory_raw_chars=1800,
                        )
                        memory_context = (memory_context or "").strip()
                        sp.set(hits=len(hits), store_size=len(store))
                        incr("retrieval.calls")
                        observe("retrieval.hits", float(len(hits)))
                except Exception as exc:
                    sp.fail(str(exc))
            return memory_context

        def _tools():
            with span("tools", chat_id=chat_id or ""):
                return run_tools_for_turn(
                    message or "",
                    recent_turns=recent_for_tools,
                    web_search_query=ws_q or None,
                    allowed_tools=allowed,
                    provider=provider,
                    api_key=api_key,
                )

        from parallel_work import call_concurrent

        memory_context, (tool_system, tool_used) = call_concurrent(_retrieve, _tools)
        custom_sys_text = ""
        if custom_profile:
            custom_sys_text = build_agent_system_prompt(custom_profile, message or "") or ""
        from agents.agent_state import load_state as _load_ast2, structured_view
        from memory.thread_context import (
            format_thread_context,
            infer_thread_from_turns,
            merge_thread,
            thread_from_state,
        )

        ast = _load_ast2(chat_id) if chat_id else {}
        thread = merge_thread(thread_from_state(ast), infer_thread_from_turns(raw_hist))
        pack = assemble_turn_context(
            user_message=message or "",
            history=raw_hist,
            memory_context=memory_context,
            tool_system=tool_system or "",
            custom_agent_system=custom_sys_text,
            untrusted_tools=bool(ws_q),
            agent_state_text=structured_view(ast),
            thread_context_text=format_thread_context(thread),
            history_checkpoint=history_checkpoint,
            history_prefix_offset=history_offset,
            chat_id=chat_id or "",
            provider=provider,
            task_brief_chars=brief_chars_for_provider(provider),
        )
        switch_block = ""
        if chat_id:
            from agents.model_switch import consume_switch_handoff, format_handoff_system_block

            switch_block = format_handoff_system_block(consume_switch_handoff(chat_id) or {})
        note = ""
        if (coding_ctx or "").strip():
            from tools.workspace_read import coding_workspace_note

            note = coding_workspace_note(coding_ctx)
        extra = ""
        opened = _normalize_turn_file(getattr(body, "active_file", None))
        if opened or (body.coding_mode and message):
            from tools.coding_harness import harness_context

            try:
                from config import get_workspace_root

                harness_root = get_workspace_root()
            except Exception:
                harness_root = ""
            extra = harness_context(message or "", opened, harness_root or None) or ""
        off_note = ""
        try:
            from agents.supervisor import shell_off_note

            off_note = shell_off_note(message or "") or ""
        except Exception:
            off_note = ""
        sys_final = fit_chat_appends(
            (pack.system or "").strip(),
            handoff=switch_block,
            workspace_index=note,
            harness=extra,
            shell_note=off_note,
            provider=provider,
        ) or None
        try:
            observe("context.system_tokens", float(pack.stats.get("system_tokens") or 0))
            observe("context.stable_tokens", float(pack.stats.get("stable_tokens") or 0))
            observe("context.dynamic_tokens", float(pack.stats.get("dynamic_tokens") or 0))
        except Exception:
            pass
        return pack.history or None, sys_final, tool_used

    async def event_stream():
        from agents.lifecycles.stream import StreamPhase

        stream_track = {"phase": StreamPhase.CONTEXT}

        def status(phase: object, message: str = "", **extra: object) -> str:
            return _sse_status(phase, message, track=stream_track, **extra)

        def stream_halt() -> str | None:
            try:
                from agents.run_control import stop_reason

                return stop_reason(stream_run_id)
            except Exception:
                return None

        def _done_with_commit(text: str, **extra: object) -> str:
            """Commit assistant (when text) and attach server_committed meta to done SSE."""
            asst = _server_commit_assistant(chat_id, text, run_id=stream_run_id) if text else {
                "server_committed": False
            }
            if asst.get("server_committed"):
                stream_commit["assistant"] = asst.get("assistant")
                stream_commit["server_committed"] = True
                if asst.get("chat_id"):
                    stream_commit["chat_id"] = asst["chat_id"]
            payload: dict = {"done": True, "reply": text, "run_id": stream_run_id}
            payload.update(extra)
            return _sse_data(_attach_commit_fields(payload, stream_commit))

        yield _sse_data({"type": "run", "run_id": stream_run_id})
        # F09: publish durable user seq before tokens so a mid-frame disconnect
        # can reconnect with GET /chat/messages?after_seq= (fetch SSE, not EventSource).
        if stream_commit.get("server_committed") and stream_commit.get("user"):
            user_pub = _commit_meta_public(stream_commit.get("user"))
            try:
                accepted_after = int((user_pub or {}).get("seq") or 0)
            except (TypeError, ValueError):
                accepted_after = 0
            yield _sse_data(
                {
                    "type": "accepted",
                    "run_id": stream_run_id,
                    "chat_id": stream_commit.get("chat_id") or chat_id,
                    "after_seq": accepted_after,
                    "user_message": user_pub,
                    "server_committed": True,
                }
            )
        if chat_id and message and is_feedback_complaint(message):
            t_fb = time.perf_counter()
            yield status(
                "feedback_assess",
                "Reviewing this thread and the alternate model…",
            )
            reply_md = ""
            try:
                result = await asyncio.to_thread(run_feedback_assessment, chat_id, provider)
                reply_md = format_feedback_assessment_markdown(result)
                trace_log(
                    provider=provider,
                    route="feedback_assess",
                    message=message,
                    reply=reply_md[:4000],
                    success=bool(result.get("ok")),
                    error=result.get("error") if not result.get("ok") else None,
                    duration_sec=time.perf_counter() - t_fb,
                )
                schedule_post_turn_observability()
                yield f"data: {json.dumps({'delta': reply_md})}\n\n"
                yield _done_with_commit(reply_md, route="feedback_assess")
            except Exception as e:
                err = str(e)
                trace_log(
                    provider=provider,
                    route="feedback_assess",
                    message=message,
                    reply="",
                    success=False,
                    error=err,
                    duration_sec=time.perf_counter() - t_fb,
                )
                fallback = f"Sorry, feedback review failed: {err}"
                yield f"data: {json.dumps({'delta': fallback})}\n\n"
                yield _done_with_commit(fallback, route="feedback_assess", ok=False, error=err)
            finish_run(stream_run_id)
            return

        # Attachments-only: go straight to chat stream
        if not message and has_attachments:
            held = stream_halt()
            if held:
                finish_run(stream_run_id, "cancelled")
                yield _done_with_commit(held, cancelled=True)
                return
            yield status('context', 'Loading context and attachments…')
            msg = "Please summarize or answer based on the attached documents."
            hist, sys, tool_used = await asyncio.to_thread(_chat_history_and_system)
            yield status('stream', 'Streaming reply…')
            async for line in _stream_chat_reply(
                api_key,
                msg,
                attachment_paths,
                hist,
                sys,
                tool_used,
                chat_id,
                provider_=provider,
                trace_user_message_=message,
                run_id_=stream_run_id,
            ):
                if await request.is_disconnected():
                    from agents.run_control import cancel_run

                    cancel_run(stream_run_id, "client_disconnect")
                    break
                yield line
            from agents.run_control import is_cancelled as _is_cancelled

            finish_run(
                stream_run_id,
                "cancelled" if _is_cancelled(stream_run_id) else "complete",
                tool_used=tool_used,
            )
            return

        if not message:
            finish_run(stream_run_id, "cancelled")
            yield _sse_data({"done": True, "ok": False, "error": "empty message"})
            return

        from agents.admission import admit_turn_preamble

        admitted = admit_turn_preamble(
            message=message,
            chat_id=chat_id or "",
            custom_profile=custom_profile,
            api_key=api_key,
            provider=provider,
            transport="stream",
            coding_mode=bool(body.coding_mode),
            custom_agent_tools=list(custom_profile.get("tools") or []) if custom_profile else None,
            google_session_id=google_session_id or "",
            resume_task_id=(getattr(body, "resume_task_id", None) or ""),
            has_attachments=has_attachments,
        )
        if admitted.action in ("scheduled", "dialogue"):
            reply = admitted.reply or ("Scheduled." if admitted.action == "scheduled" else "")
            trace_log(
                provider=provider,
                route=admitted.route or admitted.action,
                message=message,
                reply=reply,
                success=True,
                duration_sec=0,
            )
            if admitted.action == "scheduled":
                schedule_post_turn_observability()
            _schedule_turn_writeback(chat_id, message, reply)
            asst = _server_commit_assistant(chat_id, reply, run_id=stream_run_id)
            if asst.get("server_committed"):
                stream_commit["assistant"] = asst.get("assistant")
                stream_commit["server_committed"] = True
            finish_run(stream_run_id)
            if admitted.action == "scheduled":
                deferred = admitted.deferred or {}
                yield status(
                    "supervisor_done",
                    "Prometheus → scheduled" if deferred.get("id") else "No schedule saved",
                    agent=None,
                    agents=[],
                )
            done_payload = {
                "done": True,
                "reply": reply,
                "run_id": stream_run_id,
                "route": admitted.route or admitted.action,
            }
            yield _sse_data(_attach_commit_fields(done_payload, stream_commit))
            return

        yield status('supervisor', 'Running Prometheus…')
        recent_turns = []
        if chat_id:
            try:
                recent_turns = recent_chat_turns(chat_id, 8)
            except Exception:
                recent_turns = []
        thread = {}
        try:
            from agents.agent_state import load_state
            from memory.thread_context import infer_thread_from_turns, merge_thread, thread_from_state

            thread = merge_thread(thread_from_state(load_state(chat_id)), infer_thread_from_turns(recent_turns))
        except Exception:
            thread = {}
        from agents.host_queries import run_host_query

        host = await asyncio.to_thread(run_host_query, message, recent_turns, stream_run_id)
        if host:
            clock_text, clock_tool = host
            if clock_tool and chat_id:
                append_chat_log("tool", json.dumps(clock_tool), chat_id=chat_id)
            trace_log(
                provider=provider,
                route="shell",
                message=message,
                reply=clock_text,
                success=True,
                duration_sec=0,
            )
            schedule_post_turn_observability()
            _schedule_turn_writeback(chat_id, message, clock_text)
            finish_run(stream_run_id)
            command = str((clock_tool or {}).get("input") or "date")
            yield status(
                "supervisor_done",
                "Prometheus → shell",
                agent="shell",
                agents=[],
            )
            yield _sse_data(
                {
                    "type": "agent_step",
                    "step": 1,
                    "thought": "",
                    "action": "shell",
                    "description": command,
                    "result": json.dumps({"terminal": True, "runs": (clock_tool or {}).get("runs") or []}),
                    "done": True,
                    "label": f"Running {command}",
                }
            )
            extra_done: dict = {"route": "shell"}
            if clock_tool:
                extra_done["tool_used"] = clock_tool
            yield _done_with_commit(clock_text, **extra_done)
            return
        decision = await asyncio.to_thread(
            compute_supervisor_decision,
            api_key,
            provider,
            message,
            coding_mode=bool(body.coding_mode),
            coding_project_context=coding_ctx,
            recent_turns=recent_turns,
            thread=thread,
            run_id=stream_run_id,
        )
        from agents.router import apply_supervisor_gates

        resume_agents = None
        resume_id = (getattr(body, "resume_task_id", None) or "").strip()
        if resume_id:
            from agents.tasks import get_task, resume_agents_for

            task = get_task(resume_id)
            resumed = resume_agents_for(task)
            if resumed is not None:
                resume_agents = resumed
        decision = apply_supervisor_gates(
            decision,
            tools=list(custom_profile.get("tools") or []) if custom_profile else None,
            resume_agents=resume_agents,
            coding_mode=bool(body.coding_mode),
        )
        from tools.web_search import resolve_web_search_query

        # Rebind via a new name first: assigning to ws_q in this nested
        # generator would make every ws_q reference local and crash on the
        # explicit=ws_q read (UnboundLocalError) before the first chat chunk.
        explicit_ws = (body.web_search_query or "").strip()
        ws_q = resolve_web_search_query(
            message=message or "",
            explicit=explicit_ws,
            decision=decision,
        )
        agents_plan = decision.get("agents") or []
        goal = (decision.get("goal") or message).strip()
        is_task = bool(decision.get("run_agent")) and len(agents_plan) > 0
        route_labels = {
            "desktop": "desktop agent",
            "coding": "coding agent (sandbox)",
            "shell": "shell agent (host)",
            "finance": "finance agent (yfinance)",
            "google": "Google Workspace agent (Calendar / Gmail)",
        }
        if is_task:
            if len(agents_plan) == 1:
                ag = agents_plan[0].get("agent")
                sup_msg = f"Prometheus → running {route_labels.get(ag, ag)}"
            else:
                chain = " → ".join(route_labels.get(x.get("agent"), x.get("agent")) for x in agents_plan)
                sup_msg = f"Prometheus → plan: {chain}"
            if ws_q:
                sup_msg = f"{sup_msg} (+ web search)"
            yield status(
                "supervisor_done",
                sup_msg,
                agent=agents_plan[0].get("agent") if agents_plan else None,
                agents=[
                    {"agent": x.get("agent"), "goal": (x.get("goal") or "")[:500]} for x in agents_plan
                ],
                goal=goal[:500],
                reasoning=(decision.get("reasoning") or "")[:400],
                next_steps=(decision.get("next_steps") or "")[:800],
            )
        else:
            chat_msg = (
                "Prometheus → chat (web search)"
                if decision.get("web_search") or ws_q
                else "Prometheus → chat (no agent run)"
            )
            yield status(
                "supervisor_done",
                chat_msg,
                agent=None,
                agents=[],
            )

        if not is_task:
            held = stream_halt()
            if held:
                finish_run(stream_run_id, "cancelled")
                yield _done_with_commit(held, cancelled=True)
                return
            yield status('context', 'Loading memory, tools, and history…')
            hist, sys, tool_used = await asyncio.to_thread(_chat_history_and_system)
            yield status('stream', 'Streaming reply…')
            async for line in _stream_chat_reply(
                api_key,
                message,
                attachment_paths or None,
                hist,
                sys,
                tool_used,
                chat_id,
                provider_=provider,
                trace_user_message_=message,
                run_id_=stream_run_id,
            ):
                if await request.is_disconnected():
                    from agents.run_control import cancel_run

                    cancel_run(stream_run_id, "client_disconnect")
                    break
                yield line
            from agents.run_control import is_cancelled as _is_cancelled

            finish_run(
                stream_run_id,
                "cancelled" if _is_cancelled(stream_run_id) else "complete",
                tool_used=tool_used,
            )
            return

        # Agent path: stream each step over SSE as it happens (WebSocket still gets full payload + screenshots)
        ag0 = agents_plan[0].get("agent") if agents_plan else None
        if len(agents_plan) <= 1:
            start_msg = f"Starting {route_labels.get(ag0, ag0)} — plan & steps will stream here"
        else:
            start_msg = f"Starting multi-agent plan ({len(agents_plan)} specialists) — steps stream below"
        yield status(
            "agent_start",
            start_msg,
            agent=ag0,
            agents=[x.get("agent") for x in agents_plan],
        )
        step_queue: queue.Queue = queue.Queue()

        def on_step(step, thought, action, description, result, done, screenshot_base64=None):
            _persist_agent_step(step, thought, action, description, result, done)
            step_queue.put(
                {
                    "step": step,
                    "thought": thought or "",
                    "action": action or "",
                    "description": description or "",
                    "result": result,
                    "done": done,
                    "screenshot": screenshot_base64,
                }
            )

        initial_state = {
            "message": message,
            "attachment_paths": attachment_paths,
            "chat_id": chat_id,
            "api_key": api_key,
            "provider": provider,
            "on_step": on_step,
            "web_search_query": ws_q or None,
            "google_session_id": google_session_id,
            "coding_mode": bool(body.coding_mode),
            "coding_project_context": coding_ctx,
            "active_file": _normalize_turn_file(getattr(body, "active_file", None)),
            "custom_agent_id": custom_profile["id"] if custom_profile else None,
            "custom_agent_system": build_agent_system_prompt(custom_profile, message) if custom_profile else None,
            "custom_agent_tools": list(custom_profile.get("tools") or []) if custom_profile else None,
            "resume_task_id": body.resume_task_id,
            "run_id": stream_run_id,
            "supervisor_decision": decision,
        }
        graph = _get_router_graph()
        stream_start = time.perf_counter()
        reply = ""
        route = "chat"
        tool_used = None
        file_edits: list | None = None
        graph_task: asyncio.Task | None = None

        stream_cancelled = False
        result: dict = {}
        try:
            from agents.run_control import is_cancelled, set_current_ids

            set_current_ids(run_id=stream_run_id, chat_id=chat_id or "")
            from agents.graph_checkpoint import ainvoke_with_config

            graph_task = asyncio.create_task(ainvoke_with_config(graph, initial_state))

            while True:
                if await request.is_disconnected():
                    from agents.run_control import cancel_run

                    cancel_run(stream_run_id, "client_disconnect")
                    stream_cancelled = True
                    graph_task.cancel()
                    try:
                        step_queue.put_nowait(_SENTINEL)
                    except Exception:
                        pass
                    try:
                        await graph_task
                    except (asyncio.CancelledError, Exception):
                        pass
                    break
                step_wait = asyncio.create_task(asyncio.to_thread(step_queue.get))
                done_set, _ = await asyncio.wait(
                    {step_wait, graph_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if step_wait in done_set:
                    payload = step_wait.result()
                    if payload is _SENTINEL:
                        if not graph_task.done():
                            await graph_task
                        break
                    await _emit_agent_step(
                        payload["step"],
                        payload["thought"],
                        payload["action"],
                        payload["description"],
                        payload.get("result"),
                        payload.get("done", False),
                        payload.get("screenshot"),
                    )
                    yield _sse_data(_agent_step_for_sse(payload))
                    continue

                step_wait.cancel()
                try:
                    await step_wait
                except asyncio.CancelledError:
                    pass
                if graph_task.cancelled():
                    stream_cancelled = True
                    break
                exc = graph_task.exception()
                if exc is not None:
                    try:
                        step_queue.put_nowait(_SENTINEL)
                    except Exception:
                        pass
                    raise exc
                # Graph finished: all steps are already on the queue (sentinel is only queued in finally, after this try).
                while True:
                    try:
                        payload = step_queue.get_nowait()
                    except queue.Empty:
                        break
                    if payload is _SENTINEL:
                        continue
                    await _emit_agent_step(
                        payload["step"],
                        payload["thought"],
                        payload["action"],
                        payload["description"],
                        payload.get("result"),
                        payload.get("done", False),
                        payload.get("screenshot"),
                    )
                    yield _sse_data(_agent_step_for_sse(payload))

                break

            if is_cancelled(stream_run_id):
                stream_cancelled = True
            if (
                not stream_cancelled
                and graph_task is not None
                and graph_task.done()
                and not graph_task.cancelled()
            ):
                result = graph_task.result() or {}
                reply, file_edits = _strip_workspace_edits_from_reply(result.get("reply") or "No response.")
                route = result.get("route") or "chat"
                tool_used = result.get("tool_used")
                reply = _maybe_append_goal_critic(chat_id, message, reply, tool_used)
                if route != "scheduled":
                    from agents.orchestrator_schedule import attach_schedule_offer

                    reply = attach_schedule_offer(
                        message,
                        reply,
                        chat_id=chat_id or "",
                        coding_mode=bool(body.coding_mode),
                        custom_agent_id=custom_profile["id"] if custom_profile else "",
                        custom_agent_tools=list(custom_profile.get("tools") or []) if custom_profile else None,
                        google_session_id=google_session_id or "",
                    )
                if tool_used and chat_id:
                    append_chat_log("tool", json.dumps(tool_used), chat_id=chat_id)
                extra = _trace_extra(result)
                ok = _reply_counts_as_success(reply)
                trace_log(
                    provider=provider,
                    route=route,
                    message=message,
                    reply=reply,
                    success=ok,
                    error=None if ok else "empty_or_placeholder_reply",
                    duration_sec=time.perf_counter() - stream_start,
                    extra=extra,
                )
                schedule_post_turn_observability()
                _schedule_turn_writeback(chat_id, message, reply)
            elif stream_cancelled:
                trace_log(
                    provider=provider,
                    route="chat",
                    message=message,
                    reply=reply or "",
                    success=False,
                    error="cancelled",
                    duration_sec=time.perf_counter() - stream_start,
                    extra={"cancelled": True},
                )
        except asyncio.CancelledError:
            stream_cancelled = True
            try:
                from agents.run_control import cancel_run

                cancel_run(stream_run_id, "client_disconnect")
            except Exception:
                pass
            raise
        except Exception as e:
            trace_log(
                provider=provider,
                route="chat",
                message=message,
                reply="",
                success=False,
                error=str(e),
                duration_sec=time.perf_counter() - stream_start,
                extra={"failure_class": "infrastructure"},
            )
            finish_run(stream_run_id, "error")
            raise
        finally:
            try:
                step_queue.put_nowait(_SENTINEL)
            except Exception:
                pass
            # Commit in finally so CancelledError cannot skip the durable assistant line.
            final_agent_reply = reply or ("Stopped." if stream_cancelled else "")
            if final_agent_reply or stream_cancelled:
                asst = _server_commit_assistant(
                    chat_id, final_agent_reply or "Stopped.", run_id=stream_run_id
                )
                if asst.get("server_committed"):
                    stream_commit["assistant"] = asst.get("assistant")
                    stream_commit["server_committed"] = True

        final_agent_reply = reply or ("Stopped." if stream_cancelled else "")
        if stream_cancelled:
            finish_run(stream_run_id, "cancelled")
            yield _sse_data(
                _attach_commit_fields(
                    {
                        "done": True,
                        "reply": final_agent_reply or "Stopped.",
                        "cancelled": True,
                        "run_id": stream_run_id,
                    },
                    stream_commit,
                )
            )
            return

        yield status('done', 'Agent finished')
        payload = {"done": True, "reply": reply}
        if file_edits:
            payload["file_edits"] = file_edits
        if tool_used:
            payload["tool_used"] = tool_used
        pending = result.get("pending_approvals") if isinstance(result, dict) else None
        if pending:
            payload["pending_approvals"] = pending
        if isinstance(result, dict) and result.get("run_id"):
            payload["run_id"] = result.get("run_id")
        elif stream_run_id:
            payload["run_id"] = stream_run_id
        if isinstance(result, dict) and result.get("task_id"):
            payload["task_id"] = result.get("task_id")
        finish_run(stream_run_id, tool_used=tool_used)
        yield f"data: {json.dumps(_attach_commit_fields(payload, stream_commit))}\n\n"

    async def _guarded_stream():
        try:
            async for line in event_stream():
                yield line
        except asyncio.CancelledError:
            try:
                from agents.run_control import cancel_run

                cancel_run(stream_run_id, "client_disconnect")
            except Exception:
                pass
            finish_run(stream_run_id, "cancelled")
            raise
        except Exception as exc:
            # Always finish the SSE so the UI leaves "Thinking…" instead of
            # hanging on a truncated stream when a generator step raises.
            err = str(exc) or exc.__class__.__name__
            try:
                finish_run(stream_run_id, "error")
            except Exception:
                pass
            err_reply = f"Sorry, something went wrong: {err}"
            # Prefer a durable assistant line when the user was already committed.
            if not stream_commit.get("assistant"):
                asst = _server_commit_assistant(chat_id, err_reply, run_id=stream_run_id)
                if asst.get("server_committed"):
                    stream_commit["assistant"] = asst.get("assistant")
                    stream_commit["server_committed"] = True
            yield _sse_data(
                _attach_commit_fields(
                    {
                        "done": True,
                        "ok": False,
                        "error": err,
                        "reply": err_reply,
                        "run_id": stream_run_id,
                    },
                    stream_commit,
                )
            )
        finally:
            try:
                from agents.lifecycles.run import RunStatus, parse_run_status
                from agents.run_control import get_run

                rec = get_run(stream_run_id)
                if rec and parse_run_status(rec.get("status")) == RunStatus.RUNNING:
                    finish_run(stream_run_id, "cancelled")
            except Exception:
                pass

    return StreamingResponse(
        _guarded_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --- Chat log ---

@app.get("/chat/messages/{chat_id}")
async def api_chat_messages_after_seq(chat_id: str, after_seq: int = Query(0)):
    """Replay messages with seq > after_seq (PR-09 foundation)."""
    try:
        return messages_after_seq(chat_id, after_seq=after_seq)
    except InvalidChatId as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.post("/chat/append")
def api_append_chat_log(body: AppendChatLogRequest):
    """Sync handler so file I/O + chat lock run off the event loop."""
    role = (body.role or "").strip()
    if role not in ("user", "assistant", "tool"):
        raise HTTPException(status_code=400, detail="role must be user, assistant, or tool")
    content = body.content or ""
    if len(content) > 100_000:
        raise HTTPException(status_code=400, detail="content too long")
    if body.chat_id:
        _require_chat_id(body.chat_id)
    try:
        committed = commit_chat_message(role, content, chat_id=body.chat_id, files=body.files)
        cid = str(committed.get("chat_id") or "")
    except InvalidChatId as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    out = {"chat_id": cid, "server_committed": True}
    pub = _commit_meta_public(committed)
    if pub:
        out["message"] = pub
    return out


@app.post("/voice/session")
async def api_voice_session(body: VoiceSessionRequest):
    """Ephemeral realtime token plus this chat's memory and recent turns."""
    from tools.voice_log import append_server_voice_log
    from tools.voice_session import REALTIME_URL, build_voice_context, mint_ephemeral_token

    chat_id = (body.chat_id or "").strip()
    if chat_id:
        _require_chat_id(chat_id)
    else:
        chat_id = get_current_chat_id() or ""
        if not chat_id:
            chat_id = create_new_chat()
    try:
        brief = await asyncio.to_thread(
            build_voice_context,
            chat_id,
            custom_agent_id=body.custom_agent_id,
            web_search=bool(body.web_search),
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Could not assemble voice context") from exc
    started = time.perf_counter()
    try:
        token, status, elapsed = await mint_ephemeral_token()
    except ValueError as exc:
        text = str(exc)
        status = 502
        if text.startswith("status:"):
            bits = text.split(":")
            try:
                status = int(bits[1])
            except (IndexError, ValueError):
                status = 502
        elapsed = int((time.perf_counter() - started) * 1000)
        append_server_voice_log(
            body.session_id,
            "server.token",
            {"ok": False, "status": status, "ms": elapsed, "upstream": "https://api.x.ai/v1/realtime/client_secrets"},
        )
        if "xAI_API_KEY" in text or "not set" in text or "API key" in text:
            raise HTTPException(status_code=503, detail="Add an xAI API key in Settings to use voice.") from exc
        raise HTTPException(status_code=502, detail="Could not start a voice session.") from exc
    except Exception as exc:
        elapsed = int((time.perf_counter() - started) * 1000)
        append_server_voice_log(
            body.session_id,
            "server.token",
            {"ok": False, "status": 502, "ms": elapsed, "upstream": "https://api.x.ai/v1/realtime/client_secrets"},
        )
        raise HTTPException(status_code=502, detail="Could not start a voice session.") from exc
    append_server_voice_log(
        body.session_id,
        "server.token",
        {"ok": True, "status": status, "ms": elapsed, "upstream": "https://api.x.ai/v1/realtime/client_secrets"},
    )
    brief["token"] = token
    brief["expires_in"] = 300
    brief["url"] = REALTIME_URL
    return brief


@app.post("/voice/turn")
async def api_voice_turn(body: VoiceTurnRequest):
    """Store a spoken exchange on the chat log and schedule memory write-back."""
    from tools.voice_session import record_voice_turn

    chat_id = (body.chat_id or "").strip()
    if chat_id:
        _require_chat_id(chat_id)
    try:
        saved = await asyncio.to_thread(record_voice_turn, chat_id or None, body.user_text, body.assistant_text)
    except InvalidChatId as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "chat_id": saved}


@app.post("/voice/recall")
async def api_voice_recall(body: VoiceRecallRequest):
    from tools.voice_session import recall_for_voice

    chat_id = (body.chat_id or "").strip()
    if chat_id:
        _require_chat_id(chat_id)
    text = await asyncio.to_thread(recall_for_voice, chat_id, body.query or "")
    return {"text": text}


@app.post("/voice/remember")
async def api_voice_remember(body: VoiceRememberRequest):
    from tools.voice_session import remember_spoken

    fact = (body.fact or "").strip()
    if not fact:
        raise HTTPException(status_code=400, detail="empty fact")
    text = await asyncio.to_thread(remember_spoken, fact[:500])
    return {"text": text}


@app.post("/voice/propose-action")
async def api_voice_propose_action(body: VoiceProposeActionRequest):
    """F29: stage a ProposeActionTask; sensitive kinds need full read-back."""
    from tools.voice_handoff import propose_action

    chat_id = (body.chat_id or "").strip()
    if chat_id:
        _require_chat_id(chat_id)
    return await asyncio.to_thread(
        propose_action,
        intent=body.intent or "",
        kind=body.kind or "",
        chat_id=chat_id,
        session_id=body.session_id or "",
        turn_id=body.turn_id or "",
        readback=body.readback,
        args=body.args,
        partial=bool(body.partial),
    )


@app.post("/voice/confirm-action")
async def api_voice_confirm_action(body: VoiceConfirmActionRequest):
    """F29: explicit acknowledgment before admitting a sensitive voice handoff."""
    from tools.voice_handoff import confirm_action

    pid = (body.proposal_id or "").strip()
    if not pid:
        raise HTTPException(status_code=400, detail="proposal_id required")
    return await asyncio.to_thread(
        confirm_action,
        pid,
        acknowledged=bool(body.acknowledged),
        ack_text=body.ack_text or "",
    )


@app.post("/voice/action-outcome")
async def api_voice_action_outcome(body: VoiceActionOutcomeRequest):
    """F29: attach receipt-backed outcome speech (never invent success)."""
    from tools.voice_handoff import record_outcome

    pid = (body.proposal_id or "").strip()
    if not pid:
        raise HTTPException(status_code=400, detail="proposal_id required")
    return await asyncio.to_thread(
        record_outcome,
        pid,
        status=body.status or "unknown",
        detail=body.detail or "",
        receipt=body.receipt,
    )


@app.post("/voice/barge-in")
async def api_voice_barge_in(body: VoiceBargeInRequest):
    """F29: interrupt speech without duplicating the turn log."""
    from tools.voice_handoff import barge_in

    return await asyncio.to_thread(
        barge_in,
        phase=body.phase or "",
        turn_id=body.turn_id or "",
        cancel_proposal_id=body.cancel_proposal_id or "",
    )


@app.post("/voice/reconnect")
async def api_voice_reconnect(body: VoiceReconnectRequest):
    """F29: mid-session reconnect with turn dedupe."""
    from tools.voice_handoff import reconnect_session

    return await asyncio.to_thread(
        reconnect_session,
        phase=body.phase or "",
        turn_id=body.turn_id or "",
        session_id=body.session_id or "",
    )


@app.post("/improve/promote")
async def api_improve_promote(body: ImprovePromoteRequest):
    """F30: human-only promotion of an offline harness candidate."""
    from harness.candidate_pipeline import human_promote

    cid = (body.candidate_id or "").strip()
    who = (body.approved_by or "").strip()
    if not cid or not who:
        raise HTTPException(status_code=400, detail="candidate_id and approved_by required")
    return await asyncio.to_thread(human_promote, cid, approved_by=who)


@app.post("/improve/reject")
async def api_improve_reject(body: ImproveRejectRequest):
    """F30: human rejection leaves the shared harness unchanged."""
    from harness.candidate_pipeline import human_reject

    cid = (body.candidate_id or "").strip()
    who = (body.rejected_by or "").strip()
    if not cid or not who:
        raise HTTPException(status_code=400, detail="candidate_id and rejected_by required")
    return await asyncio.to_thread(
        human_reject,
        cid,
        rejected_by=who,
        reason=body.reason or "",
    )


@app.post("/voice/log")
@app.post("/api/voice/log")
async def api_voice_log(request: Request):
    """Dev voice trace. 404 in a packaged install unless VOICE_LOG=1."""
    from tools.voice_log import accept_voice_log, voice_log_enabled

    if not voice_log_enabled():
        return Response(status_code=404)
    try:
        body = await request.json()
    except Exception:
        return Response(status_code=400)
    if not isinstance(body, dict):
        return Response(status_code=400)
    status = accept_voice_log(body.get("sessionId"), body.get("entries"))
    return Response(status_code=status)


@app.post("/chat/new")
async def api_new_chat():
    """Create a new empty chat in Ask. Returns the new chat_id."""
    from config import set_run_mode

    chat_id = create_new_chat()
    mode = set_run_mode("ask")
    return {"chat_id": chat_id, "run_mode": mode}


@app.get("/chat/list")
async def api_list_chats():
    return await asyncio.to_thread(list_chats)


@app.get("/chat/search")
async def api_search_chats(q: str = Query("", min_length=0), limit: int = 30):
    from memory.chat_search import search_chats

    return {"hits": await asyncio.to_thread(search_chats, q, limit=limit)}


class SurfaceChatRequest(BaseModel):
    chat_id: str = ""
    run_id: str = ""


class SurfaceTurnRequest(BaseModel):
    """Client-authored local turn (introduce wizard); server owns durable commit."""

    chat_id: str = ""
    user_content: str = ""
    assistant_content: str = ""
    surface: str = "surface"
    run_id: str = ""


class SearchMemoryTurnRequest(BaseModel):
    chat_id: str = ""
    query: str = ""
    run_id: str = ""
    limit: int = 30


class SideTurnRequest(BaseModel):
    """`/btw` / `/side`: model answer without starting an agent plan; server commits pair."""

    chat_id: str = ""
    message: str = ""
    command: str = "side"
    run_id: str = ""
    attachment_paths: Optional[list[str]] = None
    web_search_query: Optional[str] = None


class UndoRestoreTurnRequest(BaseModel):
    chat_id: str = ""
    checkpoint_id: str = ""
    user_content: str = "/undo"
    run_id: str = ""


@app.post("/chat/help")
async def api_chat_help(body: SurfaceChatRequest):
    from memory.surface_turns import run_help_turn

    cid = (body.chat_id or "").strip()
    if cid:
        _require_chat_id(cid)
    return await asyncio.to_thread(run_help_turn, cid or None, run_id=body.run_id or "")


@app.post("/chat/surface-turn")
async def api_surface_turn(body: SurfaceTurnRequest):
    from memory.surface_turns import commit_provided_surface_turn

    cid = (body.chat_id or "").strip()
    if cid:
        _require_chat_id(cid)
    user = (body.user_content or "").strip()
    assistant = body.assistant_content if body.assistant_content is not None else ""
    if not user and not (assistant or "").strip():
        raise HTTPException(status_code=400, detail="empty surface turn")
    return await asyncio.to_thread(
        commit_provided_surface_turn,
        cid or None,
        user_content=user,
        assistant_content=assistant,
        surface=(body.surface or "surface").strip() or "surface",
        run_id=body.run_id or "",
    )


@app.post("/chat/search-memory")
async def api_search_memory_turn(body: SearchMemoryTurnRequest):
    from memory.surface_turns import run_search_memory_turn

    cid = (body.chat_id or "").strip()
    if cid:
        _require_chat_id(cid)
    lim = int(body.limit or 30)
    lim = max(1, min(lim, 100))
    return await asyncio.to_thread(
        run_search_memory_turn,
        cid or None,
        body.query or "",
        run_id=body.run_id or "",
        limit=lim,
    )


@app.post("/chat/side")
async def api_side_turn(body: SideTurnRequest):
    """Side question: chat-only reply, then durable user+assistant commit (F09)."""
    from memory.surface_turns import run_side_turn

    cid = (body.chat_id or "").strip()
    if cid:
        _require_chat_id(cid)
    q = (body.message or "").strip()
    if not q:
        raise HTTPException(status_code=400, detail="empty side question")
    cmd = (body.command or "side").strip().lstrip("/").lower() or "side"
    if cmd not in ("btw", "side"):
        cmd = "side"
    user_line = f"/{cmd} {q}"
    # Reuse chat-only generation (no router / agent plan).
    gen = await chatbot_response(
        ChatbotResponseRequest(
            message=f"Side question (do not start an agent plan; answer only):\n{q}",
            attachment_paths=body.attachment_paths,
            web_search_query=body.web_search_query,
        )
    )
    reply = ""
    run_id = (body.run_id or "").strip()
    if isinstance(gen, dict):
        reply = gen.get("reply") or ""
        if not run_id:
            run_id = str(gen.get("run_id") or "")
    else:
        reply = str(gen or "")
    out = await asyncio.to_thread(
        run_side_turn,
        cid or None,
        user_line=user_line,
        reply=reply,
        surface=cmd,
        run_id=run_id,
    )
    if isinstance(gen, dict) and gen.get("tool_used") and isinstance(out, dict):
        out = dict(out)
        out["tool_used"] = gen["tool_used"]
    if run_id and isinstance(out, dict) and not out.get("run_id"):
        out = dict(out)
        out["run_id"] = run_id
    return out


@app.post("/chat/undo-restore")
async def api_undo_restore_turn(body: UndoRestoreTurnRequest):
    from memory.surface_turns import run_undo_restore_turn

    cid = (body.chat_id or "").strip()
    if cid:
        _require_chat_id(cid)
    checkpoint_id = (body.checkpoint_id or "").strip()
    if not checkpoint_id:
        raise HTTPException(status_code=400, detail="missing checkpoint_id")
    return await asyncio.to_thread(
        run_undo_restore_turn,
        cid or None,
        checkpoint_id=checkpoint_id,
        user_content=(body.user_content or "").strip() or "/undo",
        run_id=body.run_id or "",
    )


@app.post("/chat/compact")
async def api_compact_chat(body: SurfaceChatRequest):
    from memory.surface_turns import run_compact_turn

    cid = (body.chat_id or "").strip()
    _require_chat_id(cid)
    if not chat_exists(cid):
        raise HTTPException(status_code=404, detail="unknown chat")
    return await asyncio.to_thread(run_compact_turn, cid, run_id=body.run_id or "")


@app.get("/chat/handoff/{chat_id}")
async def api_handoff(chat_id: str):
    """Raw handoff markdown (no chat commit). Prefer POST /chat/handoff for turns."""
    from memory.chat_search import handoff_markdown
    from agents.agent_state import load_state, structured_view

    _require_chat_id(chat_id)
    extra = structured_view(load_state(chat_id))
    return {"ok": True, "markdown": handoff_markdown(chat_id, extra)}


@app.post("/chat/handoff")
async def api_handoff_turn(body: SurfaceChatRequest):
    from memory.surface_turns import run_handoff_turn

    cid = (body.chat_id or "").strip()
    _require_chat_id(cid)
    if not chat_exists(cid):
        raise HTTPException(status_code=404, detail="unknown chat")
    return await asyncio.to_thread(run_handoff_turn, cid, run_id=body.run_id or "")


class ForkChatRequest(BaseModel):
    chat_id: str
    message_index: int = 0
    label: str = ""


class MergeChatRequest(BaseModel):
    source_id: str
    target_id: str = ""


@app.post("/chat/fork")
async def api_fork_chat(body: ForkChatRequest):
    from memory.chat_log import fork_chat

    _require_chat_id(body.chat_id)
    result = fork_chat(body.chat_id, body.message_index, body.label)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error") or "fork failed")
    return result


@app.get("/chat/branches/{chat_id}")
async def api_list_branches(chat_id: str):
    from memory.chat_log import list_branches

    _require_chat_id(chat_id)
    return {"branches": list_branches(chat_id)}


@app.get("/chat/meta/{chat_id}")
async def api_chat_meta(chat_id: str):
    from memory.chat_log import get_chat_meta

    _require_chat_id(chat_id)
    meta = get_chat_meta(chat_id)
    if not meta.get("ok"):
        raise HTTPException(status_code=404, detail="unknown chat")
    return meta


@app.post("/chat/merge")
async def api_merge_chat(body: MergeChatRequest):
    from memory.chat_log import merge_branch

    _require_chat_id(body.source_id)
    result = merge_branch(body.source_id, body.target_id)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error") or "merge failed")
    return result


@app.get("/chat/recap/{chat_id}")
async def api_recap(chat_id: str):
    """Raw recap markdown (no chat commit). Prefer POST /chat/recap for turns."""
    from memory.chat_search import recap_markdown
    from agents.agent_state import load_state, structured_view

    _require_chat_id(chat_id)
    extra = structured_view(load_state(chat_id))
    return {"ok": True, "markdown": recap_markdown(chat_id, extra)}


@app.post("/chat/recap")
async def api_recap_turn(body: SurfaceChatRequest):
    from memory.surface_turns import run_recap_turn

    cid = (body.chat_id or "").strip()
    _require_chat_id(cid)
    if not chat_exists(cid):
        raise HTTPException(status_code=404, detail="unknown chat")
    return await asyncio.to_thread(run_recap_turn, cid, run_id=body.run_id or "")


class SlashRequest(BaseModel):
    command: str
    args: str = ""
    chat_id: str = ""
    run_id: str = ""
    commit: bool = True


@app.post("/chat/slash")
async def api_slash(body: SlashRequest):
    from memory.surface_turns import run_slash_turn

    cid = (body.chat_id or "").strip()
    if cid:
        _require_chat_id(cid)
    result = await asyncio.to_thread(
        run_slash_turn,
        body.command,
        body.args,
        chat_id=cid,
        run_id=body.run_id or "",
        commit=bool(body.commit),
    )
    if result.get("kind") == "unknown" and not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("error") or "unknown command")
    return result


@app.get("/workspace/slash-catalog")
async def api_slash_catalog():
    from tools.slash_commands import catalog

    return catalog()


class RewindChatRequest(BaseModel):
    chat_id: str
    keep_count: Optional[int] = None
    restore_prompt: bool = False


class UndoPromptRequest(BaseModel):
    chat_id: str
    index: Optional[int] = None
    apply: bool = True


@app.post("/chat/rewind")
async def api_rewind_chat(body: RewindChatRequest):
    from memory.chat_log import rewind_chat

    _require_chat_id(body.chat_id)
    result = rewind_chat(
        body.chat_id,
        keep_count=body.keep_count,
        restore_prompt=bool(body.restore_prompt),
    )
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error") or "rewind failed")
    return result


@app.post("/chat/undo-prompt")
async def api_undo_prompt(body: UndoPromptRequest):
    from memory.chat_log import undo_to_prompt

    _require_chat_id(body.chat_id)
    result = undo_to_prompt(body.chat_id, body.index, apply=body.apply)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error") or "undo failed")
    return result


class WebhookCreateRequest(BaseModel):
    chat_id: str = ""
    prompt: str


@app.post("/automation/webhooks")
async def api_create_webhook(body: WebhookCreateRequest):
    from tools.product_asks import create_webhook

    if body.chat_id:
        _require_chat_id(body.chat_id)
    return create_webhook(body.chat_id, body.prompt)


@app.post("/automation/webhooks/{token}")
async def api_accept_webhook(token: str, request: Request, note: str = ""):
    from tools.product_asks import accept_webhook

    if not (note or "").strip():
        note = (await request.body()).decode("utf-8", errors="replace").strip()[:500]
    result = accept_webhook(token, note)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("error") or "unknown webhook")
    return result


class IssueQueueRequest(BaseModel):
    items: list[str]


@app.post("/automation/queue")
async def api_enqueue_issues(body: IssueQueueRequest):
    from tools.product_asks import enqueue_issues

    return enqueue_issues(body.items)


@app.get("/automation/queue")
async def api_list_issue_queue():
    from tools.product_asks import list_issue_queue

    return {"items": list_issue_queue()}


class A2ATaskRequest(BaseModel):
    message: str
    chat_id: str = ""


@app.post("/a2a")
async def api_a2a_rpc(body: dict):
    """Shared agent-to-agent methods: message/send and tasks/get."""
    from tools.product_asks import handle_a2a_rpc

    return handle_a2a_rpc(body)


@app.post("/a2a/tasks")
async def api_a2a_task(body: A2ATaskRequest):
    """Another agent can hand Prometheus a task. The reply is stored on the task."""
    from tools.product_asks import submit_a2a_task

    if body.chat_id:
        _require_chat_id(body.chat_id)
    result = submit_a2a_task(body.message, body.chat_id)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error") or "empty task")
    return result


@app.get("/a2a/tasks/{task_id}")
async def api_a2a_task_status(task_id: str):
    from tools.product_asks import get_a2a_task

    result = get_a2a_task(task_id)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("error") or "unknown task")
    return result


def _remote_page_response(request: Request, page: str, status: int = 200) -> HTMLResponse:
    from auth.local_token import REMOTE_COOKIE, verify_token

    response = HTMLResponse(page, status_code=status)
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    token = (request.query_params.get("token") or request.cookies.get(REMOTE_COOKIE) or "").strip()
    if verify_token(token):
        response.set_cookie(
            REMOTE_COOKIE,
            token,
            max_age=12 * 60 * 60,
            httponly=True,
            samesite="lax",
            path="/remote",
        )
    return response


@app.get("/remote")
async def api_remote_page(request: Request, chat: str = ""):
    from tools.product_asks import remote_page_html

    return _remote_page_response(request, remote_page_html(chat))


class RemoteSendRequest(BaseModel):
    message: str = ""


@app.post("/remote/send")
async def api_remote_send(request: Request, message: str = Form(""), chat: str = Form(""), view: str = Form("")):
    from tools.product_asks import queue_remote_message, remote_page_html

    result = queue_remote_message(message, chat)
    if view == "page":
        cid = str(result.get("chat_id") or chat or "")
        notice = "Sent. Waiting for the desktop session to answer." if result.get("ok") else (
            result.get("error") or "empty message"
        )
        return _remote_page_response(
            request,
            remote_page_html(cid, notice),
            status=200 if result.get("ok") else 400,
        )
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error") or "empty message")
    return result


class ProfileRequest(BaseModel):
    name: str


@app.post("/profiles")
async def api_save_profile(body: ProfileRequest):
    from tools.remaining import save_profile

    return save_profile(body.name)


@app.post("/profiles/switch")
async def api_switch_profile(body: ProfileRequest):
    from tools.remaining import switch_profile

    result = switch_profile(body.name)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("error") or "unknown profile")
    return result


class HunkRequest(BaseModel):
    path: str
    hunk_id: str = ""
    diff: str = ""


@app.post("/workspace/hunks")
async def api_stage_hunks(body: HunkRequest):
    from tools.remaining import stage_hunks

    return {"hunks": stage_hunks(body.path, body.diff)}


@app.post("/workspace/hunks/approve")
async def api_approve_hunk(body: HunkRequest):
    from tools.remaining import approve_hunk

    return approve_hunk(body.path, body.hunk_id)


class McpApproveRequest(BaseModel):
    server: str
    tool: str


@app.post("/mcp/approve")
async def api_approve_mcp(body: McpApproveRequest):
    from tools.remaining import approve_mcp_tool

    return approve_mcp_tool(body.server, body.tool)


class PluginWriteRequest(BaseModel):
    name: str = ""
    description: str = ""
    transport: str = "http"
    url: str = ""
    command: str = ""
    args: list[str] = []
    token: str = ""
    enabled: bool | None = None
    visibility: str = "personal"


class PluginCallRequest(BaseModel):
    tool: str
    arguments: dict = {}


def _plugin_error(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc) or "Could not save that plugin.")


@app.get("/plugins")
async def api_list_plugins():
    from plugins.catalog import load_catalog
    from plugins.store import list_plugins
    from tools.remaining import approved_mcp_tools

    plugins = list_plugins()
    for row in plugins:
        row["approved"] = approved_mcp_tools(row["id"])
    return {"catalog": load_catalog(), "plugins": plugins, "store_open": False}


@app.post("/plugins")
async def api_create_plugin(body: PluginWriteRequest):
    from plugins.store import create_plugin

    try:
        return create_plugin(body.model_dump())
    except ValueError as exc:
        raise _plugin_error(exc) from exc


@app.post("/plugins/mcp")
async def api_add_mcp(body: PluginWriteRequest):
    from plugins.store import add_mcp_server

    try:
        return add_mcp_server(
            body.name,
            body.url,
            command=body.command,
            args=body.args,
            token=body.token,
            description=body.description,
        )
    except ValueError as exc:
        raise _plugin_error(exc) from exc


@app.post("/plugins/archive")
async def api_upload_plugin_archive(file: UploadFile = File(...)):
    from plugins.store import _MAX_ARCHIVE, install_archive

    blob = await file.read(_MAX_ARCHIVE + 1)
    if len(blob) > _MAX_ARCHIVE:
        raise _plugin_error(ValueError("The archive is too large."))
    try:
        return install_archive(blob)
    except ValueError as exc:
        raise _plugin_error(exc) from exc


@app.post("/plugins/catalog/{connector_id}/install")
async def api_install_catalog_connector(connector_id: str):
    from plugins.store import install_catalog_connector

    try:
        return install_catalog_connector(connector_id)
    except ValueError as exc:
        raise _plugin_error(exc) from exc


@app.post("/plugins/{plugin_id}/publish")
async def api_publish_plugin(plugin_id: str):
    from plugins.store import publish_to_store

    try:
        return publish_to_store(plugin_id)
    except ValueError as exc:
        raise _plugin_error(exc) from exc


@app.patch("/plugins/{plugin_id}")
async def api_update_plugin(plugin_id: str, body: PluginWriteRequest):
    from plugins.store import update_plugin

    fields = body.model_dump(exclude_unset=True)
    try:
        return update_plugin(plugin_id, fields)
    except ValueError as exc:
        raise _plugin_error(exc) from exc


@app.delete("/plugins/{plugin_id}")
async def api_delete_plugin(plugin_id: str):
    from plugins.store import delete_plugin

    try:
        return delete_plugin(plugin_id)
    except ValueError as exc:
        raise _plugin_error(exc) from exc


@app.post("/plugins/{plugin_id}/tools")
async def api_plugin_tools(plugin_id: str):
    from plugins.mcp_client import list_tools
    from plugins.store import enabled_mcp_target

    target = enabled_mcp_target(plugin_id)
    if not target:
        raise HTTPException(status_code=400, detail="Enable the plugin before checking its tools.")
    try:
        found = list_tools(target)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc) or "The MCP server did not answer.") from exc
    from plugins.store import remember_tools

    remember_tools(plugin_id, found.get("tools") or [])
    return found


@app.post("/plugins/{plugin_id}/call")
async def api_plugin_call(plugin_id: str, body: PluginCallRequest):
    from agents.execution_policy import mcp_call_block
    from tools.remaining import call_mcp_tool

    blocked = mcp_call_block()
    if blocked:
        return blocked
    return call_mcp_tool(".", plugin_id, body.tool, body.arguments)


class PersonalProfileRequest(BaseModel):
    name: str = ""
    email: str = ""
    phone: str = ""
    timezone: str = ""
    about: str = ""


class PersonalLoginRequest(BaseModel):
    id: str = ""
    channel: str = ""
    username: str = ""
    password: str = ""
    label: str = ""
    instance: str = ""
    community: str = ""


class PersonalPostRequest(BaseModel):
    text: str = ""
    accounts: list[str] = []
    post_at: str = ""
    media_id: str = ""


def _personal_error(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc) or "Could not save that.")


@app.get("/personal")
async def api_personal():
    from personal.service import snapshot

    return snapshot()


@app.put("/personal/profile")
async def api_personal_profile(body: PersonalProfileRequest):
    from personal.service import save_profile

    try:
        return save_profile(body.model_dump())
    except ValueError as exc:
        raise _personal_error(exc) from exc


@app.post("/personal/logins")
async def api_personal_login(body: PersonalLoginRequest):
    from personal.service import save_account

    try:
        return save_account(body.model_dump())
    except ValueError as exc:
        raise _personal_error(exc) from exc


@app.delete("/personal/logins/{account_id}")
async def api_personal_login_delete(account_id: str):
    from personal.service import remove_account

    try:
        return remove_account(account_id)
    except ValueError as exc:
        raise _personal_error(exc) from exc


@app.post("/personal/media")
async def api_personal_media(file: UploadFile = File(...)):
    from personal.service import store_media

    blob = await file.read(8_000_001)
    try:
        return store_media(blob, file.filename or "")
    except ValueError as exc:
        raise _personal_error(exc) from exc


@app.post("/personal/posts")
async def api_personal_post(body: PersonalPostRequest):
    from personal.service import publish

    try:
        return publish(body.model_dump())
    except ValueError as exc:
        raise _personal_error(exc) from exc


class HandoffApplyRequest(BaseModel):
    files: dict[str, str]


@app.post("/handoff/apply")
async def api_apply_handoff(body: HandoffApplyRequest):
    from config import get_workspace_root
    from tools.remaining import apply_handoff

    root = get_workspace_root()
    if not root:
        raise HTTPException(status_code=400, detail="No workspace is linked.")
    return apply_handoff(root, body.files)


class GitHandoffRequest(BaseModel):
    remote: str
    branch: str = "prometheus/handoff"


@app.post("/handoff/push")
async def api_push_handoff(body: GitHandoffRequest):
    from config import get_workspace_root
    from tools.remaining import push_handoff_branch

    root = get_workspace_root()
    if not root:
        raise HTTPException(status_code=400, detail="No workspace is linked.")
    result = push_handoff_branch(root, body.remote, body.branch)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error") or "push failed")
    return result


@app.post("/handoff/pull")
async def api_pull_handoff(body: GitHandoffRequest):
    from config import get_workspace_root
    from tools.remaining import pull_handoff_branch

    root = get_workspace_root()
    if not root:
        raise HTTPException(status_code=400, detail="No workspace is linked.")
    result = pull_handoff_branch(root, body.remote, body.branch)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error") or "pull failed")
    return result


class ReviewRequest(BaseModel):
    host: str
    repo: str
    change: str
    body: str


@app.post("/review")
async def api_post_review(body: ReviewRequest):
    from tools.product_wave2 import post_review

    return post_review(body.host, body.repo, body.change, body.body)


class ShellSessionRequest(BaseModel):
    command: str = ""
    cols: int = 80
    rows: int = 24
    data: str = ""
    after: int = 0


@app.post("/shell/session")
async def api_start_shell_session(body: ShellSessionRequest = ShellSessionRequest()):
    from tools.shell_runner import start_shell_session

    result = await asyncio.to_thread(start_shell_session, cols=int(body.cols or 80), rows=int(body.rows or 24))
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error") or "shell session failed")
    return result


@app.post("/shell/session/{session_id}")
async def api_write_shell_session(session_id: str, body: ShellSessionRequest):
    from tools.shell_runner import write_shell_session

    result = await asyncio.to_thread(write_shell_session, session_id, body.command)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error") or "shell write failed")
    return result


@app.post("/shell/session/{session_id}/raw")
async def api_write_shell_session_raw(session_id: str, body: ShellSessionRequest):
    from tools.shell_runner import write_shell_session_raw

    result = await asyncio.to_thread(write_shell_session_raw, session_id, body.data or body.command)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error") or "shell write failed")
    return result


@app.get("/shell/session/{session_id}/poll")
async def api_poll_shell_session(session_id: str, after: int = 0):
    from tools.shell_runner import poll_shell_session

    result = await asyncio.to_thread(poll_shell_session, session_id, after)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("error") or "unknown shell session")
    return result


@app.post("/shell/session/{session_id}/resize")
async def api_resize_shell_session(session_id: str, body: ShellSessionRequest):
    from tools.shell_runner import resize_shell_session

    result = await asyncio.to_thread(resize_shell_session, session_id, body.cols, body.rows)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("error") or "unknown shell session")
    return result


@app.delete("/shell/session/{session_id}")
async def api_stop_shell_session(session_id: str):
    from tools.shell_runner import stop_shell_session

    result = await asyncio.to_thread(stop_shell_session, session_id)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("error") or "unknown shell session")
    return result


class ReactionRequest(BaseModel):
    chat_id: str = ""
    vote: str
    excerpt: str = ""
    message_id: str = ""


@app.post("/chat/reaction")
async def api_reaction(body: ReactionRequest):
    from memory.reactions import add_reaction

    return add_reaction(body.chat_id, body.vote, body.excerpt, body.message_id)


@app.get("/chat/reactions")
async def api_list_reactions(chat_id: str = ""):
    from memory.reactions import votes_for_chat

    return {"ok": True, "votes": votes_for_chat(chat_id)}


@app.get("/bookmarks")
async def api_list_bookmarks():
    from memory.bookmarks import list_bookmarks

    return {"bookmarks": list_bookmarks()}


class BookmarkAddRequest(BaseModel):
    chat_id: str = ""
    content: str
    title: str = ""


@app.post("/bookmarks")
async def api_add_bookmark(body: BookmarkAddRequest):
    from memory.bookmarks import add_bookmark

    return add_bookmark(body.chat_id, body.content, body.title)


@app.delete("/bookmarks/{bookmark_id}")
async def api_delete_bookmark(bookmark_id: str):
    from memory.bookmarks import remove_bookmark

    ok = remove_bookmark(bookmark_id)
    if not ok:
        raise HTTPException(status_code=404, detail="unknown bookmark")
    return {"ok": True}


class CanvasWriteRequest(BaseModel):
    title: str = "Canvas"
    kind: str = "html"
    body: str = ""
    chat_id: str = ""
    canvas_id: str = ""


class CanvasUpdateRequest(BaseModel):
    title: Optional[str] = None
    kind: Optional[str] = None
    body: Optional[str] = None


@app.get("/canvases")
async def api_list_canvases(chat_id: str = "", limit: int = 40):
    from tools.canvas_store import list_canvases

    return await asyncio.to_thread(list_canvases, chat_id=chat_id, limit=limit)


@app.post("/canvases")
async def api_create_canvas(body: CanvasWriteRequest):
    from tools.canvas_store import create_canvas, write_canvas_from_agent

    if body.canvas_id:
        result = await asyncio.to_thread(
            write_canvas_from_agent,
            title=body.title,
            body=body.body,
            kind=body.kind,
            chat_id=body.chat_id,
            canvas_id=body.canvas_id,
        )
    else:
        result = await asyncio.to_thread(
            create_canvas,
            title=body.title,
            kind=body.kind,
            body=body.body,
            chat_id=body.chat_id,
            source="user",
        )
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error") or "canvas failed")
    return result


@app.get("/canvases/{canvas_id}")
async def api_get_canvas(canvas_id: str):
    from tools.canvas_store import get_canvas

    result = await asyncio.to_thread(get_canvas, canvas_id)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("error") or "not found")
    return result


@app.patch("/canvases/{canvas_id}")
async def api_patch_canvas(canvas_id: str, body: CanvasUpdateRequest):
    from tools.canvas_store import update_canvas

    result = await asyncio.to_thread(
        update_canvas,
        canvas_id,
        title=body.title,
        kind=body.kind,
        body=body.body,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("error") or "not found")
    return result


@app.delete("/canvases/{canvas_id}")
async def api_delete_canvas(canvas_id: str):
    from tools.canvas_store import delete_canvas

    result = await asyncio.to_thread(delete_canvas, canvas_id)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("error") or "not found")
    return result


@app.post("/canvases/{canvas_id}/share")
async def api_share_canvas(canvas_id: str):
    from tools.canvas_store import mint_share_token

    result = await asyncio.to_thread(mint_share_token, canvas_id)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("error") or "not found")
    return result


@app.delete("/canvases/{canvas_id}/share")
async def api_revoke_canvas_share(canvas_id: str):
    from tools.canvas_store import revoke_share_token

    result = await asyncio.to_thread(revoke_share_token, canvas_id)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("error") or "not found")
    return result


@app.get("/canvas/share/{token}")
async def api_canvas_share_page(token: str):
    """Read-only HTML for a share token. No API bearer required (opaque token is the gate)."""
    from tools.canvas_store import share_page_html

    status, media, body = await asyncio.to_thread(share_page_html, token)
    return HTMLResponse(content=body, status_code=status, media_type=media)


@app.get("/observability/usage/history")
async def api_usage_history(range: str = "week"):
    """Daily, weekly, monthly, and longer usage totals for the Usage page."""
    from observability.usage_daily import UsageRangeError, usage_report

    window = range
    try:
        return await asyncio.to_thread(usage_report, window)
    except UsageRangeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/observability/usage")
async def api_usage():
    traces = list_traces(limit=80)
    tin = sum(int(t.get("token_input") or 0) for t in traces)
    tout = sum(int(t.get("token_output") or 0) for t in traces)
    last = traces[-1] if traces else {}
    return {
        "window": "last_80_traces",
        "recent_runs": len(traces),
        "token_input": tin,
        "token_output": tout,
        "last": {
            "route": last.get("route"),
            "token_input": last.get("token_input"),
            "token_output": last.get("token_output"),
            "duration_sec": last.get("duration_sec"),
        },
    }


@app.post("/chat/set-current")
async def api_set_current_chat(body: SetCurrentChatRequest):
    try:
        set_current_chat(body.chat_id)
    except InvalidChatId as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {}


@app.get("/chat/current-id")
async def api_get_current_chat_id():
    return {"chat_id": get_current_chat_id()}


@app.get("/chat/read/{chat_id}")
async def api_read_chat_log(chat_id: str):
    try:
        return await asyncio.to_thread(read_chat_log, chat_id)
    except InvalidChatId as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/chat/{chat_id}")
async def api_delete_chat(chat_id: str):
    """Delete a chat by id. Returns ok and deleted=true if the chat was removed."""
    try:
        deleted = delete_chat(chat_id)
    except InvalidChatId as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="unknown chat")
    return {"ok": True, "deleted": deleted}


# --- Memory: vector retrieval and ingest ---
class IngestChatRequest(BaseModel):
    chat_id: str


class UserIdentity(BaseModel):
    name: str | None = None
    pronouns: str | None = None
    languages: str | None = None


class UserDemographics(BaseModel):
    age_range: str | None = None
    gender: str | None = None
    timezone: str | None = None
    location: str | None = None


class UserPersonality(BaseModel):
    communication: str | None = None
    learning_style: str | None = None
    risk_tolerance: str | None = None


class UserPreferences(BaseModel):
    tools_stack: str | None = None
    editor_environment: str | None = None
    code_style: str | None = None
    docs_comments: str | None = None


class UserGoals(BaseModel):
    current_projects: str | None = None
    standing_goals: str | None = None


class UserBoundaries(BaseModel):
    topics_avoid: str | None = None
    accessibility_needs: str | None = None


class UserProfilePayload(BaseModel):
    identity: UserIdentity
    demographics: UserDemographics
    personality: UserPersonality
    preferences: UserPreferences
    goals: UserGoals
    boundaries: UserBoundaries
    appendix_notes: list[str] = Field(default_factory=list)


@app.post("/memory/ingest")
async def api_memory_ingest(body: IngestChatRequest):
    """Ingest a chat's history into the vector store for retrieval."""
    from observability.rate_limit import allow as rate_allow

    if not rate_allow("memory.ingest", limit=4, window_sec=20.0):
        raise HTTPException(status_code=429, detail="Memory ingest is rate-limited.")
    _require_chat_id(body.chat_id)
    if not chat_exists(body.chat_id):
        raise HTTPException(status_code=404, detail="unknown chat")
    try:
        api_key = get_openai_api_key()
    except Exception:
        try:
            api_key = get_llm_api_key()
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
    store = get_memory_store()
    n = ingest_chat(store, api_key, body.chat_id)
    return {"ok": True, "chunks_added": n, "store_size": len(store)}


@app.get("/memory/status")
async def api_memory_status():
    """Episodic store size, fact count, and context token budgets."""
    from config import get_context_budgets
    from memory.dreaming import status as dreaming_status
    from memory.facts import fact_count

    store = get_memory_store()
    facts = fact_count()
    return {
        "episodic_chunks": max(0, len(store) - facts),
        "facts": facts,
        "budgets": get_context_budgets(),
        "persistent": True,
        "hybrid_search": True,
        "writeback": True,
        "projection": "pca",
        "dreaming": dreaming_status(),
    }


@app.get("/memory/dream")
async def api_dream_status():
    from memory.dreaming import status as dreaming_status

    return dreaming_status()


@app.post("/memory/dream")
async def api_run_dream(force: bool = Query(True)):
    """Run the nightly memory pass now. Force ignores the enabled toggle's schedule only when True."""
    from memory.dreaming import run_dream

    return await asyncio.to_thread(run_dream, force=bool(force))


@app.post("/memory/dream/revert")
async def api_revert_dream():
    from memory.dreaming import revert_last_dream

    return await asyncio.to_thread(revert_last_dream)


@app.get("/memory/map")
async def api_memory_map():
    """2D PCA coordinates of embedded memories plus Unified Ontology graph."""

    def _build_map() -> dict[str, Any]:
        store = get_memory_store()
        payload = store.embedding_map()
        try:
            from ontology.memory_graph import ontology_store_for_memory

            ont = ontology_store_for_memory(store)
            unproj = [
                {
                    "id": c.chunk_id,
                    "label": (c.summary or c.content or "")[:80],
                    "text": (c.content or "")[:500],
                    "source_type": c.source_type,
                    "key": (c.metadata or {}).get("key") or "",
                }
                for c in getattr(store, "_plain", ())
            ]
            payload["ontology"] = (
                ont.graph_payload(include_superseded=True, unprojected_facts=unproj)
                if ont is not None
                else {"entities": [], "claims": [], "edges": [], "unprojected_facts": unproj}
            )
        except Exception:
            payload["ontology"] = {"entities": [], "claims": [], "edges": [], "unprojected_facts": []}
        return payload

    return await asyncio.to_thread(_build_map)


@app.get("/memory/ontology")
async def api_memory_ontology(include_superseded: bool = True):
    """Direct inspection of the Unified Ontology entity & bi-temporal claim graph."""

    def _build_ontology() -> dict[str, Any]:
        from ontology.memory_graph import ontology_store_for_memory

        store = get_memory_store()
        ont = ontology_store_for_memory(store)
        unproj = [
            {
                "id": c.chunk_id,
                "label": (c.summary or c.content or "")[:80],
                "text": (c.content or "")[:500],
                "source_type": c.source_type,
                "key": (c.metadata or {}).get("key") or "",
            }
            for c in getattr(store, "_plain", ())
        ]
        if ont is None:
            return {"ok": True, "entities": [], "claims": [], "edges": [], "unprojected_facts": unproj}
        data = ont.graph_payload(include_superseded=bool(include_superseded), unprojected_facts=unproj)
        data["ok"] = True
        return data

    return await asyncio.to_thread(_build_ontology)


@app.get("/memory/user-profile")
async def api_get_user_profile():
    """Structured profile (JSON on disk under `memory/user_profile.json`)."""
    return read_user_profile()


@app.put("/memory/user-profile")
async def api_put_user_profile(body: UserProfilePayload):
    """Replace profile on disk (validated shape)."""
    write_user_profile(body.model_dump(mode="json"))
    return {"ok": True}


# --- Storage ---
@app.get("/storage/chats-path")
async def api_get_chats_storage_path():
    return {"path": get_chats_storage_path()}


@app.post("/storage/chats-path")
async def api_set_chats_storage_path(body: SetStoragePathRequest):
    try:
        resolved = set_chats_storage_path(body.path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "path": resolved}


# --- Settings: LLM model / provider ---
def _model_settings_payload() -> dict:
    from agents.models.effort import capabilities
    from config import get_model_generation

    provider = get_llm_provider()
    generation = get_model_generation(provider)
    return {
        "provider": provider,
        "local_model_id": get_local_model_id() or None,
        "effort": generation.get("effort") or "",
        "fast": bool(generation.get("fast")),
        "capabilities": capabilities(),
    }


@app.get("/settings/model")
async def api_get_model():
    """Return current LLM provider, local model id, and effort/fast options."""
    return _model_settings_payload()


@app.post("/settings/model")
async def api_set_model(body: SetModelRequest):
    """Set LLM provider, and optionally thinking effort or fast mode."""
    from config import set_model_generation

    p = (body.provider or "").strip().lower()
    if p.startswith("local:"):
        body.local_model_id = p.split(":", 1)[1]
        p = "local"
    if p:
        set_llm_provider(p)
    provider = get_llm_provider()
    if p == "local" and (body.local_model_id or "").strip():
        mid = body.local_model_id.strip()
        set_local_model_id(mid)
        from agents.local_endpoint import EXTERNAL_MODEL_ID
        from agents.local_models import connect_endpoint, is_installed, load_model
        from config import get_local_endpoint, get_local_endpoint_model

        if mid == EXTERNAL_MODEL_ID:
            ep = get_local_endpoint()
            if ep:
                try:
                    await asyncio.to_thread(
                        connect_endpoint,
                        ep,
                        model=get_local_endpoint_model() or None,
                    )
                except (ValueError, RuntimeError) as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
        elif is_installed(mid):
            await asyncio.to_thread(load_model, mid)
    if body.effort is not None or body.fast is not None:
        set_model_generation(provider, effort=body.effort, fast=body.fast)
    return _model_settings_payload()


@app.post("/settings/model/switch")
async def api_switch_model(body: SwitchModelRequest):
    """Mid-conversation switch: block while a tool/edit run is live; hand off text+artifacts.

    Does not transfer KV across providers. Returns a handoff pack the next turn can use.
    """
    from agents.model_switch import switch_provider

    result = await asyncio.to_thread(
        switch_provider,
        body.provider,
        chat_id=(body.chat_id or "").strip(),
        run_id=(body.run_id or None),
        local_model_id=body.local_model_id,
        force=bool(body.force),
    )
    if not result.get("ok"):
        status = 409 if result.get("blocked") else 400
        raise HTTPException(status_code=status, detail=result.get("error") or "switch failed")
    return {**result, "settings": _model_settings_payload()}


@app.get("/settings/hardware")
async def api_hardware():
    from agents.local_models import public_status

    return await asyncio.to_thread(public_status)


@app.get("/settings/local-models")
async def api_local_models():
    from agents.local_models import public_status

    return await asyncio.to_thread(public_status)


@app.get("/settings/local-models/status")
async def api_local_models_status():
    from agents.local_models import job_status, loaded_model_id

    return {**job_status(), "loaded_model_id": loaded_model_id()}


@app.post("/settings/local-models/download")
async def api_local_models_download(body: LocalModelRequest):
    from agents.local_models import download_model

    return await asyncio.to_thread(download_model, body.model_id)


@app.post("/settings/local-models/cancel")
async def api_local_models_cancel():
    from agents.local_models import cancel_download

    return await asyncio.to_thread(cancel_download)


@app.post("/settings/local-models/delete")
async def api_local_models_delete(body: LocalModelRequest):
    from agents.local_models import delete_model
    from agents.models.local_client import refresh_chat_model_label

    result = await asyncio.to_thread(delete_model, body.model_id)
    if get_local_model_id() == (body.model_id or "").strip():
        set_local_model_id("")
        if get_llm_provider() == "local":
            set_llm_provider("openai")
        try:
            refresh_chat_model_label()
        except Exception:
            pass
    return result


@app.post("/settings/local-models/endpoint/probe")
async def api_local_endpoint_probe(body: LocalEndpointRequest):
    from agents.local_endpoint import probe_endpoint

    try:
        return await asyncio.to_thread(
            probe_endpoint,
            body.endpoint,
            model=(body.model or None),
        )
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/settings/local-models/endpoint")
async def api_local_endpoint_connect(body: LocalEndpointRequest):
    from agents.local_models import connect_endpoint
    from agents.models.local_client import refresh_chat_model_label

    try:
        result = await asyncio.to_thread(
            connect_endpoint,
            body.endpoint,
            model=(body.model or None),
        )
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        refresh_chat_model_label()
    except Exception:
        pass
    return result


@app.post("/settings/local-models/endpoint/clear")
async def api_local_endpoint_clear():
    from agents.local_models import clear_endpoint

    return await asyncio.to_thread(clear_endpoint)


class LocalAcceleratorRequest(BaseModel):
    backend: str = "auto"


@app.post("/settings/local-models/accelerator")
async def api_local_models_accelerator(body: LocalAcceleratorRequest):
    """Pin where local models run (or "auto"). A loaded model is reloaded there."""
    from agents.accelerators import set_override
    from agents.local_models import load_model, loaded_model_id, public_status

    try:
        choice = await asyncio.to_thread(set_override, body.backend)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    reload_error = ""
    mid = loaded_model_id()
    if mid:
        try:
            await asyncio.to_thread(load_model, mid)
        except Exception as exc:  # noqa: BLE001 - shown in Settings
            reload_error = str(exc)[:600]
    status = await asyncio.to_thread(public_status)
    return {"ok": True, "backend": choice, "reload_error": reload_error, "status": status}


@app.post("/settings/local-models/load")
async def api_local_models_load(body: LocalModelRequest):
    from agents.local_models import load_model
    from agents.models.local_client import refresh_chat_model_label

    result = await asyncio.to_thread(load_model, body.model_id)
    set_local_model_id(body.model_id)
    set_llm_provider("local")
    refresh_chat_model_label()
    return result


def _chats_encrypted_now() -> bool:
    try:
        from memory.chat_log import _chats_encrypted

        return bool(_chats_encrypted())
    except Exception:
        return False


def _debug_enabled_now() -> bool:
    try:
        from config import get_debug_enabled

        return bool(get_debug_enabled())
    except Exception:
        return False


def _shell_enabled_now() -> bool:
    try:
        from tools.shell_runner import is_shell_enabled

        return bool(is_shell_enabled())
    except Exception:
        return False


def _capability_gateway_now() -> bool:
    try:
        from config import capability_gateway_enabled

        return bool(capability_gateway_enabled())
    except Exception:
        return True


@app.get("/settings/runtime")
async def api_get_runtime():
    hw = {}
    try:
        from agents.hardware import hardware_snapshot

        hw = hardware_snapshot()
    except Exception:
        hw = {}
    budget: dict = {}
    try:
        from agents.hardware import public_inference_budget

        loaded = public_inference_budget()
        if isinstance(loaded, dict):
            budget = loaded
    except Exception:
        budget = {}
    from agents.lifecycles.mode import autonomy_authorization_table

    return {
        "provider": get_llm_provider(),
        "local_model_id": get_local_model_id() or "",
        "autonomy": get_autonomy_level(),
        "autonomy_table": autonomy_authorization_table(),
        "desktop_armed": is_desktop_armed(),
        "packaged": is_packaged(),
        "keys": api_keys_status(),
        "hardware": hw,
        "inference_budget": budget,
        "run_mode": get_run_mode(),
        "assistance_mode": get_assistance_mode(),
        "spend": get_spend_limits(),
        "quiet_hours": get_quiet_hours(),
        "dreaming": get_dreaming_settings(),
        "composer_predictions": get_composer_predictions(),
        "quiet_progress": get_quiet_progress(),
        "chats_encrypted": _chats_encrypted_now(),
        "shell_enabled": _shell_enabled_now(),
        "capability_gateway": _capability_gateway_now(),
        "debug_enabled": _debug_enabled_now(),
        "settings_repair": get_settings_repair(),
        "learning": _runtime_learning_snapshot(),
    }


class SetRunModeRequest(BaseModel):
    run_mode: str


class SetAssistanceModeRequest(BaseModel):
    assistance_mode: str
    owner_id: Optional[str] = None
    scope_id: Optional[str] = None


class LearningEnrollRequest(BaseModel):
    owner_id: Optional[str] = None
    scope_id: Optional[str] = None
    capture_categories: Optional[list[str]] = None


class LearningOwnerRequest(BaseModel):
    owner_id: Optional[str] = None
    scope_id: Optional[str] = None


class SetSpendRequest(BaseModel):
    max_tokens_per_run: Optional[int] = None
    warn_tokens: Optional[int] = None


def _runtime_learning_snapshot() -> dict:
    try:
        from learning.ui_surface import runtime_learning_snapshot

        return runtime_learning_snapshot()
    except Exception as exc:
        return {
            "assistance_mode": "do",
            "enrolled": False,
            "claims_allowed": False,
            "error": str(exc),
        }


class SetQuietHoursRequest(BaseModel):
    enabled: Optional[bool] = None
    start: Optional[str] = None
    end: Optional[str] = None
    timezone: Optional[str] = None


class SetDreamingRequest(BaseModel):
    enabled: Optional[bool] = None
    cloud_consent: Optional[bool] = None
    hour_local: Optional[int] = None
    lookback_hours: Optional[int] = None
    max_chats: Optional[int] = None
    max_turns_per_chat: Optional[int] = None


class SetComposerPredictionsRequest(BaseModel):
    enabled: Optional[bool] = None


class SetQuietProgressRequest(BaseModel):
    enabled: Optional[bool] = None


class PredictNextRequest(BaseModel):
    chat_id: str
    composer_text: Optional[str] = ""


class FactRequest(BaseModel):
    text: str
    key: Optional[str] = None


class IdentityRequest(BaseModel):
    soul: Optional[str] = None
    user: Optional[str] = None
    memory: Optional[str] = None


class TaskPatchRequest(BaseModel):
    status: Optional[str] = None
    next_action: Optional[str] = None
    owner: Optional[str] = None


class SteerRequest(BaseModel):
    note: str = ""


class CheckpointRestoreRequest(BaseModel):
    checkpoint_id: str


@app.post("/settings/autonomy")
async def api_set_autonomy(body: SetAutonomyRequest):
    from agents.lifecycles.mode import autonomy_authorization_table

    set_autonomy_level(body.autonomy)
    return {"autonomy": get_autonomy_level(), "autonomy_table": autonomy_authorization_table()}


@app.post("/settings/run-mode")
async def api_set_run_mode(body: SetRunModeRequest):
    return {"run_mode": set_run_mode(body.run_mode)}


@app.post("/settings/assistance-mode")
async def api_set_assistance_mode(body: SetAssistanceModeRequest):
    """Do / Collaborate / Coach preference — orthogonal to security run_mode."""
    from learning.gates import LearningDenied
    from learning.ui_surface import set_assistance_mode_for_owner

    try:
        return set_assistance_mode_for_owner(
            body.assistance_mode,
            owner_id=body.owner_id,
            scope_id=body.scope_id,
            persist=True,
        )
    except LearningDenied as exc:
        raise HTTPException(status_code=403, detail=exc.as_dict()) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/learning/status")
async def api_learning_status():
    from learning.ui_surface import runtime_learning_snapshot

    return runtime_learning_snapshot()


@app.get("/learning/pilot")
async def api_learning_pilot():
    from learning.pilot import pilot_status_snapshot

    return pilot_status_snapshot()


@app.post("/learning/enroll")
async def api_learning_enroll(body: LearningEnrollRequest):
    from learning.ui_surface import enroll_learning

    return enroll_learning(
        owner_id=body.owner_id,
        scope_id=body.scope_id,
        capture_categories=body.capture_categories,
    )


@app.post("/learning/revoke")
async def api_learning_revoke(body: LearningOwnerRequest):
    from learning.ui_surface import revoke_learning

    return revoke_learning(owner_id=body.owner_id, scope_id=body.scope_id)


@app.get("/learning/progress")
async def api_learning_progress(owner_id: Optional[str] = None):
    from learning.ui_surface import progress_card

    return progress_card(owner_id=owner_id)


@app.delete("/learning/data")
async def api_learning_delete(owner_id: Optional[str] = Query(None)):
    from learning.ui_surface import delete_owner_learning

    return delete_owner_learning(owner_id=owner_id)


@app.get("/learning/export")
async def api_learning_export(owner_id: Optional[str] = Query(None)):
    """Private learning export (I-08 / V4-PV-04 foundations; Wave71)."""
    from learning.ui_surface import export_owner_learning_pack

    return export_owner_learning_pack(owner_id=owner_id)


@app.get("/learning/lineage")
async def api_learning_lineage():
    """Store lineage register snapshot (I-08 / PR-37 foundations; Wave71)."""
    from learning.ui_surface import lineage_register_snapshot

    return lineage_register_snapshot()


@app.post("/settings/spend")
async def api_set_spend(body: SetSpendRequest):
    return set_spend_limits(
        max_tokens_per_run=body.max_tokens_per_run,
        warn_tokens=body.warn_tokens,
    )


@app.post("/settings/quiet-hours")
async def api_set_quiet_hours(body: SetQuietHoursRequest):
    return set_quiet_hours(
        enabled=body.enabled,
        start=body.start,
        end=body.end,
        timezone=body.timezone,
    )


@app.post("/settings/dreaming")
async def api_set_dreaming(body: SetDreamingRequest):
    return set_dreaming_settings(
        enabled=body.enabled,
        cloud_consent=body.cloud_consent,
        hour_local=body.hour_local,
        lookback_hours=body.lookback_hours,
        max_chats=body.max_chats,
        max_turns_per_chat=body.max_turns_per_chat,
    )


@app.post("/settings/repair/acknowledge")
async def api_acknowledge_settings_repair():
    """Dismiss the corrupt-settings banner after rewriting the current healthy file."""
    return acknowledge_settings_repair()


@app.post("/settings/composer-predictions")
async def api_set_composer_predictions(body: SetComposerPredictionsRequest):
    return set_composer_predictions(enabled=body.enabled)


@app.post("/settings/quiet-progress")
async def api_set_quiet_progress(body: SetQuietProgressRequest):
    return set_quiet_progress(enabled=body.enabled)


@app.post("/chat/predict-next")
async def api_predict_next(body: PredictNextRequest):
    from tools.composer_predict import predict_next_message

    return await asyncio.to_thread(
        predict_next_message,
        body.chat_id,
        composer_text=body.composer_text or "",
    )


@app.post("/settings/desktop-armed")
async def api_set_desktop_armed(body: SetDesktopArmedRequest):
    from agents.hitl import arm_desktop

    armed = arm_desktop(bool(body.armed))
    return {"desktop_armed": armed}


class SetChatEncryptionRequest(BaseModel):
    enabled: bool


class SetShellEnabledRequest(BaseModel):
    enabled: bool


@app.post("/settings/chat-encryption")
async def api_set_chat_encryption(body: SetChatEncryptionRequest):
    from memory.chat_log import set_chat_encryption

    result = set_chat_encryption(bool(body.enabled))
    return {"chats_encrypted": bool(result.get("enabled")), "rewritten": result.get("rewritten") or 0}


@app.post("/settings/shell")
async def api_set_shell(body: SetShellEnabledRequest):
    from config import set_shell_enabled_pref

    set_shell_enabled_pref(bool(body.enabled))
    return {"shell_enabled": _shell_enabled_now()}


class SetCapabilityGatewayRequest(BaseModel):
    enabled: bool


@app.post("/settings/capability-gateway")
async def api_set_capability_gateway(body: SetCapabilityGatewayRequest):
    """Toggle PR-05 typed gateway. Off restores legacy parity; does not widen ceilings."""
    from config import set_capability_gateway_pref

    set_capability_gateway_pref(bool(body.enabled))
    return {"capability_gateway": _capability_gateway_now()}


class SetDebugEnabledRequest(BaseModel):
    enabled: bool


@app.post("/settings/debug")
async def api_set_debug(body: SetDebugEnabledRequest):
    from config import set_debug_enabled
    from observability.debug_log import record

    enabled = set_debug_enabled(bool(body.enabled))
    if enabled:
        record("Debugging on. HTTP requests and backend logs will appear here.")
    else:
        record("Debugging off.")
    return {"debug_enabled": enabled}


@app.get("/debug/output")
async def api_debug_output(after: int = 0):
    """Terminal lines. Empty unless Settings → Debugging is on."""
    from observability.debug_log import lines_after

    if not _debug_enabled_now():
        return {"enabled": False, "lines": []}
    return {"enabled": True, "lines": lines_after(after, limit=200)}


@app.get("/settings/keys-status")
async def api_keys_status_ep():
    return api_keys_status()


@app.post("/settings/keys")
async def api_set_keys(body: SetApiKeysRequest):
    write_api_keys(
        openai_key=body.openai_api_key,
        xai_key=body.xai_api_key,
        anthropic_key=body.anthropic_api_key,
        deepseek_key=body.deepseek_api_key,
        glm_key=body.glm_api_key,
        kimi_key=body.kimi_api_key,
    )
    return api_keys_status()


@app.get("/workspace/status")
async def api_workspace_status():
    from tools.workspace_io import status as ws_status

    return ws_status()


@app.post("/workspace/link")
async def api_workspace_link(body: WorkspaceLinkRequest):
    from tools.workspace_io import link_workspace

    return link_workspace(body.path)


@app.post("/workspace/unlink")
async def api_workspace_unlink():
    from tools.workspace_io import unlink_workspace

    unlink_workspace()
    return {"ok": True}


@app.get("/folders/grants")
async def api_list_folder_grants():
    from tools.folder_grants import list_grants

    return {"ok": True, "grants": list_grants()}


@app.post("/folders/grants")
async def api_add_folder_grant(body: FolderGrantRequest):
    from tools.folder_grants import add_grant

    return add_grant(body.path, body.mode)


@app.post("/folders/grants/remove")
async def api_remove_folder_grant(body: FolderGrantRequest):
    from tools.folder_grants import remove_grant

    return remove_grant(body.path)


@app.post("/workspace/snapshot")
async def api_workspace_snapshot():
    from tools.workspace_io import snapshot as ws_snapshot

    try:
        return await asyncio.to_thread(ws_snapshot)
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.get("/workspace/file")
async def api_workspace_read(rel_path: str = Query(...)):
    from tools.workspace_io import read_file

    try:
        return read_file(rel_path)
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.put("/workspace/file")
async def api_workspace_write(body: WorkspaceWriteRequest):
    """Apply one full file. An existing workspace file goes through the patch journal.

    Linked-workspace writes use S1 ``admit_coding_patch_write`` so Ask denial and
    revision conflicts return typed receipts on the same write-gate as agents.
    """
    from config import get_workspace_root
    from coding_v2.patches import linked_write_rel

    try:
        root = (get_workspace_root() or "").strip()
        rel = linked_write_rel(root, body.rel_path or "")
        if rel:
            from agents.admission_receipts import admit_coding_patch_write

            return admit_coding_patch_write(root, rel, body.content)
        from tools.workspace_io import write_file

        got = write_file(body.rel_path, body.content)
        if isinstance(got, dict) and "save_kind" not in got:
            got = dict(got)
            got["save_kind"] = "durable_disk_write" if got.get("ok") else "failed"
        # Gateway denial from write_file already carries blocked/kind; stamp S1 receipt.
        if isinstance(got, dict) and got.get("blocked"):
            from agents.admission_receipts import denial_receipt, SURFACE_CODING

            return denial_receipt(got, surface=SURFACE_CODING, path=str(got.get("path") or body.rel_path or ""))
        return got
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.get("/workspace/list")
async def api_workspace_list():
    from tools.workspace_io import list_tree_paths

    try:
        paths = await asyncio.to_thread(list_tree_paths)
        return {"ok": True, "paths": paths}
    except Exception as e:
        return {"ok": False, "error": str(e), "paths": []}


@app.get("/workspace/tree-stamp")
async def api_workspace_tree_stamp():
    from tools.workspace_io import tree_stamp

    try:
        return await asyncio.to_thread(tree_stamp)
    except Exception as e:
        return {"ok": False, "error": str(e), "stamp": "", "count": 0}


@app.post("/workspace/run")
async def api_workspace_run(body: WorkspaceRunRequest):
    """Run one workspace file on a run id the existing Stop route cancels.

    The IDE Run button posts here and does not pick the id. Stop is
    ``POST /agent/runs/{run_id}/stop``, which latches this id. The spawner
    kills only the child this call started.
    """
    from agents.execution_policy import deny_if_blocked
    from agents.run_control import (
        current_run_id,
        finish_run,
        is_cancelled,
        set_current_ids,
        set_live_status,
        start_run,
    )
    from tools.workspace_run import run_workspace_file

    rid = ""
    result: dict = {
        "ok": False,
        "returncode": -1,
        "stdout": "",
        "stderr": "",
        "error": "Run failed.",
        "runtime": None,
        "display": "",
    }
    blocked = deny_if_blocked("host_exec")
    if blocked:
        return {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": "",
            "error": blocked.get("error") or "Host execution blocked by run mode.",
            "blocked": True,
            "run_mode": blocked.get("run_mode"),
            "runtime": None,
            "display": "",
        }
    try:
        rec = start_run()
        rid = str(rec.get("run_id") or "")
        label = str(body.rel_path or "").replace("\\", "/").strip() or "file"
        set_live_status(rid, f"Run {label}")
        result = await asyncio.to_thread(
            run_workspace_file,
            body.rel_path,
            body.timeout_sec,
            run_id=rid,
        )
    except Exception as e:
        result = {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": "",
            "error": str(e),
            "runtime": None,
            "display": "",
        }
    finally:
        if rid:
            if is_cancelled(rid):
                finish_run(rid, "cancelled")
            elif isinstance(result, dict) and result.get("ok"):
                finish_run(rid, "complete")
            else:
                finish_run(rid, "error")
            if current_run_id() == rid:
                set_current_ids(run_id="")
    if isinstance(result, dict):
        result["run_id"] = rid
    return result


@app.post("/coding/complete")
async def api_coding_complete(body: CodingCompleteRequest):
    from tools.inline_complete import complete_inline

    try:
        return await asyncio.to_thread(
            complete_inline, body.path, body.prefix, body.suffix, body.language
        )
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.get("/agent/pending")
async def api_agent_pending(chat_id: Optional[str] = None):
    from agents.hitl import list_pending

    return {"pending": list_pending(chat_id)}


@app.post("/agent/approve")
# QA-40: plain def so FastAPI runs the approved action (a whole desktop run) in the threadpool.
# As async def it blocked the event loop and the run deadlocked with the server hung.
def api_agent_approve(body: AgentApproveRequest):
    from agents.hitl import resolve_approval

    return resolve_approval(body.approval_id, bool(body.approve), chat_id=body.chat_id)


@app.get("/tasks")
async def api_list_tasks(chat_id: Optional[str] = None, open_only: bool = False):
    from agents.tasks import list_tasks

    return {"tasks": list_tasks(chat_id=chat_id, open_only=open_only)}


@app.get("/tasks/{task_id}")
async def api_get_task(task_id: str):
    from agents.tasks import get_task

    task = get_task(task_id)
    if not task:
        return JSONResponse({"ok": False, "error": "unknown_task"}, status_code=404)
    return task


@app.patch("/tasks/{task_id}")
async def api_patch_task(task_id: str, body: TaskPatchRequest):
    from agents.tasks import update_task

    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    task = update_task(task_id, **fields)
    if not task:
        return JSONResponse({"ok": False, "error": "unknown_task"}, status_code=404)
    return task


@app.post("/tasks/{task_id}/cancel")
async def api_cancel_task(task_id: str):
    from agents.tasks import get_task, update_task
    from agents.run_control import cancel_run

    task = get_task(task_id)
    if not task:
        return JSONResponse({"ok": False, "error": "unknown_task"}, status_code=404)
    if task.get("run_id"):
        cancel_run(task["run_id"], "task_cancel")
    return update_task(task_id, status="cancelled") or task


@app.get("/agent/runs")
async def api_list_runs(chat_id: Optional[str] = None):
    from agents.run_control import list_active, recent_costs

    return {"runs": list_active(chat_id), "finished": recent_costs()}


@app.post("/agent/runs/{run_id}/stop")
async def api_stop_run(run_id: str):
    from agents.run_control import cancel_run

    rec = cancel_run(run_id, "user_stop")
    if not rec:
        return JSONResponse({"ok": False, "error": "unknown_run"}, status_code=404)
    return rec


@app.post("/agent/runs/{run_id}/steer")
async def api_steer_run(run_id: str, body: SteerRequest):
    from agents.run_control import push_steer

    rec = push_steer(run_id, body.note)
    if not rec:
        return JSONResponse({"ok": False, "error": "unknown_run"}, status_code=404)
    return rec


@app.get("/agent/checkpoints")
async def api_list_checkpoints(run_id: Optional[str] = None):
    from agents.run_control import list_checkpoints

    return {"checkpoints": list_checkpoints(run_id)}


@app.post("/agent/checkpoints/restore")
async def api_restore_checkpoint(body: CheckpointRestoreRequest):
    from agents.run_control import restore_checkpoint

    return restore_checkpoint(body.checkpoint_id)


@app.get("/memory/facts")
async def api_list_facts():
    from memory.facts import list_facts

    return {"facts": list_facts()}


@app.post("/memory/facts")
async def api_add_fact(body: FactRequest):
    from memory.facts import add_fact
    from memory.writeback import fact_key_for

    text = body.text or ""
    key = (body.key or "").strip() or fact_key_for(text)
    item = add_fact(text, key=key, source="user")
    return {"ok": bool(item), "fact": item}


@app.get("/memory/facts/diff")
async def api_fact_diff():
    from memory.facts import preview_fact_diff

    return preview_fact_diff()


@app.post("/memory/facts/revert")
async def api_revert_facts():
    from memory.facts import revert_last_facts

    return revert_last_facts()


@app.delete("/memory/facts/{fact_id}")
async def api_delete_fact(fact_id: str):
    from memory.facts import delete_fact

    return {"ok": delete_fact(fact_id)}


@app.get("/memory/identity")
async def api_get_identity():
    from memory.identity import read_identity

    return read_identity()


@app.put("/memory/identity")
async def api_put_identity(body: IdentityRequest):
    from memory.identity import write_identity

    return write_identity(soul=body.soul, user=body.user, memory=body.memory)


# --- Google OAuth (multi-user scaffold) ---
@app.get("/auth/google/status")
async def api_google_auth_status(request: Request):
    sid = _google_session_cookie(request)
    info = google_status_by_session(sid)
    info["redirect_uri"] = oauth_redirect_uri()
    info["client_id_hint"] = oauth_client_id_hint()
    info["javascript_origin_hint"] = oauth_suggested_javascript_origin()
    if not info.get("configured"):
        info["missing_fields"] = oauth_missing_config_fields()
    return info


@app.get("/auth/google/login")
async def api_google_auth_login(next_path: str = Query("/", alias="next"), handoff: str = ""):
    try:
        auth_url = create_login_url(next_path=next_path)
    except Exception as e:
        if (handoff or "").strip() == "1":
            raise HTTPException(status_code=400, detail=str(e)) from e
        resp = RedirectResponse(url=callback_error_redirect(str(e)))
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Cache-Control"] = "no-store"
        return resp
    if (handoff or "").strip() == "1":
        return JSONResponse(
            {"url": auth_url},
            headers={"Referrer-Policy": "no-referrer", "Cache-Control": "no-store"},
        )
    resp = RedirectResponse(url=auth_url)
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/auth/google/callback")
async def api_google_auth_callback(code: str | None = None, state: str | None = None):
    if not code or not state:
        return RedirectResponse(url=callback_error_redirect("Missing OAuth code/state"))
    try:
        sid, next_path = await asyncio.to_thread(
            exchange_code_and_create_session, code=code, state=state
        )
        redirect_url = callback_success_redirect(next_path)
        resp = RedirectResponse(url=redirect_url)
        resp.set_cookie(
            _GOOGLE_SID_COOKIE,
            sid,
            httponly=True,
            samesite="lax",
            secure=cookie_secure(),
            max_age=30 * 24 * 60 * 60,
            path="/",
        )
        return resp
    except Exception as e:
        return RedirectResponse(url=callback_error_redirect(str(e)))


@app.post("/auth/google/logout")
async def api_google_auth_logout(request: Request):
    sid = _google_session_cookie(request)
    logout_session(sid)
    out = JSONResponse({"ok": True})
    _clear_google_sid_cookies(out)
    return out


@app.post("/auth/google/disconnect")
async def api_google_auth_disconnect(request: Request):
    sid = _google_session_cookie(request)
    disconnect_session(sid)
    out = JSONResponse({"ok": True})
    _clear_google_sid_cookies(out)
    return out


@app.get("/integrations/gmail/profile")
async def api_gmail_profile(request: Request):
    """Gmail API profile for the signed-in Google user (uses OAuth token from sign-in)."""
    sid = _google_session_cookie(request)
    token, err = get_valid_access_token_for_session(sid)
    if not token:
        return JSONResponse({"ok": False, "error": err or "Unauthorized"}, status_code=401)
    try:
        profile = await asyncio.to_thread(fetch_gmail_profile, token)
        return {
            "ok": True,
            "emailAddress": profile.get("emailAddress"),
            "messagesTotal": profile.get("messagesTotal"),
            "threadsTotal": profile.get("threadsTotal"),
        }
    except httpx.HTTPStatusError as e:
        detail = ""
        try:
            detail = (e.response.text or "")[:400]
        except Exception:
            pass
        return JSONResponse(
            {
                "ok": False,
                "error": f"Gmail API HTTP {e.response.status_code}",
                "detail": detail,
            },
            status_code=502,
        )
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=502)


# --- Observability: traces, evals, optimization (per-model) ---
@app.get("/observability/traces")
async def api_get_traces(limit: int = 500):
    """List recent trace logs (success rates, tokens, errors per run)."""
    return {"traces": list_traces(limit=limit)}


@app.get("/observability/spans")
async def api_get_spans(limit: int = 200, trace_id: Optional[str] = None):
    """Hierarchical turn spans (retrieval, tools, llm, specialists)."""
    from observability.spans import list_spans

    return {"spans": list_spans(limit=max(1, min(limit, 2000)), trace_id=trace_id)}


@app.get("/observability/metrics")
async def api_get_metrics():
    """In-process counters/histograms plus last flushed snapshot."""
    from observability.metrics import load_latest, snapshot

    return {"live": snapshot(), "persisted": load_latest()}


@app.get("/observability/logs")
async def api_get_struct_logs(limit: int = 200):
    """Tail structured JSON application logs."""
    from observability.struct_log import list_recent_logs

    return {"logs": list_recent_logs(limit=max(1, min(limit, 2000)))}


@app.get("/observability/actions")
async def api_get_agent_actions(limit: int = 200, trace_id: Optional[str] = None):
    """Persisted specialist steps (desktop clicks, coding, shell)."""
    from observability.actions import list_actions

    return {"actions": list_actions(limit=max(1, min(limit, 2000)), trace_id=trace_id)}


@app.post("/observability/feedback-assess")
async def api_feedback_assess(body: FeedbackAssessRequest):
    """
    Run user-triggered quality review for a chat whose last log line is a complaint
    (same logic as POST /chat/send-message when the message matches complaint heuristics).
    """
    provider = get_llm_provider()
    result = await asyncio.to_thread(run_feedback_assessment, body.chat_id, provider)
    return {
        "ok": result.get("ok"),
        "reply": format_feedback_assessment_markdown(result),
        "meta": {
            "selected_provider": result.get("selected_provider"),
            "alternate_provider": result.get("alternate_provider"),
            "assessor_provider": result.get("assessor_provider"),
        },
        "error": result.get("error"),
    }


@app.post("/observability/evals/generate")
async def api_generate_evals(num_traces: int = 30, num_cases: int = 5):
    """Generate multi-turn eval cases from recent trace logs (LLM-based)."""
    from observability.rate_limit import allow as rate_allow

    if not rate_allow("obs.evals.generate", limit=2, window_sec=30.0):
        raise HTTPException(status_code=429, detail="Eval generate is rate-limited.")
    cases = await asyncio.to_thread(generate_evals_from_logs, num_traces=num_traces, num_cases=num_cases)
    return {"generated": len(cases), "cases": [c.to_dict() for c in cases]}


@app.get("/observability/evals/cases")
async def api_get_eval_cases(limit: int = 100):
    return {"cases": [c.to_dict() for c in load_eval_cases(limit=limit)]}


@app.post("/observability/evals/run")
async def api_run_evals(case_limit: int = 20):
    """Run eval cases for all models (openai, xai); record pass@k."""
    from observability.rate_limit import allow as rate_allow

    if not rate_allow("obs.evals.run", limit=2, window_sec=60.0):
        raise HTTPException(status_code=429, detail="Eval run is rate-limited.")
    runs = await asyncio.to_thread(run_evals_for_all_models, case_limit=case_limit)
    by_provider = pass_at_k([r.to_dict() for r in runs])
    return {"runs": len(runs), "pass_at_1": by_provider}


@app.get("/observability/evals/runs")
async def api_get_eval_runs(limit: int = 200):
    return {"runs": load_eval_runs(limit=limit)}


@app.get("/observability/optimization")
async def api_get_optimization():
    """Latest optimization stats (success rates, eval pass, suggestions)."""
    stats = get_latest_optimization_stats()
    return stats if stats is not None else {"note": "Run POST /observability/optimization/run first"}


@app.post("/observability/optimization/run")
async def api_run_optimization():
    """Aggregate traces + eval runs, compute per-model stats and suggestions."""
    from observability.rate_limit import allow as rate_allow

    if not rate_allow("obs.optimize", limit=2, window_sec=30.0):
        raise HTTPException(status_code=429, detail="Optimization is rate-limited.")
    return await asyncio.to_thread(run_optimization_step)


@app.post("/observability/human-eval")
async def api_human_eval(max_problems: int = 5):
    """Run HumanEval benchmark for each model (optional; needs datasets)."""
    from observability.rate_limit import allow as rate_allow

    if not rate_allow("obs.human_eval", limit=1, window_sec=60.0):
        raise HTTPException(status_code=429, detail="HumanEval is rate-limited.")
    return await asyncio.to_thread(run_human_eval_benchmark, max_problems=max_problems)


# --- File upload for attachments (web: frontend sends files as multipart) ---
@app.post("/chat/send-message-with-files")
async def send_message_with_files(
    request: Request,
    message: str = Form(""),
    chat_id: Optional[str] = Form(None),
    web_search_query: Optional[str] = Form(None),
    coding_mode: bool = Form(False),
    coding_project_snapshot: Optional[str] = Form(None),
    active_file: Optional[str] = Form(None),
    custom_agent_id: Optional[str] = Form(None),
    resume_task_id: Optional[str] = Form(None),
    files: list[UploadFile] = File(default=[]),
):
    """Accept multipart form: message + files. Saves files to temp and calls send_message."""
    import os
    import re
    import uuid

    paths = []
    _UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
    try:
        for f in files[:8]:
            if not f.filename:
                continue
            ext = os.path.splitext(f.filename)[1].lower()
            if not re.fullmatch(r"\.[a-z0-9]{1,8}", ext or ""):
                ext = ".bin"
            stem = re.sub(r"[^A-Za-z0-9._ -]+", "_", Path(f.filename).name).strip(" .") or "file"
            if not stem.lower().endswith(ext):
                stem = f"{Path(stem).stem}{ext}"
            path = _UPLOAD_ROOT / f"{uuid.uuid4().hex}-{stem[:80]}"
            data = await f.read(_ATTACHMENT_MAX + 1)
            if len(data) > _ATTACHMENT_MAX:
                raise HTTPException(status_code=413, detail="attachment too large")
            path.write_bytes(data)
            paths.append(str(path))
        body = SendMessageRequest(
            message=_form_str(message),
            attachment_paths=paths if paths else None,
            chat_id=_form_str(chat_id) or None,
            web_search_query=_form_str(web_search_query) or None,
            coding_mode=bool(coding_mode) if isinstance(coding_mode, bool) else bool(getattr(coding_mode, "default", False)),
            coding_project_snapshot=_form_str(coding_project_snapshot) or None,
            active_file=_active_file_form(active_file),
            custom_agent_id=_form_str(custom_agent_id) or None,
            resume_task_id=_form_str(resume_task_id) or None,
        )
        result = await send_message(body, request)
        return result
    finally:
        for p in paths:
            try:
                os.unlink(p)
            except Exception:
                pass


# --- WebSocket for desktop-agent-step ---
@app.websocket("/ws/agent-steps")
async def websocket_agent_steps(ws: WebSocket):
    from auth.local_token import ws_has_valid_token

    if not ws_has_valid_token(ws):
        await ws.close(code=4401)
        return
    await ws.accept()
    async with _ws_lock:
        _ws_connections.append(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        async with _ws_lock:
            if ws in _ws_connections:
                _ws_connections.remove(ws)


# --- Tools ---
@app.get("/tools/weather")
async def api_tools_weather(
    location: str = Query("", description="City or place name"),
    latitude: Optional[float] = Query(None, ge=-90, le=90),
    longitude: Optional[float] = Query(None, ge=-180, le=180),
    unit: str = Query("celsius", description="celsius or fahrenheit"),
):
    """Get current weather for a city, or for a device coordinate (Open-Meteo, no API key)."""
    fahrenheit = unit.strip().lower() in {"f", "fahrenheit"}
    if latitude is not None and longitude is not None:
        report = await asyncio.to_thread(weather_at, latitude, longitude, fahrenheit=fahrenheit)
        place = str((report.get("brief") or {}).get("place") or "")
        return {"location": place, "result": report["result"], "brief": report["brief"]}
    if not location.strip():
        raise HTTPException(status_code=400, detail="location or coordinates required")
    report = await asyncio.to_thread(weather_lookup, location, fahrenheit=fahrenheit)
    return {"location": location, "result": report["result"], "brief": report["brief"]}


@app.get("/tools/grep")
async def api_tools_grep(
    q: str = Query(..., description="Search pattern (literal by default; set regex=1 for regex)"),
    root: Optional[str] = Query(
        None,
        description="Directory to search (defaults to grep.default_root in prometheus-config.yaml or prometheus-grep-root.txt)",
    ),
    limit: int = Query(100, ge=1, le=5000),
    regex: bool = Query(False, description="If true, pattern is a regex (ripgrep / Python re)"),
    case_sensitive: bool = Query(False),
):
    """
    Search files under a directory like Cursor-style ripgrep (uses `rg` when on PATH, else Python scan).
    Skips common noise dirs (.git, node_modules, __pycache__, …). No vector index.
    """
    raw_root = (root or "").strip()
    if raw_root:
        allowed = get_grep_root()
        try:
            base = Path(raw_root).expanduser().resolve()
        except OSError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        allowed_ok = False
        if allowed is not None:
            try:
                base.relative_to(allowed.resolve())
                allowed_ok = True
            except ValueError:
                allowed_ok = False
        if not allowed_ok:
            ws = ""
            try:
                from config import get_workspace_root

                ws = (get_workspace_root() or "").strip()
            except Exception:
                ws = ""
            if ws:
                try:
                    wr = Path(ws).expanduser().resolve()
                    base.relative_to(wr)
                except (OSError, ValueError) as exc:
                    raise HTTPException(status_code=403, detail="grep root is not allowed") from exc
            else:
                raise HTTPException(status_code=403, detail="grep root is not allowed")
    else:
        gr = get_grep_root()
        if gr is None:
            return {
                "ok": False,
                "error": "No search root: pass root= or set grep.default_root in prometheus-config.yaml or create prometheus-grep-root.txt with a directory path.",
                "matches": [],
            }
        base = gr
    return await asyncio.to_thread(
        grep_files,
        base,
        q.strip(),
        max_results=limit,
        fixed_string=not regex,
        ignore_case=not case_sensitive,
    )


@app.post("/tools/web-search")
async def api_tools_web_search(body: WebSearchRequest):
    """Web search. Same engine as the chat web_search tool."""
    from tools.web_search import web_search_text

    q = (body.query or "").strip()
    if not q:
        raise HTTPException(status_code=400, detail="empty query")
    text = await asyncio.to_thread(web_search_text, q)
    return {"ok": True, "query": q, "results_text": text}


@app.post("/tools/python-sandbox")
async def api_tools_python_sandbox(body: PythonSandboxRequest):
    """
    Execute code in the coding sandbox.
    Python uses the restricted worker. JavaScript uses Node's permission model.
    For agents/models: prefer this over exec on the server process.
    """
    from observability.rate_limit import allow as rate_allow

    if not rate_allow("tools.sandbox", limit=8, window_sec=15.0):
        raise HTTPException(status_code=429, detail="Sandbox is rate-limited. Try again shortly.")
    result = await asyncio.to_thread(
        run_sandboxed_code, body.language, body.code, body.timeout_sec
    )
    if isinstance(result, dict):
        return redact_sandbox_result_dict(result)
    return result


@app.post("/tools/shell")
async def api_tools_shell(body: ShellRunRequest):
    """
    Run a single shell command on the host (same backend as the shell agent).
    Disabled only if PROMETHEUS_ENABLE_SHELL=0 or PROMETHEUS_DISABLE_SHELL=1. Dangerous — do not expose publicly.
    """
    if not is_shell_enabled():
        raise HTTPException(
            status_code=403,
            detail="Shell disabled on server (remove PROMETHEUS_DISABLE_SHELL or set PROMETHEUS_ENABLE_SHELL=1).",
        )
    if in_quiet_hours():
        raise HTTPException(status_code=403, detail="Quiet hours are enabled; shell is paused.")
    from observability.rate_limit import allow as rate_allow

    if not rate_allow("tools.shell", limit=6, window_sec=15.0):
        raise HTTPException(status_code=429, detail="Shell is rate-limited. Try again shortly.")
    from agents.hitl import maybe_gate_shell
    from agents.run_control import finish_run, start_run

    rec = start_run(chat_id="", task_id="")
    rid = rec.get("run_id")
    try:
        result = await asyncio.to_thread(
            maybe_gate_shell,
            body.command,
            execute=lambda: run_shell_command(body.command, body.timeout_sec, run_id=rid),
        )
    finally:
        from agents.run_control import is_cancelled

        finish_run(rid, "cancelled" if is_cancelled(rid) else "complete")
    return result


@app.get("/health")
async def health():
    """Public liveness only. Identity is on authenticated GET /ready (PR-04 / F28)."""
    hw: dict = {}
    try:
        from agents.hardware import hardware_snapshot

        raw = hardware_snapshot()
        hw = {
            "os": raw.get("os"),
            "arch": raw.get("arch"),
            "has_gpu": raw.get("has_gpu"),
            "has_npu": raw.get("has_npu"),
            "system_ram_gb": raw.get("system_ram_gb"),
            "usable_memory_gb": raw.get("usable_memory_gb"),
            "recommended_runtime": raw.get("recommended_runtime"),
        }
    except Exception:
        pass
    return {"status": "ok", "packaged": is_packaged(), "hardware": hw}


@app.get("/ready")
async def ready():
    """Authenticated sidecar handshake for the Tauri shell (not TCP-only readiness)."""
    from auth.sidecar_handshake import handshake_payload

    return handshake_payload()


if __name__ == "__main__":
    import os

    import uvicorn

    # So imports (config, agents, …) work even if you run from repo root
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    port = int(os.environ.get("PORT", "8000"))
    reload = os.environ.get("UVICORN_RELOAD", "0").lower() in ("1", "true", "yes")
    uvicorn.run("main:app", host="127.0.0.1", port=port, reload=reload)
