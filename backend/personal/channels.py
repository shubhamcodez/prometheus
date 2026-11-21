"""Networks a person can sign up for and post to from Personal info."""
from __future__ import annotations

import re
from typing import Any


def _named(hay: str, needle: str) -> bool:
    if not needle:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(needle.lower())}(?![a-z0-9])", hay.lower()) is not None


_POST_TOOL = re.compile(r"(post|publish|tweet|share|status|send)", re.IGNORECASE)


CHANNELS: tuple[dict[str, Any], ...] = (
    {
        "id": "x",
        "name": "X",
        "hints": ("x", "twitter"),
        "signup_url": "https://x.com/i/flow/signup",
        "password_help": "Username and password. An enabled X plugin posts instead of this login.",
        "postable": True,
        "media": "",
        "browser": {
            "login": "https://x.com/i/flow/login",
            "compose": "https://x.com/compose/post",
            "user": ["input[autocomplete='username']", "input[name='text']"],
            "next": ["[data-testid='ocfEnterTextNextButton']"],
            "password": ["input[name='password']", "input[autocomplete='current-password']"],
            "submit": ["[data-testid='LoginForm_Login_Button']"],
            "composer": ["[data-testid='tweetTextarea_0']", "div[role='textbox']"],
            "send": ["[data-testid='tweetButton']", "[data-testid='tweetButtonInline']"],
        },
    },
    {
        "id": "linkedin",
        "name": "LinkedIn",
        "hints": ("linkedin",),
        "signup_url": "https://www.linkedin.com/signup",
        "password_help": "Email and password. An enabled LinkedIn plugin posts instead of this login.",
        "postable": True,
        "media": "",
        "browser": {
            "login": "https://www.linkedin.com/login",
            "compose": "https://www.linkedin.com/feed/?shareActive=true",
            "user": ["#username", "input[name='session_key']"],
            "password": ["#password", "input[name='session_password']"],
            "submit": ["button[type='submit']"],
            "composer": ["div.ql-editor", "div[role='textbox']"],
            "send": ["button.share-actions__primary-action"],
        },
    },
    {
        "id": "instagram",
        "name": "Instagram",
        "hints": ("instagram",),
        "signup_url": "https://www.instagram.com/accounts/emailsignup/",
        "password_help": "Username and password. A picture is required unless a plugin publishes it.",
        "postable": True,
        "media": "image",
        "browser": {
            "login": "https://www.instagram.com/accounts/login/",
            "compose": "https://www.instagram.com/",
            "user": ["input[name='username']"],
            "password": ["input[name='password']"],
            "submit": ["button[type='submit']"],
            "media_steps": [
                {"click": ["[aria-label='New post']", "svg[aria-label='New post']"]},
                {"file": ["input[type='file']"]},
                {"click": ["button:has-text('Next')", "div[role='button']:has-text('Next')"]},
                {"click": ["button:has-text('Next')", "div[role='button']:has-text('Next')"]},
                {"fill": ["textarea", "div[role='textbox']"], "value": "text"},
                {"click": ["button:has-text('Share')", "div[role='button']:has-text('Share')"]},
            ],
        },
    },
    {
        "id": "facebook",
        "name": "Facebook",
        "hints": ("facebook",),
        "signup_url": "https://www.facebook.com/r.php",
        "password_help": "Email and password. An enabled Facebook plugin posts instead of this login.",
        "postable": True,
        "media": "",
        "browser": {
            "login": "https://www.facebook.com/login",
            "compose": "https://www.facebook.com/",
            "user": ["#email", "input[name='email']"],
            "password": ["#pass", "input[name='pass']"],
            "submit": ["#loginbutton", "button[name='login']"],
            "composer": ["div[role='textbox']"],
            "send": ["div[aria-label='Post']"],
        },
    },
    {
        "id": "threads",
        "name": "Threads",
        "hints": ("threads",),
        "signup_url": "https://www.threads.com/",
        "password_help": "Instagram username and password. Threads uses that login.",
        "postable": True,
        "media": "",
        "browser": {
            "login": "https://www.threads.com/login",
            "compose": "https://www.threads.com/",
            "user": ["input[autocomplete='username']", "input[name='username']"],
            "password": ["input[type='password']"],
            "submit": ["div[role='button']"],
            "composer": ["div[role='textbox']"],
            "send": ["div[role='button']"],
        },
    },
    {
        "id": "reddit",
        "name": "Reddit",
        "hints": ("reddit",),
        "signup_url": "https://www.reddit.com/register/",
        "password_help": "Username and password. Add a community name to post it there.",
        "postable": True,
        "media": "",
        "browser": {
            "login": "https://www.reddit.com/login/",
            "compose": "https://www.reddit.com/submit",
            "compose_community": "https://www.reddit.com/r/{community}/submit",
            "user": ["input[name='username']", "#login-username"],
            "password": ["input[name='password']", "#login-password"],
            "submit": ["button[type='submit']"],
            "title": ["textarea[name='title']", "input[name='title']"],
            "composer": ["div[role='textbox']", "textarea[name='body']"],
            "send": ["button[type='submit']"],
        },
    },
    {
        "id": "bluesky",
        "name": "Bluesky",
        "hints": ("bluesky", "bsky"),
        "signup_url": "https://bsky.app/",
        "password_help": "Handle and an app password from Bluesky settings. Posts stay within 300 characters.",
        "postable": True,
        "media": "",
        "api": "bluesky",
    },
    {
        "id": "mastodon",
        "name": "Mastodon",
        "hints": ("mastodon",),
        "signup_url": "https://mastodon.social/auth/sign_up",
        "password_help": "Instance URL and password. Or leave the username blank and paste an access token.",
        "postable": True,
        "media": "",
        "api": "mastodon",
    },
    {
        "id": "tiktok",
        "name": "TikTok",
        "hints": ("tiktok",),
        "signup_url": "https://www.tiktok.com/signup",
        "password_help": "Username and password. Publishing a video needs a plugin.",
        "postable": True,
        "media": "video",
    },
    {
        "id": "youtube",
        "name": "YouTube",
        "hints": ("youtube",),
        "signup_url": "https://accounts.google.com/signup",
        "password_help": "YouTube uses a Google account. Publishing a video needs a plugin.",
        "postable": True,
        "media": "video",
    },
    {
        "id": "pinterest",
        "name": "Pinterest",
        "hints": ("pinterest",),
        "signup_url": "https://www.pinterest.com/",
        "password_help": "Email and password. A picture is required unless a plugin publishes it.",
        "postable": True,
        "media": "image",
        "browser": {
            "login": "https://www.pinterest.com/login/",
            "compose": "https://www.pinterest.com/pin-creation-tool/",
            "user": ["input[name='id']", "input[type='email']"],
            "password": ["input[name='password']", "input[type='password']"],
            "submit": ["button[type='submit']"],
            "media_steps": [
                {"file": ["input[type='file']"]},
                {"fill": ["input[id*='title']", "input[placeholder*='title']"], "value": "title"},
                {"fill": ["div[role='textbox']", "textarea"], "value": "text"},
                {"click": ["button[type='submit']"]},
            ],
        },
    },
    {
        "id": "other",
        "name": "Other",
        "hints": (),
        "signup_url": "",
        "password_help": "A login for a site that is not listed. It stays on this computer and is not used to post.",
        "postable": False,
        "media": "",
    },
)


