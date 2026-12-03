# Model Commands and Parameter Reference

This guide provides a comprehensive reference for all commands, scripts, parameters, and flags used in **AgroTwin v2**. It covers the two-stage orthomosaic pipeline, multispectral band orthophoto generation, 3D Gaussian Splatting, reality meshing, deep tile pyramid construction, weed detection, and the offline agronomy AI assistant.

---

## 1. Environment Setup & Pre-Flight Checks

Before executing computationally intensive photogrammetry or neural rendering workloads, verify interpreter and GPU status.

### Pre-Flight Verification Commands

#### Linux Workstation
```bash
# Verify active Python interpreter
which python
python --version

# Verify NVIDIA GPU detection and CUDA compute capability
nvidia-smi

# Confirm PyTorch GPU availability and active device name
python -c "import torch; print('CUDA Available:', torch.cuda.is_available()); print('Device Name:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'None')"
```

#### Windows Field Laptop
```powershell
python -c "import torch; print(torch.__version__, torch.cuda.is_available())"
```

---

## 2. Stage 1: Fast Direct Georeferencing (Quick Mosaic)

The Quick Mosaic pipeline provides immediate field-side feedback in under 90 seconds by projecting raw drone captures onto a horizontal plane using camera GPS coordinates, altitude, and gimbal angles.

### Execution
The quick mosaic is triggered automatically upon survey ingestion or via API, and can be manually re-run via `mosaic_service.py`.

### Algorithmic Parameters & Guards
| Parameter / Mechanism | Default Value | Description |
|-----------------------|---------------|-------------|
| `output_gsd` | `0.01` (1 cm/px) | Ground Sampling Distance of the output GeoTIFF. (Formerly 2 cm/px; upgraded to 1 cm/px for crisp field detail). |
| `draft_mode` | `False` | Previously used PIL `im.draft()` which discarded 75% of raw pixels; now permanently disabled to eliminate zoom-in blur. |
| `blending_mode` | `nadir_priority` | Winner-takes-all based on distance from optical center. Eliminates multi-exposure ghosting and double targets. |
| `roll_compensation` | `True` | Checks `GimbalRollDegree`. If $|roll| > 90^\circ$, heading is rotated $+180^\circ$ to prevent upside-down frame placement. |
| `lens_guard_r` | `1.23` | Maximum radial normalization limit for DJI Mavic 3M polynomial lens distortion model to prevent edge divergence. |

---

## 3. Stage 2: Survey-Grade Photogrammetry (WebODM / SfM)

Stage 2 runs full Structure-from-Motion (SfM), bundle adjustment, Multi-View Stereo (MVS), and seamline optimization via OpenDroneMap (ODM) running inside Docker.

### Docker Execution Command
```bash
docker run -ti --rm \
  --gpus all \
  -v /media/cdev/Personal1/argoTwinv2/Data:/code/datasets \
  opendronemap/odm \
  --project-path /code/datasets ditty_road \
  --orthophoto-resolution 0.8 \
  --dsm \
  --dtm \
  --mesh-octree-depth 11 \
  --feature-quality high \
  --pc-quality medium
```

### Key OpenDroneMap Parameters Reference
| Parameter | Default | Recommended | Description |
|-----------|---------|-------------|-------------|
| `--project-path` | - | `/code/datasets` | Path mounted to host dataset storage directory. |
| `--orthophoto-resolution` | `5.0` | `0.8` (cm/px) | Native resolution of output orthophoto. Sub-centimeter resolution resolves individual plant leaves. |
| `--dsm` | `False` | `True` | Generates Digital Surface Model GeoTIFF (`dsm.tif`) capturing canopy height. |
| `--dtm` | `False` | `True` | Generates Digital Terrain Model GeoTIFF (`dtm.tif`) representing bare earth elevation. |
| `--mesh-octree-depth` | `9` | `11` | Poisson surface reconstruction octree depth. Higher values yield sharper 3D meshes. |
| `--feature-quality` | `medium` | `high` | SIFT/AKAZE feature detection density on input frames. |
| `--pc-quality` | `medium` | `high` | Multi-view stereo point cloud density. |

