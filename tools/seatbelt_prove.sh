#!/usr/bin/env bash
# Wave48 — macOS Seatbelt prove placeholder. Does NOT claim Done on non-Darwin.
# Usage: bash tools/seatbelt_prove.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MARKER="$ROOT/docs/release/wave48-f24-seatbelt-prove.json"
OS="$(uname -s 2>/dev/null || echo unknown)"
mkdir -p "$(dirname "$MARKER")"
if [[ "$OS" != "Darwin" ]]; then
  cat >"$MARKER" <<EOF
{
  "wave": 48,
  "finding": "F24",
  "kind": "seatbelt_macos_prove",
  "ok": false,
  "seatbelt_macos_done": false,
  "detail": "not macOS (uname=$OS) — residual mapped explicit; do not invent Done"
}
EOF
  cat "$MARKER"
  exit 3
fi

# Darwin path: minimal sandbox-exec profile denying network except localhost.
PROFILE="$ROOT/tools/seatbelt_loopback.sb"
if [[ ! -f "$PROFILE" ]]; then
  cat >"$PROFILE" <<'SB'
(version 1)
(deny default)
(allow file-read*)
(allow process-exec)
(allow process-fork)
(allow sysctl-read)
(allow system-socket)
(allow network-outbound (remote ip "localhost:*"))
(allow network-inbound (local ip "localhost:*"))
(deny network*)
SB
fi
TMP="$(mktemp -d /tmp/prometheus-seatbelt.XXXXXX)"
echo ok >"$TMP/ok.txt"
set +e
OUT="$(sandbox-exec -f "$PROFILE" /bin/cat "$TMP/ok.txt" 2>&1)"
RC=$?
set -e
python3 - <<PY
import json, pathlib
ok = $RC == 0
data = {
  "wave": 48, "finding": "F24", "kind": "seatbelt_macos_prove",
  "ok": ok, "seatbelt_macos_done": ok, "exit": $RC,
  "detail": """$OUT"""[:400], "profile": r"$PROFILE",
}
pathlib.Path(r"$MARKER").write_text(json.dumps(data, indent=2) + "\n")
print(pathlib.Path(r"$MARKER").read_text())
raise SystemExit(0 if ok else 7)
PY
