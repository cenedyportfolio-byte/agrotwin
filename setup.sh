#!/usr/bin/env bash
# One-time setup on Linux / macOS (also works from an exFAT/USB drive shared
# with Windows). Needs: Python 3.11+, Node.js 20+, internet.
# GPU-only on an NVIDIA machine: creates a CUDA PyTorch venv
# (backend/.venv-gpu on native Linux filesystems, or ~/.venvs/agrotwin when the
# drive is exFAT / shared with a Windows .venv-gpu) with CUDA torch,
# backend/requirements.txt and the backend/requirements-gpu.txt extras (prebuilt
# wheels, no compiler needed to install). If that fails setup stops with the
# reason; it never drops to the CPU on its own. Only a machine without an
# NVIDIA GPU, or --cpu-only, gets the CPU venv (backend/.venv).
#   ./setup.sh            install
#   ./setup.sh --cpu-only CPU-only venv (backend/.venv) even on an NVIDIA
#                         machine; run.sh then stops asking for the GPU setup
#   ./setup.sh --skip-odm don't download the detailed-map program now (about
#                         9 GB; the first detailed map downloads it instead)
# Detailed maps (OpenDroneMap) run in Docker on the GPU: with Docker and the
# NVIDIA Container Toolkit installed, setup checks Docker reaches the GPU and
# downloads the ODM image once; AgroTwin then switches detailed maps on.
set -euo pipefail
cd "$(dirname "$0")"
ROOT_DIR="$PWD"

CPU_ONLY=0
SKIP_ODM=0
for arg in "$@"; do
  case "$arg" in
    --cpu-only) CPU_ONLY=1 ;;
    --skip-odm) SKIP_ODM=1 ;;  # don't download the detailed-map program now (about 9 GB)
    *)
      echo "Unknown option: $arg" >&2
      echo "Usage: ./setup.sh [--cpu-only] [--skip-odm]" >&2
      exit 1
      ;;
  esac
done

mkdir -p logs .cache/tmp .cache/uv .cache/pip .cache/torch_extensions
export TEMP="$ROOT_DIR/.cache/tmp"
export TMP="$TEMP"
export UV_CACHE_DIR="$ROOT_DIR/.cache/uv"
export PIP_CACHE_DIR="$ROOT_DIR/.cache/pip"
export TORCH_EXTENSIONS_DIR="$ROOT_DIR/.cache/torch_extensions"