def get_channel(channel_id: str) -> dict[str, Any] | None:
    key = (channel_id or "").strip().lower()
    for row in CHANNELS:
        if row["id"] == key:
            return row
    return None


def public_channel(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "signup_url": row.get("signup_url") or "",
        "password_help": row.get("password_help") or "",
        "postable": bool(row.get("postable")),
        "needs_media": row.get("media") or "",
    }


def public_channels() -> list[dict[str, Any]]:
    return [public_channel(row) for row in CHANNELS]


def pick_tool(tools: list[str]) -> str:
    names = [str(name) for name in tools if str(name).strip()]
    ranked = [name for name in names if _POST_TOOL.search(name)]
    for prefer in ("create_post", "posts_create", "publish", "post", "tweet", "share"):
        for name in ranked:
            if prefer in name.lower():
                return name
    if ranked:
        return ranked[0]
    if len(names) == 1:
        return names[0]
    return ""


def _blob(plugin: dict[str, Any]) -> str:
    tools = " ".join(str(name) for name in (plugin.get("tools") or []))
    return " ".join(
        [
            str(plugin.get("id") or ""),
            str(plugin.get("name") or ""),
            str(plugin.get("description") or ""),
            tools,
        ]
    )


def _is_hub(plugin: dict[str, Any]) -> bool:
    blob = _blob(plugin).lower()
    return "postiz" in blob or "posts:create" in blob or "integrations:list" in blob


def plugin_for(channel_id: str, plugins: list[dict[str, Any]]) -> dict[str, Any] | None:
    channel = get_channel(channel_id)
    if not channel or not channel.get("postable"):
        return None
    specific = None
    hub = None
    for row in plugins:
        if not row.get("enabled"):
            continue
        blob = _blob(row)
        if any(_named(blob, hint) for hint in channel.get("hints") or ()):
            specific = row
            break
        if hub is None and _is_hub(row):
            hub = row
    return specific or hub
