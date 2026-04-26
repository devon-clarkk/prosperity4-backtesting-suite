param(
  [switch]$SkipNodeBuild
)

$ErrorActionPreference = "Stop"

function Require-Command([string]$Name, [string]$Hint) {
  if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
    Write-Host ""
    Write-Host "Missing dependency: $Name" -ForegroundColor Red
    Write-Host $Hint
    exit 1
  }
}

function Ensure-GitClone([string]$Repo, [string]$Dir) {
  if (Test-Path $Dir) {
    Write-Host "==> $Dir already exists, skipping clone."
    return
  }
  Write-Host "==> Cloning $Repo ..."
  git clone $Repo $Dir
}

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

Write-Host "==> Prosperity setup (Windows, no-WSL)"

Require-Command git "Install Git for Windows, then re-run."
Require-Command python "Install Python 3.10+ (and ensure 'python' is on PATH), then re-run."

$pythonVer = & python -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
Write-Host "==> Python detected: $pythonVer"

Write-Host "==> Creating local virtual environment (.venv)..."
if (Test-Path ".venv") {
  # If the directory exists but is missing pyvenv.cfg, it's not a usable venv.
  # This can happen after partial copies, OneDrive sync issues, or interrupted creation.
  if (-not (Test-Path ".venv\\pyvenv.cfg")) {
    Write-Host "==> Existing .venv looks broken (missing pyvenv.cfg). Recreating it..." -ForegroundColor Yellow
    Remove-Item -Recurse -Force ".venv"
  }
}
if (-not (Test-Path ".venv")) { python -m venv .venv }

$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) { throw "Virtualenv python not found at $VenvPython" }

Write-Host "==> Upgrading pip..."
& $VenvPython -m pip install --upgrade pip

Write-Host "==> Ensuring vendor repos..."
if (-not (Test-Path "vendor")) { New-Item -ItemType Directory -Path "vendor" | Out-Null }
Ensure-GitClone "https://github.com/devon-clarkk/imc-prosperity-4-backtester-batch.git" "vendor\imc-prosperity-4-backtester-batch"
Ensure-GitClone "https://github.com/chrispyroberts/imc-prosperity-4.git" "vendor\chrispyroberts"
Ensure-GitClone "https://github.com/Xeeshan85/imc-prosperity-4-backtester.git" "vendor\xeeshan_backtester"

Write-Host "==> Installing backtester + CLI (editable)..."
& $VenvPython -m pip install -e "vendor\imc-prosperity-4-backtester-batch\"
& $VenvPython -m pip install -e "."

if (-not $SkipNodeBuild) {
  Require-Command npm "Install Node.js LTS (includes npm), then re-run. Or re-run with -SkipNodeBuild and build later."

  Write-Host "==> Building visualizer frontend..."
  Push-Location "vendor\xeeshan_backtester\visualizer"
  npm install
  npm run build
  Pop-Location

  Write-Host "==> Copying built visualizer to visualizer_dist/..."
  if (-not (Test-Path "visualizer_dist")) { New-Item -ItemType Directory -Path "visualizer_dist" | Out-Null }
  Copy-Item -Recurse -Force "vendor\xeeshan_backtester\visualizer\dist\*" "visualizer_dist\"
} else {
  Write-Host "==> Skipping Node build (requested)."
  Write-Host "    Note: visualizer auto-open will only work after building visualizer_dist/."
}

Write-Host ""
Write-Host "Setup complete." -ForegroundColor Green
Write-Host "Next:"
Write-Host "  - Run GUI:               .\scripts\run_gui.ps1"
Write-Host "  - Run GUI (Docker StdRust): .\scripts\run_gui_docker_rust.ps1"
Write-Host "  - WSL-enabled setup:     .\scripts\setup_wsl.ps1"
Write-Host "  - CLI help:              .\.venv\Scripts\batch.exe --help"