find_python() {
  local fallback=""
  local cand ver major minor
  for cand in python3.11 python3.12 python3.13 python3 python; do
    command -v "$cand" >/dev/null 2>&1 || continue
    ver=$("$cand" -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")' 2>/dev/null || true)
    [ -n "$ver" ] || continue
    major="${ver%%.*}"
    minor="${ver#*.}"
    if [ "$major" -eq 3 ] && [ "$minor" -ge 11 ]; then
      if [ "$minor" -le 13 ]; then
        command -v "$cand"
        return 0
      fi
      [ -n "$fallback" ] || fallback="$(command -v "$cand")"
    fi
  done
  [ -n "$fallback" ] && printf '%s\n' "$fallback" && return 0
  return 1
}

supports_symlinks() {
  local probe="$ROOT_DIR/backend/.symlink_probe_$$"
  if ln -s "." "$probe" 2>/dev/null; then
    rm -f "$probe"
    return 0
  fi
  rm -f "$probe" 2>/dev/null || true
  return 1
}

find_nvcc() {
  if command -v nvcc >/dev/null 2>&1; then
    command -v nvcc
    return 0
  fi
  if [ -n "${CUDA_HOME:-}" ] && [ -x "$CUDA_HOME/bin/nvcc" ]; then
    printf '%s\n' "$CUDA_HOME/bin/nvcc"
    return 0
  fi
  if [ -x "/usr/local/cuda/bin/nvcc" ]; then
    printf '%s\n' "/usr/local/cuda/bin/nvcc"
    return 0
  fi
  return 1
}

select_cuda_tag() {
  local drv_major="$1" drv_minor="$2" nvcc_bin="${3:-}"
  if [ -n "${AGROTWIN_CUDA_TAG:-}" ]; then
    printf '%s\n' "$AGROTWIN_CUDA_TAG"
    return 0
  fi
  local eff=$((drv_major * 100 + drv_minor))
  if [ -n "$nvcc_bin" ]; then
    local tk_ver
    tk_ver=$("$nvcc_bin" --version 2>/dev/null | sed -n 's/.*release \([0-9]\+\)\.\([0-9]\+\).*/\1 \2/p' | head -n 1 || true)
    if [ -n "$tk_ver" ]; then
      local tk_maj="${tk_ver%% *}" tk_min="${tk_ver#* }"
      local tk_num=$((tk_maj * 100 + tk_min))
      [ "$tk_num" -lt "$eff" ] && eff="$tk_num"
    fi
  fi
  if [ "$eff" -ge 1300 ]; then echo "cu130"
  elif [ "$eff" -ge 1208 ]; then echo "cu128"
  elif [ "$eff" -ge 1206 ]; then echo "cu126"
  elif [ "$eff" -ge 1204 ]; then echo "cu124"
  elif [ "$eff" -ge 1201 ]; then echo "cu121"
  elif [ "$eff" -ge 1108 ]; then echo "cu118"
  else return 1
  fi
}

with_nv_libs() {
  local py="$1"
  shift
  local nv_libs
  nv_libs=$("$py" -c "import glob,site;print(':'.join(p for sp in site.getsitepackages() for p in sorted(glob.glob(f'{sp}/nvidia/*/lib'))))" 2>/dev/null || true)
  if [ -n "$nv_libs" ]; then
    LD_LIBRARY_PATH="${nv_libs}${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" "$@"
  else
    "$@"
  fi
}

test_backend_env() {
  local py="$1" require_cuda="${2:-0}"
  [ -x "$py" ] || return 1
  if [ "$require_cuda" = "1" ]; then
    with_nv_libs "$py" "$py" -c "import fastapi, uvicorn, numpy, cv2, rasterio, torch, sys; sys.exit(0 if torch.cuda.is_available() else 1)" >/dev/null 2>&1
  else
    "$py" -c "import fastapi, uvicorn, numpy, cv2, rasterio" >/dev/null 2>&1
  fi
}

test_gpu_extras() {
  local py="$1"
  [ -x "$py" ] || return 1
  with_nv_libs "$py" "$py" -c "import gsplat, pycolmap, plyfile, ultralytics, cv2, torch, sys; sys.exit(0 if torch.cuda.is_available() else 1)" >/dev/null 2>&1
}

pkg_install() {
  local py="$1"
  shift
  if command -v uv >/dev/null 2>&1; then
    uv pip install --python "$py" "$@"
  else
    "$py" -m pip install "$@"
  fi
}

pkg_uninstall() {
  local py="$1" pkg="$2"
  if command -v uv >/dev/null 2>&1; then
    uv pip uninstall --python "$py" "$pkg" >/dev/null 2>&1 || true
  else
    "$py" -m pip uninstall -y "$pkg" >/dev/null 2>&1 || true
  fi
}

# All prebuilt wheels: gsplat is pure Python (it compiles its CUDA kernels on
# first use), pycolmap ships binaries. So no compiler is needed here, and no
# PyTorch index either: torch is installed already and satisfies them. (With
# uv an extra index would be searched before PyPI.)
install_gpu_extras() {
  local py="$1"
  local specs=()
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%%#*}"
    line="$(printf '%s' "$line" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
    [ -n "$line" ] || continue
    case "$line" in
      -r\ *|torch|torch[=\<\>~]*|torchvision|torchvision[=\<\>~]*) continue ;;
      *) specs+=("$line") ;;
    esac
  done < "$ROOT_DIR/backend/requirements-gpu.txt"

  [ "${#specs[@]}" -gt 0 ] || return 0
  echo "== Installing GPU extras (gsplat, pycolmap, ultralytics) =="
  if ! pkg_install "$py" "${specs[@]}"; then
    return 1
  fi
  pkg_uninstall "$py" opencv-python
  if command -v uv >/dev/null 2>&1; then
    uv pip install --python "$py" --reinstall --no-deps opencv-python-headless >/dev/null 2>&1 || true
  else
    "$py" -m pip install --force-reinstall --no-deps opencv-python-headless >/dev/null 2>&1 || true
  fi
  test_gpu_extras "$py"
}

