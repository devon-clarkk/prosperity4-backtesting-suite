$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Py = Join-Path $Root ".venv\Scripts\python.exe"
$Pyw = Join-Path $Root ".venv\Scripts\pythonw.exe"
if (Test-Path $Py) {
  $Cfg = Join-Path $Root ".venv\pyvenv.cfg"
  if (-not (Test-Path $Cfg)) {
    throw @"
Found .venv\Scripts\python.exe but .venv\pyvenv.cfg is missing.

This means the virtual environment is corrupted/incomplete.

Fix:
  Remove-Item -Recurse -Force .venv
  .\scripts\setup.ps1
"@
  }
  # Launch detached so PowerShell doesn't look "hung" while the GUI is open.
  # Also capture stdout/stderr so failures aren't silent.
  $LogDir = Join-Path $Root "results"
  if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory -Path $LogDir | Out-Null }
  $OutLogPath = Join-Path $LogDir "gui_launch.stdout.log"
  $ErrLogPath = Join-Path $LogDir "gui_launch.stderr.log"

  # Prefer pythonw.exe so we don't open a new terminal window.
  $Exe = $Py
  if (Test-Path $Pyw) { $Exe = $Pyw }

  $p = Start-Process `
    -FilePath $Exe `
    -ArgumentList @("gui.py") `
    -WorkingDirectory $Root `
    -RedirectStandardOutput $OutLogPath `
    -RedirectStandardError $ErrLogPath `
    -PassThru

  Start-Sleep -Milliseconds 700
  if ($p.HasExited) {
    Write-Host ""
    Write-Host "GUI process exited immediately. Last log lines:" -ForegroundColor Yellow
    if (Test-Path $ErrLogPath) { Get-Content $ErrLogPath -Tail 80 }
    if (Test-Path $OutLogPath) { Get-Content $OutLogPath -Tail 80 }
    throw "GUI failed to launch. See: $ErrLogPath"
  }

  Write-Host "GUI launched (PID $($p.Id)). Logs: $OutLogPath , $ErrLogPath"
  exit 0
}

throw "Could not find .venv. Run: .\scripts\setup.ps1"

