#!/usr/bin/env bash
# Starts AgroTwin from this folder (any machine / mount point).
#   ./run.sh        production: builds the frontend when its source changed, then serves it
#   ./run.sh dev    hot-reloading dev servers (slow from a USB/exFAT drive)
# Backend :8000, frontend :3000 (also from other computers: http://<this machine>:3000).
# Ctrl-C stops both. The first time (or when something is missing) it runs
# ./setup.sh, which installs everything, from a plain terminal. When setup
# installed the background service, AgroTwin already runs: this says so.
# Map tiles, 3D models and splats live in data/field-files and are served as
# soon as they are made (frontend/lib/server/fieldFiles): no restart needed.
set -euo pipefail
cd "$(dirname "$0")"
SELF="$PWD/$(basename "$0")"
MODE="${1:-prod}"
NEXT="node node_modules/next/dist/bin/next"   # no node_modules/.bin on exFAT

# uv and Node.js that setup.sh installed under your home folder (no sudo), and
# what the background service's bare PATH lacks
TOOLS_DIR="${AGROTWIN_TOOLS_DIR:-$HOME/.local/share/agrotwin}"
for d in "$HOME/.local/bin" "$TOOLS_DIR/node/bin"; do
  if [ -d "$d" ]; then
    case ":$PATH:" in *":$d:"*) ;; *) PATH="$d:$PATH" ;; esac
  fi
done
export PATH

lan_addresses() {
  if command -v ip >/dev/null 2>&1; then
    ip -4 -o addr show scope global 2>/dev/null \
      | awk '$2 !~ /^(docker|br-|veth|virbr|lxc|cni|flannel)/ {split($4, a, "/"); print a[1]}'
  else
    hostname -I 2>/dev/null | tr ' ' '\n' | grep -E '^[0-9]+\.' | grep -vE '^(127|172\.(1[7-9]|2[0-9]|3[01]))\.' || true
  fi
}

say_addresses() {
  echo "AgroTwin: http://localhost:3000  (API http://localhost:8000/docs)"
  if [ -n "${SLURM_JOB_ID:-}" ]; then
    # a cluster's compute node: your PC reaches it through the login node
    echo "  To open it, run this in a terminal on your own PC (keep it open):"
    echo "    ssh -N -L 3000:$(hostname -s):3000 $(id -un)@<the cluster address you log in to>"
    echo "  then open http://localhost:3000 on your PC. The job ends AgroTwin when its time is up."
    return 0
  fi
  for a in $(lan_addresses); do
    echo "  from other computers: http://$a:3000"
  done
  if [ -r /etc/ufw/ufw.conf ] && grep -q '^ENABLED=yes' /etc/ufw/ufw.conf; then
    echo "  (the firewall, ufw, is on: to let other computers in:  sudo ufw allow 3000/tcp)"
  fi
}

# setup.sh's background service (systemd) runs this script with
# AGROTWIN_SERVICE=1; started by hand while it runs, there is nothing to do
if [ "${AGROTWIN_SERVICE:-0}" != 1 ] && command -v systemctl >/dev/null 2>&1 \
  && systemctl is-active --quiet agrotwin 2>/dev/null; then
  echo "AgroTwin already runs in the background (service agrotwin)."
  say_addresses
  echo "  logs: journalctl -u agrotwin -f    restart: sudo systemctl restart agrotwin    stop: sudo systemctl stop agrotwin"
  exit 0
fi

# A Slurm cluster's login node has no GPU and is not for servers: AgroTwin
# runs in a GPU job there (AGROTWIN_LOGIN_NODE_OK=1 starts it here anyway).
if command -v sbatch >/dev/null 2>&1 && [ -z "${SLURM_JOB_ID:-}" ] && ! nvidia-smi -L >/dev/null 2>&1 \
  && [ "${AGROTWIN_LOGIN_NODE_OK:-0}" != 1 ] && [ ! -f backend/.venv/.cpu-only ]; then
  PARTITION="$(sinfo -h -o "%P %G" 2>/dev/null | awk '$2 ~ /gpu/ {p = $1; sub(/\*$/, "", p); if (!seen[p]++) print p}' \
    | awk '{print ($0 ~ /interactive/) * 2 + ($0 ~ /gpu/), $0}' | sort -s -k1,1nr | head -n 1 | cut -d' ' -f2 || true)"
  echo "This is the cluster's login node: no GPU here, and no place for servers. Start AgroTwin in"
  echo "a GPU job (it waits until a GPU is free; it stops when the job's time is up):"
  echo
  echo "  srun -p ${PARTITION:-<a GPU partition>} --gres=gpu:1 -c 8 --mem=32G -t 4:00:00 --pty ./run.sh${*:+ $*}"
  echo
  exit 1
fi

# A docker group that setup.sh just gave counts from the next login: start
# with it now (sg), so detailed maps can use Docker without logging out.
with_new_docker_group() {
  if [ "${AGROTWIN_SG:-0}" != 1 ] && [ "$(id -u)" -ne 0 ] && command -v sg >/dev/null 2>&1 \
    && ! id -nG | tr ' ' '\n' | grep -qx docker \
    && getent group docker 2>/dev/null | cut -d: -f4 | tr ',' '\n' | grep -qx "$(id -un)"; then
    export AGROTWIN_SG=1
    exec sg docker -c "$(printf '%q ' "$SELF" "$@")"
  fi
}
with_new_docker_group "$@"