echo "============================="
echo "  AgroTwin - Linux Setup"
echo "============================="

PY_BIN="$(find_python || true)"
if [ -z "$PY_BIN" ]; then
  echo "ERROR: Python 3.11+ is required but was not found on PATH." >&2
  exit 1
fi
echo "[OK] Python: $PY_BIN ($("$PY_BIN" --version 2>&1))"

if ! command -v node >/dev/null 2>&1; then
  echo "ERROR: Node.js 20+ is required but was not found on PATH." >&2
  exit 1
fi
NODE_MAJOR="$(node -p 'process.versions.node.split(".")[0]')"
if [ "$NODE_MAJOR" -lt 20 ]; then
  echo "ERROR: Node.js 20+ is required, found $(node -v)." >&2
  exit 1
fi
echo "[OK] Node.js: $(node -v)"

SYMLINKS_OK=0
supports_symlinks && SYMLINKS_OK=1

# Determine Linux GPU venv path: keep local ~/.venvs/agrotwin when on exFAT or
# when backend/.venv-gpu holds a Windows venv (Scripts/), avoiding collisions.
if [ -n "${AGROTWIN_GPU_VENV:-}" ]; then
  GPU_VENV_DIR="$AGROTWIN_GPU_VENV"
elif [ "$SYMLINKS_OK" -eq 0 ] || [ -d "$ROOT_DIR/backend/.venv-gpu/Scripts" ]; then
  GPU_VENV_DIR="$HOME/.venvs/agrotwin"
else
  GPU_VENV_DIR="$ROOT_DIR/backend/.venv-gpu"
fi

gpu_problem() {
  echo "ERROR: NVIDIA GPU found, but $1." >&2
  echo "  To run on the CPU anyway (much slower): ./setup.sh --cpu-only" >&2
  exit 1
}

GPU_OK=0
GPU_NAME=""
CUDA_TAG=""
NVCC_BIN=""
CXX_BIN=""
# An NVIDIA card whose driver cannot be used is an error, not "no GPU": setup
# must not quietly build the CPU venv on such a machine.
if [ "$CPU_ONLY" -eq 0 ] && command -v nvidia-smi >/dev/null 2>&1; then
  SMI_OUT="$(nvidia-smi 2>/dev/null)" || gpu_problem "nvidia-smi failed - the NVIDIA driver is not working (reinstall it and reboot)"
  CUDA_VER="$(printf '%s\n' "$SMI_OUT" | sed -n 's/.*CUDA\( UMD\)\? Version: \([0-9]\+\)\.\([0-9]\+\).*/\2 \3/p' | head -n 1 || true)"
  [ -n "$CUDA_VER" ] || gpu_problem "could not read the driver's CUDA version from nvidia-smi (update the NVIDIA driver)"
  DRV_MAJ="${CUDA_VER%% *}"
  DRV_MIN="${CUDA_VER#* }"
  NVCC_BIN="$(find_nvcc || true)"
  CUDA_TAG="$(select_cuda_tag "$DRV_MAJ" "$DRV_MIN" "$NVCC_BIN" || true)"
  [ -n "$CUDA_TAG" ] || gpu_problem "the NVIDIA driver supports only CUDA ${DRV_MAJ}.${DRV_MIN}, too old for PyTorch (update the driver)"
  GPU_OK=1
  GPU_NAME="$(nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | head -n 1 | sed 's/^[[:space:]]*//;s/[[:space:]]*$//' || echo 'NVIDIA GPU')"
  command -v g++ >/dev/null 2>&1 && CXX_BIN="$(command -v g++)"
  [ -z "$CXX_BIN" ] && command -v clang++ >/dev/null 2>&1 && CXX_BIN="$(command -v clang++)"
  echo "[OK] NVIDIA GPU detected: $GPU_NAME (driver CUDA ${DRV_MAJ}.${DRV_MIN}, wheel ${CUDA_TAG})"
fi

if [ "$CPU_ONLY" -eq 1 ]; then
  echo "[INFO] --cpu-only specified: skipping GPU setup."
