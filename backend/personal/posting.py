"""Interactive Personal-info posting (plugin → API → browser).

F07 grant APIs live in ``personal.publish``. This module is the user-initiated
driver the Personal page and ``test_personal_social`` expect. Ambient / agent
posts still go through ``publish_with_grant`` and never inherit run mode.
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from personal.browser_post import open_browser, run_flow
from personal.channels import (
    CHANNELS,
    get_channel,
    pick_tool,
    plugin_for,
    public_channel,
)
from personal.http_json import request_json
from personal.posts import add_post, claim_due, new_id, update_post
from personal.vault import get_secret

_MEDIA_ID = re.compile(r"^media_[a-f0-9]{32}$")
_MEDIA_MAX = 8_000_000
_PNG = b"\x89PNG\r\n\x1a\n"
_JPEG = b"\xff\xd8\xff"
_GIF = b"GIF8"
_WEBP = b"RIFF"


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _plugins() -> list[dict[str, Any]]:
    try:
        from plugins.store import list_plugins

        return list_plugins()
    except Exception:
        return []


def annotate_channels() -> list[dict[str, Any]]:
    """Public channel rows, plus whether an enabled plugin can post."""
    plugins = _plugins()
    rows: list[dict[str, Any]] = []
    for channel in CHANNELS:
        row = public_channel(channel)
        plug = plugin_for(channel["id"], plugins)
        row["has_plugin"] = bool(plug)
        if plug:
            row["plugin_name"] = str(plug.get("name") or "")
        rows.append(row)
    return rows


def _media_dir(*, create: bool = False) -> Path:
    from config import data_root

    path = data_root() / "personal" / "media"
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def _media_kind(data: bytes) -> str:
    if data.startswith(_PNG):
        return "png"
    if data.startswith(_JPEG):
        return "jpg"
    if data.startswith(_GIF):
        return "gif"
    if data.startswith(_WEBP) and b"WEBP" in data[:16]:
        return "webp"
    return ""


def save_media(data: bytes, filename: str) -> dict[str, str]:
    blob = data or b""
    if len(blob) > _MEDIA_MAX:
        raise ValueError("That picture is larger than 8 MB.")
    kind = _media_kind(blob)
    if not kind:
        raise ValueError("Only PNG, JPEG, GIF, or WebP pictures are accepted.")
    name = Path(filename or f"upload.{kind}").name
    media_id = "media_" + uuid.uuid4().hex
    folder = _media_dir(create=True)
    path = folder / f"{media_id}.{kind}"
    path.write_bytes(blob)
    return {"id": media_id, "filename": name, "path": str(path)}


def _media_path(media_id: str) -> str:
    mid = (media_id or "").strip()
    if not mid or not _MEDIA_ID.match(mid):
        return ""
    folder = _media_dir()
    if not folder.is_dir():
        return ""
    for child in folder.iterdir():
        if child.is_file() and child.name.startswith(mid + "."):
            return str(child)
    return ""


def _scrub(detail: str, secrets: list[str]) -> str:
    text = str(detail or "")
    for secret in secrets:
        if secret and secret in text:
            text = text.replace(secret, "••••")
    return text


def _http_default(
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    form: bool = False,
) -> tuple[int, Any]:
    return request_json(method, url, payload=payload, headers=headers, form=form)


def _post_plugin(
    plugin: dict[str, Any],
    channel_id: str,
    text: str,
    media_id: str,
) -> dict[str, Any]:
    tool = pick_tool(list(plugin.get("tools") or []))
    if not tool:
        return {"ok": False, "detail": "The plugin has no posting tool.", "route": "plugin"}
    from config import data_root
    from tools.remaining import call_mcp_tool

    arguments: dict[str, Any] = {"channel": channel_id, "text": text}
    if media_id:
        arguments["media_id"] = media_id
    out = call_mcp_tool(data_root(), str(plugin.get("id") or ""), tool, arguments)
    if out.get("ok"):
        return {"ok": True, "detail": "Posted with the connected plugin.", "route": "plugin"}
    return {
        "ok": False,
        "detail": str(out.get("error") or "The plugin could not post."),
        "route": "plugin",
    }


def _post_bluesky(
    username: str,
    password: str,
    text: str,
    http: Callable[..., tuple[int, Any]],
) -> dict[str, Any]:
    body_text = (text or "")[:300]
    status, session = http(
        "POST",
        "https://bsky.social/xrpc/com.atproto.server.createSession",
        payload={"identifier": username, "password": password},
    )
    if status != 200 or not isinstance(session, dict):
        return {"ok": False, "detail": "Bluesky sign-in failed.", "route": "api"}
    jwt = str(session.get("accessJwt") or "")
    did = str(session.get("did") or "")
    if not jwt or not did:
        return {"ok": False, "detail": "Bluesky did not return a session.", "route": "api"}
    created = _now().isoformat().replace("+00:00", "Z")
    status, posted = http(
        "POST",
        "https://bsky.social/xrpc/com.atproto.repo.createRecord",
        payload={
            "repo": did,
            "collection": "app.bsky.feed.post",
            "record": {
                "$type": "app.bsky.feed.post",
                "text": body_text,
                "createdAt": created,
            },
        },
        headers={"Authorization": f"Bearer {jwt}"},
    )
    if status != 200:
        return {"ok": False, "detail": "Bluesky rejected the post.", "route": "api"}
    return {"ok": True, "detail": "Posted to Bluesky.", "route": "api"}


def _post_mastodon(
    username: str,
    password: str,
    instance: str,
    text: str,
    http: Callable[..., tuple[int, Any]],
) -> dict[str, Any]:
    base = (instance or "").rstrip("/")
    if not base:
        return {"ok": False, "detail": "Mastodon needs an instance URL.", "route": "api"}
    if not username:
        status, _body = http(
            "POST",
            f"{base}/api/v1/statuses",
            payload={"status": text},
            headers={"Authorization": f"Bearer {password}"},
        )
        if status in (200, 201):
            return {"ok": True, "detail": "Posted to Mastodon.", "route": "api"}
        return {"ok": False, "detail": "Mastodon rejected the post.", "route": "api"}
    # Password login would register an OAuth app per overview; keep fail-closed
    # until that path is restored with tests.
    return {
        "ok": False,
        "detail": "Mastodon password login needs an access token in the password field for now.",
        "route": "api",
    }


def _post_browser(
    channel: dict[str, Any],
    username: str,
    password: str,
    text: str,
    media_path: str,
    extra: dict[str, Any],
    driver_factory: Optional[Callable[[], Any]],
) -> dict[str, Any]:
    spec = channel.get("browser")
    if not isinstance(spec, dict):
        return {
            "ok": False,
            "detail": "This network needs a connected plugin to post.",
            "route": "browser",
        }
    factory = driver_factory or open_browser
    driver = factory()
    closer = getattr(driver, "__exit__", None)
    enter = getattr(driver, "__enter__", None)
    try:
        if callable(enter):
            driver = enter()
        out = run_flow(spec, username, password, text, media_path, driver, extra)
        return {
            "ok": bool(out.get("ok")),
            "detail": str(out.get("detail") or ""),
            "route": "browser",
        }
    finally:
        if callable(closer):
            try:
                closer(None, None, None)
            except Exception:
                pass


def _deliver_one(
    account_id: str,
    text: str,
    media_id: str,
    *,
    http: Optional[Callable[..., tuple[int, Any]]] = None,
    driver_factory: Optional[Callable[[], Any]] = None,
) -> dict[str, Any]:
    # Resolve plugins through personal.publish so test patches on that module apply.
    import personal.publish as publish_mod

    secret = get_secret(account_id)
    if not secret:
        return {"ok": False, "detail": "Unknown login.", "account_id": account_id}
    channel_id = str(secret.get("channel") or "")
    channel = get_channel(channel_id)
    username = str(secret.get("username") or "")
    password = str(secret.get("password") or "")
    extra = secret.get("extra") if isinstance(secret.get("extra"), dict) else {}
    secrets = [password] if password else []
    if not channel or not channel.get("postable"):
        return {
            "ok": False,
            "detail": "That login is stored only and is not used to post.",
            "account_id": account_id,
            "channel": channel_id,
        }

    plugins = publish_mod._plugins()
    plug = plugin_for(channel_id, plugins)
    http_fn = http or _http_default
    media_path = _media_path(media_id) if media_id else ""

    try:
        if plug:
            result = _post_plugin(plug, channel_id, text, media_id)
        elif channel.get("api") == "bluesky":
            result = _post_bluesky(username, password, text, http_fn)
        elif channel.get("api") == "mastodon":
            result = _post_mastodon(
                username,
                password,
                str(extra.get("instance") or ""),
                text,
                http_fn,
            )
        else:
            needs = str(channel.get("media") or "")
            if needs == "image" and not media_path:
                result = {
                    "ok": False,
                    "detail": "This network needs a picture attached to the post.",
                    "route": "browser",
                }
            elif needs == "video":
                result = {
                    "ok": False,
                    "detail": "Publishing video needs a connected plugin.",
                    "route": "plugin",
                }
            else:
                result = _post_browser(
                    channel,
                    username,
                    password,
                    text,
                    media_path,
                    {
                        "community": str(extra.get("community") or ""),
                    },
                    driver_factory,
                )
    except Exception as exc:
        result = {
            "ok": False,
            "detail": _scrub(str(exc), secrets),
            "route": "error",
        }

    detail = _scrub(str(result.get("detail") or ""), secrets)
    return {
        "ok": bool(result.get("ok")),
        "detail": detail,
        "route": result.get("route") or "",
        "account_id": account_id,
        "channel": channel_id,
    }


def create_post(
    text: str,
    accounts: list[str],
    post_at: str = "",
    media_id: str = "",
    *,
    http: Optional[Callable[..., tuple[int, Any]]] = None,
    driver_factory: Optional[Callable[[], Any]] = None,
    **_kwargs: Any,
) -> dict[str, Any]:
    """Publish now, or schedule for ``post_at``. Never stores passwords in the row."""
    body = (text or "").strip()
    if not body:
        raise ValueError("Write something to post.")
    targets = [str(item).strip() for item in (accounts or []) if str(item).strip()]
    if not targets:
        raise ValueError("Choose at least one account.")
    mid = (media_id or "").strip()
    if mid and not _MEDIA_ID.match(mid):
        raise ValueError("Unknown media attachment.")
    if mid and not _media_path(mid):
        raise ValueError("That picture is no longer on this computer.")

    when_raw = (post_at or "").strip()
    scheduled_for: datetime | None = None
    if when_raw:
        try:
            scheduled_for = datetime.fromisoformat(when_raw.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("That post time is not valid.") from exc
        if scheduled_for.tzinfo is None:
            raise ValueError("That post time needs a timezone.")

    post = {
        "id": new_id(),
        "text": body[:4000],
        "targets": targets,
        "media_id": mid,
        "status": "sending",
        "post_at": when_raw,
        "created_at": _now().isoformat(),
        "results": [],
    }

    if scheduled_for is not None and scheduled_for > _now():
        post["status"] = "scheduled"
        return add_post(post)

    results = [
        _deliver_one(
            account_id,
            body,
            mid,
            http=http,
            driver_factory=driver_factory,
        )
        for account_id in targets
    ]
    post["results"] = results
    if results and all(row.get("ok") for row in results):
        post["status"] = "posted"
    elif results and any(row.get("ok") for row in results):
        post["status"] = "partial"
    else:
        post["status"] = "error"
    return add_post(post)


def run_due(
    now: datetime | None = None,
    *,
    http: Optional[Callable[..., tuple[int, Any]]] = None,
    driver_factory: Optional[Callable[[], Any]] = None,
) -> int:
    """Fire due Personal-info scheduled posts (user-authored ``posts.json`` rows)."""
    claimed = claim_due(now)
    fired = 0
    for row in claimed:
        results = [
            _deliver_one(
                str(account_id),
                str(row.get("text") or ""),
                str(row.get("media_id") or ""),
                http=http,
                driver_factory=driver_factory,
            )
            for account_id in list(row.get("targets") or [])
        ]
        if results and all(item.get("ok") for item in results):
            status = "posted"
        elif results and any(item.get("ok") for item in results):
            status = "partial"
        else:
            status = "error"
        update_post(str(row.get("id") or ""), status=status, results=results)
        fired += 1
    return fired
