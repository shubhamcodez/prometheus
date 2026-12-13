import os
from pathlib import Path
from agents.browser_use.playwright_bundle import (
    find_bundled_browser_executable,
    launch_attempt_options,
    reset_playwright_pin_cache,
)
from playwright.sync_api import sync_playwright

reset_playwright_pin_cache()
found = find_bundled_browser_executable()
print("found=", found)
inst = Path(os.environ["PROMETHEUS_INSTALL_DIR"]).resolve()
assert found and Path(found).is_file()
assert str(Path(found).resolve()).lower().startswith(str(inst).lower())
attempts = launch_attempt_options(headless=True)
assert len(attempts) == 1 and "channel" not in attempts[0]
with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=found, headless=True)
    try:
        page = browser.new_page()
        page.set_content("<html><body><p id='ok'>wave36</p></body></html>")
        print("body=", page.locator("#ok").inner_text())
    finally:
        browser.close()
print("OK")