elif [ "$GPU_OK" -eq 0 ]; then
  echo "[WARN] No NVIDIA GPU detected via nvidia-smi - setup will fall back to CPU (backend/.venv)."
fi

BACKEND_PY=""
if [ "$CPU_ONLY" -eq 0 ] && [ "$GPU_OK" -eq 1 ]; then
  rm -f "$ROOT_DIR/backend/.venv/.cpu-only" "$ROOT_DIR/backend/.venv/.gpu-fallback-tried" 2>/dev/null || true

  # Reuse an existing working Linux CUDA venv if already present
  for cand in "${AGROTWIN_PYTHON:-}" "$ROOT_DIR/backend/.venv-gpu/bin/python" "$HOME/.venvs/agrotwin/bin/python" "$GPU_VENV_DIR/bin/python"; do
    [ -n "$cand" ] && [ -x "$cand" ] || continue
    if test_backend_env "$cand" 1; then
      BACKEND_PY="$cand"
      GPU_VENV_DIR="$(dirname "$(dirname "$cand")")"
      printf '%s (%s)\n' "$GPU_NAME" "$CUDA_TAG" > "$GPU_VENV_DIR/.setup-complete" 2>/dev/null || true
      echo "[OK] Backend GPU venv ready ($GPU_VENV_DIR)"
      break
    fi
  done

  if [ -z "$BACKEND_PY" ]; then
    echo "== Creating GPU virtualenv ($GPU_VENV_DIR) =="
    mkdir -p "$(dirname "$GPU_VENV_DIR")"
    if [ ! -x "$GPU_VENV_DIR/bin/python" ]; then
      if command -v uv >/dev/null 2>&1; then
        uv venv --seed --python "$PY_BIN" "$GPU_VENV_DIR"
      else
        "$PY_BIN" -m venv "$GPU_VENV_DIR"
      fi
    fi
    GPU_PY="$GPU_VENV_DIR/bin/python"
    if ! command -v uv >/dev/null 2>&1; then
      "$GPU_PY" -m pip install --upgrade pip -q
    fi
    CUDA_IDX="https://download.pytorch.org/whl/${CUDA_TAG}"
    echo "== Installing CUDA PyTorch ($CUDA_TAG) into $GPU_VENV_DIR =="
    # A torch already here cannot see the GPU (built for a CUDA this driver does
    # not run, or the CPU build): it would satisfy "torch>=2.4" and stay, so
    # replace it with the build for this driver.
    REINSTALL=()
    if "$GPU_PY" -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('torch') else 1)" 2>/dev/null; then
      if command -v uv >/dev/null 2>&1; then
        REINSTALL=(--reinstall-package torch --reinstall-package torchvision)
      else
        REINSTALL=(--force-reinstall)
      fi
    fi
    if pkg_install "$GPU_PY" --index-url "$CUDA_IDX" ${REINSTALL[@]+"${REINSTALL[@]}"} "torch>=2.4" "torchvision>=0.19" \
      && pkg_install "$GPU_PY" -r "$ROOT_DIR/backend/requirements.txt" \
      && test_backend_env "$GPU_PY" 1; then
      printf '%s (%s)\n' "$GPU_NAME" "$CUDA_TAG" > "$GPU_VENV_DIR/.setup-complete"
      BACKEND_PY="$GPU_PY"
      echo "[OK] Core CUDA PyTorch + backend dependencies installed ($GPU_VENV_DIR)"
    else
      # never drop to the CPU on an NVIDIA machine without being told to
      echo "ERROR: the GPU backend (CUDA PyTorch in $GPU_VENV_DIR) could not be set up on $GPU_NAME." >&2
      echo "  See the error above. Usual causes: no internet, an old NVIDIA driver (update it and" >&2
      echo "  reboot), or too little disk space (about 6 GB). Then run ./setup.sh again." >&2
      echo "  To run on the CPU anyway (much slower): ./setup.sh --cpu-only" >&2
      exit 1
    fi
  fi

  if test_gpu_extras "$BACKEND_PY"; then
    echo "[OK] GPU extras ready (gsplat, pycolmap, ultralytics)"
  elif install_gpu_extras "$BACKEND_PY"; then
    echo "[OK] GPU extras installed (gsplat, pycolmap, ultralytics)"
  else
    # all processing still runs on the GPU; what is missing is the trained
    # weed detector (ultralytics) and the 3D tools (gsplat, pycolmap)
    echo "[WARN] GPU extras (gsplat/pycolmap/ultralytics) failed to install - see the error above."
    echo "       Processing runs on the GPU; the trained detector and 3D tools are unavailable until"
    echo "       ./setup.sh is run again successfully."
  fi
  if [ -z "$NVCC_BIN" ] || [ -z "$CXX_BIN" ]; then
    echo "[INFO] 3D splat training (gsplat) compiles CUDA kernels on first use and needs the CUDA"
    echo "       Toolkit (nvcc, ${CUDA_TAG}) and a C++ compiler (g++). Nothing else does."
  fi
