# One-time setup on a Windows machine. Needs: Python 3.11+, Node.js 20+, internet.
# GPU-only on an NVIDIA machine: creates backend\.venv-gpu with CUDA PyTorch,
# requirements.txt and the requirements-gpu.txt extras (gsplat, pycolmap,
# ultralytics - prebuilt wheels, no compiler needed to install). If that fails
# setup stops with the reason; it never drops to the CPU on its own. Only a PC
# without an NVIDIA GPU, or -CpuOnly, gets the CPU venv (.venv).
#   .\setup.ps1            install everything and start AgroTwin
#   .\setup.ps1 -NoStart   install only, don't start the servers
#   .\setup.ps1 -CpuOnly   CPU-only venv (.venv) even on an NVIDIA machine;
#                          run.ps1 then stops asking for the GPU setup
#   .\setup.ps1 -SkipOdm   don't download the detailed-map program now (about
#                          9 GB; the first detailed map downloads it instead)
# Detailed maps (OpenDroneMap) run in Docker on the GPU: with Docker Desktop
# installed and running, setup checks it reaches the GPU and downloads the ODM
# image once; AgroTwin then switches detailed maps on by itself.
# After this, start with: npm start  (or .\run.ps1 dev)
# Safe to run again: it only installs what is missing.
# Keep this file ASCII-only: Windows PowerShell 5.1 reads a .ps1 without a BOM
# in the ANSI code page, not UTF-8.
param([switch]$NoStart, [switch]$CpuOnly, [switch]$SkipOdm)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
Set-Location $root

function Find-Python311Plus {
  $fallback = $null
  $candidates = New-Object System.Collections.Generic.List[string]

  $pyLauncher = Get-Command py -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($pyLauncher) {
    $ErrorActionPreference = "Continue"
    foreach ($tag in "-3.11", "-3.12", "-3.13") {
      try {
        $exe = & $pyLauncher.Source $tag -c "import sys; print(sys.executable)" 2>$null
        if (($LASTEXITCODE -eq 0) -and $exe) {
          $exePath = "$($exe | Select-Object -Last 1)".Trim()
          if ($exePath -and (Test-Path $exePath)) { $candidates.Add($exePath) }
        }
      } catch { }
    }
    $ErrorActionPreference = "Stop"
  }

  foreach ($cmd in "python", "py", "python3") {
    foreach ($found in @(Get-Command $cmd -CommandType Application -All -ErrorAction SilentlyContinue)) {
      if ($found.Source -and -not $candidates.Contains($found.Source)) {
        $candidates.Add($found.Source)
      }
    }
  }

  $ErrorActionPreference = "Continue"
  foreach ($cand in $candidates) {
    try {
      $ver = & $cand --version 2>&1
      if (($LASTEXITCODE -eq 0) -and ("$ver" -match "(\d+)\.(\d+)")) {
        $major = [int]$Matches[1]; $minor = [int]$Matches[2]
        if (($major -eq 3) -and ($minor -ge 11)) {
          if ($minor -le 13) {
            $ErrorActionPreference = "Stop"
            return $cand
          }
          if (-not $fallback) { $fallback = $cand }
        }
      }
    } catch { }
  }
  $ErrorActionPreference = "Stop"
  return $fallback
}

function Find-NvidiaSmi {
  $cmd = Get-Command nvidia-smi -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($cmd) { return $cmd.Source }
  foreach ($p in "$env:ProgramFiles\NVIDIA Corporation\NVSMI\nvidia-smi.exe", "$env:SystemRoot\System32\nvidia-smi.exe") {
    if (Test-Path $p) { return $p }
  }
  return $null
}

