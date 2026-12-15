#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
PYTHON_BIN="${TRIPLUS_PYTHON:-$(command -v python3 || true)}"

if [ -n "$PYTHON_BIN" ]; then
  PYTHONPATH="$REPO_ROOT/src" "$PYTHON_BIN" -m triplus uninstall || true
fi

if [ "$(uname -s)" = "Darwin" ]; then
  pkill -x TriplusHUD 2>/dev/null || true
fi

echo "Triplus skill registration removed. User config (~/.config/triplus) and state (~/.local/state/triplus) were preserved; delete them manually if desired."
