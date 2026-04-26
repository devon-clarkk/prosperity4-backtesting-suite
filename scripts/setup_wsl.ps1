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

function Ensure-WSLUbuntuAndRust() {
  Write-Host "==> Ensuring WSL2 Ubuntu + Rust toolchain (for Standard Rust backtester)..."

  $distros = (& wsl -l -q) 2>$null
  $distroList = @()
  if ($distros) {
    $distroList = ($distros | ForEach-Object { $_.ToString().Trim() }) | Where-Object { $_ -ne "" }
  }

  if (-not ($distroList -contains "Ubuntu")) {
    Write-Host "==> Ubuntu WSL distro not found. Installing it now (may require admin + reboot)..." -ForegroundColor Yellow
    Start-Process -FilePath "wsl.exe" -ArgumentList "--install -d Ubuntu" -WindowStyle Normal
    Write-Host ""
    Write-Host "Ubuntu installation has been started." -ForegroundColor Yellow
    Write-Host "If Windows asks you to reboot, reboot and then re-run:" -ForegroundColor Yellow
    Write-Host "  .\scripts\setup_wsl.ps1" -ForegroundColor Yellow
    Write-Host ""
    Write-Host "If Ubuntu opens a first-run prompt, complete it once, then re-run this setup script." -ForegroundColor Yellow
    exit 0
  }

  # If Ubuntu exists but hasn't been initialized yet, WSL commands can hang.
  $probe = Start-Job -ScriptBlock { wsl -d Ubuntu -u root sh -lc "echo ready" }
  $ready = $false
  try { $ready = (Wait-Job $probe -Timeout 10) -ne $null } catch { $ready = $false }
  if (-not $ready) {
    try { Stop-Job $probe -Force | Out-Null } catch {}
    Write-Host ""
    Write-Host "Ubuntu WSL is installed but not initialized yet." -ForegroundColor Yellow
    Write-Host "One-time step: open the Ubuntu app (or run: wsl -d Ubuntu) and complete the first-run prompt." -ForegroundColor Yellow
    Write-Host "Then re-run: .\scripts\setup_wsl.ps1" -ForegroundColor Yellow
    exit 0
  }
  Receive-Job $probe | Out-Null
  Remove-Job $probe | Out-Null

  # Install build deps + Rust in Ubuntu, then install rust_backtester binary if missing.
  $installCmd = @(
    "set -e",
    "command -v rust_backtester >/dev/null 2>&1 && { echo 'rust_backtester already installed.'; exit 0; }",
    "apt-get update",
    "apt-get install -y build-essential curl pkg-config ca-certificates python3-dev python3-pip python3-jsonpickle",
    "if ! command -v rustup >/dev/null 2>&1; then RUSTUP_INIT_SKIP_PATH_CHECK=yes curl https://sh.rustup.rs -sSf | sh -s -- -y; fi",
    ". /root/.cargo/env",
    "rustup set profile minimal",
    "rustup toolchain install nightly -c cargo -c rustc",
    "PYO3_PYTHON=python3 cargo +nightly install rust_backtester --locked --root /usr/local"
  ) -join "; "

  Write-Host "==> Installing rust_backtester inside Ubuntu (this can take a few minutes the first time)..."
  & wsl -d Ubuntu -u root sh -lc $installCmd
}

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

Write-Host "==> Prosperity setup (Windows, WSL-enabled)"

Require-Command git "Install Git for Windows, then re-run."
Require-Command python "Install Python 3.10+ (and ensure 'python' is on PATH), then re-run."
Require-Command wsl "Install WSL (Windows Subsystem for Linux), then re-run."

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
Ensure-GitClone "https://github.com/GeyzsoN/prosperity_rust_backtester.git" "vendor\prosperity_rust_backtester"

Write-Host "==> Installing backtester + CLI (editable)..."
& $VenvPython -m pip install -e "vendor\imc-prosperity-4-backtester-batch\"
& $VenvPython -m pip install -e "."

# Standard Rust backtester support (WSL2 + Ubuntu)
Ensure-WSLUbuntuAndRust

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
Write-Host "  - Run GUI (WSL):    .\scripts\run_gui_wsl.ps1"
Write-Host "  - Run GUI (Docker): .\scripts\run_gui_docker_rust.ps1"
Write-Host "  - CLI help:         .\.venv\Scripts\batch.exe --help"