function Find-CudaToolkit {
  foreach ($envDir in $env:CUDA_HOME, $env:CUDA_PATH) {
    if ($envDir -and (Test-Path (Join-Path $envDir "bin\nvcc.exe"))) {
      return $envDir
    }
  }
  $cudaBase = "$env:ProgramFiles\NVIDIA GPU Computing Toolkit\CUDA"
  if (Test-Path $cudaBase) {
    $dirs = @(Get-ChildItem $cudaBase -Directory -ErrorAction SilentlyContinue | Sort-Object {
      try { [version]($_.Name.TrimStart("v")) } catch { [version]"0.0" }
    })
    if ($dirs.Count -gt 0) {
      $latest = $dirs[-1].FullName
      if (Test-Path (Join-Path $latest "bin\nvcc.exe")) { return $latest }
    }
  }
  $nvcc = Get-Command nvcc -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($nvcc) {
    return (Split-Path (Split-Path $nvcc.Source -Parent) -Parent)
  }
  return $null
}

function Find-Vcvars64 {
  $vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
  if (Test-Path $vswhere) {
    $ErrorActionPreference = "Continue"
    $inst = & $vswhere -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -latest -property installationPath 2>$null
    $ErrorActionPreference = "Stop"
    if ($inst) {
      $vc = Join-Path ("$inst".Trim()) "VC\Auxiliary\Build\vcvars64.bat"
      if (Test-Path $vc) { return $vc }
    }
  }
  foreach ($ver in "18", "2022", "17", "2019") {
    foreach ($ed in "BuildTools", "Community", "Professional", "Enterprise") {
      $vc = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\$ver\$ed\VC\Auxiliary\Build\vcvars64.bat"
      if (Test-Path $vc) { return $vc }
      $vc64 = "$env:ProgramFiles\Microsoft Visual Studio\$ver\$ed\VC\Auxiliary\Build\vcvars64.bat"
      if (Test-Path $vc64) { return $vc64 }
    }
  }
  return $null
}

function Select-CudaWheelTag([int]$DriverMajor, [int]$DriverMinor, $CudaHome) {
  if ($env:AGROTWIN_CUDA_TAG) { return $env:AGROTWIN_CUDA_TAG.Trim() }
  $eff = $DriverMajor * 100 + $DriverMinor
  if ($CudaHome) {
    $nvccExe = Join-Path $CudaHome "bin\nvcc.exe"
    if (Test-Path $nvccExe) {
      $ErrorActionPreference = "Continue"
      $nvccOut = (& $nvccExe --version 2>&1) -join "`n"
      $ErrorActionPreference = "Stop"
      if ($nvccOut -match "release\s+(\d+)\.(\d+)") {
        $tkVer = ([int]$Matches[1]) * 100 + ([int]$Matches[2])
        if ($tkVer -lt $eff) { $eff = $tkVer }
      }
    }
  }
  if ($eff -ge 1300) { return "cu130" }
  if ($eff -ge 1208) { return "cu128" }
  if ($eff -ge 1206) { return "cu126" }
  if ($eff -ge 1204) { return "cu124" }
  if ($eff -ge 1201) { return "cu121" }
  if ($eff -ge 1108) { return "cu118" }
  return $null
}

function Get-GpuInfo {
  $smi = Find-NvidiaSmi
  if (-not $smi) { return @{ Available = $false } }

  $ErrorActionPreference = "Continue"
  $header = (& $smi 2>&1) -join "`n"
  $smiExit = $LASTEXITCODE
  $gpuName = (& $smi --query-gpu=name --format=csv,noheader 2>$null | Select-Object -First 1)
  $ErrorActionPreference = "Stop"

  # An NVIDIA card whose driver cannot be used is reported as a Problem, not
  # as "no GPU": setup must not quietly build the CPU venv on such a machine.
  if ($smiExit -ne 0) {
    return @{ Available = $false; Problem = "nvidia-smi is installed but failed - the NVIDIA driver is not working (reinstall it and restart)" }
  }
  if ($header -notmatch "CUDA(?:\s+UMD)?\s+Version:\s*(\d+)\.(\d+)") {
    return @{ Available = $false; Problem = "could not read the driver's CUDA version from nvidia-smi (update the NVIDIA driver)" }
  }
  $drvMajor = [int]$Matches[1]; $drvMinor = [int]$Matches[2]
  $cudaHome = Find-CudaToolkit
  $cudaTag = Select-CudaWheelTag $drvMajor $drvMinor $cudaHome
  if (-not $cudaTag) {
    return @{ Available = $false; Problem = "the NVIDIA driver supports only CUDA $drvMajor.$drvMinor, too old for PyTorch (update the driver)" }
  }

  $vcvars = Find-Vcvars64
  $hasBuildTools = [bool]($cudaHome -and (($vcvars -ne $null) -or (Get-Command cl -ErrorAction SilentlyContinue)))
  return @{
    Available     = $true
    Name          = if ($gpuName) { "$gpuName".Trim() } else { "NVIDIA GPU" }
    DriverCuda    = "$drvMajor.$drvMinor"
    CudaTag       = $cudaTag
    CudaHome      = $cudaHome
    Vcvars        = $vcvars
    HasBuildTools = $hasBuildTools
  }
}

