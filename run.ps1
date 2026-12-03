# Starts AgroTwin on Windows from this folder.
#   .\run.ps1              production: builds the frontend when its source changed, then serves it
#   .\run.ps1 dev          hot-reloading dev servers
#   .\run.ps1 -Lan         also listen on the LAN (0.0.0.0) so phones running
#                          the mobile app can reach :8000 and :3000
#   .\run.ps1 stop         stops servers started by any of the above, even
#                          from another window
# From the repo root, npm start / npm run start:lan / npm run stop call this.
# Backend :8000 from the first Python whose PyTorch sees an NVIDIA GPU
# (AGROTWIN_PYTHON, backend\.venv-gpu, then backend\.venv); on a PC with an
# NVIDIA GPU it refuses to start on the CPU unless .\setup.ps1 -CpuOnly chose
# that. Frontend :3000. Ctrl-C stops both. Logs go to .\logs\.
# Everything project-related stays on this drive: temp files, package caches
# and compiled CUDA kernels live under .\.cache\.
param([ValidateSet("prod", "dev", "stop")][string]$Mode = "prod", [switch]$Lan)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
Set-Location $root
$pidFile = "$root\.cache\run.pid"

function Get-PortOwners {
  @(Get-NetTCPConnection -LocalPort 8000, 3000 -State Listen -ErrorAction SilentlyContinue |
    Select-Object -ExpandProperty OwningProcess -Unique)
}

if ($Mode -eq "stop") {
  # The launcher goes first, with its whole tree (watchfiles, uvicorn, next);
  # killing only uvicorn would let watchfiles start it again.
  $launchers = @()
  if (Test-Path $pidFile) { $launchers += [int](Get-Content $pidFile) }
  $self = [regex]::Escape("$root\run.ps1")
  $launchers += Get-CimInstance Win32_Process |
    Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -match $self -and $_.CommandLine -notmatch '\bstop\b' } |
    Select-Object -ExpandProperty ProcessId
  foreach ($id in $launchers | Sort-Object -Unique) {
    if (Get-Process -Id $id -ErrorAction SilentlyContinue) { & taskkill /PID $id /T /F 2>&1 | Out-Null }
  }
  Remove-Item $pidFile -ErrorAction SilentlyContinue
  # then orphans still holding a port (docs/DEV_NOTES.md, "stale backend")
  foreach ($id in Get-PortOwners) {
    $p = Get-CimInstance Win32_Process -Filter "ProcessId=$id"
    if ($p -and $p.CommandLine -match 'agrotwin|uvicorn app\.main') { & taskkill /PID $id /T /F 2>&1 | Out-Null }
  }
  Start-Sleep -Milliseconds 500
  $left = Get-PortOwners
  if ($left) {
    Write-Host "Port 8000 or 3000 is held by another program (PID $($left -join ', ')), not AgroTwin - left alone."
  } else {
    Write-Host "AgroTwin stopped."
  }
  exit 0
}

if (Get-PortOwners) {
  # A second backend binds :8000 fine on Windows, but the old one keeps
  # answering with old code - so never start twice.
  Write-Host "AgroTwin is already running: http://localhost:3000"
  Write-Host "To restart it: npm run stop, then npm start"
  exit 0
}

foreach ($d in "logs", ".cache\tmp", ".cache\uv", ".cache\pip", ".cache\torch_extensions") {
  New-Item -ItemType Directory -Force -Path (Join-Path $root $d) | Out-Null
}
$env:TEMP = "$root\.cache\tmp"; $env:TMP = $env:TEMP
$env:UV_CACHE_DIR = "$root\.cache\uv"
$env:PIP_CACHE_DIR = "$root\.cache\pip"
$env:TORCH_EXTENSIONS_DIR = "$root\.cache\torch_extensions"

function Find-NvidiaSmiPath {
  $cmd = Get-Command nvidia-smi -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($cmd) { return $cmd.Source }
  foreach ($p in "$env:ProgramFiles\NVIDIA Corporation\NVSMI\nvidia-smi.exe", "$env:SystemRoot\System32\nvidia-smi.exe") {
    if (Test-Path $p) { return $p }
  }
  return $null
}

