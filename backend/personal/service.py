"""Personal info page: profile, passwords, and posts."""
from __future__ import annotations

from typing import Any

from personal.channels import public_channels
from personal.posts import list_posts
from personal.profile import read_profile, write_profile
from personal.publish import annotate_channels, create_post, save_media
from personal.vault import delete_login, list_accounts, save_login


def snapshot() -> dict[str, Any]:
    channels = annotate_channels()
    if not channels:
        channels = public_channels()
    return {
        "profile": read_profile(),
        "channels": channels,
        "accounts": list_accounts(),
        "posts": list_posts(),
    }


def save_profile(fields: dict[str, Any]) -> dict[str, Any]:
    write_profile(fields)
    return snapshot()


def save_account(fields: dict[str, Any]) -> dict[str, Any]:
    save_login(fields)
    return snapshot()


def remove_account(account_id: str) -> dict[str, Any]:
    delete_login(account_id)
    return snapshot()


def store_media(data: bytes, filename: str) -> dict[str, str]:
    return save_media(data, filename)


def publish(fields: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
    post = create_post(
        str(fields.get("text") or ""),
        list(fields.get("accounts") or []),
        str(fields.get("post_at") or ""),
        str(fields.get("media_id") or ""),
        **kwargs,
    )
    return {"post": post, **snapshot()}