function Invoke-PipInstall([string]$PyExe, $UvCmd, [string[]]$PipArgs) {
  $ErrorActionPreference = "Continue"
  if ($UvCmd) {
    & $UvCmd.Source pip install --python $PyExe @PipArgs
  } else {
    & $PyExe -m pip install @PipArgs
  }
  $code = $LASTEXITCODE
  $ErrorActionPreference = "Stop"
  return ($code -eq 0)
}

function Invoke-PipUninstall([string]$PyExe, $UvCmd, [string]$PackageName) {
  $ErrorActionPreference = "Continue"
  if ($UvCmd) {
    & $UvCmd.Source pip uninstall --python $PyExe $PackageName 2>$null | Out-Null
  } else {
    & $PyExe -m pip uninstall -y $PackageName 2>$null | Out-Null
  }
  $ErrorActionPreference = "Stop"
}

function Ensure-Venv([string]$BasePy, [string]$VenvDir, $UvCmd) {
  $venvPy = Join-Path $VenvDir "Scripts\python.exe"
  if (Test-Path $venvPy) { return $true }
  Write-Host "== Creating virtualenv ($VenvDir) ==" -ForegroundColor Yellow
  $ErrorActionPreference = "Continue"
  & $BasePy -m venv $VenvDir
  $code = $LASTEXITCODE
  if (($code -ne 0) -and $UvCmd) {
    & $UvCmd.Source venv --seed --python $BasePy $VenvDir
    $code = $LASTEXITCODE
  }
  $ErrorActionPreference = "Stop"
  return (($code -eq 0) -and (Test-Path $venvPy))
}

function Test-BackendEnv([string]$PyExe, [switch]$RequireCuda) {
  if (-not (Test-Path $PyExe)) { return $false }
  $code = if ($RequireCuda) {
    "import fastapi, uvicorn, numpy, cv2, rasterio, torch, sys; sys.exit(0 if torch.cuda.is_available() else 1)"
  } else {
    "import fastapi, uvicorn, numpy, cv2, rasterio"
  }
  $ErrorActionPreference = "Continue"
  & $PyExe -c $code 2>$null | Out-Null
  $ok = ($LASTEXITCODE -eq 0)
  $ErrorActionPreference = "Stop"
  return $ok
}

function Test-GpuExtras([string]$PyExe) {
  # Training OP's AI help needs Ultralytics 8.4 (backend/requirements-gpu.txt)
  if (-not (Test-Path $PyExe)) { return $false }
  $ErrorActionPreference = "Continue"
  & $PyExe -c "import gsplat, pycolmap, plyfile, ultralytics, cv2, torch, sys; sys.exit(0 if torch.cuda.is_available() and tuple(int(n) for n in ultralytics.__version__.split('.')[:2]) >= (8, 4) else 1)" 2>$null | Out-Null
  $ok = ($LASTEXITCODE -eq 0)
  $ErrorActionPreference = "Stop"
  return $ok
}

