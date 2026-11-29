# One-time setup on a Windows machine. Needs: Python 3.11+, Node.js 20+, internet.
#   .\setup.ps1            install everything and start AgroTwin
#   .\setup.ps1 -NoStart   install only, don't start the servers
# After this, start with: npm start  (or .\run.ps1 dev)
# Safe to run again: it only installs what is missing.
# Keep this file ASCII-only: Windows PowerShell 5.1 reads a .ps1 without a BOM
# in the ANSI code page, not UTF-8.
param([switch]$NoStart)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
Set-Location $root

# -- Check prerequisites ------------------------------------------------------

Write-Host ""
Write-Host "=============================" -ForegroundColor Cyan
Write-Host "  AgroTwin - Windows Setup"    -ForegroundColor Cyan
Write-Host "=============================" -ForegroundColor Cyan
Write-Host ""

# Python - try "python" and "py" before "python3": on Windows, "python3.exe"
# is often a Microsoft Store alias that opens the Store instead of running
# Python. -All also finds a real python.exe that a Store alias earlier on PATH
# hides.
$py = $null
:search foreach ($cmd in "python", "py", "python3") {
  foreach ($found in @(Get-Command $cmd -CommandType Application -All -ErrorAction SilentlyContinue)) {
    try {
      $ver = & $found.Source --version 2>&1
      if ("$ver" -match "(\d+)\.(\d+)") {
        $major = [int]$Matches[1]; $minor = [int]$Matches[2]
        if ($major -eq 3 -and $minor -ge 11) { $py = $found.Source; break search }
      }
    } catch {
      # Microsoft Store alias or broken symlink - skip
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

# -- Backend virtualenv -------------------------------------------------------

$venvGpu = "$root\backend\.venv-gpu\Scripts\python.exe"
$venvCpu = "$root\backend\.venv\Scripts\python.exe"
# Written only after pip finished, so an install that failed halfway (no
# internet, a package that would not build) is retried on the next run
# instead of leaving a venv that exists but cannot start the backend.
# run.ps1 checks the same file.
$venvStamp = "$root\backend\.venv\.setup-complete"

if (Test-Path $venvGpu) {
  Write-Host "[OK] Backend venv already exists (.venv-gpu)" -ForegroundColor Green
  $backendPy = $venvGpu
} else {
  $backendPy = $venvCpu
  if (-not (Test-Path $venvCpu)) {
    Write-Host "== Creating backend virtualenv ==" -ForegroundColor Yellow
    & $py -m venv "$root\backend\.venv"
    if ($LASTEXITCODE -ne 0) { Write-Host "Failed to create venv" -ForegroundColor Red; exit 1 }
  }
  if (Test-Path $venvStamp) {
    Write-Host "[OK] Backend venv already exists (.venv)" -ForegroundColor Green
  } else {
    Write-Host "== Installing Python dependencies (this may take a few minutes) ==" -ForegroundColor Yellow
    & $backendPy -m pip install --upgrade pip -q
    & $backendPy -m pip install -r "$root\backend\requirements.txt"
    if ($LASTEXITCODE -ne 0) { Write-Host "pip install failed - fix the error above and run setup again" -ForegroundColor Red; exit 1 }
    Set-Content -Path $venvStamp -Value (Get-Date -Format o)
    Write-Host "[OK] Python dependencies installed" -ForegroundColor Green
  }
}
Write-Host ""

# -- Frontend dependencies ----------------------------------------------------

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

# -- Database -----------------------------------------------------------------

# The backend's Python runs from backend\ so that "import app" resolves. With
# "Stop", Windows PowerShell 5.1 turns any stderr line of a native command
# whose stderr is redirected into a terminating error, so a single Python
# warning would end setup here; exit codes are checked instead.
$ErrorActionPreference = "Continue"
Push-Location "$root\backend"

# stored absolute paths -> this checkout (no-op on a fresh clone). Also
# creates the database (data\agrotwin.db, or under AGROTWIN_DATA_DIR).
& $backendPy -m scripts.relocate_paths 2>$null | Out-Null

# -- Create first admin account if the database has no users -----------------

$userCount = & $backendPy -c "from app.database import SessionLocal, init_db; from app import models; init_db(); db = SessionLocal(); print(db.query(models.User).count()); db.close()" 2>$null
$countOk = $LASTEXITCODE -eq 0
$userCount = "$($userCount | Select-Object -Last 1)".Trim()

if (-not $countOk) {
  Write-Host "Could not read the database to check for login accounts." -ForegroundColor Yellow
  Write-Host "  If you cannot sign in, create one from the backend folder:"
  Write-Host "  & `"$backendPy`" -m scripts.create_user --email you@example.com --name `"Your Name`" --role admin"
  Write-Host ""
} elseif ($userCount -eq "0") {
  Write-Host "=============================" -ForegroundColor Yellow
  Write-Host "  No login accounts exist yet." -ForegroundColor Yellow
  Write-Host "  Let's create the first admin account." -ForegroundColor Yellow
  Write-Host "=============================" -ForegroundColor Yellow
  $email = Read-Host "  Admin email (Enter for admin@agrotwin.local)"
  $name  = Read-Host "  Display name (Enter for Admin)"
  if (-not $email) { $email = "admin@agrotwin.local" }
  if (-not $name)  { $name = "Admin" }
  # create_user asks for the password twice; give a typo another chance
  for ($try = 1; $try -le 3; $try++) {
    & $backendPy -m scripts.create_user --email $email --name $name --role admin
    if ($LASTEXITCODE -eq 0) { break }
    if ($try -lt 3) { Write-Host "  Let's try that again." -ForegroundColor Yellow }
  }
  if ($LASTEXITCODE -eq 0) {
    Write-Host "[OK] Sign in as $email" -ForegroundColor Green
  } else {
    Write-Host "No admin account was created. Create one later from the backend folder:" -ForegroundColor Yellow
    Write-Host "  & `"$backendPy`" -m scripts.create_user --email $email --role admin"
  }
  Write-Host ""
}

Pop-Location
$ErrorActionPreference = "Stop"

# -- Done ---------------------------------------------------------------------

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
