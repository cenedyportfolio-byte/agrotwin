#!/usr/bin/env bash
# Sets AgroTwin up on Linux from a plain terminal (no desktop needed; also from
# an exFAT/USB drive shared with Windows). ./run.sh runs it by itself the first
# time. Safe to run again: it installs what is missing and checks the rest.
#   - System packages (curl, git, a C++ compiler, Python's venv and header
#     parts) and, on an NVIDIA machine without one, the NVIDIA driver (then a
#     restart). These use sudo, on Ubuntu / Debian and their derivatives (Mint,
#     Pop!_OS, ...); elsewhere setup names what to install.
#   - uv and Python 3.12 when the system has no Python 3.11-3.13, Node.js LTS
#     when it has no Node.js 20+: both under your home folder, no sudo.
#   - GPU-only on an NVIDIA machine: a CUDA PyTorch venv (backend/.venv-gpu on
#     native Linux filesystems, or ~/.venvs/agrotwin when the drive is exFAT /
#     shared with a Windows .venv-gpu) with the newest PyTorch CUDA build the
#     driver runs, tested by running on the GPU; backend/requirements.txt, the
#     backend/requirements-gpu.txt extras, and the CUDA Toolkit of that
#     PyTorch's version (3D splat training compiles its GPU code with it). If
#     the GPU setup fails setup stops with the reason; it never drops to the
#     CPU on its own. Only a machine without an NVIDIA GPU, or --cpu-only, gets
#     the CPU venv (backend/.venv).
#   - Detailed maps (OpenDroneMap in Docker on the GPU): Docker and the NVIDIA
#     Container Toolkit, then the ODM image downloaded once.
#   - The first admin account: asked for here, or AGROTWIN_ADMIN_EMAIL and
#     AGROTWIN_ADMIN_PASSWORD (+ AGROTWIN_ADMIN_NAME) when nobody is at the
#     terminal.
#   - Optionally a background service (systemd): AgroTwin keeps running after
#     you log out and starts at boot.
#
#   ./setup.sh                      install / repair
#   ./setup.sh --cpu-only           CPU-only venv (backend/.venv) even on an NVIDIA
#                                   machine; run.sh then stops asking for the GPU setup
#   ./setup.sh --skip-odm           don't download the detailed-map program now (about
#                                   9 GB; the first detailed map downloads it instead)
#   ./setup.sh --no-system-install  install nothing with sudo; only say what is missing
#   ./setup.sh --service            install the background service without asking
#   ./setup.sh --no-service         don't ask about the background service

TOOLS_DIR="${AGROTWIN_TOOLS_DIR:-$HOME/.local/share/agrotwin}"  # Node.js when the system has none
NODE_HOME="$TOOLS_DIR/node"
SERVICE_UNIT=/etc/systemd/system/agrotwin.service
NO_SYSTEM=0
APT_UPDATED=0

# -- Python, venvs, packages --------------------------------------------------