function Get-GpuExtrasSpecs([string]$ReqGpuPath) {
  $specs = New-Object System.Collections.Generic.List[string]
  foreach ($raw in (Get-Content $ReqGpuPath)) {
    $line = ($raw -replace "#.*$", "").Trim()
    if (-not $line) { continue }
    if ($line -match "^-r\s+") { continue }
    if ($line -match "^(torch|torchvision)\b") { continue }
    $specs.Add($line)
  }
  return @($specs)
}

function Install-GpuExtras([string]$PyExe, $UvCmd) {
  $specs = Get-GpuExtrasSpecs "$root\backend\requirements-gpu.txt"
  if ($specs.Count -eq 0) { return $true }

  # All prebuilt wheels: gsplat is pure Python (it compiles its CUDA kernels on
  # first use, via run_gpu.ps1), pycolmap ships binaries. So no compiler is
  # needed here, and no PyTorch index either: torch is installed already and
  # satisfies them. (With uv an extra index would be searched before PyPI.)
  Write-Host "== Installing GPU extras (gsplat, pycolmap, ultralytics) ==" -ForegroundColor Yellow
  if (-not (Invoke-PipInstall $PyExe $UvCmd $specs)) { return $false }

  # ultralytics pulls opencv-python, which shadows opencv-python-headless
  Invoke-PipUninstall $PyExe $UvCmd "opencv-python"
  if ($UvCmd) {
    $ErrorActionPreference = "Continue"
    & $UvCmd.Source pip install --python $PyExe --reinstall --no-deps opencv-python-headless
    $ErrorActionPreference = "Stop"
  } else {
    Invoke-PipInstall $PyExe $null @("--force-reinstall", "--no-deps", "opencv-python-headless") | Out-Null
  }

  return (Test-GpuExtras $PyExe)
}

# -- Check prerequisites ------------------------------------------------------

Write-Host ""
Write-Host "=============================" -ForegroundColor Cyan
Write-Host "  AgroTwin - Windows Setup"    -ForegroundColor Cyan
Write-Host "=============================" -ForegroundColor Cyan
Write-Host ""

$py = Find-Python311Plus
if (-not $py) {
  Write-Host "ERROR: Python 3.11+ is required but not found on PATH." -ForegroundColor Red
  Write-Host "  Download from https://www.python.org/downloads/"
  Write-Host "  Make sure to check 'Add Python to PATH' during installation."
  exit 1
}
Write-Host "[OK] Python: $py ($(& $py --version 2>&1))" -ForegroundColor Green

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

# Keep caches and temp files on this drive under .cache\
foreach ($d in "logs", ".cache\tmp", ".cache\uv", ".cache\pip", ".cache\torch_extensions") {
  New-Item -ItemType Directory -Force -Path (Join-Path $root $d) | Out-Null
}
$env:TEMP = "$root\.cache\tmp"; $env:TMP = $env:TEMP
$env:UV_CACHE_DIR = "$root\.cache\uv"
$env:PIP_CACHE_DIR = "$root\.cache\pip"
$env:TORCH_EXTENSIONS_DIR = "$root\.cache\torch_extensions"

$uvCmd = Get-Command uv -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if ($uvCmd) {
  Write-Host "[OK] Package manager: uv ($($uvCmd.Source))" -ForegroundColor Green
}

$gpuInfo = if ($CpuOnly) { @{ Available = $false } } else { Get-GpuInfo }
if ($gpuInfo.Problem) {
  Write-Host "ERROR: NVIDIA GPU found, but $($gpuInfo.Problem)." -ForegroundColor Red
  Write-Host "  Driver downloads: https://www.nvidia.com/Download/index.aspx"
  Write-Host "  To run on the CPU anyway (much slower): .\setup.ps1 -CpuOnly"
  exit 1
}
if ($gpuInfo.Available) {
  Write-Host "[OK] NVIDIA GPU detected: $($gpuInfo.Name) (driver CUDA $($gpuInfo.DriverCuda), wheel $($gpuInfo.CudaTag))" -ForegroundColor Green
} elseif ($CpuOnly) {
  Write-Host "[INFO] -CpuOnly specified: skipping GPU setup." -ForegroundColor Yellow
} else {
  Write-Host "[WARN] No NVIDIA GPU detected via nvidia-smi - setup will fall back to CPU (.venv)." -ForegroundColor Yellow
}
Write-Host ""

