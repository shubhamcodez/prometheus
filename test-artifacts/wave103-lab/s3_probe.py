import json, os, sys
from pathlib import Path
out = {
  "playwright_import": False,
  "playwright_error": None,
  "chromium_launchable": False,
  "chromium_error": None,
  "google_oauth_token_present": False,
  "google_credentials_present": False,
  "desktop_armed": None,
  "live_product_e2e_test_module": None,
  "hard_stop": True,
  "detail": "",
}
try:
  from playwright.sync_api import sync_playwright
  out["playwright_import"] = True
except Exception as e:
  out["playwright_error"] = str(e)[:300]

chrome = Path(r"D:\JARVIS\src-tauri\resources\browsers\chromium\chrome.exe")
if out["playwright_import"] and chrome.is_file():
  try:
    with sync_playwright() as p:
      browser = p.chromium.launch(executable_path=str(chrome), headless=True, args=["--disable-gpu"])
      page = browser.new_page()
      page.set_content("<html><body>wave103-s3</body></html>")
      body = page.inner_text("body")
      browser.close()
      out["chromium_launchable"] = body.strip() == "wave103-s3"
      if not out["chromium_launchable"]:
        out["chromium_error"] = f"unexpected body={body!r}"
  except Exception as e:
    out["chromium_error"] = str(e)[:500]

# Google token / credentials under data root
candidates = [
  Path(os.environ.get("APPDATA", "")) / "Prometheus" / "secrets",
  Path(r"D:\JARVIS\user_data\secrets"),
]
for root in candidates:
  if not root.is_dir():
    continue
  for name in ("google-oauth-token.json", "google_token.json", "token.json", "credentials.json"):
    p = root / name
    if p.is_file():
      if "cred" in name:
        out["google_credentials_present"] = True
      else:
        out["google_oauth_token_present"] = True

try:
  from agents import hitl
  out["desktop_armed"] = bool(hitl.is_desktop_armed())
except Exception as e:
  out["desktop_armed"] = None
  out["desktop_armed_error"] = str(e)[:200]

# No dedicated live product E2E module — foundations only
live_mods = list(Path("tests").glob("*live*"))
out["live_test_modules"] = [p.name for p in live_mods]
out["s3_foundation_modules"] = [
  "test_s3_cross_modal.py",
  "test_s3_product_preview_wire.py",
]
# Live product Playwright E2E / isolated desktop VM / live Google are out-of-band.
reasons = []
if not out["chromium_launchable"]:
  reasons.append("chromium_live_launch_failed_or_unavailable")
else:
  reasons.append("local_chromium_headless_ok_but_not_product_live_e2e")
if not out.get("desktop_armed"):
  reasons.append("desktop_not_armed_or_unknown")
if not (out["google_oauth_token_present"] or out["google_credentials_present"]):
  reasons.append("no_live_google_oauth_token_in_data_secrets")
reasons.append("no_isolated_desktop_vm")
reasons.append("no_product_live_playwright_e2e_module")
out["hard_stop_reasons"] = reasons
out["s3_live_go"] = False
out["detail"] = "; ".join(reasons)
print(json.dumps(out, indent=2))