### ODM Asset Ingestion Script: `scripts/import_odm.py`
Imports completed ODM artifacts into AgroTwin's SQLite database and assets directory.

```bash
python -m scripts.import_odm --survey <survey_id> --odm-dir <path_to_odm_output> [flags]
```

#### Supported Arguments
| Flag | Type | Default | Description |
|------|------|---------|-------------|
| `--survey` | string | *Required* | UUID of the target survey. |
| `--odm-dir` | string | *Required* | Directory containing ODM output folders (`odm_orthophoto/`, `odm_dem/`, `odm_texturing/`). |
| `--skip-tiles` | flag | `False` | Omit building deep XYZ raster tile pyramids during import. |
| `--skip-mesh` | flag | `False` | Omit tiling the 3D reality mesh into Cesium 3D Tiles. |

---

## 4. Multispectral Band Orthophotos: `scripts/build_band_orthos.py`

Projects narrow-band multispectral frames (Green: 560nm, Red: 650nm, RedEdge: 730nm, NIR: 860nm) onto the calibrated photogrammetric camera poses to produce co-registered band orthophotos and vegetation indices.

### Execution Command
```bash
python -m scripts.build_band_orthos --survey <survey_id> --gsd 0.01
```

### Supported Arguments
| Flag | Type | Default | Description |
|------|------|---------|-------------|
| `--survey` | string | *Required* | UUID of the target survey (e.g. `cb0880056259`). |
| `--gsd` | float | `0.01` | Output ground sampling distance in meters per pixel (default: 1 cm/px). |
| `--skip-tiles` | flag | `False` | Skip generating XYZ tile pyramids for the multispectral layers. |
| `--skip-analysis` | flag | `False` | Skip automatic crop-row and weed density calculation. |
| `--reuse` | flag | `False` | Reuse previously generated band GeoTIFFs if available on disk. |

### Generated Outputs & Vegetation Indices
- **Single Bands:** `band_green.tif`, `band_red.tif`, `band_red_edge.tif`, `band_nir.tif`
- **NDVI (Normalized Difference Vegetation Index):**
  $$\text{NDVI} = \frac{\text{NIR} - \text{Red}}{\text{NIR} + \text{Red}}$$
- **NDRE (Normalized Difference Red Edge):**
  $$\text{NDRE} = \frac{\text{NIR} - \text{RedEdge}}{\text{NIR} + \text{RedEdge}}$$
- **GNDVI (Green Normalized Difference Vegetation Index):**
  $$\text{GNDVI} = \frac{\text{NIR} - \text{Green}}{\text{NIR} + \text{Green}}$$
- **False Color Composite:** NIR-Red-Green RGB synthesis highlighting vegetative biomass.
- **QA Metrics:** `band_ortho_qa.json` verifying band-to-band spatial alignment.

---

## 5. 3D Gaussian Splatting Training: `scripts/gsplat_train.py`

Native in-repo PyTorch trainer implementing 3D Gaussian Splatting (`gsplat`) over the COLMAP-calibrated camera workspace.

### Execution Command
```bash
python -m scripts.gsplat_train \
  --survey cb0880056259 \
  --steps 30000 \
  --sh-degree 3 \
  --max-scale-m 1.5 \
  --ground-below-m 0.5 \
  --cap-max 1500000 \
  --save-every 5000
```