# -- Backend virtualenv (GPU-first) -------------------------------------------

$venvGpuDir   = "$root\backend\.venv-gpu"
$venvGpu      = "$venvGpuDir\Scripts\python.exe"
$venvGpuStamp = "$venvGpuDir\.setup-complete"
$venvCpuDir   = "$root\backend\.venv"
$venvCpu      = "$venvCpuDir\Scripts\python.exe"
$venvCpuStamp = "$venvCpuDir\.setup-complete"
# written only by -CpuOnly on an NVIDIA machine: run.ps1 then starts on the CPU
# instead of running this setup again for the GPU
$cpuOnlyFlag  = "$venvCpuDir\.cpu-only"
$backendPy    = $null

if (-not $CpuOnly -and $gpuInfo.Available) {
  Remove-Item "$venvCpuDir\.cpu-only", "$venvCpuDir\.gpu-fallback-tried" -ErrorAction SilentlyContinue
  if ((Test-Path $venvGpu) -and (Test-BackendEnv $venvGpu -RequireCuda)) {
    if (-not (Test-Path $venvGpuStamp)) {
      Set-Content -Path $venvGpuStamp -Value "$($gpuInfo.Name) ($($gpuInfo.CudaTag))"
    }
    Write-Host "[OK] Backend GPU venv ready (.venv-gpu)" -ForegroundColor Green
    $backendPy = $venvGpu
  } else {
    if (Ensure-Venv $py $venvGpuDir $uvCmd) {
      if (-not $uvCmd) {
        $ErrorActionPreference = "Continue"
        & $venvGpu -m pip install --upgrade pip -q
        $ErrorActionPreference = "Stop"
      }
      $ErrorActionPreference = "Continue"
      & $venvGpu -c "pass" 2>$null | Out-Null
      $venvRuns = ($LASTEXITCODE -eq 0)
      $ErrorActionPreference = "Stop"
      if (-not $venvRuns) {
        Write-Host "ERROR: backend\.venv-gpu cannot start here - it was made on another PC, whose Python this PC lacks." -ForegroundColor Red
        Write-Host "  Delete the backend\.venv-gpu folder, then run .\setup.ps1 again."
        exit 1
      }
      $cudaIdx = "https://download.pytorch.org/whl/$($gpuInfo.CudaTag)"
      Write-Host "== Installing CUDA PyTorch ($($gpuInfo.CudaTag)) into .venv-gpu ==" -ForegroundColor Yellow
      # A torch already here cannot see the GPU (built for a CUDA this driver
      # does not run, or the CPU build): it would satisfy "torch>=2.4" and stay,
      # so replace it with the build for this driver.
      $reinstall = @()
      if (Test-Path "$venvGpuDir\Lib\site-packages\torch") {
        $reinstall = if ($uvCmd) { @("--reinstall-package", "torch", "--reinstall-package", "torchvision") } else { @("--force-reinstall") }
      }
      $torchOk = Invoke-PipInstall $venvGpu $uvCmd (@("--index-url", $cudaIdx) + $reinstall + @("torch>=2.4", "torchvision>=0.19"))
      $reqOk = $false
      if ($torchOk) {
        Write-Host "== Installing backend dependencies (requirements.txt) ==" -ForegroundColor Yellow
        $reqOk = Invoke-PipInstall $venvGpu $uvCmd @("-r", "$root\backend\requirements.txt")
      }
      if ($torchOk -and $reqOk -and (Test-BackendEnv $venvGpu -RequireCuda)) {
        Set-Content -Path $venvGpuStamp -Value "$($gpuInfo.Name) ($($gpuInfo.CudaTag))"
        Write-Host "[OK] Core CUDA PyTorch + backend dependencies installed (.venv-gpu)" -ForegroundColor Green
        $backendPy = $venvGpu
      }
    }
  }

  if (-not $backendPy) {
    # never drop to the CPU on an NVIDIA machine without being told to
    Write-Host ""
    Write-Host "ERROR: the GPU backend (.venv-gpu with CUDA PyTorch) could not be set up on $($gpuInfo.Name)." -ForegroundColor Red
    Write-Host "  See the error above. Usual causes: no internet, an old NVIDIA driver (update it and restart),"
    Write-Host "  or too little disk space (about 6 GB is needed). Then run .\setup.ps1 again."
    Write-Host "  To run on the CPU anyway (much slower): .\setup.ps1 -CpuOnly"
    exit 1
  }

  if (Test-GpuExtras $backendPy) {
    Write-Host "[OK] GPU extras ready (gsplat, pycolmap, ultralytics)" -ForegroundColor Green
  } elseif (Install-GpuExtras $backendPy $uvCmd) {
    Write-Host "[OK] GPU extras installed (gsplat, pycolmap, ultralytics)" -ForegroundColor Green
  } else {
    # all processing still runs on the GPU; what is missing is the trained
    # weed detector (ultralytics) and the 3D tools (gsplat, pycolmap)
    Write-Host "[WARN] GPU extras (gsplat/pycolmap/ultralytics) failed to install - see the error above." -ForegroundColor Yellow
    Write-Host "       Processing runs on the GPU; the trained detector and 3D tools are unavailable until"
    Write-Host "       .\setup.ps1 is run again successfully."
  }
  if (-not $gpuInfo.HasBuildTools) {
    Write-Host "[INFO] 3D splat training (run_gpu.ps1, gsplat) compiles CUDA kernels on first use and needs" -ForegroundColor Yellow
    Write-Host "       the CUDA Toolkit ($($gpuInfo.CudaTag)) and Visual Studio Build Tools (C++). Nothing else does."
  }
}

