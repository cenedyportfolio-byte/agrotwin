# Runs a command in the GPU venv with CUDA + MSVC on PATH, so gsplat can
# JIT-compile its kernels. Everything this project writes - package caches,
# compiled kernels, temp files, logs - is kept under this folder on E:; only
# system-level tools (Python, CUDA toolkit, VS Build Tools) live on C:.
#   .\run_gpu.ps1 -m scripts.build_splats --survey <id>
# Keep this file ASCII-only (Windows PowerShell 5.1 reads it in the ANSI code page).
$root = $PSScriptRoot
$vsInstaller = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer"
# Visual Studio or its Build Tools, any version and edition: the PCs differ
$vsPath = $null
if (Test-Path "$vsInstaller\vswhere.exe") {
  $vsPath = & "$vsInstaller\vswhere.exe" -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -latest -property installationPath |
    Select-Object -First 1
}
if (-not $vsPath) { $vsPath = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\18\BuildTools" }
$vsBuild = "$vsPath\VC"
$vcvars = "$vsBuild\Auxiliary\Build\vcvars64.bat"
if (-not (Test-Path $vcvars)) {
  Write-Host "Visual Studio Build Tools with C++ not found - install 'Desktop development with C++' from" -ForegroundColor Red
  Write-Host "https://visualstudio.microsoft.com/visual-cpp-build-tools/ (gsplat compiles its CUDA kernels with it)." -ForegroundColor Red
  exit 1
}
# newest installed toolkit / toolset: the versions differ between machines
$cudaHome = (Get-ChildItem "$env:ProgramFiles\NVIDIA GPU Computing Toolkit\CUDA" -Directory -ErrorAction SilentlyContinue |
  Sort-Object { [version]($_.Name.TrimStart("v")) } | Select-Object -Last 1).FullName
if (-not $cudaHome) {
  Write-Host "CUDA Toolkit not found - install the one matching the GPU venv's PyTorch (backend\.venv-gpu\.setup-complete" -ForegroundColor Red
  Write-Host "names it, e.g. cu130 = CUDA 13.0) from https://developer.nvidia.com/cuda-downloads" -ForegroundColor Red
  exit 1
}
$venvScripts = "$root\backend\.venv-gpu\Scripts"
$msvcVer = (Get-ChildItem "$vsBuild\Tools\MSVC" -Directory | Sort-Object { [version]$_.Name } | Select-Object -Last 1).Name
$msvcBin = "$vsBuild\Tools\MSVC\$msvcVer\bin\Hostx64\x64"
$cache = "$root\.cache"
# Kernels compiled for one GPU generation do not run on another (RTX 2060 is
# sm_75, 3050 sm_86, 4060 Ti sm_89): one cache per compute capability, so the
# drive can move between PCs.
$cap = if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
  & nvidia-smi --query-gpu=compute_cap --format=csv,noheader 2>$null | Select-Object -First 1
}
$torchExt = if ($cap) { "$cache\torch_extensions\sm$(("$cap".Trim()) -replace '\.', '')" } else { "$cache\torch_extensions" }
foreach ($d in "$cache\tmp", "$cache\uv", "$cache\pip", $torchExt, "$root\logs") { New-Item -ItemType Directory -Force -Path $d | Out-Null }

$argline = ($args | ForEach-Object { if ($_ -match '\s') { "`"$_`"" } else { $_ } }) -join ' '
# PYTHONUTF8: piped stdout defaults to cp1252 on Windows and chokes on the tiler's approx-equal sign
# CL: CUDA 13.2's CCCL headers refuse MSVC's traditional preprocessor (#error C1189)
$env = "set PYTHONUTF8=1&& set CL=/Zc:preprocessor&& set TEMP=$cache\tmp&& set TMP=$cache\tmp&& set UV_CACHE_DIR=$cache\uv&& set PIP_CACHE_DIR=$cache\pip&& set TORCH_EXTENSIONS_DIR=$torchExt"
cmd /c "set PATH=$vsInstaller;%PATH%&& call `"$vcvars`" && $env&& set CUDA_HOME=$cudaHome&& set CUDA_PATH=$cudaHome&& set PATH=$venvScripts;$msvcBin;$cudaHome\bin;%PATH%&& cd /d `"$root\backend`" && `"$venvScripts\python.exe`" $argline"
exit $LASTEXITCODE
