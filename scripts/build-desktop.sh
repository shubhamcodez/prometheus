#!/usr/bin/env bash
# Build the native Linux or macOS installer. Run on that OS and architecture.
# Linux: releases/Prometheus_*_amd64.deb, .AppImage (or arm64)
# macOS: releases/Prometheus_*_aarch64.dmg or *_x64.dmg
# Requires: Node 20+, Python 3.11+, Poetry, Rust.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if ! command -v poetry >/dev/null 2>&1; then
  python3 -m pip install --user poetry
  export PATH="${HOME}/.local/bin:${PATH}"
fi
if ! command -v rustc >/dev/null 2>&1; then
  echo "Rust is required (https://rustup.rs)" >&2
  exit 1
fi

TRIPLE="$(rustc --print host-tuple)"
echo "==> Target ${TRIPLE}"

echo "==> Poetry deps"
(
  cd "$ROOT/backend"
  poetry install --no-interaction --with dev --no-root
)

if [[ ! -f "$ROOT/src-tauri/icons/icon.icns" || ! -f "$ROOT/src-tauri/icons/icon.ico" ]]; then
  echo "==> Icons"
  (cd "$ROOT/backend" && poetry run python "$ROOT/scripts/make_tauri_icons.py")
else
  echo "==> Icons (already present)"
fi

echo "==> PyInstaller sidecar"
(
  cd "$ROOT/backend"
  poetry run pyinstaller --noconfirm prometheus-backend.spec
)
SIDECAR="$ROOT/backend/dist/prometheus-backend"
if [[ ! -f "$SIDECAR" ]]; then
  echo "PyInstaller did not produce backend/dist/prometheus-backend" >&2
  exit 1
fi
mkdir -p "$ROOT/src-tauri/binaries"
install -m 755 "$SIDECAR" "$ROOT/src-tauri/binaries/prometheus-backend-${TRIPLE}"
echo "Sidecar copied to src-tauri/binaries/prometheus-backend-${TRIPLE}"

if [[ -z "${CARGO_BUILD_JOBS:-}" ]]; then
  if command -v nproc >/dev/null 2>&1; then
    export CARGO_BUILD_JOBS="$(nproc)"
  elif command -v sysctl >/dev/null 2>&1; then
    export CARGO_BUILD_JOBS="$(sysctl -n hw.ncpu)"
  else
    export CARGO_BUILD_JOBS=8
  fi
fi
echo "==> Rust compile jobs ${CARGO_BUILD_JOBS}"

echo "==> Frontend + Tauri bundle"
npm install
npm install --prefix frontend
npm run tauri:build

mkdir -p "$ROOT/releases" "$ROOT/dist"
roots=("$ROOT/src-tauri/target")
if [[ -n "${CARGO_TARGET_DIR:-}" ]]; then
  roots+=("$CARGO_TARGET_DIR")
fi
found=0
for root in "${roots[@]}"; do
  if [[ ! -d "$root" ]]; then
    continue
  fi
  while IFS= read -r -d '' file; do
    cp -f "$file" "$ROOT/releases/"
    cp -f "$file" "$ROOT/dist/"
    echo "Installer: $ROOT/releases/$(basename "$file")"
    found=1
  done < <(find "$root" -path '*/release/bundle/*' -type f \
    \( -name '*.deb' -o -name '*.AppImage' -o -name '*.dmg' \) -print0)
done
if [[ "$found" -ne 1 ]]; then
  echo "Tauri build finished without a .deb, .AppImage, or .dmg" >&2
  exit 1
fi
chmod a+x "$ROOT/releases/"*.AppImage 2>/dev/null || true