if (-not $backendPy) {
  $backendPy = $venvCpu
  if (-not (Ensure-Venv $py $venvCpuDir $uvCmd)) {
    Write-Host "Failed to create CPU venv" -ForegroundColor Red
    exit 1
  }
  if ((Test-Path $venvCpuStamp) -and (Test-BackendEnv $venvCpu)) {
    Write-Host "[OK] Backend CPU venv ready (.venv)" -ForegroundColor Green
  } else {
    Write-Host "== Installing CPU Python dependencies (requirements.txt) ==" -ForegroundColor Yellow
    if (-not $uvCmd) {
      $ErrorActionPreference = "Continue"
      & $backendPy -m pip install --upgrade pip -q
      $ErrorActionPreference = "Stop"
    }
    if (-not (Invoke-PipInstall $backendPy $uvCmd @("-r", "$root\backend\requirements.txt"))) {
      Write-Host "pip install failed - fix the error above and run setup again" -ForegroundColor Red
      exit 1
    }
    Set-Content -Path $venvCpuStamp -Value (Get-Date -Format o)
    Write-Host "[OK] CPU Python dependencies installed (.venv)" -ForegroundColor Green
  }
  if ($CpuOnly -and (Find-NvidiaSmi)) {
    Set-Content -Path $cpuOnlyFlag -Value (Get-Date -Format o)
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

# -- Detailed maps: OpenDroneMap in Docker, on the GPU -------------------------

# The same check the API makes before it switches detailed maps on; a missing
# Docker is not an error (quick maps run without it), the script says what to
# install. -SkipOdm: only check, the first detailed map downloads the image.
if ($gpuInfo.Available) {
  Write-Host "== Detailed maps: Docker and the GPU ==" -ForegroundColor Yellow
  Push-Location "$root\backend"
  $ErrorActionPreference = "Continue"
  if ($SkipOdm) { & $backendPy -m scripts.odm_ready --check } else { & $backendPy -m scripts.odm_ready }
  $ErrorActionPreference = "Stop"
  Pop-Location
  Write-Host ""
}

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