function Resolve-BackendPython {
  param([string]$RootDir)
  $candidates = @()
  if ($env:AGROTWIN_PYTHON) { $candidates += $env:AGROTWIN_PYTHON }
  $candidates += "$RootDir\backend\.venv-gpu\Scripts\python.exe"
  $candidates += "$RootDir\backend\.venv\Scripts\python.exe"

  $fallback = $null
  $ErrorActionPreference = "Continue"
  foreach ($cand in $candidates) {
    if ((-not $cand) -or (-not (Test-Path $cand))) { continue }
    if (-not $fallback) { $fallback = $cand }
    # one process: a cold "import torch" from an HDD can take a minute
    $dev = & $cand -c "import fastapi, torch, sys; ok = torch.cuda.is_available(); print(torch.cuda.get_device_name(0) if ok else ''); sys.exit(0 if ok else 1)" 2>$null
    if ($LASTEXITCODE -eq 0) {
      $ErrorActionPreference = "Stop"
      return @{ Python = $cand; HasCuda = $true; Device = "$($dev | Select-Object -Last 1)".Trim() }
    }
  }
  $ErrorActionPreference = "Stop"
  return @{ Python = $fallback; HasCuda = $false; Device = $null }
}

$gpuStamp = "$root\backend\.venv-gpu\.setup-complete"
$cpuStamp = "$root\backend\.venv\.setup-complete"
# written by .\setup.ps1 -CpuOnly on an NVIDIA machine: the CPU was chosen
$cpuOnlyFlag = "$root\backend\.venv\.cpu-only"
# nvidia-smi installed = an NVIDIA machine, even when it fails right now: a
# broken driver must lead to setup.ps1 naming the problem, not to the CPU
$smiPath = Find-NvidiaSmiPath
$hasGpu = [bool]$smiPath

$resolved = Resolve-BackendPython -RootDir $root
$python = $resolved.Python

$pythonHealthy = $false
if ($python) {
  $ErrorActionPreference = "Continue"
  & $python -c "import fastapi, uvicorn" 2>$null | Out-Null
  $pythonHealthy = ($LASTEXITCODE -eq 0)
  $ErrorActionPreference = "Stop"
}

$cpuVenvIncomplete = (-not $resolved.HasCuda) -and (Test-Path "$root\backend\.venv\Scripts\python.exe") -and (-not (Test-Path $cpuStamp))
$gpuVenvNeeded = $hasGpu -and (-not $resolved.HasCuda) -and (-not (Test-Path $cpuOnlyFlag))
$needSetup = (-not $pythonHealthy) -or $cpuVenvIncomplete -or $gpuVenvNeeded -or (-not (Test-Path "$root\frontend\node_modules"))
if ($needSetup) {
  if (Test-Path "$root\setup.ps1") {
    Write-Host "Dependencies not ready - running setup.ps1 (GPU-first)..." -ForegroundColor Yellow
    & powershell -NoProfile -ExecutionPolicy Bypass -File "$root\setup.ps1" -NoStart
    if ($LASTEXITCODE -ne 0) {
      Write-Host "Setup did not finish - fix the error above, then run npm start again." -ForegroundColor Red
      exit 1
    }
    $resolved = Resolve-BackendPython -RootDir $root
    $python = $resolved.Python
  }
  if (-not $python) {
    Write-Host "No backend virtualenv found. Run .\setup.ps1 first, or manually:" -ForegroundColor Red
    Write-Host "  python -m venv backend\.venv"
    Write-Host "  backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt"
    exit 1
  }
  if (-not (Test-Path "$root\frontend\node_modules")) {
    Write-Host "frontend\node_modules missing. Run .\setup.ps1 first, or: cd frontend; npm ci" -ForegroundColor Red
    exit 1
  }
}

if ($resolved.HasCuda) {
  Write-Host "Processing on the GPU: $($resolved.Device) ($python)" -ForegroundColor Green
} elseif ($hasGpu -and -not (Test-Path $cpuOnlyFlag)) {
  # setup.ps1 refuses to leave an NVIDIA machine on the CPU; this is a backend
  # Python that lost its CUDA PyTorch afterwards (e.g. a driver update)
  Write-Host "ERROR: this PC has an NVIDIA GPU but the backend's PyTorch cannot use it ($python)." -ForegroundColor Red
  Write-Host "  Run .\setup.ps1 to repair it, or .\setup.ps1 -CpuOnly to run on the CPU." -ForegroundColor Red
  exit 1
} else {
  Write-Host "WARNING: processing runs on the CPU (slow) - no CUDA PyTorch backend is active." -ForegroundColor Yellow
  Write-Host "  With an NVIDIA card: install its driver, then run .\setup.ps1" -ForegroundColor Yellow
}

# Ask AI: the backend's default Ollama address is :11435 (the ollama-agrotwin
# service on Linux), but the Ollama app for Windows listens on :11434
if (-not $env:AGROTWIN_OLLAMA_BASE_URL) {
  foreach ($port in 11435, 11434) {
    if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
      $env:AGROTWIN_OLLAMA_BASE_URL = "http://127.0.0.1:$port"
      break
    }
  }
}

