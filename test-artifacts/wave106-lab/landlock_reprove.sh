#!/usr/bin/env bash
# Wave106 — re-prove after READ_FILE bitmask fix
set -uo pipefail
ROOT=/mnt/d/JARVIS
OUT="$ROOT/test-artifacts/wave106-lab"
mkdir -p "$OUT"
cd "$ROOT"

# Prefer in-tree script (writes docs/release/wave48-f24-landlock-prove.json)
sed -i 's/\r$//' tools/landlock_prove.sh 2>/dev/null || true
echo "=== landlock_prove.sh ==="
set +e
bash tools/landlock_prove.sh | tee "$OUT/landlock_prove_sh.out"
SH_RC=$?
set -e
echo "landlock_prove.sh_exit=$SH_RC"

# Capture binary JSON separately for Wave106 evidence
ALLOW=/tmp/prometheus-ll-allow-w106
mkdir -p "$ALLOW"
echo ok >"$ALLOW/ok.txt"
cc -O2 -o /tmp/landlock_prove_w106 tools/landlock_prove.c
echo "=== binary /etc/passwd ==="
set +e
/tmp/landlock_prove_w106 "$ALLOW" /etc/passwd | tee "$OUT/prove_passwd_fixed.json"
RC1=$?
echo exit=$RC1
/tmp/landlock_prove_w106 "$ALLOW" /tmp/prometheus-ll-deny.txt | tee "$OUT/prove_tmpdeny_fixed.json"
RC2=$?
echo exit=$RC2
set -e

# Kernel/LSM snapshot for evidence
{
  echo "uname=$(uname -a)"
  echo "abi_probe:"
  /tmp/ll_abi 2>/dev/null || true
  echo "dmesg_landlock:"
  dmesg 2>/dev/null | grep -i landlock | tail -5 || true
  zcat /proc/config.gz 2>/dev/null | grep LANDLOCK || true
  echo "script_exit=$SH_RC passwd_exit=$RC1 tmpdeny_exit=$RC2"
} | tee "$OUT/kernel_snapshot.txt"

# Marker status
ls -la tools/landlock-prove-ok.marker 2>&1 | tee "$OUT/marker_status.txt" || true
exit 0
