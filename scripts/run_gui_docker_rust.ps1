$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Start-DockerDesktopIfNeeded() {
  if (Get-Command docker -ErrorAction SilentlyContinue) {
    return
  }
  throw "docker.exe not found on PATH. Install Docker Desktop first."
}

function Wait-ForDocker([int]$TimeoutSeconds = 120) {
  $start = Get-Date
  $lastNote = Get-Date
  while ($true) {
    try {
      # Keep this check fast and low-output to avoid apparent hangs.
      # We only need to know the daemon is reachable.
      $null = & docker version --format "{{.Server.Version}}" 2>$null
      if ($LASTEXITCODE -eq 0) { return }
    } catch {}

    if (((Get-Date) - $lastNote).TotalSeconds -ge 6) {
      Write-Host "Waiting for Docker to become ready..." -ForegroundColor Yellow
      $lastNote = Get-Date
    }

    if (((Get-Date) - $start).TotalSeconds -ge $TimeoutSeconds) {
      Write-Host "Docker isn't responding. If Docker Desktop isn't ready, open it and wait for it to finish starting, then rerun this script." -ForegroundColor Red
      exit 1
    }
    Start-Sleep -Seconds 2
  }
}

function Ensure-DockerDesktopRunning() {
  return
}

Start-DockerDesktopIfNeeded
Ensure-DockerDesktopRunning
Write-Host "Tip: if Docker Desktop isn't open/ready, open it first." -ForegroundColor Red
Wait-ForDocker -TimeoutSeconds 180

Write-Host "Building rustbt image (one-time, can take a few minutes)..." -ForegroundColor Yellow
& docker compose build rustbt

# Force GUI to default to Docker runner for Standard Rust.
$env:PROSPERITY_STD_RUST_RUNNER = "docker"

Write-Host "Launching GUI with Standard Rust runner = docker..." -ForegroundColor Green
& "$PSScriptRoot\run_gui.ps1"