### Parameter Reference
| Flag | Type | Default | Description |
|------|------|---------|-------------|
| `--survey` | string | *Required* | Target survey UUID. |
| `--steps` | integer | `30000` | Total training iterations. 30k delivers optimal photorealistic convergence. |
| `--sh-degree` | integer | `3` | Maximum degree of Spherical Harmonics for view-dependent radiance (0 to 3). |
| `--max-scale-m` | float | `1.5` | Maximum allowable 3D radius for individual Gaussians in meters. |
| `--ground-below-m` | float | `0.5` | Elevation cutoff below estimated ground plane to eliminate subterranean floaters. |
| `--cap-max` | integer | `1500000` | Hard cap on total Gaussian primitive count to fit in laptop VRAM (6 GB limit). |
| `--save-every` | integer | `5000` | Interval in steps at which validation PLY checkpoints are exported. |

---

## 6. End-to-End Splat Pipeline: `scripts/build_splats.py`

Coordinates COLMAP feature extraction, sequential matching, sparse reconstruction, coordinate alignment, training, and 3D Tiles packaging.

### Execution Command
```bash
python -m scripts.build_splats --survey <survey_id> --steps 30000 --max-image-size 2048
```

### Parameter Reference
| Flag | Type | Default | Description |
|------|------|---------|-------------|
| `--survey` | string | *Required* | Target survey UUID. |
| `--steps` | integer | `30000` | Training step count passed directly to `gsplat_train.py`. |
| `--max-image-size` | integer | `2048` | Maximum image dimension for COLMAP feature matching (conserves VRAM). |
| `--stop-after` | string | `None` | Optional early exit point: `colmap` (SfM only), `train` (PLY only), or `tiles`. |
| `--stride` | integer | `1` | Subsampling stride for input frames (e.g., `2` uses every second frame). |
| `--limit` | integer | `None` | Maximum number of frames to ingest for rapid testing. |

---

## 7. SPZ Splat Compression & Tiling: `scripts/tile_splats_spz.py`

Converts a trained Gaussian Splat PLY into an SPZ-compressed GLB tile conformant with CesiumJS `KHR_gaussian_splatting` and `KHR_gaussian_splatting_compression_spz_2`.

### Execution Command
```bash
python -m scripts.tile_splats_spz \
  --ply data/surveys/cb0880056259/splats/iteration_30000.ply \
  --out-dir data/field-files/models/cb0880056259/splat-spz \
  --lon0 -86.84521 \
  --lat0 40.42891 \
  --h0 215.3 \
  --yaw-deg 180.0
```

### Parameter Reference
| Flag | Type | Description |
|------|------|-------------|
| `--ply` | path | Source 3D Gaussian Splatting PLY file. |
| `--out-dir` | path | Destination directory for Cesium 3D Tileset (`tileset.json` + `.glb`). |
| `--lon0`, `--lat0` | float | Geographic anchor longitude and latitude in WGS84 decimal degrees. |
| `--h0` | float | Ellipsoidal height anchor in meters. |
| `--yaw-deg` | float | Rotation offset to orient the model with True North. |

---

## 8. Dense Photogrammetry & Mesh Tiling

### Dense Point Cloud Reconstruction: `scripts/build_dense.py`
```bash
python -m scripts.build_dense --survey <survey_id> --voxel 0.02 --dsm-gsd 0.02
```
| Flag | Type | Default | Description |
|------|------|---------|-------------|
| `--survey` | string | *Required* | Target survey UUID. |
| `--max-image-size` | integer | `2048` | Image downsampling limit for multi-view stereo. |
| `--voxel` | float | `0.02` | Point cloud voxel downsampling grid size in meters. |
| `--dsm-gsd` | float | `0.02` | Resolution of the dense surface model raster. |
| `--skip-mesh` | flag | `False` | Skip Poisson mesh reconstruction. |
| `--dtm-open-m` | float | `5.0` | Morphological filter opening radius for bare-earth extraction. |

