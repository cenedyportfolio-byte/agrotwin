# AgroTwin v2 — Command History

This document records the commands used across the lifecycle of AgroTwin v2, including environment bootstrapping, database seeding, photogrammetry execution, 3D Gaussian Splatting training, deep tile generation, and local AI runtime management. Commands are documented for both Linux (primary server/workstation) and Windows (field laptop).

---

## 1. System & Environment Setup Commands

### Linux Workstation (Ubuntu 22.04 / 24.04 LTS)

#### NVIDIA Driver & Container Toolkit Setup
Enables GPU acceleration for PyTorch, OpenCV, and Docker-based WebODM photogrammetry:

```bash
# Verify discrete GPU detection and driver status
nvidia-smi

# Install NVIDIA Container Toolkit for Docker GPU passthrough
curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | sudo gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list | \
  sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' | \
  sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list

sudo apt update
sudo apt install -y nvidia-container-toolkit
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker
```

#### One-Time Project Bootstrapping
```bash
# Setup Python virtualenv, install dependencies, and build Cesium assets
bash setup.sh

# Or manual bootstrap via uv:
uv venv backend/.venv --python 3.12
source backend/.venv/bin/activate
uv pip install -r backend/requirements.txt

# Install frontend packages and copy Cesium static assets
cd frontend
npm ci
node scripts/copy-cesium.mjs
cd ..
```

#### Starting & Stopping Application Services
```bash
# Start backend (:8000) and frontend (:3000) in production mode
./run.sh

# Start in development mode with hot-reloading
./run.sh dev

# Graceful termination
# Press Ctrl+C in the terminal (kills process group cleanly)
```

---

### Windows Field Laptop Setup

```powershell
# Quick start both backend and frontend dev servers
npm start

# Start servers accessible from local network (for mobile testing)
npm run start:lan

# Stop all running AgroTwin processes cleanly
npm run stop

# Direct PowerShell execution (development mode)
.\run.ps1 dev

# Direct PowerShell execution (production build)
.\run.ps1
```

---

## 2. Database & Data Seeding Commands

Commands are run from the `backend/` directory using the active Python virtual environment:

```bash
cd backend
source .venv/bin/activate

# Seed SQLite database from real DJI Mavic 3M drone missions (Ditty Road Soybean Field)
python -m scripts.seed_from_real_data

# Relocate paths in SQLite after moving the project to a new path or disk mount
python -m scripts.relocate_paths

# Create initial administrator account for the web UI
python -m scripts.create_user --email admin@example.com --name "Field Admin" --role admin

# Download and cache US Census Bureau county boundary data for local offline geolocation
python -m scripts.fetch_counties --year 2023
```

---

## 3. Photogrammetry & Orthomosaic Commands (Solution B)

### OpenDroneMap (ODM) Full Photogrammetric Reconstruction
Runs true bundle adjustment, Structure-from-Motion (SfM), and orthorectification via Docker:

```bash
# Run ODM with GPU acceleration on raw DJI RGB captures
docker run -ti --rm \
  --gpus all \
  -v /media/cdev/Personal1/argoTwinv2/Data:/code/datasets \
  opendronemap/odm \
  --project-path /code/datasets ditty_road \
  --orthophoto-resolution 0.8 \
  --dsm \
  --dtm \
  --mesh-octree-depth 11 \
  --feature-quality high

# Import ODM outputs (orthophoto, DSM, DTM, mesh) into AgroTwin survey assets
python -m scripts.import_odm --survey cb0880056259 --odm-dir Data/ditty_road
```

### Multispectral Band Orthophotos & Vegetation Indices
Projects raw multispectral captures onto the photogrammetric camera solution:

```bash
# Generate band orthophotos (Green, Red, RedEdge, NIR) and compute NDVI/NDRE/GNDVI
python -m scripts.build_band_orthos --survey cb0880056259 --gsd 0.01

# Re-run with tile generation and analysis skipped for faster turnaround
python -m scripts.build_band_orthos --survey cb0880056259 --gsd 0.01 --skip-tiles --skip-analysis
```

### Ground Control Point (GCP) Target Detection
```bash
# Detect checkerboard targets, refine georeferencing, and clamp field boundary
python -m scripts.detect_gcps --survey cb0880056259
```

---

## 4. 3D Twin & Gaussian Splatting Commands

### 3D Gaussian Splatting Training (`gsplat`)
On Linux:
```bash
# Full 30,000-step training using in-repo PyTorch trainer
python -m scripts.gsplat_train --survey cb0880056259 --steps 30000 --cap-max 1500000 --save-every 5000

# Full end-to-end pipeline: COLMAP SfM -> 3DGS -> 3D Tiles export
python -m scripts.build_splats --survey cb0880056259 --steps 30000
```

On Windows (ensures CUDA Toolkit + MSVC on PATH for JIT kernel compilation):
```powershell
.\run_gpu.ps1 -m scripts.build_splats --survey cb0880056259 --steps 30000
```

### Reality Mesh & Dense Point Cloud Tiling
```bash
# Tile OpenDroneMap textured mesh into hierarchical Cesium 3D Tileset
python -m scripts.tile_mesh --survey cb0880056259 --depth 12 --tex 2048

# Tile dense point cloud (LAZ) into 3D Tileset
python -m scripts.tile_points --survey cb0880056259 --max-points 5000000

# Dense multi-view stereo point cloud reconstruction
python -m scripts.build_dense --survey cb0880056259 --voxel 0.02 --dsm-gsd 0.02
```

---

## 5. Tile Pyramid Building Commands

Generates deep XYZ tile pyramids (WebP format) into `data/field-files/tiles/<survey>/<layer>/` for smooth CesiumJS viewing:

```bash
# Build XYZ tile pyramids down to Zoom Level 24 for all map layers
python -m scripts.build_tiles --survey cb0880056259 --layers orthomosaic,ndvi,ndre,gndvi,dsm --max-zoom 24

# Build tiles for orthomosaic only
python -m scripts.build_tiles --survey cb0880056259 --layers orthomosaic --max-zoom 24
```

---

## 6. Local LLM & Offline Knowledge Base Commands

Controls the local Ollama instance used for offline agronomic assistance and RAG question-answering:

```bash
# Start Ollama service (defaulting to port 11434 or dedicated 11435)
ollama serve

# Pull recommended lightweight agronomy models
ollama pull llama3.2:3b
ollama pull qwen2.5:3b

# Verify Ollama API responsiveness
curl -s http://127.0.0.1:11435/api/tags
curl -s http://127.0.0.1:11434/api/tags
```

---

## 7. Verification & Testing Commands

```bash
# Verify backend API health endpoint
curl -s http://127.0.0.1:8000/api/health

# Run unit tests for mosaic service (nadir priority, roll adjustment, lens model)
python -m pytest tests/test_mosaic_service.py -v

# Run unit tests for RAG agronomy assistant service
python -m pytest tests/test_rag_service.py -v

# Verify frontend Next.js compilation
cd frontend && npm run build
```

