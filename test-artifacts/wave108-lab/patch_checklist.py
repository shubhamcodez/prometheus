from pathlib import Path
p = Path(r"D:\JARVIS\Prometheus_V5_Final_Engineering_Handoff\Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md")
t = p.read_text(encoding="utf-8")
start = t.find("**Blockers (summary — Wave107):**")
if start < 0:
    raise SystemExit("start not found")
end = t.find("\n\n---\n", start)
if end < 0:
    raise SystemExit("end not found")
new = (
    "**Blockers (summary — Wave108):** leap **committed** `3a9c590` / **0.2.0**; "
    "Actions CI unblock **Go** historically (Wave99/100, in-repo); tip Actions on `d702ea3` still "
    "**unverified** — Wave108 public WebFetch/curl REST+HTML for `prometheus`/`JARVIS` all **404** "
    "(auth hard-stop; historical run URLs also 404 unauth). Spec verdict **opt_in_only** (Wave102). "
    "Wave104/105 arm64 NSIS + attestation (S5 prep only). **Wave106 Landlock lab Done** kept "
    "(`deny_after=-13`, `proved:true`). **Wave108:** no new lab path (Hyper-V/Sandbox/Docker/Ubuntu VHDX still absent); "
    "elevate DryRun exit 3; Seatbelt not Darwin; S3 live hard-stop (`desktop_armed: false`, no Google OAuth). "
    "Residual F24 = **live elevated firewall** + **macOS Seatbelt**. Clean-lab / x64 / tip auth / S3 live / S4 attest / S5 advertise still open. "
    "**#1** = clean-lab VM/Sandbox/Docker (+ EV/OV); **#2** = native x64 builder; **#3** = elevated firewall + Seatbelt macOS; "
    "**#4** = auth + reconfirm Actions tip; **#5** = S3 live; **#6** = S4 human attest; **#7** = S5 advertise/x64/claim; "
    "**#8** = optional shipping-defaults-on canary. F13/F24 **Partial**; **S0–S5 all Not Go**. Exact: `WAVE108-LAB-BLOCKER-MATRIX.md`."
)
t = t[:start] + new + t[end:]
t = t.replace(
    "**Wave103/105/107** clean-lab installer E2E **hard-stop** (no Hyper-V/Sandbox/Docker; Ubuntu VHDX missing; Wave107 tip Actions unverified after honest auth attempt)",
    "**Wave103/105/107/108** clean-lab installer E2E **hard-stop** (no Hyper-V/Sandbox/Docker; Ubuntu VHDX missing; Wave108 public tip Actions all 404 / auth hard-stop)",
    1,
)
t = t.replace(
    "**Wave103/105/107:** desktop not Armed; no Google OAuth token; no isolated desktop VM — live labs **hard-stop**.",
    "**Wave103/105/107/108:** desktop not Armed; no Google OAuth token; no isolated desktop VM — live labs **hard-stop**.",
    1,
)
p.write_text(t, encoding="utf-8")
print("ok", start, end)
