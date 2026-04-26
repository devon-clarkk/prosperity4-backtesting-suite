#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

command -v git >/dev/null 2>&1 || { echo "Missing: git"; exit 1; }
command -v python >/dev/null 2>&1 || { echo "Missing: python (3.10+)"; exit 1; }

echo "==> Creating local virtual environment (.venv)..."
if [ -d ".venv" ] && [ ! -f ".venv/pyvenv.cfg" ]; then
  echo "==> Existing .venv looks broken (missing pyvenv.cfg). Recreating it..."
  rm -rf .venv
fi
if [ -d ".venv" ] && [ ! -x ".venv/bin/python" ]; then
  echo "==> Existing .venv is not a Linux venv (missing bin/python). Recreating it..."
  rm -rf .venv
fi
if [ ! -d ".venv" ]; then
  python -m venv .venv
fi

VENV_PY="$ROOT/.venv/bin/python"
"$VENV_PY" -m pip install --upgrade pip

mkdir -p vendor

ensure_clone () {
  local repo="$1"
  local dir="$2"
  if [ -d "$dir" ]; then
    echo "==> $dir already exists, skipping clone."
  else
    echo "==> Cloning $repo ..."
    git clone "$repo" "$dir"
  fi
}

ensure_clone "https://github.com/devon-clarkk/imc-prosperity-4-backtester-batch.git" "vendor/imc-prosperity-4-backtester-batch"
ensure_clone "https://github.com/chrispyroberts/imc-prosperity-4.git" "vendor/chrispyroberts"
ensure_clone "https://github.com/Xeeshan85/imc-prosperity-4-backtester.git" "vendor/xeeshan_backtester"
ensure_clone "https://github.com/GeyzsoN/prosperity_rust_backtester.git" "vendor/prosperity_rust_backtester"

echo "==> Installing backtester + CLI (editable)..."
"$VENV_PY" -m pip install -e "vendor/imc-prosperity-4-backtester-batch/"
"$VENV_PY" -m pip install -e "."

echo "==> Building visualizer frontend..."
command -v npm >/dev/null 2>&1 || { echo "Missing: npm (Node.js LTS)"; exit 1; }
pushd "vendor/xeeshan_backtester/visualizer" >/dev/null
npm install
npm run build
popd >/dev/null

echo "==> Copying built visualizer to visualizer_dist/..."
mkdir -p visualizer_dist
cp -r vendor/xeeshan_backtester/visualizer/dist/* visualizer_dist/

echo ""
echo "Setup complete."
echo "Next: ./scripts/run_gui.sh"

