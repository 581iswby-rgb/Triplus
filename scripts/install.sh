#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
BUILD_HUD=0
SKIP_PIP=0

for arg in "$@"; do
  case "$arg" in
    --with-hud) BUILD_HUD=1 ;;
    --skip-pip) SKIP_PIP=1 ;;
    -h|--help)
      echo "Usage: ./scripts/install.sh [--with-hud] [--skip-pip]"
      echo "  --with-hud  Also build native macOS TriplusHUD.app into ./dist/"
      echo "  --skip-pip  Skip pip editable install (only register Antigravity skill & init config)"
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 2
      ;;
  esac
done

PYTHON_BIN="${TRIPLUS_PYTHON:-$(command -v python3 || true)}"
if [ -z "$PYTHON_BIN" ]; then
  echo "Error: python3 (>= 3.10) is required." >&2
  exit 1
fi

if [ "$SKIP_PIP" -eq 0 ]; then
  echo "[1/3] Installing triplus CLI package (editable, zero external deps)..."
  if ! "$PYTHON_BIN" -m pip install --no-build-isolation --no-deps --user -e "$REPO_ROOT" 2>/dev/null; then
    echo "Notice: pip install skipped (PEP 668 / no pip). You can still run via PYTHONPATH=\"$REPO_ROOT/src\" python3 -m triplus"
  fi
fi

echo "[2/3] Registering Triplus skill in ~/.gemini/config/skills.json & initializing default config..."
PYTHONPATH="$REPO_ROOT/src" "$PYTHON_BIN" -m triplus install --init-config

if [ "$BUILD_HUD" -eq 1 ]; then
  if [ "$(uname -s)" = "Darwin" ]; then
    echo "[3/3] Building native macOS TriplusHUD.app..."
    bash "$REPO_ROOT/macos/TriplusHUD/build_hud.sh" "$REPO_ROOT/dist/TriplusHUD.app"
  else
    echo "[3/3] Skipping macOS HUD on $(uname -s); use 'triplus dashboard' for the web concentric-ring dashboard."
  fi
fi

echo ""
echo "Running triplus doctor..."
PYTHONPATH="$REPO_ROOT/src" "$PYTHON_BIN" -m triplus doctor || true