fi

if [ -z "$BACKEND_PY" ]; then
  echo "== Setting up CPU backend venv (backend/.venv) =="
  if [ ! -x "$ROOT_DIR/backend/.venv/bin/python" ]; then
    if [ "$SYMLINKS_OK" -eq 0 ]; then
      TMPV="$(mktemp -d)/venv"
      "$PY_BIN" -m venv --copies "$TMPV"
      "$TMPV/bin/python" -m pip install --upgrade pip -q
      "$TMPV/bin/python" -m pip install -r "$ROOT_DIR/backend/requirements.txt" -q
      rm -f "$TMPV/lib64"
      rm -rf "$ROOT_DIR/backend/.venv" && cp -r "$TMPV" "$ROOT_DIR/backend/.venv" && rm -rf "$(dirname "$TMPV")"
    else
      "$PY_BIN" -m venv "$ROOT_DIR/backend/.venv"
      "$ROOT_DIR/backend/.venv/bin/python" -m pip install --upgrade pip -q
      "$ROOT_DIR/backend/.venv/bin/python" -m pip install -r "$ROOT_DIR/backend/requirements.txt" -q
    fi
  elif ! test_backend_env "$ROOT_DIR/backend/.venv/bin/python" 0; then
    "$ROOT_DIR/backend/.venv/bin/python" -m pip install -r "$ROOT_DIR/backend/requirements.txt" -q
  fi
  date -Iseconds > "$ROOT_DIR/backend/.venv/.setup-complete"
  # written only by --cpu-only on an NVIDIA machine: run.sh then starts on the
  # CPU instead of running this setup again for the GPU
  if [ "$CPU_ONLY" -eq 1 ] && command -v nvidia-smi >/dev/null 2>&1; then
    date -Iseconds > "$ROOT_DIR/backend/.venv/.cpu-only"
  fi
  BACKEND_PY="$ROOT_DIR/backend/.venv/bin/python"
  echo "[OK] CPU backend venv ready (backend/.venv)"
fi

echo "== frontend dependencies =="
if [ -d "$ROOT_DIR/frontend/node_modules" ]; then
  echo "[OK] frontend/node_modules already exists"
else
  if [ "$SYMLINKS_OK" -eq 0 ]; then
    ( cd "$ROOT_DIR/frontend" && npm ci --no-bin-links --no-audit --no-fund --ignore-scripts && node scripts/copy-cesium.mjs )
  else
    ( cd "$ROOT_DIR/frontend" && npm ci && node scripts/copy-cesium.mjs )
  fi
fi

echo "== database paths -> this location =="
( cd "$ROOT_DIR/backend" && "$BACKEND_PY" -m scripts.relocate_paths )

# Detailed maps (OpenDroneMap in Docker, on the GPU): the same check the API
# makes before it switches them on, and the ODM image downloaded once. A
# missing Docker or NVIDIA Container Toolkit is not an error (quick maps run
# without them): the script says what to install.
if [ "$GPU_OK" -eq 1 ]; then
  echo "== detailed maps: Docker and the GPU =="
  ODM_FLAG=""
  [ "$SKIP_ODM" -eq 1 ] && ODM_FLAG="--check"
  ( cd "$ROOT_DIR/backend" && "$BACKEND_PY" -m scripts.odm_ready $ODM_FLAG ) || true
fi

echo "done ($BACKEND_PY). Start with ./run.sh (production) or ./run.sh dev"
