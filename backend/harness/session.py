"""Short tool loop so an editor reads a scratch directory and writes a harness."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .store import safe_join


def _parse(raw: str) -> dict | None:
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```\s*$", "", text)
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if not match:
            return None
        try:
            obj = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
    return obj if isinstance(obj, dict) else None


def _llm(api_key: str, provider: str, system: str, history: list[dict[str, str]]) -> str:
    from agents.models import chat_completion_limit_kwargs, get_llm_client, should_omit_temperature

    mod = get_llm_client(provider)
    client = mod._client(api_key)
    model = getattr(mod, "CHAT_MODEL", "gpt-4o")
    create_kw: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "system", "content": system}, *history],
        **chat_completion_limit_kwargs(provider, model, 1800),
    }
    if not should_omit_temperature(provider, model):
        create_kw["temperature"] = 0.1
    resp = client.chat.completions.create(**create_kw)
    return (resp.choices[0].message.content or "").strip()


def run_editor_session(
    system: str,
    user: str,
    scratch: Path,
    allow_prefix: str,
    *,
    api_key: str,
    provider: str,
    max_steps: int = 8,
) -> dict[str, Any]:
    """Read and write under scratch. Writes outside allow_prefix are refused."""
    prefix = allow_prefix.replace("\\", "/").strip("/")
    tool_note = (
        "\n\nTools, JSON only: "
        '{"tool":"list_dir"|"read_file"|"write_file"|"finish","args":{...}}. '
        f"write_file path must start with {prefix}/. "
        'finish args: {"decision":"KEEP|EDIT|ADOPT|MERGE","adopt":"","notes":"..."}.'
    )
    history = [{"role": "user", "content": user + tool_note}]
    notes = ""
    decision = "KEEP"
    adopt = ""
    wrote = False
    for _ in range(max_steps):
        try:
            raw = _llm(api_key, provider, system, history)
        except Exception as exc:
            return {"decision": "KEEP", "notes": f"editor error: {exc}", "adopt": ""}
        call = _parse(raw)
        if not call:
            history.append({"role": "assistant", "content": (raw or "")[:1500]})
            history.append({"role": "user", "content": "Invalid JSON. Reply with a tool object."})
            continue
        tool = str(call.get("tool") or "")
        args = call.get("args") if isinstance(call.get("args"), dict) else {}
        if tool == "list_dir":
            rels = []
            for path in scratch.rglob("*"):
                if path.is_file():
                    rels.append(path.relative_to(scratch).as_posix())
            result = {"ok": True, "paths": rels[:200]}
        elif tool == "read_file":
            try:
                path = safe_join(scratch, str(args.get("path") or ""))
                result = {"ok": True, "content": path.read_text(encoding="utf-8", errors="replace")[:8000]}
            except (ValueError, OSError) as exc:
                result = {"ok": False, "error": str(exc)}
        elif tool == "write_file":
            rel = str(args.get("path") or "").replace("\\", "/")
            if not rel.startswith(prefix + "/") and rel != prefix:
                result = {"ok": False, "error": f"path must stay under {prefix}/"}
            else:
                try:
                    path = safe_join(scratch, rel)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(str(args.get("content") or ""), encoding="utf-8")
                    wrote = True
                    result = {"ok": True, "path": rel}
                except (ValueError, OSError) as exc:
                    result = {"ok": False, "error": str(exc)}
        elif tool == "finish":
            decision = str(args.get("decision") or ("EDIT" if wrote else "KEEP")).upper()
            notes = str(args.get("notes") or "")
            adopt = str(args.get("adopt") or "")
            return {"decision": decision, "notes": notes, "adopt": adopt}
        else:
            result = {"ok": False, "error": f"unknown tool {tool}"}
        history.append({"role": "assistant", "content": raw[:1500]})
        history.append({"role": "user", "content": json.dumps(result)[:4000]})
    return {"decision": "EDIT" if wrote else "KEEP", "notes": notes, "adopt": adopt}
