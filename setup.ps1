# One-time setup on a Windows machine. Needs: Python 3.11+, Node.js 20+, internet.
#   .\setup.ps1            install everything and start AgroTwin
#   .\setup.ps1 -NoStart   install only, don't start the servers
# After this, start with: npm start  (or .\run.ps1 dev)
param([switch]$NoStart)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
Set-Location $root

# ── Check prerequisites ─────────────────────────────────────────────────────

Write-Host ""
Write-Host "=============================" -ForegroundColor Cyan
Write-Host "  AgroTwin - Windows Setup"    -ForegroundColor Cyan
Write-Host "=============================" -ForegroundColor Cyan
Write-Host ""

# Python — try "python" and "py" before "python3": on Windows, "python3.exe"
# is often a Microsoft Store alias that opens the Store instead of running Python.
$py = $null
foreach ($cmd in "python", "py", "python3") {
  $found = Get-Command $cmd -ErrorAction SilentlyContinue
  if ($found) {
    try {
      $ver = & $found.Source --version 2>&1
      if ($ver -match "(\d+)\.(\d+)") {
        $major = [int]$Matches[1]; $minor = [int]$Matches[2]
        if ($major -eq 3 -and $minor -ge 11) { $py = $found.Source; break }
      }
    } catch {
      # Microsoft Store alias or broken symlink — skip
    }
  }
}
if (-not $py) {
  Write-Host "ERROR: Python 3.11+ is required but not found on PATH." -ForegroundColor Red
  Write-Host "  Download from https://www.python.org/downloads/"
  Write-Host "  Make sure to check 'Add Python to PATH' during installation."
  exit 1
}
Write-Host "[OK] Python: $py ($(& $py --version 2>&1))" -ForegroundColor Green

# Node.js
$node = Get-Command node -ErrorAction SilentlyContinue
if (-not $node) {
  Write-Host "ERROR: Node.js 20+ is required but not found on PATH." -ForegroundColor Red
  Write-Host "  Download from https://nodejs.org/"
  exit 1
}
$nodeVer = (& node --version 2>&1) -replace "^v", ""
if ([int]($nodeVer.Split(".")[0]) -lt 20) {
  Write-Host "ERROR: Node.js 20+ is required, found v$nodeVer" -ForegroundColor Red
  exit 1
}
Write-Host "[OK] Node.js: v$nodeVer" -ForegroundColor Green
Write-Host ""

# ── Backend virtualenv ───────────────────────────────────────────────────────

$venvGpu = "$root\backend\.venv-gpu\Scripts\python.exe"
$venvCpu = "$root\backend\.venv\Scripts\python.exe"

if (Test-Path $venvGpu) {
  Write-Host "[OK] Backend venv already exists (.venv-gpu)" -ForegroundColor Green
  $backendPy = $venvGpu
} elseif (Test-Path $venvCpu) {
  Write-Host "[OK] Backend venv already exists (.venv)" -ForegroundColor Green
  $backendPy = $venvCpu
} else {
  Write-Host "== Creating backend virtualenv ==" -ForegroundColor Yellow
  & $py -m venv "$root\backend\.venv"
  if ($LASTEXITCODE -ne 0) { Write-Host "Failed to create venv" -ForegroundColor Red; exit 1 }
  $backendPy = $venvCpu

  Write-Host "== Installing Python dependencies (this may take a few minutes) ==" -ForegroundColor Yellow
  & $backendPy -m pip install --upgrade pip -q
  & $backendPy -m pip install -r "$root\backend\requirements.txt"
  if ($LASTEXITCODE -ne 0) { Write-Host "pip install failed" -ForegroundColor Red; exit 1 }
  Write-Host "[OK] Python dependencies installed" -ForegroundColor Green
}
Write-Host ""

# ── Frontend dependencies ────────────────────────────────────────────────────

if (Test-Path "$root\frontend\node_modules") {
  Write-Host "[OK] frontend\node_modules already exists" -ForegroundColor Green
} else {
  Write-Host "== Installing frontend dependencies (npm ci) ==" -ForegroundColor Yellow
  Push-Location "$root\frontend"
  & npm ci
  if ($LASTEXITCODE -ne 0) { Write-Host "npm ci failed" -ForegroundColor Red; Pop-Location; exit 1 }
  Pop-Location
  Write-Host "[OK] Frontend dependencies installed" -ForegroundColor Green
}
Write-Host ""

# ── Relocate database paths (no-op on a fresh clone) ────────────────────────

Push-Location "$root\backend"
& $backendPy -m scripts.relocate_paths 2>$null | Out-Null
Pop-Location

# ── Create first admin account if the database has no users ──────────────────

# init_db() is called by relocate_paths above, so the DB file exists now
$dbFile = "$root\backend\agrotwin.db"
if (-not (Test-Path "$root\Data\agrotwin.db")) { $dbFile = "$root\backend\agrotwin.db" }
if (Test-Path $dbFile) {
  # Check if any users exist (sqlite3 may not be available, so use Python)
  $hasUsers = & $backendPy -c "
import sys; sys.path.insert(0,'.')
from app.database import SessionLocal, init_db
from app import models
init_db(); db = SessionLocal()
print(db.query(models.User).count())
db.close()
" 2>$null
  if ($hasUsers -eq "0") {
    Write-Host "=============================" -ForegroundColor Yellow
    Write-Host "  No login accounts exist yet." -ForegroundColor Yellow
    Write-Host "  Let's create the first admin account." -ForegroundColor Yellow
    Write-Host "=============================" -ForegroundColor Yellow
    $email = Read-Host "  Admin email"
    $name  = Read-Host "  Display name"
    if (-not $email) { $email = "admin@agrotwin.local" }
    if (-not $name)  { $name = "Admin" }
    Push-Location "$root\backend"
    & $backendPy -m scripts.create_user --email $email --name $name --role admin
    Pop-Location
    Write-Host ""
  }
}

# ── Done ─────────────────────────────────────────────────────────────────────

Write-Host "=============================" -ForegroundColor Green
Write-Host "  Setup complete!" -ForegroundColor Green
Write-Host "=============================" -ForegroundColor Green
Write-Host ""

if ($NoStart) {
  Write-Host "Start AgroTwin with:  npm start  (or .\run.ps1 dev)"
} else {
  Write-Host "Starting AgroTwin..." -ForegroundColor Cyan
  Write-Host ""
  & powershell -NoProfile -ExecutionPolicy Bypass -File "$root\run.ps1" dev
}