# A Python 3.11-3.13 on PATH (every package has wheels for those); with "any",
# also 3.14+ as the last resort.
find_python() {
  local any="${1:-}" fallback="" cand ver major minor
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
  if [ "$any" = any ] && [ -n "$fallback" ]; then
    printf '%s\n' "$fallback"
    return 0
  fi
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

nvcc_version() {
  "$1" --version 2>/dev/null | sed -n 's/.*release \([0-9]\+\.[0-9]\+\).*/\1/p' | head -n 1
}

# The CUDA Toolkit's compiler: on PATH, $CUDA_HOME, /usr/local/cuda, or the
# newest /usr/local/cuda-X.Y. With a major version: only one of that version.
find_nvcc() {
  local major="${1:-}" c v
  for c in "$(command -v nvcc 2>/dev/null || true)" "${CUDA_HOME:+$CUDA_HOME/bin/nvcc}" /usr/local/cuda/bin/nvcc \
           $(ls -d /usr/local/cuda-*/bin/nvcc 2>/dev/null | sort -rV); do
    [ -n "$c" ] && [ -x "$c" ] || continue
    if [ -n "$major" ]; then
      v="$(nvcc_version "$c")"
      [ "${v%%.*}" = "$major" ] || continue
    fi
    printf '%s\n' "$c"
    return 0
  done
  return 1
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
    # a sum on the GPU, not only torch.cuda.is_available(): a PyTorch built
    # without this GPU's architecture says yes there, then fails every kernel
    with_nv_libs "$py" "$py" -c "import fastapi, uvicorn, numpy, cv2, rasterio, torch, sys; sys.exit(0 if torch.cuda.is_available() and float((torch.ones(8, device='cuda') * 2).sum()) == 16.0 else 1)" >/dev/null 2>&1
  else
    "$py" -c "import fastapi, uvicorn, numpy, cv2, rasterio" >/dev/null 2>&1
  fi
}

test_gpu_extras() {
  # Training OP's AI help needs Ultralytics 8.4 (backend/requirements-gpu.txt)
  local py="$1"
  [ -x "$py" ] || return 1
  with_nv_libs "$py" "$py" -c "import gsplat, pycolmap, plyfile, ultralytics, cv2, torch, sys; sys.exit(0 if torch.cuda.is_available() and tuple(int(n) for n in ultralytics.__version__.split('.')[:2]) >= (8, 4) else 1)" >/dev/null 2>&1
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

# PyTorch's CUDA builds that have torch and torchvision wheels for this Python
# and processor (download.pytorch.org), newest first: "cu134 cu132 cu130 ...".
# Nothing when offline.
torch_cuda_builds() {
  local py="$1" tmp
  tmp="$(mktemp -d)"
  if curl -fsSL --retry 2 --max-time 120 -o "$tmp/torch.html" https://download.pytorch.org/whl/torch/ \
    && curl -fsSL --retry 2 --max-time 120 -o "$tmp/torchvision.html" https://download.pytorch.org/whl/torchvision/; then
    "$py" - "$tmp" <<'PY' 2>/dev/null || true
import platform, re, sys
from pathlib import Path

cp = f"cp{sys.version_info[0]}{sys.version_info[1]}"
arch = {"amd64": "x86_64", "arm64": "aarch64"}.get(platform.machine().lower(), platform.machine().lower())

def builds(pkg):
    html = (Path(sys.argv[1]) / f"{pkg}.html").read_text(errors="replace")
    return set(re.findall(rf"{pkg}-\d[^\"#/]*?%2B(cu\d+)-{cp}-{cp}-[^\"#/]*?_{arch}\.whl", html))

number = lambda tag: int(tag[2:-1]) * 100 + int(tag[-1])  # cu134 -> 1304
print(" ".join(sorted(builds("torch") & builds("torchvision"), key=number, reverse=True)))
PY
  fi
  rm -rf "$tmp"
}

cuda_build_number() {  # cu134 -> 1304, cu118 -> 1108
  [[ "$1" =~ ^cu([0-9]+)([0-9])$ ]] || return 1
  echo $(( BASH_REMATCH[1] * 100 + BASH_REMATCH[2] ))
}

# The PyTorch CUDA builds to try on this GPU, best first: the newest the driver
# runs (a new GPU needs the newest), but those of an installed CUDA Toolkit's
# major version before the others (3D splat training compiles its GPU code
# with that toolkit, which must be PyTorch's major version). CUDA 13 dropped
# GPUs older than compute capability 7.5 (GTX 10xx, Titan V). Fails when the
# driver is too old for every build.
cuda_build_candidates() {  # driver_major driver_minor gpu_compute_capability nvcc_or_empty python
  local drv=$(( $1 * 100 + $2 )) cc="$3" nvcc="$4" py="$5" builds t n tk="" ccn=0
  local first=() rest=()
  if [ -n "${AGROTWIN_CUDA_TAG:-}" ]; then
    printf '%s\n' "$AGROTWIN_CUDA_TAG"
    return 0
  fi
  builds="$(torch_cuda_builds "$py")"
  [ -n "$builds" ] || builds="cu130 cu128 cu126 cu124 cu121 cu118"  # offline: builds known to exist
  if [ -n "$nvcc" ]; then
    tk="$(nvcc_version "$nvcc")"
    tk="${tk%%.*}"
  fi
  if [[ "$cc" =~ ^([0-9]+)\.([0-9])$ ]]; then
    ccn=$(( BASH_REMATCH[1] * 10 + BASH_REMATCH[2] ))
  fi
  for t in $builds; do
    n="$(cuda_build_number "$t")" || continue
    [ "$n" -le "$drv" ] || continue
    if [ "$ccn" -gt 0 ] && [ "$ccn" -lt 75 ] && [ "$n" -ge 1300 ]; then
      continue
    fi
    if [ -n "$tk" ] && [ $(( n / 100 )) = "$tk" ]; then
      first+=("$t")
    else
      rest+=("$t")
    fi
  done
  [ $(( ${#first[@]} + ${#rest[@]} )) -gt 0 ] || return 1
  echo ${first[@]+"${first[@]}"} ${rest[@]+"${rest[@]}"}
}

# -- System software (sudo; Ubuntu / Debian and their derivatives) -------------

as_root() {
  if [ "$(id -u)" -eq 0 ]; then
    "$@"
  else
    sudo "$@"
  fi
}

can_install_system() {
  [ "$NO_SYSTEM" -eq 0 ] && command -v apt-get >/dev/null 2>&1 \
    && { [ "$(id -u)" -eq 0 ] || command -v sudo >/dev/null 2>&1; }
}

apt_missing() {  # prints the packages of "$@" that are not installed
  local p
  for p in "$@"; do
    dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q "ok installed" || printf '%s\n' "$p"
  done
}

apt_install() {
  if [ "$APT_UPDATED" -eq 0 ]; then
    as_root apt-get update -q || return 1
    APT_UPDATED=1
  fi
  as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends "$@"
}

read_os() {
  OS_ID="" OS_LIKE="" OS_VERSION="" OS_UBUNTU=""
  [ -r /etc/os-release ] || return 0
  eval "$(. /etc/os-release; printf 'OS_ID=%q OS_LIKE=%q OS_VERSION=%q OS_UBUNTU=%q\n' \
    "${ID:-}" "${ID_LIKE:-}" "${VERSION_ID:-}" "${UBUNTU_CODENAME:-}")"
}

ubuntu_like() {
  case " $OS_ID $OS_LIKE " in *" ubuntu "*) return 0 ;; esac
  return 1
}

# NVIDIA's CUDA package repository for this system: ubuntu2404, debian12, ...
cuda_repo_distro() {
  local v=""
  if [ "$OS_ID" = ubuntu ]; then
    v="$OS_VERSION"
  elif ubuntu_like; then
    case "$OS_UBUNTU" in
      focal) v=20.04 ;; jammy) v=22.04 ;; noble) v=24.04 ;; resolute) v=26.04 ;;
    esac
  elif [ "$OS_ID" = debian ]; then
    printf 'debian%s\n' "${OS_VERSION%%.*}"
    return 0
  fi
  [ -n "$v" ] || return 1
  printf 'ubuntu%s\n' "${v//./}"
}

# An NVIDIA graphics card on the PCI bus, whether its driver works or not.
nvidia_gpu_present() {
  local d
  for d in /sys/bus/pci/devices/*; do
    [ "$(cat "$d/vendor" 2>/dev/null)" = "0x10de" ] || continue
    case "$(cat "$d/class" 2>/dev/null)" in 0x03*) return 0 ;; esac
  done
  return 1
}

# What setup itself needs from the system: downloads (curl, certificates),
# git, a C++ compiler (3D splat training builds its GPU code with it), gpg
# (package signing keys) and Python's venv and header parts.
ensure_base_packages() {
  local missing=() c
  if command -v dpkg-query >/dev/null 2>&1; then
    mapfile -t missing < <(apt_missing ca-certificates curl git build-essential gnupg python3 python3-venv python3-dev)
    if [ "${#missing[@]}" -gt 0 ]; then
      if can_install_system; then
        echo "== Installing system packages: ${missing[*]} (sudo) =="
        apt_install "${missing[@]}" || echo "[WARN] Could not install ${missing[*]} - see the error above." >&2
      else
        echo "[WARN] Missing system packages: ${missing[*]}" >&2
        echo "       Install them with:  sudo apt-get install ${missing[*]}" >&2
      fi
    fi
  else
    for c in curl git g++; do
      command -v "$c" >/dev/null 2>&1 || missing+=("$c")
    done
    [ "${#missing[@]}" -eq 0 ] || echo "[WARN] Not found: ${missing[*]} - install them with this system's package manager." >&2
  fi
  if ! command -v curl >/dev/null 2>&1; then
    echo "ERROR: curl is required (setup downloads with it)." >&2
    exit 1
  fi
}

gpu_problem() {
  echo "ERROR: NVIDIA GPU found, but $1." >&2
  echo "  To run on the CPU anyway (much slower): ./setup.sh --cpu-only" >&2
  exit 1
}

# An NVIDIA card without its driver: Ubuntu's recommended driver (the one the
# desktop's "Additional Drivers" would pick), then a restart.
install_nvidia_driver() {
  local a
  if ! can_install_system || ! ubuntu_like; then
    gpu_problem "no NVIDIA driver is installed (install this system's NVIDIA driver package, restart, and run ./run.sh again)"
  fi
  echo "== Installing the NVIDIA driver (sudo; Ubuntu's recommended one) =="
  if ! apt_install ubuntu-drivers-common || ! as_root ubuntu-drivers install || ! command -v nvidia-smi >/dev/null 2>&1; then
    gpu_problem "the NVIDIA driver could not be installed (see the messages above)"
  fi
  echo "[OK] NVIDIA driver installed. It starts after a restart."
  echo "     After the restart, run ./run.sh again: setup carries on from here."
  if [ -t 0 ]; then
    read -r -p "Restart now? [Y/n] " a || a=n
    case "$a" in
      [nN]*) ;;
      *) as_root reboot ;;
    esac
  fi
  exit 3
}

# uv (the Python package installer setup uses; it also provides Python 3.12
# when the system has none that fits) into ~/.local/bin, checksum-verified.
ensure_uv() {
  local arch name url tmp
  command -v uv >/dev/null 2>&1 && return 0
  if [ -x "$HOME/.local/bin/uv" ]; then
    export PATH="$HOME/.local/bin:$PATH"
    return 0
  fi
  case "$(uname -m)" in
    x86_64|amd64) arch=x86_64 ;;
    aarch64|arm64) arch=aarch64 ;;
    *) return 1 ;;
  esac
  name="uv-$arch-unknown-linux-gnu"
  url="https://github.com/astral-sh/uv/releases/latest/download/$name.tar.gz"
  echo "== Installing uv (Python package installer) into ~/.local/bin =="
  tmp="$(mktemp -d)"
  if curl -fsSL --retry 3 -o "$tmp/uv.tar.gz" "$url" && curl -fsSL --retry 3 -o "$tmp/uv.sha256" "$url.sha256" \
    && [ "$(cut -d' ' -f1 "$tmp/uv.sha256")" = "$(sha256sum "$tmp/uv.tar.gz" | cut -d' ' -f1)" ] \
    && tar -xzf "$tmp/uv.tar.gz" -C "$tmp" && mkdir -p "$HOME/.local/bin" \
    && install -m 755 "$tmp/$name/uv" "$tmp/$name/uvx" "$HOME/.local/bin/"; then
    rm -rf "$tmp"
    export PATH="$HOME/.local/bin:$PATH"
    echo "[OK] uv $(uv --version 2>/dev/null | cut -d' ' -f2)"
    return 0
  fi
  rm -rf "$tmp"
  echo "[WARN] Could not install uv." >&2
  return 1
}

# Python 3.11-3.13 from the system, else 3.12 from uv (no sudo), else the
# system's 3.14+ as the last resort.
choose_python() {
  local py
  if py="$(find_python)"; then
    printf '%s\n' "$py"
    return 0
  fi
  if ensure_uv >&2 && uv python install 3.12 >&2 && py="$(uv python find 3.12)"; then
    printf '%s\n' "$py"
    return 0
  fi
  find_python any
}

node_major() {
  node -p 'process.versions.node.split(".")[0]' 2>/dev/null || echo 0
}

# Node.js 20+ that runs: the system's, else from nodejs.org into $TOOLS_DIR (no
# sudo), checksum-verified: the newest LTS line whose build runs here. Node 26
# needs libatomic.so.1, which RHEL / Rocky systems without the libatomic
# package lack ("error while loading shared libraries"); Node 24 does not.
# run.sh puts it on PATH.
ensure_node() {
  local py="$1" arch ver versions file tmp sum dir
  if [ -x "$NODE_HOME/bin/node" ]; then
    export PATH="$NODE_HOME/bin:$PATH"
  fi
  if command -v node >/dev/null 2>&1 && [ "$(node_major)" -ge 20 ]; then
    return 0
  fi
  case "$(uname -m)" in
    x86_64|amd64) arch=x64 ;;
    aarch64|arm64) arch=arm64 ;;
    *) return 1 ;;
  esac
  # the newest release of each LTS line from Node 20 on, newest line first
  versions="$(curl -fsSL --retry 3 https://nodejs.org/dist/index.json | "$py" -c '
import json, sys
newest = {}
for r in json.load(sys.stdin):
    major = int(r["version"][1:].split(".")[0])
    if r.get("lts") and major >= 20:
        newest.setdefault(major, r["version"])
print(" ".join(newest[m] for m in sorted(newest, reverse=True)))' 2>/dev/null)" || return 1
  for ver in $versions; do
    echo "== Installing Node.js $ver (LTS) into $TOOLS_DIR (no sudo needed) =="
    file="node-$ver-linux-$arch.tar.gz"
    dir="$TOOLS_DIR/node-$ver-linux-$arch"
    tmp="$(mktemp -d)"
    if ! { curl -fsSL --retry 3 -o "$tmp/$file" "https://nodejs.org/dist/$ver/$file" \
      && curl -fsSL --retry 3 -o "$tmp/SHASUMS256.txt" "https://nodejs.org/dist/$ver/SHASUMS256.txt" \
      && sum="$(awk -v f="$file" '$2 == f {print $1}' "$tmp/SHASUMS256.txt")" && [ -n "$sum" ] \
      && [ "$sum" = "$(sha256sum "$tmp/$file" | cut -d' ' -f1)" ] \
      && mkdir -p "$TOOLS_DIR" && tar -xzf "$tmp/$file" -C "$TOOLS_DIR"; }; then
      rm -rf "$tmp"
      return 1  # a download problem: an older line would not fix it
    fi
    rm -rf "$tmp"
    if "$dir/bin/node" -v >/dev/null 2>&1; then
      ln -sfn "node-$ver-linux-$arch" "$NODE_HOME"
      export PATH="$NODE_HOME/bin:$PATH"
      return 0
    fi
    echo "[INFO] Node.js $ver does not run here: $("$dir/bin/node" -v 2>&1 | head -n 1)"
    echo "       Trying the previous LTS line."
    rm -rf "$dir"
  done
  return 1
}

# The CUDA Toolkit of PyTorch's CUDA version, for 3D splat training: gsplat
# compiles its GPU code on first use with nvcc + g++, and nvcc must be the
# major version PyTorch was built with. From NVIDIA's CUDA repository; an apt
# pin keeps the NVIDIA driver coming from this system's own packages (mixing
# the two makes the driver fail after an update).
ensure_cuda_toolkit() {
  local py="$1" ver maj min distro arch tmp pkg
  ver="$(with_nv_libs "$py" "$py" -c 'import torch; print(torch.version.cuda or "")' 2>/dev/null | tail -n 1)"
  [ -n "$ver" ] || return 0
  maj="${ver%%.*}"
  min="${ver#*.}"
  min="${min%%.*}"
  if NVCC_BIN="$(find_nvcc "$maj")"; then
    echo "[OK] CUDA Toolkit $(nvcc_version "$NVCC_BIN") for 3D splat training ($NVCC_BIN)"
    return 0
  fi
  NVCC_BIN=""
  if ! can_install_system; then
    echo "[INFO] 3D splat training compiles GPU code on first use: it needs the CUDA Toolkit $maj.x"
    if on_cluster; then
      echo "       (nvcc): on this cluster 'module load' its CUDA $maj module before ./run.sh. Nothing else needs it."
    else
      echo "       (nvcc; https://developer.nvidia.com/cuda-downloads). Nothing else does."
    fi
    return 0
  fi
  if ! grep -rqs "developer.download.nvidia.com/compute/cuda/repos" /etc/apt/sources.list /etc/apt/sources.list.d/; then
    case "$(uname -m)" in
      x86_64) arch=x86_64 ;;
      aarch64) arch=sbsa ;;
      *) arch="" ;;
    esac
    if ! distro="$(cuda_repo_distro)" || [ -z "$arch" ]; then
      echo "[INFO] NVIDIA has no CUDA Toolkit packages for this system: 3D splat training needs the"
      echo "       CUDA Toolkit $maj.x (https://developer.nvidia.com/cuda-downloads). Nothing else does."
      return 0
    fi
    echo "== Adding NVIDIA's CUDA repository ($distro) for the CUDA Toolkit (sudo) =="
    printf '%s\n' \
      "# Written by AgroTwin's setup.sh: only the CUDA Toolkit comes from NVIDIA's CUDA" \
      "# repository; the NVIDIA driver keeps coming from this system's own packages" \
      "# (mixing the two makes the driver fail after an update)." \
      "Package: nvidia-* libnvidia-* xserver-xorg-video-nvidia-* cuda-drivers*" \
      "Pin: origin developer.download.nvidia.com" \
      "Pin-Priority: -1" | as_root tee /etc/apt/preferences.d/agrotwin-cuda-toolkit >/dev/null
    tmp="$(mktemp -d)"
    if ! curl -fsSL --retry 3 -o "$tmp/cuda-keyring.deb" \
        "https://developer.download.nvidia.com/compute/cuda/repos/$distro/$arch/cuda-keyring_1.1-1_all.deb" \
      || ! as_root dpkg -i "$tmp/cuda-keyring.deb" >/dev/null; then
      rm -rf "$tmp"
      echo "[WARN] Could not add NVIDIA's CUDA repository: 3D splat training needs the CUDA Toolkit $maj.x." >&2
      return 0
    fi
    rm -rf "$tmp"
    APT_UPDATED=0
  fi
  if [ "$APT_UPDATED" -eq 0 ]; then
    as_root apt-get update -q || return 0
    APT_UPDATED=1
  fi
  # this exact version, else the newest of the same major (a minor difference is fine)
  pkg="cuda-toolkit-$maj-$min"
  if ! apt-cache show "$pkg" >/dev/null 2>&1; then
    pkg="$(apt-cache pkgnames "cuda-toolkit-$maj-" 2>/dev/null | grep -E "^cuda-toolkit-$maj-[0-9]+$" | sort -V | tail -n 1 || true)"
  fi
  if [ -z "$pkg" ]; then
    echo "[WARN] No CUDA Toolkit $maj.x package found: 3D splat training needs it." >&2
    return 0
  fi
  echo "== Installing the CUDA Toolkit ($pkg, a few GB) for 3D splat training (sudo) =="
  if apt_install "$pkg" && NVCC_BIN="$(find_nvcc "$maj")"; then
    echo "[OK] CUDA Toolkit $(nvcc_version "$NVCC_BIN") ($NVCC_BIN)"
  else
    NVCC_BIN=""
    echo "[WARN] The CUDA Toolkit did not install - see the error above. Only 3D splat training needs it." >&2
  fi
}

in_docker_group() {  # this user is in the docker group (maybe only since this run)
  getent group docker 2>/dev/null | cut -d: -f4 | tr ',' '\n' | grep -qx "$(id -un)"
}

# Runs a command with the docker group even when setup only just gave it:
# group membership counts from the next login, sg applies it now.
with_docker_group() {
  if [ "$(id -u)" -eq 0 ] || id -nG | tr ' ' '\n' | grep -qx docker \
    || ! in_docker_group || ! command -v sg >/dev/null 2>&1; then
    "$@"
  else
    sg docker -c "$(printf '%q ' "$@")"
  fi
}

# Detailed maps run OpenDroneMap in Docker; Docker hands it the GPU through
# NVIDIA's Container Toolkit.
ensure_docker_gpu() {
  local key=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
  local list=/etc/apt/sources.list.d/nvidia-container-toolkit.list
  if ! command -v docker >/dev/null 2>&1; then
    echo "== Installing Docker (sudo) =="
    apt_install docker.io || return 1
  fi
  if [ -d /run/systemd/system ]; then
    as_root systemctl enable --now docker >/dev/null 2>&1 || true
  fi
  if [ "$(id -u)" -ne 0 ] && ! in_docker_group; then
    as_root usermod -aG docker "$(id -un)" && echo "[OK] $(id -un) may use Docker now (group docker)"
  fi
  if ! command -v nvidia-ctk >/dev/null 2>&1; then
    echo "== Installing the NVIDIA Container Toolkit (sudo) =="
    curl -fsSL --retry 3 https://nvidia.github.io/libnvidia-container/gpgkey | as_root gpg --dearmor --yes -o "$key" || return 1
    curl -fsSL --retry 3 https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
      | sed "s#deb https://#deb [signed-by=$key] https://#g" | as_root tee "$list" >/dev/null || return 1
    APT_UPDATED=0
    apt_install nvidia-container-toolkit || return 1
  fi
  if ! as_root docker info 2>/dev/null | grep -qi '^ *runtimes:.*nvidia'; then
    echo "== Letting Docker use the GPU (nvidia-ctk; restarts Docker) =="
    as_root nvidia-ctk runtime configure --runtime=docker >/dev/null && as_root systemctl restart docker
  fi
}

# -- Accounts, service, addresses ----------------------------------------------

# The first admin account, when the database has none (as setup.ps1 does).
create_first_admin() {
  local py="$1" count email name try
  count="$(cd "$ROOT_DIR/backend" && "$py" -c "from app.database import SessionLocal, init_db; from app import models; init_db(); db = SessionLocal(); print(db.query(models.User).count()); db.close()" 2>/dev/null | tail -n 1 || true)"
  case "$count" in
    0) ;;
    ''|*[!0-9]*)
      echo "[WARN] Could not read the database to check for login accounts. If you cannot sign in:"
      echo "       (cd backend && $py -m scripts.create_user --email you@example.com --role admin)"
      return 0 ;;
    *) return 0 ;;
  esac
  if [ -n "${AGROTWIN_ADMIN_EMAIL:-}" ] && [ -n "${AGROTWIN_ADMIN_PASSWORD:-}" ]; then
    ( cd "$ROOT_DIR/backend" && "$py" -m scripts.create_user --email "$AGROTWIN_ADMIN_EMAIL" \
        --name "${AGROTWIN_ADMIN_NAME:-Admin}" --role admin --password "$AGROTWIN_ADMIN_PASSWORD" ) \
      && echo "[OK] Sign in as $AGROTWIN_ADMIN_EMAIL" && return 0
  elif [ -t 0 ]; then
    echo "============================="
    echo "  No login accounts exist yet."
    echo "  Let's create the first admin account."
    echo "============================="
    read -r -p "  Admin email (Enter for admin@agrotwin.local): " email || email=""
    read -r -p "  Display name (Enter for Admin): " name || name=""
    email="${email:-admin@agrotwin.local}"
    name="${name:-Admin}"
    # create_user asks for the password twice; a typo gets another chance
    for try in 1 2 3; do
      if ( cd "$ROOT_DIR/backend" && "$py" -m scripts.create_user --email "$email" --name "$name" --role admin ); then
        echo "[OK] Sign in as $email"
        return 0
      fi
      [ "$try" -lt 3 ] && echo "  Let's try that again."
    done
  fi
  echo "[WARN] No admin account yet. Create one from the backend folder:"
  echo "       (cd backend && $py -m scripts.create_user --email you@example.com --name \"Your Name\" --role admin)"
}

# Starts ./run.sh at boot and keeps it running after you log out (systemd).
install_service() {
  local mnt exe="$ROOT_DIR/run.sh"
  exe="${exe//%/%%}"
  exe="${exe//\$/\$\$}"
  mnt="$(findmnt -n -o TARGET --target "$ROOT_DIR" 2>/dev/null || true)"
  echo "== Installing the background service agrotwin (sudo) =="
  {
    echo "# Written by AgroTwin's setup.sh: runs ./run.sh in the background and at boot."
    echo "#   status: systemctl status agrotwin    logs: journalctl -u agrotwin -f"
    echo "#   remove: sudo systemctl disable --now agrotwin && sudo rm $SERVICE_UNIT"
    echo "[Unit]"
    echo "Description=AgroTwin (web app :3000, API :8000)"
    echo "After=network-online.target docker.service"
    echo "Wants=network-online.target"
    # the drive the project is on (a USB drive must be in /etc/fstab to be there at boot)
    if [ -n "$mnt" ] && [ "$mnt" != / ]; then
      case "$mnt" in *[[:space:]]*) ;; *) echo "RequiresMountsFor=$mnt" ;; esac
    fi
    echo "StartLimitIntervalSec=600"
    echo "StartLimitBurst=5"
    echo
    echo "[Service]"
    echo "User=$(id -un)"
    echo "Environment=AGROTWIN_SERVICE=1"
    echo "ExecStart=\"$exe\""
    echo "Restart=on-failure"
    echo "RestartSec=10"
    echo "TimeoutStopSec=60"
    echo
    echo "[Install]"
    echo "WantedBy=multi-user.target"
  } | as_root tee "$SERVICE_UNIT" >/dev/null || return 1
  as_root systemctl daemon-reload && as_root systemctl enable --now agrotwin
}

# This machine's network addresses, for opening AgroTwin from other computers
# (not Docker's or virtual machines' internal ones).
lan_addresses() {
  if command -v ip >/dev/null 2>&1; then
    ip -4 -o addr show scope global 2>/dev/null \
      | awk '$2 !~ /^(docker|br-|veth|virbr|lxc|cni|flannel)/ {split($4, a, "/"); print a[1]}'
  else
    hostname -I 2>/dev/null | tr ' ' '\n' | grep -E '^[0-9]+\.' | grep -vE '^(127|172\.(1[7-9]|2[0-9]|3[01]))\.' || true
  fi
}

firewall_hint() {
  if [ -r /etc/ufw/ufw.conf ] && grep -q '^ENABLED=yes' /etc/ufw/ufw.conf; then
    echo "  The firewall (ufw) is on: to let other computers in:  sudo ufw allow 3000/tcp"
  fi
}

# -- Slurm clusters (university HPC): GPUs only inside jobs, no sudo ----------

on_cluster() { command -v sbatch >/dev/null 2>&1; }

# A cluster's login node: no job running here and no GPU (the GPUs are on the
# compute nodes, handed out by Slurm).
on_login_node() {
  on_cluster && [ -z "${SLURM_JOB_ID:-}" ] && ! nvidia-smi -L >/dev/null 2>&1
}

# A partition with GPUs, for the srun command to suggest: interactive GPU
# partitions first (gpu-interactive), then the others in sinfo's order.
slurm_gpu_partition() {
  command -v sinfo >/dev/null 2>&1 || return 1
  sinfo -h -o "%P %G" 2>/dev/null | awk '$2 ~ /gpu/ {p = $1; sub(/\*$/, "", p); if (!seen[p]++) print p}' \
    | awk '{print ($0 ~ /interactive/) * 2 + ($0 ~ /gpu/), $0}' | sort -s -k1,1nr | head -n 1 | cut -d' ' -f2
}

# Sourced (tests): the functions only.
[ "${BASH_SOURCE[0]}" = "$0" ] || return 0

# == Setup =====================================================================

set -euo pipefail
cd "$(dirname "$0")"
ROOT_DIR="$PWD"

CPU_ONLY=0
SKIP_ODM=0
SERVICE=ask
for arg in "$@"; do
  case "$arg" in
    --cpu-only) CPU_ONLY=1 ;;
    --skip-odm) SKIP_ODM=1 ;;  # don't download the detailed-map program now (about 9 GB)
    --no-system-install) NO_SYSTEM=1 ;;
    --service) SERVICE=yes ;;
    --no-service) SERVICE=no ;;
    *)
      echo "Unknown option: $arg" >&2
      echo "Usage: ./setup.sh [--cpu-only] [--skip-odm] [--no-system-install] [--service | --no-service]" >&2
      exit 1
      ;;
  esac
done

mkdir -p logs .cache/tmp .cache/uv .cache/pip .cache/torch_extensions
SYMLINKS_OK=0
supports_symlinks && SYMLINKS_OK=1
export TEMP="$ROOT_DIR/.cache/tmp"
export TMP="$TEMP"
if [ "$SYMLINKS_OK" -eq 1 ]; then
  export UV_CACHE_DIR="$ROOT_DIR/.cache/uv"
else
  # uv's cache links its own files together: on an exFAT drive every package
  # failed with "failed to symlink ... Operation not permitted"
  export UV_CACHE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/uv"
fi
export PIP_CACHE_DIR="$ROOT_DIR/.cache/pip"
export TORCH_EXTENSIONS_DIR="$ROOT_DIR/.cache/torch_extensions"
# what an earlier run installed under your home folder
for d in "$HOME/.local/bin" "$NODE_HOME/bin"; do
  if [ -d "$d" ]; then
    case ":$PATH:" in *":$d:"*) ;; *) PATH="$d:$PATH" ;; esac
  fi
done
export PATH
read_os

# On a Slurm cluster: no sudo and no background service (not ours to install),
# and setup belongs in a GPU job: on the login node it would see no GPU and
# build the CPU venv. AGROTWIN_LOGIN_NODE_OK=1 runs it there anyway.
if on_cluster; then
  NO_SYSTEM=1
  SERVICE=no
  if [ "$CPU_ONLY" -eq 0 ] && on_login_node && [ "${AGROTWIN_LOGIN_NODE_OK:-0}" != 1 ]; then
    PARTITION="$(slurm_gpu_partition || true)"
    if [ -n "$PARTITION" ]; then
      echo "This is the cluster's login node: no GPU here, the GPUs are on the compute nodes."
      echo "Run setup in a GPU job instead (it waits until a GPU is free, then asks its questions):"
      echo
      echo "  srun -p $PARTITION --gres=gpu:1 -c 8 --mem=32G -t 2:00:00 --pty ./setup.sh${*:+ $*}"
      echo
      exit 1
    fi
  fi
fi

echo "============================="
echo "  AgroTwin - Linux Setup"
echo "============================="
if on_cluster; then
  echo "On a cluster (Slurm${SLURM_JOB_ID:+ job $SLURM_JOB_ID}): everything installs under your home folder, nothing with sudo."
elif can_install_system && [ "$(id -u)" -ne 0 ]; then
  echo "Missing system software is installed with sudo (it may ask for your password)."
fi

ensure_base_packages

# An NVIDIA card whose driver cannot be used is an error, not "no GPU": setup
# must not quietly build the CPU venv on such a machine.
if [ "$CPU_ONLY" -eq 0 ] && ! command -v nvidia-smi >/dev/null 2>&1 && nvidia_gpu_present; then
  install_nvidia_driver
fi

PY_BIN="$(choose_python || true)"
if [ -z "$PY_BIN" ]; then
  echo "ERROR: Python 3.11+ is required but was not found, and uv could not provide it" >&2
  echo "  (no internet?). Install python3 (3.11-3.13) and run ./setup.sh again." >&2
  exit 1
fi
echo "[OK] Python: $PY_BIN ($("$PY_BIN" --version 2>&1))"
# uv installs packages and makes venvs without the system's python3-venv
ensure_uv || true

if ! ensure_node "$PY_BIN"; then
  echo "ERROR: Node.js 20+ is required, and none that runs here could be installed (see above;" >&2
  echo "  no internet?). On a cluster, 'module load nodejs' first may provide one." >&2
  exit 1
fi
echo "[OK] Node.js: $(node -v) ($(command -v node))"

# Determine Linux GPU venv path: keep local ~/.venvs/agrotwin when on exFAT or
# when backend/.venv-gpu holds a Windows venv (Scripts/), avoiding collisions.
if [ -n "${AGROTWIN_GPU_VENV:-}" ]; then
  GPU_VENV_DIR="$AGROTWIN_GPU_VENV"
elif [ "$SYMLINKS_OK" -eq 0 ] || [ -d "$ROOT_DIR/backend/.venv-gpu/Scripts" ]; then
  GPU_VENV_DIR="$HOME/.venvs/agrotwin"
else
  GPU_VENV_DIR="$ROOT_DIR/backend/.venv-gpu"
fi

GPU_OK=0
GPU_NAME=""
CUDA_TAG=""
CUDA_TAGS=()
NVCC_BIN=""
if [ "$CPU_ONLY" -eq 0 ] && command -v nvidia-smi >/dev/null 2>&1; then
  if ! SMI_OUT="$(nvidia-smi 2>/dev/null)"; then
    if [ -f /var/run/reboot-required ]; then
      gpu_problem "its driver is not running yet - restart the machine (an update is waiting for it), then run ./run.sh again"
    fi
    gpu_problem "nvidia-smi failed - the NVIDIA driver is not working (reinstall it and restart)"
  fi
  CUDA_VER="$(printf '%s\n' "$SMI_OUT" | sed -n 's/.*CUDA\( UMD\)\? Version: \([0-9]\+\)\.\([0-9]\+\).*/\2 \3/p' | head -n 1 || true)"
  [ -n "$CUDA_VER" ] || gpu_problem "could not read the driver's CUDA version from nvidia-smi (update the NVIDIA driver)"
  DRV_MAJ="${CUDA_VER%% *}"
  DRV_MIN="${CUDA_VER#* }"
  GPU_NAME="$(nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | head -n 1 | sed 's/^[[:space:]]*//;s/[[:space:]]*$//' || true)"
  GPU_NAME="${GPU_NAME:-NVIDIA GPU}"
  GPU_CC="$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader 2>/dev/null | head -n 1 | tr -d '[:space:]' || true)"
  NVCC_BIN="$(find_nvcc || true)"
  read -r -a CUDA_TAGS <<< "$(cuda_build_candidates "$DRV_MAJ" "$DRV_MIN" "$GPU_CC" "$NVCC_BIN" "$PY_BIN" || true)"
  [ "${#CUDA_TAGS[@]}" -gt 0 ] || gpu_problem "the NVIDIA driver supports only CUDA ${DRV_MAJ}.${DRV_MIN}, too old for PyTorch (update the driver)"
  CUDA_TAG="${CUDA_TAGS[0]}"
  GPU_OK=1
  echo "[OK] NVIDIA GPU detected: $GPU_NAME (driver CUDA ${DRV_MAJ}.${DRV_MIN}, PyTorch build ${CUDA_TAG})"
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
      printf '%s\n' "$GPU_NAME" > "$GPU_VENV_DIR/.setup-complete" 2>/dev/null || true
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
    # The best build first; should it not run on this GPU (a GPU newer than
    # an installed CUDA Toolkit), the newest one the driver runs.
    ATTEMPTS=("$CUDA_TAG")
    for tag in "${CUDA_TAGS[@]}"; do
      if [ "$(cuda_build_number "$tag")" -gt "$(cuda_build_number "${ATTEMPTS[-1]}")" ]; then
        ATTEMPTS=("$CUDA_TAG" "$tag")
      fi
    done
    for tag in "${ATTEMPTS[@]}"; do
      echo "== Installing CUDA PyTorch ($tag) into $GPU_VENV_DIR =="
      # A torch already here cannot run on the GPU (built for a CUDA this driver
      # does not run, or the CPU build): it would satisfy "torch>=2.4" and
      # stay, so replace it with the build for this driver.
      REINSTALL=()
      if "$GPU_PY" -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('torch') else 1)" 2>/dev/null; then
        if command -v uv >/dev/null 2>&1; then
          REINSTALL=(--reinstall-package torch --reinstall-package torchvision)
        else
          REINSTALL=(--force-reinstall)
        fi
      fi
      if ! pkg_install "$GPU_PY" --index-url "https://download.pytorch.org/whl/${tag}" ${REINSTALL[@]+"${REINSTALL[@]}"} "torch>=2.4" "torchvision>=0.19" \
        || ! pkg_install "$GPU_PY" -r "$ROOT_DIR/backend/requirements.txt"; then
        break  # a download or install error: another build will not fix it
      fi
      if test_backend_env "$GPU_PY" 1; then
        CUDA_TAG="$tag"
        printf '%s (%s)\n' "$GPU_NAME" "$CUDA_TAG" > "$GPU_VENV_DIR/.setup-complete"
        BACKEND_PY="$GPU_PY"
        echo "[OK] Core CUDA PyTorch + backend dependencies installed ($GPU_VENV_DIR)"
        break
      fi
      echo "[WARN] PyTorch $tag installed, but it cannot run on the $GPU_NAME."
    done
    if [ -z "$BACKEND_PY" ]; then
      # never drop to the CPU on an NVIDIA machine without being told to
      echo "ERROR: the GPU backend (CUDA PyTorch in $GPU_VENV_DIR) could not be set up on $GPU_NAME." >&2
      echo "  See the error above. Usual causes: no internet, an old NVIDIA driver (update it and" >&2
      echo "  restart), or too little disk space (about 6 GB). Then run ./setup.sh again." >&2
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
  ensure_cuda_toolkit "$BACKEND_PY"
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
    elif command -v uv >/dev/null 2>&1; then
      uv venv --seed --python "$PY_BIN" "$ROOT_DIR/backend/.venv"
      pkg_install "$ROOT_DIR/backend/.venv/bin/python" -r "$ROOT_DIR/backend/requirements.txt"
    else
      "$PY_BIN" -m venv "$ROOT_DIR/backend/.venv"
      "$ROOT_DIR/backend/.venv/bin/python" -m pip install --upgrade pip -q
      "$ROOT_DIR/backend/.venv/bin/python" -m pip install -r "$ROOT_DIR/backend/requirements.txt" -q
    fi
  elif ! test_backend_env "$ROOT_DIR/backend/.venv/bin/python" 0; then
    pkg_install "$ROOT_DIR/backend/.venv/bin/python" -r "$ROOT_DIR/backend/requirements.txt"
  fi
  date -Iseconds > "$ROOT_DIR/backend/.venv/.setup-complete"
  # written only by --cpu-only on an NVIDIA machine: run.sh then starts on the
  # CPU instead of running this setup again for the GPU
  if [ "$CPU_ONLY" -eq 1 ] && { command -v nvidia-smi >/dev/null 2>&1 || nvidia_gpu_present; }; then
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

create_first_admin "$BACKEND_PY"

# Detailed maps (OpenDroneMap in Docker, on the GPU): Docker and NVIDIA's
# Container Toolkit installed when missing, the same check the API makes
# before it switches them on, and the ODM image downloaded once. Without them
# (no apt, --no-system-install) it is not an error: quick maps run without
# Docker, and the script says what to install. A cluster without Docker:
# its instructions (sudo) do not apply there.
if [ "$GPU_OK" -eq 1 ] && on_cluster && ! command -v docker >/dev/null 2>&1; then
  echo "[INFO] Detailed maps need Docker, which this cluster does not have: AgroTwin makes the"
  echo "       quick maps here (everything else works)."
elif [ "$GPU_OK" -eq 1 ]; then
  echo "== detailed maps: Docker and the GPU =="
  ODM_FLAG=()
  [ "$SKIP_ODM" -eq 1 ] && ODM_FLAG=(--check)
  if can_install_system && { ! command -v docker >/dev/null 2>&1 || ! command -v nvidia-ctk >/dev/null 2>&1 \
      || { [ "$(id -u)" -ne 0 ] && ! in_docker_group; }; }; then
    ensure_docker_gpu || echo "[WARN] Docker / the NVIDIA Container Toolkit did not install - see the error above." >&2
  fi
  ODM_RC=0
  ( cd "$ROOT_DIR/backend" && with_docker_group "$BACKEND_PY" -m scripts.odm_ready ${ODM_FLAG[@]+"${ODM_FLAG[@]}"} ) || ODM_RC=$?
  if [ "$ODM_RC" -eq 2 ] && can_install_system; then
    # Docker is there but cannot reach the GPU: let it (NVIDIA's runtime), then check again
    if ensure_docker_gpu; then
      ( cd "$ROOT_DIR/backend" && with_docker_group "$BACKEND_PY" -m scripts.odm_ready ${ODM_FLAG[@]+"${ODM_FLAG[@]}"} ) || true
    fi
  fi
fi

# A machine reached from a terminal keeps AgroTwin running after you log out,
# and after a restart, as a background service.
if [ -d /run/systemd/system ] && { [ "$(id -u)" -eq 0 ] || command -v sudo >/dev/null 2>&1; }; then
  if [ -f "$SERVICE_UNIT" ]; then
    if systemctl is-active --quiet agrotwin 2>/dev/null; then
      echo "== restarting the background service agrotwin with this setup =="
      as_root systemctl restart agrotwin || true
    fi
  else
    if [ "$SERVICE" = ask ] && [ -t 0 ]; then
      # a desktop session usually starts it by hand; a terminal-only machine wants it
      if [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
        read -r -p "Run AgroTwin in the background, also after a restart (service)? [y/N] " ANSWER || ANSWER=n
        case "$ANSWER" in [yY]*) SERVICE=yes ;; *) SERVICE=no ;; esac
      else
        read -r -p "Run AgroTwin in the background, also after a restart (service)? [Y/n] " ANSWER || ANSWER=n
        case "$ANSWER" in [nN]*) SERVICE=no ;; *) SERVICE=yes ;; esac
      fi
    fi
    if [ "$SERVICE" = yes ]; then
      install_service || echo "[WARN] The background service could not be installed - start AgroTwin with ./run.sh." >&2
    fi
  fi
fi

echo
echo "============================="
echo "  Setup complete ($BACKEND_PY)"
echo "============================="
if on_cluster; then
  echo "Start AgroTwin in a GPU job; it prints the ssh command that opens it on your PC:"
  echo "  srun -p $(slurm_gpu_partition || echo '<a GPU partition>') --gres=gpu:1 -c 8 --mem=32G -t 4:00:00 --pty ./run.sh"
  exit 0
fi
if systemctl is-active --quiet agrotwin 2>/dev/null; then
  echo "AgroTwin runs in the background (it is starting; the first start builds the web app)."
  echo "  logs: journalctl -u agrotwin -f    restart: sudo systemctl restart agrotwin    stop: sudo systemctl stop agrotwin"
else
  echo "Start with ./run.sh (production) or ./run.sh dev"
fi
echo "Open http://localhost:3000 on this machine."
for ADDR in $(lan_addresses); do
  echo "  From other computers: http://$ADDR:3000"
done
firewall_hint