### Mesh Tiling: `scripts/tile_mesh.py`
```bash
python -m scripts.tile_mesh --survey <survey_id> --depth 12 --tex 2048 --draco
```
| Flag | Type | Default | Description |
|------|------|---------|-------------|
| `--survey` | string | *Required* | Target survey UUID. |
| `--depth` | integer | `12` | Octree subdivision depth for LOD generation. |
| `--tex` | integer | `2048` | Maximum texture atlas size per tile. |
| `--draco` | flag | `True` | Applies Draco geometry compression to reduce mesh payload size. |

### Point Cloud Tiling: `scripts/tile_points.py`
```bash
python -m scripts.tile_points --survey <survey_id> --max-points 5000000
```
| Flag | Type | Default | Description |
|------|------|---------|-------------|
| `--survey` | string | *Required* | Target survey UUID. |
| `--max-points` | integer | `5000000` | Cap on maximum points rendered across all visible LOD tiles. |

---

## 9. Deep Tile Pyramid Builder: `scripts/build_tiles.py`

Generates deep WebP XYZ raster pyramids into `data/field-files/tiles/<survey>/<layer>/` for fast zoomable display in CesiumJS down to Zoom Level 24.

### Execution Command
```bash
python -m scripts.build_tiles --survey <survey_id> --layers orthomosaic,ndvi,ndre,gndvi,dsm --max-zoom 24
```

### Parameter Reference
| Flag | Type | Default | Description |
|------|------|---------|-------------|
| `--survey` | string | *Required* | Target survey UUID. |
| `--layers` | string | `all` | Comma-separated list of layers to process (`orthomosaic`, `ndvi`, `ndre`, `gndvi`, `dsm`). |
| `--max-zoom` | integer | `24` | Maximum zoom level for the tile pyramid (Level 24 corresponds to ~0.5 cm/px). |

---

## 10. AI Weed Detection & Crop-Row Analysis

The weed detection service (`backend/app/services/weed_service.py`) and detector plug-in identify crop rows and locate weed clusters.

### Algorithmic Parameters
| Parameter | Default | Description |
|-----------|---------|-------------|
| `row_detection_method` | `hough_peaks` | Hough transform over plant canopy mask to identify dominant crop-row orientation. |
| `expected_row_spacing_m` | `0.76` (30 in) | Standard soybean row spacing used to validate detected rows. |
| `inter_row_buffer_m` | `0.15` | Exclusion buffer around detected crop rows; green biomass outside is flagged as weed. |
| `min_weed_cluster_cm2` | `25.0` | Minimum contiguous pixel area to qualify as a distinct weed patch. |
| `yolo_model_framework` | `ultralytics` | Optional detector plugin defined in `Data/models/<model_name>/manifest.json`. |
| `yolo_confidence_threshold` | `0.45` | Minimum confidence score for detected weed bounding boxes. |

---

## 11. Offline Agronomy AI Assistant (Ollama & RAG)

Configuration parameters for the local LLM service (`app/services/llm_service.py`) and Retrieval-Augmented Generation pipeline (`app/services/rag_service.py`).

### Service Parameters
| Setting | Environment Variable | Default Value | Description |
|---------|----------------------|---------------|-------------|
| **Ollama Base URL** | `AGROTWIN_OLLAMA_BASE_URL` | `http://127.0.0.1:11435` | Local endpoint for Ollama (checks 11435, then 11434). |
| **Model Name** | `AGROTWIN_OLLAMA_MODEL` | `llama3.2:3b` | Default offline model (`llama3.2:3b` or `qwen2.5:3b`). |
| **Temperature** | - | `0.2` | Low temperature ensures factual agronomic responses without hallucination. |
| **Top P** | - | `0.9` | Nucleus sampling cutoff. |
| **Context Window** | - | `4096` | Token context window for multi-turn agronomy conversation. |
| **Knowledge Base Path** | - | `backend/app/knowledge/` | Markdown files covering soybean weed profiles, herbicide modes of action, and drone scouting. |
| **Embedding Similarity** | - | Cosine similarity | Vector matching score threshold for relevant knowledge chunk retrieval. |