# The backend's Python: the first one whose torch sees a CUDA GPU, so mosaics,
# band orthophotos and analysis run on the NVIDIA GPU. AGROTWIN_PYTHON
# overrides; ~/.venvs/agrotwin is the Linux CUDA venv when the drive's own
# venvs are Windows builds (exFAT drive shared with Windows).
resolve_backend_python() {
  PY=""
  FALLBACK=""
  GPU_DEV=""
  TORCH_CUDA=""
  local out
  for c in "${AGROTWIN_PYTHON:-}" "$PWD/backend/.venv-gpu/bin/python" "$HOME/.venvs/agrotwin/bin/python" "$PWD/backend/.venv/bin/python"; do
    [ -n "$c" ] && [ -x "$c" ] || continue
    [ -n "$FALLBACK" ] || FALLBACK="$c"
    # one process: a cold "import torch" from a USB drive can take a minute
    if out="$("$c" -c "import fastapi, torch, sys; ok = torch.cuda.is_available(); print(torch.cuda.get_device_name(0) + '|' + (torch.version.cuda or '') if ok else ''); sys.exit(0 if ok else 1)" 2>/dev/null)"; then
      PY="$c"
      GPU_DEV="${out%|*}"
      TORCH_CUDA="${out##*|}"
      break
    fi
  done
}

resolve_backend_python
# nvidia-smi installed = an NVIDIA machine, even when it fails right now (e.g.
# a kernel update before the reboot), and so is an NVIDIA card without its
# driver: setup.sh then installs or names the driver problem instead of the
# backend quietly running on the CPU
HAS_GPU=0
if command -v nvidia-smi >/dev/null 2>&1; then
  HAS_GPU=1
else
  for dev in /sys/bus/pci/devices/*; do
    if [ "$(cat "$dev/vendor" 2>/dev/null)" = "0x10de" ]; then
      case "$(cat "$dev/class" 2>/dev/null)" in 0x03*) HAS_GPU=1 ;; esac
    fi
  done
fi

NEED_SETUP=0
[ -n "$FALLBACK" ] || NEED_SETUP=1
[ -d frontend/node_modules ] || NEED_SETUP=1
# (one that cannot start, e.g. a missing system library, counts as none)
node -v >/dev/null 2>&1 || NEED_SETUP=1
# backend/.venv/.cpu-only: ./setup.sh --cpu-only chose the CPU on this NVIDIA machine
if [ "$HAS_GPU" -eq 1 ] && [ -z "$PY" ] && [ ! -f backend/.venv/.cpu-only ]; then
  NEED_SETUP=1
fi
if [ "$NEED_SETUP" -eq 1 ]; then
  if [ "${AGROTWIN_SERVICE:-0}" = 1 ]; then
    # setup asks questions and uses sudo: not from the background service
    echo "AgroTwin needs ./setup.sh (something is missing or the GPU setup broke): run it in a terminal." >&2
    exit 1
  fi
  echo "Dependencies not ready - running ./setup.sh..."
  ./setup.sh
  # setup may have started the background service: then that one runs AgroTwin
  if command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet agrotwin 2>/dev/null; then
    exit 0
  fi
  for d in "$HOME/.local/bin" "$TOOLS_DIR/node/bin"; do
    if [ -d "$d" ]; then
      case ":$PATH:" in *":$d:"*) ;; *) PATH="$d:$PATH" ;; esac
    fi
  done
  with_new_docker_group "$@"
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

# The CUDA Toolkit of PyTorch's CUDA version (setup.sh installs it): 3D splat
# training (gsplat) compiles its GPU code with it on first use.
if [ -n "$TORCH_CUDA" ] && [ -z "${CUDA_HOME:-}" ]; then
  for d in "/usr/local/cuda-$TORCH_CUDA" $(ls -d "/usr/local/cuda-${TORCH_CUDA%%.*}".* 2>/dev/null | sort -rV); do
    if [ -x "$d/bin/nvcc" ]; then
      export CUDA_HOME="$d"
      export PATH="$d/bin:$PATH"
      break
    fi
  done
fi

# Say so when that toolkit is missing: nothing else needs it, so AgroTwin
# still starts. run.sh runs setup.sh only when something it needs is missing,
# so a machine set up before setup.sh installed the toolkit never gets it.
# The nvcc checked is the one PyTorch will compile with: $CUDA_HOME, else
# $CUDA_PATH, else nvcc on the PATH, else /usr/local/cuda (torch's own order),
# and its major version must be PyTorch's.
if [ -n "$TORCH_CUDA" ]; then
  CUDA_MAJOR="${TORCH_CUDA%%.*}"
  if [ -n "${CUDA_HOME:-}" ]; then
    NVCC="$CUDA_HOME/bin/nvcc"
  elif [ -n "${CUDA_PATH:-}" ]; then
    NVCC="$CUDA_PATH/bin/nvcc"
  else
    NVCC="$(command -v nvcc 2>/dev/null || echo /usr/local/cuda/bin/nvcc)"
  fi
  NVCC_MAJOR=""
  if [ -x "$NVCC" ]; then
    NVCC_MAJOR="$("$NVCC" --version 2>/dev/null | sed -n 's/.*release \([0-9][0-9]*\)\..*/\1/p' || true)"
  fi
  if [ "$NVCC_MAJOR" != "$CUDA_MAJOR" ]; then
    echo "Note: 3D splat training (backend/scripts/build_splats.py) needs the CUDA Toolkit $CUDA_MAJOR.x,"
    echo "  the CUDA version of this PyTorch ($TORCH_CUDA). Everything else works without it."
    if [ -n "$NVCC_MAJOR" ]; then
      echo "  Found CUDA Toolkit $NVCC_MAJOR.x instead ($NVCC)."
    fi
    if [ -n "${SLURM_JOB_ID:-}" ]; then
      echo "  On this cluster: 'module load' its CUDA $CUDA_MAJOR module before ./run.sh."
    else
      echo "  To install it, run ./setup.sh once in a terminal (it uses sudo; a download of a few GB)."
    fi
  fi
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
say_addresses
wait
