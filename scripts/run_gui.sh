#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ -x ".venv/bin/prosperity-gui" ]; then
  exec ".venv/bin/prosperity-gui"
fi

exec ".venv/bin/python" "gui.py"