# stored absolute paths -> this checkout (no-op when nothing moved). Also moves
# map files an older version kept in frontend\public into data\field-files,
# once, and says so on stderr: shown here, under "Continue" because Windows
# PowerShell 5.1 turns a redirected stderr line into a terminating error.
Push-Location "$root\backend"
$ErrorActionPreference = "Continue"
& $python -m scripts.relocate_paths 2>&1 | ForEach-Object {
  if ($_ -is [System.Management.Automation.ErrorRecord]) { Write-Host $_.ToString() }
}
$ErrorActionPreference = "Stop"
Pop-Location

$bind = if ($Lan) { "0.0.0.0" } else { "127.0.0.1" }
$backendArgs = "-m uvicorn app.main:app --host $bind --port 8000"
# Dev reload watches app\ only: the API never imports backend\scripts (the GPU
# pipeline), so edits there must not restart it.
if ($Mode -eq "dev") {
  # uvicorn's own --reload cannot restart its worker here: on Windows it sends
  # CTRL_C_EVENT, which never stops the worker in this hidden console, and the
  # reloader then waits forever (verified 2026-09-18). watchfiles restarts the
  # whole uvicorn process with TerminateProcess instead, which works.
  $backendArgs = "-m watchfiles --filter python --target-type command `"$python $backendArgs`" app"
}
# The backend gets its own (hidden) console. On Windows, uvicorn --reload
# restarts its worker with CTRL_C_EVENT, which is delivered to every process
# on the same console; with -NoNewWindow that Ctrl-C also hit this script and
# the frontend, so every reload took the whole stack down.
$backend = Start-Process -FilePath $python -ArgumentList $backendArgs -WorkingDirectory "$root\backend" -PassThru -WindowStyle Hidden `
  -RedirectStandardOutput "$root\logs\backend.log" -RedirectStandardError "$root\logs\backend.err.log"

$next = "node_modules\next\dist\bin\next"
if ($Mode -eq "dev") {
  $frontendArgs = "$next dev --webpack -H $bind -p 3000"
} else {
  # rebuild when the source changed since the last build, or the old frontend keeps being served
  $buildId = "$root\frontend\.next\BUILD_ID"
  $stale = -not (Test-Path $buildId)
  if (-not $stale) {
    $built = (Get-Item $buildId).LastWriteTime
    $sources = "app", "components", "lib", "next.config.ts", "package.json" | ForEach-Object { "$root\frontend\$_" }
    $stale = [bool](Get-ChildItem $sources -Recurse -File -ErrorAction SilentlyContinue |
      Where-Object { $_.LastWriteTime -gt $built } | Select-Object -First 1)
  }
  if ($stale) {
    Write-Host "Building the frontend (source changed since the last build)..."
    Push-Location "$root\frontend"
    & node scripts\copy-cesium.mjs
    & node $next build
    Pop-Location
  }
  $frontendArgs = "$next start -H $bind -p 3000"
}
$frontend = Start-Process -FilePath "node" -ArgumentList $frontendArgs -WorkingDirectory "$root\frontend" -PassThru -NoNewWindow `
  -RedirectStandardOutput "$root\logs\frontend.log" -RedirectStandardError "$root\logs\frontend.err.log"

Write-Host "AgroTwin: http://localhost:3000   (API docs: http://localhost:8000/docs)   mode=$Mode"
if ($Lan) {
  $ip = (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" } | Select-Object -First 1).IPAddress
  if ($ip) { Write-Host "LAN: http://${ip}:3000  API http://${ip}:8000  (use these in mobile\.env; allow ports 3000/8000 in Windows Firewall)" }
}
Write-Host "Logs: logs\backend.log, logs\frontend.log   Ctrl-C stops both servers."
if (-not $env:AGROTWIN_OLLAMA_BASE_URL) {
  Write-Host "Note: Ollama is not running, so Ask AI can't use the local model - start the Ollama app, then npm start again."
}
Set-Content -Path $pidFile -Value $PID
try {
  while (-not $backend.HasExited -and -not $frontend.HasExited) { Start-Sleep -Seconds 1 }
  if ($backend.HasExited) { Write-Host "backend exited ($($backend.ExitCode)) - see logs\backend.err.log" }
  if ($frontend.HasExited) { Write-Host "frontend exited ($($frontend.ExitCode)) - see logs\frontend.err.log" }
} finally {
  # Kill the whole trees: watchfiles/uvicorn and next both spawn children,
  # and an orphaned child keeps the port and answers with stale code.
  foreach ($p in $backend, $frontend) {
    if ($p -and -not $p.HasExited) { & taskkill /PID $p.Id /T /F 2>&1 | Out-Null }
  }
  Remove-Item $pidFile -ErrorAction SilentlyContinue
}
