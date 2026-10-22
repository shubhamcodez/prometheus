#!/usr/bin/env bash
# Build the native Linux or macOS installer. Run on that OS and architecture.
# Linux: releases/Prometheus_*_amd64.deb, .AppImage (or arm64)
# macOS: releases/Prometheus_*_aarch64.dmg or *_x64.dmg
# Requires: Node 20+, Python 3.11+, Poetry, Rust.
# Pass --rebuild to force Poetry, PyInstaller, and npm. Rust still reuses its cache.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
REBUILD=0
if [[ "${1:-}" == "--rebuild" ]]; then
  REBUILD=1
fi

stamp() {
  python3 "$ROOT/scripts/build_stamp.py" "$@"
}

saved_stamp() {
  local path="$1" value="$2"
  [[ "$REBUILD" -eq 0 && -n "$value" && -f "$path" && "$(tr -d '[:space:]' < "$path")" == "$value" ]]
}

write_stamp() {
  local path="$1" value="$2"
  mkdir -p "$(dirname "$path")"
  printf '%s' "$value" > "$path"
}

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
POETRY_STAMP="$ROOT/backend/dist/poetry.stamp"
POETRY_HASH="$(stamp poetry "$ROOT")"
if saved_stamp "$POETRY_STAMP" "$POETRY_HASH"; then
  echo "==> Poetry deps (unchanged)"
else
  (
    cd "$ROOT/backend"
    poetry install --no-interaction --with dev --no-root
  )
  write_stamp "$POETRY_STAMP" "$POETRY_HASH"
fi

if [[ ! -f "$ROOT/src-tauri/icons/icon.icns" || ! -f "$ROOT/src-tauri/icons/icon.ico" ]]; then
  echo "==> Icons"
  (cd "$ROOT/backend" && poetry run python "$ROOT/scripts/make_tauri_icons.py")
else
  echo "==> Icons (already present)"
fi

SIDECAR="$ROOT/backend/dist/prometheus-backend"
SIDECAR_STAMP="$ROOT/backend/dist/sidecar.stamp"
SIDECAR_HASH="$(stamp sidecar "$ROOT")"
if [[ -f "$SIDECAR" ]] && saved_stamp "$SIDECAR_STAMP" "$SIDECAR_HASH"; then
  echo "==> PyInstaller sidecar (unchanged)"
else
  echo "==> PyInstaller sidecar"
  (
    cd "$ROOT/backend"
    poetry run pyinstaller --noconfirm prometheus-backend.spec
  )
  if [[ ! -f "$SIDECAR" ]]; then
    echo "PyInstaller did not produce backend/dist/prometheus-backend" >&2
    exit 1
  fi
  write_stamp "$SIDECAR_STAMP" "$SIDECAR_HASH"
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
export CARGO_INCREMENTAL="${CARGO_INCREMENTAL:-1}"
if [[ -z "${RUSTC_WRAPPER:-}" ]] && command -v sccache >/dev/null 2>&1; then
  export RUSTC_WRAPPER=sccache
  echo "==> sccache on"
fi

install_npm() {
  local prefix="$1" lock_rel="$2"
  local dir="$ROOT"
  if [[ -n "$prefix" ]]; then
    dir="$ROOT/$prefix"
  fi
  local stamp_path="$dir/node_modules/.install.stamp"
  local hash
  hash="$(stamp npm "$ROOT" "$lock_rel")"
  if [[ -d "$dir/node_modules" ]] && saved_stamp "$stamp_path" "$hash"; then
    echo "==> npm $lock_rel (unchanged)"
    return
  fi
  if [[ -n "$prefix" ]]; then
    npm install --prefix "$prefix"
  else
    npm install
  fi
  write_stamp "$stamp_path" "$hash"
}

echo "==> Frontend + Tauri bundle"
install_npm "" "package-lock.json"
install_npm "frontend" "frontend/package-lock.json"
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
