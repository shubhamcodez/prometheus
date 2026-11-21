#!/usr/bin/env bash
# Wave48 — build + run minimal Landlock prove (Linux / WSL2).
# Usage: bash tools/landlock_prove.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/tools/landlock_prove.c"
OUT="$ROOT/tools/landlock_prove"
EVIDENCE_DIR="$ROOT/docs/release"
MARKER="$EVIDENCE_DIR/wave48-f24-landlock-prove.json"
ALLOW_DIR="${TMPDIR:-/tmp}/prometheus-landlock-allow-$$"
mkdir -p "$ALLOW_DIR"
echo "landlock-allow" >"$ALLOW_DIR/ok.txt"
DENY_PATH="${LANDLOCK_DENY_PATH:-/etc/passwd}"

if [[ "$(uname -s)" != "Linux" ]]; then
  python3 - <<PY
import json, pathlib
p = pathlib.Path(r"$MARKER")
p.parent.mkdir(parents=True, exist_ok=True)
p.write_text(json.dumps({
  "wave": 48, "finding": "F24", "kind": "landlock_linux_prove",
  "ok": False, "landlock_linux_done": False,
  "detail": "not Linux (uname=$(uname -s))",
}, indent=2) + "\n")
print(p.read_text())
PY
  exit 3
fi

if [[ ! -e /usr/include/linux/landlock.h ]] && [[ ! -e /usr/include/linux/landlock.h ]]; then
  # Still compile with syscall numbers from the .c fallbacks if headers missing.
  true
fi

cc -O2 -o "$OUT" "$SRC" 2>"$ALLOW_DIR/cc.err" || {
  python3 - <<PY
import json, pathlib
p = pathlib.Path(r"$MARKER")
err = pathlib.Path(r"$ALLOW_DIR/cc.err").read_text(errors="replace")[:800]
p.write_text(json.dumps({
  "wave": 48, "finding": "F24", "kind": "landlock_linux_prove",
  "ok": False, "landlock_linux_done": False,
  "detail": "compile failed", "cc_err": err,
}, indent=2) + "\n")
print(p.read_text())
PY
  exit 2
}

set +e
JSON="$("$OUT" "$ALLOW_DIR" "$DENY_PATH")"
RC=$?
set -e
python3 - <<PY
import json, pathlib, os
raw = """$JSON""".strip() or "{}"
try:
    data = json.loads(raw)
except Exception:
    data = {"ok": False, "landlock_linux_done": False, "raw": raw, "exit": $RC}
data.update({
  "wave": 48, "finding": "F24", "kind": "landlock_linux_prove",
  "exit": $RC, "binary": r"$OUT",
})
p = pathlib.Path(r"$MARKER")
p.parent.mkdir(parents=True, exist_ok=True)
p.write_text(json.dumps(data, indent=2) + "\n")
print(p.read_text())
# marker for platform_guarantees
ok = bool(data.get("proved") or data.get("landlock_linux_done"))
marker = pathlib.Path(r"$ROOT/tools/landlock-prove-ok.marker")
if ok:
    marker.write_text("ok\n", encoding="utf-8")
elif marker.exists():
    marker.unlink()
raise SystemExit(0 if ok else 7)
PY
