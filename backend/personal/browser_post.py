"""Sign in with a saved login and publish. Stops when a site asks for a check this app will not bypass."""
from __future__ import annotations

import re
from typing import Any

_CHALLENGE = re.compile(
    r"captcha|verification code|two-factor|two factor|check your email|"
    r"confirm your identity|unusual activity|checkpoint|suspicious login|authentication app",
    re.IGNORECASE,
)
_CHALLENGE_DETAIL = (
    "The site asked for an extra check. This app will not bypass it. "
    "Finish that sign-in yourself, or connect a plugin."
)


def challenged(driver: Any) -> bool:
    try:
        text = driver.body_text() or ""
    except Exception:
        return False
    return _CHALLENGE.search(str(text)) is not None


def _fail(detail: str) -> dict[str, Any]:
    return {"ok": False, "detail": detail}


def run_flow(
    spec: dict[str, Any],
    username: str,
    password: str,
    text: str,
    media_path: str,
    driver: Any,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    extra = extra or {}
    driver.goto(spec["login"])
    driver.wait(300)
    if challenged(driver):
        return _fail(_CHALLENGE_DETAIL)
    if not driver.fill_first(spec.get("user") or [], username):
        return _fail("Could not find the username field.")
    if spec.get("next"):
        driver.click_first(spec["next"])
        driver.wait(500)
        if challenged(driver):
            return _fail(_CHALLENGE_DETAIL)
    if not driver.fill_first(spec.get("password") or [], password):
        return _fail("Could not find the password field.")
    if not driver.click_first(spec.get("submit") or []):
        return _fail("Could not submit the login.")
    driver.wait(700)
    if challenged(driver):
        return _fail(_CHALLENGE_DETAIL)
    if media_path and spec.get("media_steps"):
        return _media(spec, text, media_path, driver)
    compose = spec.get("compose") or ""
    template = spec.get("compose_community") or ""
    community = str(extra.get("community") or "")
    if template and community:
        compose = template.format(community=community)
    if compose:
        driver.goto(compose)
        driver.wait(400)
    if challenged(driver):
        return _fail(_CHALLENGE_DETAIL)
    if spec.get("title"):
        driver.fill_first(spec["title"], text.split("\n", 1)[0][:300])
    if not driver.fill_first(spec.get("composer") or [], text):
        return _fail("Signed in, but the composer was not on the page.")
    if not driver.click_first(spec.get("send") or []):
        return _fail("Could not press Post.")
    driver.wait(400)
    if challenged(driver):
        return _fail(_CHALLENGE_DETAIL)
    return {"ok": True, "detail": "Posted with the saved login."}


def _media(spec: dict[str, Any], text: str, media_path: str, driver: Any) -> dict[str, Any]:
    compose = spec.get("compose") or ""
    if compose:
        driver.goto(compose)
        driver.wait(400)
    title = text.split("\n", 1)[0][:300]
    for step in spec.get("media_steps") or []:
        if step.get("click") and not driver.click_first(step["click"]):
            return _fail("Could not move through the post screen.")
        elif step.get("file") and not driver.set_files(step["file"], media_path):
            return _fail("Could not attach the picture.")
        elif step.get("fill"):
            value = title if step.get("value") == "title" else text
            if value and not driver.fill_first(step["fill"], value):
                return _fail("Could not add the caption.")
        driver.wait(350)
        if challenged(driver):
            return _fail(_CHALLENGE_DETAIL)
    return {"ok": True, "detail": "Posted with the saved login."}


class PlaywrightSession:
    """Visible Chromium window. Closed when the post attempt finishes."""

    def __enter__(self) -> PlaywrightSession:
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=False)
        self._page = self._browser.new_page()
        self._page.set_default_timeout(12_000)
        return self

    def __exit__(self, *exc: object) -> None:
        try:
            self._browser.close()
        finally:
            self._pw.stop()

    def goto(self, url: str) -> None:
        self._page.goto(url, wait_until="domcontentloaded", timeout=20_000)

    def wait(self, ms: int) -> None:
        self._page.wait_for_timeout(ms)

    def body_text(self) -> str:
        try:
            return self._page.inner_text("body", timeout=3_000)[:4_000]
        except Exception:
            return ""

    def _first(self, selectors: list[str]):
        for sel in selectors:
            loc = self._page.locator(sel)
            try:
                if loc.count() < 1:
                    continue
                target = loc.first
                target.wait_for(state="visible", timeout=3_000)
                return target
            except Exception:
                continue
        return None

    def fill_first(self, selectors: list[str], value: str) -> bool:
        target = self._first(selectors)
        if target is None:
            return False
        try:
            target.fill(value, timeout=4_000)
            return True
        except Exception:
            try:
                target.click(timeout=2_000)
                target.type(value, timeout=8_000)
                return True
            except Exception:
                return False

    def click_first(self, selectors: list[str]) -> bool:
        target = self._first(selectors)
        if target is None:
            return False
        try:
            target.click(timeout=4_000)
            return True
        except Exception:
            return False

    def set_files(self, selectors: list[str], path: str) -> bool:
        for sel in selectors:
            loc = self._page.locator(sel)
            try:
                if loc.count() < 1:
                    continue
                loc.first.set_input_files(path, timeout=4_000)
                return True
            except Exception:
                continue
        return False


def open_browser() -> PlaywrightSession:
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError as exc:
        raise RuntimeError(
            "No plugin is connected, and password sign-in needs Playwright in the backend. "
            "Connect a plugin, or install Playwright."
        ) from exc
    return PlaywrightSession()
