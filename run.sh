#!/usr/bin/env bash
# Starts AgroTwin from this folder (any machine / mount point).
#   ./run.sh        production: builds the frontend when its source changed, then serves it
#   ./run.sh dev    hot-reloading dev servers (slow from a USB/exFAT drive)
# Backend :8000, frontend :3000. Ctrl-C stops both.
# Map tiles, 3D models and splats live in data/field-files and are served as
# soon as they are made (frontend/lib/server/fieldFiles): no restart needed.
set -euo pipefail
cd "$(dirname "$0")"
MODE="${1:-prod}"
NEXT="node node_modules/next/dist/bin/next"   # no node_modules/.bin on exFAT

# The backend's Python: the first one whose torch sees a CUDA GPU, so mosaics,
# band orthophotos and analysis run on the NVIDIA GPU. AGROTWIN_PYTHON
# overrides; ~/.venvs/agrotwin is the Linux CUDA venv when the drive's own
# venvs are Windows builds (exFAT drive shared with Windows).
resolve_backend_python() {
  PY=""
  FALLBACK=""
  GPU_DEV=""
  for c in "${AGROTWIN_PYTHON:-}" "$PWD/backend/.venv-gpu/bin/python" "$HOME/.venvs/agrotwin/bin/python" "$PWD/backend/.venv/bin/python"; do
    [ -n "$c" ] && [ -x "$c" ] || continue
    [ -n "$FALLBACK" ] || FALLBACK="$c"
    # one process: a cold "import torch" from a USB drive can take a minute
    if GPU_DEV="$("$c" -c "import fastapi, torch, sys; ok = torch.cuda.is_available(); print(torch.cuda.get_device_name(0) if ok else ''); sys.exit(0 if ok else 1)" 2>/dev/null)"; then
      PY="$c"
      break
    fi
    GPU_DEV=""
  done
}

resolve_backend_python
# nvidia-smi installed = an NVIDIA machine, even when it fails right now (e.g.
# a kernel update before the reboot): setup.sh then names the driver problem
# instead of the backend quietly running on the CPU
HAS_GPU=0
if command -v nvidia-smi >/dev/null 2>&1; then
  HAS_GPU=1
fi

NEED_SETUP=0
[ -n "$FALLBACK" ] || NEED_SETUP=1
[ -d frontend/node_modules ] || NEED_SETUP=1
# backend/.venv/.cpu-only: ./setup.sh --cpu-only chose the CPU on this NVIDIA machine
if [ "$HAS_GPU" -eq 1 ] && [ -z "$PY" ] && [ ! -f backend/.venv/.cpu-only ]; then
  NEED_SETUP=1
fi
if [ "$NEED_SETUP" -eq 1 ]; then
  echo "Dependencies not ready - running ./setup.sh..."
  ./setup.sh
  resolve_backend_python
fi

if [ -n "$PY" ]; then
  echo "Processing on the GPU: ${GPU_DEV:-NVIDIA GPU} ($PY)"
elif [ "$HAS_GPU" -eq 1 ] && [ ! -f backend/.venv/.cpu-only ]; then
  # setup.sh refuses to leave an NVIDIA machine on the CPU; this is a backend
  # Python that lost its CUDA PyTorch afterwards (e.g. a driver update)
  echo "ERROR: this machine has an NVIDIA GPU but no backend Python whose PyTorch can use it." >&2
  echo "  Run ./setup.sh to repair it, or ./setup.sh --cpu-only to run on the CPU." >&2
  exit 1
else
  [ -n "$FALLBACK" ] || { echo "run ./setup.sh first"; exit 1; }
  PY="$FALLBACK"
  echo "WARNING: no Python with CUDA torch found - processing will run on the CPU ($PY)"
fi

# cuDNN and other NVIDIA pip-package libraries live inside site-packages;
# add them to LD_LIBRARY_PATH so torch.nn.functional.conv2d finds cuDNN.
NV_LIBS=$("$PY" -c "import glob,site;print(':'.join(p for sp in site.getsitepackages() for p in sorted(glob.glob(f'{sp}/nvidia/*/lib'))))" 2>/dev/null || true)
if [ -n "$NV_LIBS" ]; then
  export LD_LIBRARY_PATH="${NV_LIBS}${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
  echo "NVIDIA libs added to LD_LIBRARY_PATH"
fi

# stored paths follow the checkout; also moves map files an older version kept
# under frontend/public into data/field-files, once (says so on stderr)
( cd backend && "$PY" -m scripts.relocate_paths >/dev/null ) || true

# Auto-detect local Ollama: default service (11435 from ollama-agrotwin, or 11434)
if [ -z "${AGROTWIN_OLLAMA_BASE_URL:-}" ]; then
  if curl -s --max-time 0.5 http://127.0.0.1:11435/api/tags >/dev/null 2>&1; then
    export AGROTWIN_OLLAMA_BASE_URL="http://127.0.0.1:11435"
    export AGROTWIN_OLLAMA_MODEL="${AGROTWIN_OLLAMA_MODEL:-llama3.2:3b}"
    echo "Ollama detected on port 11435 (model: $AGROTWIN_OLLAMA_MODEL)"
  elif curl -s --max-time 0.5 http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
    # Ollama's own default port (the backend's default is 11435)
    export AGROTWIN_OLLAMA_BASE_URL="http://127.0.0.1:11434"
    echo "Ollama detected on port 11434"
  fi
fi

cleanup() { kill 0 2>/dev/null || true; }
trap cleanup EXIT INT TERM

( cd backend && exec "$PY" -m uvicorn app.main:app --host 0.0.0.0 --port 8000 $([ "$MODE" = dev ] && echo --reload) ) &

if [ "$MODE" = dev ]; then
  ( cd frontend && exec $NEXT dev -H 0.0.0.0 ) &
else
  # Rebuild when there is no production build or the source changed since the
  # last one: otherwise the server keeps serving the old frontend.
  ( cd frontend
    if [ ! -f .next/BUILD_ID ] || [ -n "$(find app components lib next.config.ts package.json -newer .next/BUILD_ID -print -quit)" ]; then
      echo "Building the frontend (source changed since the last build)..."
      node scripts/copy-cesium.mjs && $NEXT build
    fi
    exec $NEXT start -H 0.0.0.0 ) &
fi
echo "AgroTwin: http://localhost:3000  (API http://localhost:8000/docs)"
wait
