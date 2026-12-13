#!/usr/bin/env bash
# Wave106 — Landlock diagnostics on graphcast WSL2
set -uo pipefail
ROOT="${ROOT:-/mnt/d/JARVIS}"
OUT_DIR="$ROOT/test-artifacts/wave106-lab"
mkdir -p "$OUT_DIR"
LOG="$OUT_DIR/landlock_diag.log"
exec > >(tee "$LOG") 2>&1

echo "=== uname ==="
uname -a
echo "=== id ==="
id
echo "=== landlock.h present ==="
ls -la /usr/include/linux/landlock.h 2>&1 || true
echo "=== kernel config LANDLOCK ==="
if [[ -r /proc/config.gz ]]; then
  zcat /proc/config.gz | grep -i LANDLOCK || true
elif [[ -r /boot/config-$(uname -r) ]]; then
  grep -i LANDLOCK "/boot/config-$(uname -r)" || true
else
  echo "no config source"
fi
echo "=== dmesg landlock ==="
dmesg 2>/dev/null | grep -i landlock | tail -20 || true
echo "=== securityfs before ==="
ls -la /sys/kernel/security 2>&1 | head -20 || true
cat /sys/kernel/security/lsm 2>&1 || true
echo "=== try mount securityfs ==="
mkdir -p /sys/kernel/security 2>/dev/null || true
mount -t securityfs securityfs /sys/kernel/security 2>&1 || true
ls -la /sys/kernel/security 2>&1 | head -20 || true
cat /sys/kernel/security/lsm 2>&1 || true

echo "=== ABI probe compile/run ==="
cat > /tmp/ll_abi.c <<'EOF'
#define _GNU_SOURCE
#include <stdio.h>
#include <errno.h>
#include <string.h>
#include <sys/syscall.h>
#include <unistd.h>
#ifndef __NR_landlock_create_ruleset
#define __NR_landlock_create_ruleset 444
#endif
#ifndef __NR_landlock_add_rule
#define __NR_landlock_add_rule 445
#endif
#ifndef __NR_landlock_restrict_self
#define __NR_landlock_restrict_self 446
#endif
#ifndef LANDLOCK_CREATE_RULESET_VERSION
#define LANDLOCK_CREATE_RULESET_VERSION (1U << 0)
#endif
int main(void) {
  errno = 0;
  long r = syscall(__NR_landlock_create_ruleset, NULL, 0, LANDLOCK_CREATE_RULESET_VERSION);
  printf("abi_version=%ld errno=%d (%s)\n", r, errno, strerror(errno));
  return 0;
}
EOF
cc -O2 -o /tmp/ll_abi /tmp/ll_abi.c && /tmp/ll_abi

echo "=== compile landlock_prove.c ==="
cc -O2 -o /tmp/landlock_prove "$ROOT/tools/landlock_prove.c" 2>"$OUT_DIR/cc.err"
CC_RC=$?
echo "cc_exit=$CC_RC"
if [[ $CC_RC -ne 0 ]]; then
  cat "$OUT_DIR/cc.err"
  exit 2
fi

ALLOW=/tmp/prometheus-ll-allow
mkdir -p "$ALLOW"
echo ok >"$ALLOW/ok.txt"
echo secret >/tmp/prometheus-ll-deny.txt

echo "=== prove /etc/passwd ==="
set +e
/tmp/landlock_prove "$ALLOW" /etc/passwd | tee "$OUT_DIR/prove_passwd.json"
RC1=$?
echo "exit=$RC1"
echo "=== prove /tmp/prometheus-ll-deny.txt ==="
/tmp/landlock_prove "$ALLOW" /tmp/prometheus-ll-deny.txt | tee "$OUT_DIR/prove_tmpdeny.json"
RC2=$?
echo "exit=$RC2"
set -e

echo "=== strace (if available) ==="
if command -v strace >/dev/null 2>&1; then
  strace -f -e trace=landlock_create_ruleset,landlock_add_rule,landlock_restrict_self,openat,prctl \
    /tmp/landlock_prove "$ALLOW" /etc/passwd >"$OUT_DIR/strace.out" 2>"$OUT_DIR/strace.err"
  echo "strace_stdout:"; tail -20 "$OUT_DIR/strace.out" || true
  echo "strace_stderr:"; tail -60 "$OUT_DIR/strace.err" || true
else
  echo "no-strace"
  # Fallback: verbose syscall return dump via small C wrapper already covered
fi

echo "=== /proc/self/status caps ==="
grep -E 'Cap|Seccomp|NoNewPrivs' /proc/self/status || true

echo "=== done ==="
exit 0
