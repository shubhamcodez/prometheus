"""Personal info page: profile, passwords, and posts."""
from __future__ import annotations

from typing import Any

from personal.channels import public_channels
from personal.posts import list_posts
from personal.profile import read_profile, write_profile
from personal.vault import delete_login, list_accounts, save_login

# F07 replaced free-form create_post with grant-based publish. Keep the page
# snapshot working; posting goes through publish_with_grant / schedule APIs.
try:
    from personal.publish import annotate_channels, create_post, save_media
except ImportError:  # pragma: no cover - leap tree ships grants without create_post
    annotate_channels = None  # type: ignore[assignment]
    create_post = None  # type: ignore[assignment]
    save_media = None  # type: ignore[assignment]


def snapshot() -> dict[str, Any]:
    channels = annotate_channels() if callable(annotate_channels) else None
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
    if not callable(save_media):
        raise RuntimeError("Personal media upload is not available in this build.")
    return save_media(data, filename)


def publish(fields: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
    if not callable(create_post):
        raise RuntimeError(
            "Personal create_post was replaced by grant-based publish (F07). "
            "Use create_grant / publish_with_grant."
        )
    post = create_post(
        str(fields.get("text") or ""),
        list(fields.get("accounts") or []),
        str(fields.get("post_at") or ""),
        str(fields.get("media_id") or ""),
        **kwargs,
    )
    return {"post": post, **snapshot()}
