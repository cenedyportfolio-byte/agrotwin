# AgroTwin v2 — Chat & Decision History

Chronological record of user questions, technical discussions, problem diagnoses, and engineering decisions concerning the AgroTwin v2 project. Internal tool calls and temporary intermediate states are omitted.

---

## 1. Initial System Launch on External Drive

### Topic: External Drive Execution (Windows & Linux)
* **User Query / Request:** Run the project strictly on the external drive (`argoTwinv2`) following `EXTERNAL_HDD_README.md` without modifying other system drives or altering host configurations.
* **Discussion & Actions Taken:**
  - Configured git safe directories and exFAT filemode permissions (`core.filemode false`).
  - Built Python virtual environment under `backend/.venv` using `uv`.
  - Installed all backend dependencies from `backend/requirements.txt`.
  - Configured npm cache to `.cache/npm` and installed 704 frontend packages.
  - Copied Cesium assets using `copy-cesium.mjs`.
  - Addressed exFAT stability: added `PRAGMA synchronous = OFF` to `backend/app/database.py` and `--webpack` flag in Next.js to prevent filesystem lock crashes.
  - Successfully verified backend at `http://127.0.0.1:8000/api/health` and frontend at `http://127.0.0.1:3000`.

---

## 2. Stopping Services & System Architecture

### Topic: Graceful Process Termination & Dataflow Architecture
* **User Query / Request:** Stop all running servers cleanly, followed by a request for a comprehensive system architecture diagram.
* **Discussion & Actions Taken:**
  - Gracefully stopped ports 8000 (FastAPI) and 3000 (Next.js) using process tree termination.
  - Provided comprehensive system architecture and data-flow diagrams illustrating:
    - Raw Drone Imagery Ingestion (DJI Mavic 3M RGB + Multispectral: Green, Red, RedEdge, NIR).
    - Metadata extraction service (`metadata_service.py`) extracting EXIF and XMP tags (RTK coordinates, gimbal angles, flight parameters).
    - Two-stage processing pipeline: Stage 1 Quick Mosaic (Direct Georeferencing) and Stage 2 Photogrammetry (WebODM / SfM).
    - Deep tiling engine (`tile_service.py` / `build_tiles.py`) generating deep WebP pyramids.
    - Frontend CesiumJS 3D geospatial viewer.
    - Local LLM offline assistant (Ollama with RAG knowledge base).

---

## 3. The Ghosting & Double Target Problem

### Topic: Parallax Shifts and Frame Inversion in Direct Georeferencing
* **User Query / Request:** *"Do not code. We need solution. Drone image showing after image when combining."* The user provided an image showing duplicate Ground Control Point (GCP) checkerboards and blurred tractor tracks.
* **Engineering Diagnosis & Analysis:**
  1. **Flat-Ground Assumption:** Direct georeferencing assumes flat ground at takeoff elevation. Sloped agricultural fields cause parallax shifts of 1–1.5 meters between opposite passes.
  2. **Weighted Averaging Blending:** The original quick-mosaic code combined overlapping frames with weighted transparency:
     $$\text{Canvas Pixel} = \frac{\sum (\text{Frame Pixel} \times \text{Weight})}{\sum \text{Weight}}$$
     When Pass 1 and Pass 2 placed a target at coordinates $(X_1, Y_1)$ and $(X_2, Y_2)$ displaced by 1 to 1.5 meters, averaging drew both instances on top of each other, creating a ghost target.
  3. **180° Gimbal Roll Inversion:** In the test missions (`DJI_..._012` and `_013`), 101 of the 230 frames had `GimbalRollDegree = 180.0°`. On return flight legs, the drone rotated 180° around roll while pointing straight down. Because `mosaic_service.py` originally positioned frames using `GimbalYawDegree` only, 44% of photos were placed upside down around their centers.

---

## 4. External Repositories Evaluation

### Topic: Open-Source Multispectral Stacking & Vignette Tooling
* **User Query / Request:** Evaluated two open-source GitHub repositories:
  1. `https://github.com/mirrormapper/m3m-image-stacking`
  2. `https://github.com/jurriandoornbos/msdata`
* **Technical Evaluation:**
  - **`m3m-image-stacking`:** Focused on per-frame 5-band registration (aligning Green, Red, RedEdge, NIR to RGB within a single capture). Valuable for band-to-band alignment, but does **not** solve flight-pass-to-flight-pass orthorectification across an entire field.
  - **`msdata`:** DJI multispectral vignette calibration and sun-sensor irradiance normalization. Useful for reflectance accuracy, but not a photogrammetry engine.
  - **Conclusion:** Neither repo alone creates a survey-grade orthomosaic or 3D terrain mesh. Full photogrammetry (WebODM / SfM) is necessary for high-accuracy orthorectification.

---

## 5. Inspection of Test Mission Datasets

### Topic: Multi-Battery Drone Survey Characteristics
* **User Query / Request:** Check the raw drone dataset folders:
  - `Data/DJI_202606031411_012_DittyRoadSoybeanfield` (38 captures, Pass 1)
  - `Data/DJI_202606031442_013_DittyRoadSoybeanfield` (192 captures, Passes 2 & 3)
* **Key Findings:**
  - Multi-battery survey covering a single soybean field ("Ditty Road Soybean Field") flown on 2026-06-03 at ~30 meters AGL.
  - Every capture contains 5 synchronous sensors: 4/3" RGB (20 MP, 5280x3956) + 4 narrow-band multispectral sensors (Green, Red, RedEdge, NIR at 2592x1944).
  - EXIF/XMP analysis confirmed RTK centimeter GNSS accuracy and identified the 180° gimbal roll inversion on alternate passes.

---

## 6. Project MVP Completion Audit

### Topic: MVP Scope & Readiness Assessment
* **User Query / Request:** *"Do not code tell me how much of we have completed?"* evaluated against the complete MVP specification.
* **Audit Results:** Approximately **90% of MVP features** were already implemented in the repository:
  - Fast local ingestion & camera calibration extraction (`metadata_service.py`).
  - Stage 1 Direct Georeferencing mosaic pipeline.
  - Deep XYZ tile generation (`build_tiles.py`) for CesiumJS streaming.
  - CesiumJS interactive web viewer with layer toggles (Orthomosaic, NDVI, NDRE, GNDVI, DSM).
  - Crop-row detection and weed cluster analysis (`weed_service.py`).
  - Offline LLM assistant (Ollama) with agronomic RAG knowledge base.
  - Mobile Expo application with WebView bridge to the Cesium twin.

---

## 7. Blurriness Problem & Solution B (WebODM Photogrammetry)

### Topic: Root Cause of Zoom-in Blurriness vs. SfM Solution
* **User Query / Request:** *"The current images are too much blur when zoom in but the actual images are clear. I wanted a clear field images with no error like blur, ghosting. You told about Solution B — OpenDroneMap / True Photogrammetry (SfM) [Survey-Grade]. So, WebODM and Solution B will be good??"*
* **Detailed Explanation & Confirmation:**
  - **Why Quick Mosaic was Blurry:**
    1. It used `im.draft("RGB", (2640, ...))`, cutting image resolution in half and discarding 75% of raw pixels.
    2. Locked output grid to 2.0 cm/px (drone native capture at 30m AGL is ~0.75 cm/px).
    3. Multi-frame averaging blurred misaligned pixels like a low-pass filter.
  - **Why Solution B (WebODM) is the Definitive Fix:**
    1. **Graph-Cut Seamlines:** WebODM cuts seamlines along natural boundaries and takes 100% of pixels from the single sharpest, most perpendicular frame (0% ghosting).
    2. **Native Camera GSD:** WebODM preserves native sub-centimeter resolution ($\le 0.8\text{ cm/px}$), keeping individual soybean leaves sharp.
    3. **True Elevation Modeling (DSM):** Structure-from-Motion generates thousands of 3D tie points, orthorectifying pixels over the real 3D slope of the terrain.
    4. **3D Reality Mesh:** Produces textured `.obj` / 3D Tiles mesh for flying through the field in 3D in Cesium.

---

## 8. Code Fixes Implemented & Verified

### Topic: Gimbal Roll, Nadir Priority, Resolution, and Distortion Guard
* **User Query / Request:** *"Can you check how much has been fixed after our conversation?"*
* **Verification & Git Audit:**
  1. **180° Gimbal Roll Inversion Fixed:**
     - `models.py`: Added `gimbal_roll_deg`.
     - `metadata_service.py`: Extracted `GimbalRollDegree` from XMP.
     - `survey_service.py`: Added `backfill_gimbal_roll()` for existing surveys.
     - `mosaic_service.py`: Adjusts heading by $+180^\circ$ when $|roll| > 90^\circ$.
  2. **Nadir-Priority Winner-Takes-All:**
     - Replaced weighted-average blending with nadir scoring in `mosaic_service.py`. Each pixel belongs to the most perpendicular photo.
  3. **Full Resolution:** Removed draft decoding; set grid to 1.0 cm/px.
  4. **Lens Model Guard:** Added boundary checks for DJI M3M polynomial distortion ($r > 1.23$).
  5. **Automated Unit Tests:** Executed `test_mosaic_service`: **all checks passed**.

---

## 9. Verification of Solution B Status

### Topic: Survey-Grade Assets on Disk & Tile Service Priority
* **User Query / Request:** *"Can you check is this done or fixed. You told about Solution B — OpenDroneMap / True Photogrammetry (SfM) [Survey-Grade]. So, WebODM and Solution B ?"*
* **Database & Disk Inspection Result:**
  - Solution B was confirmed **100% completed and stored in AgroTwin for survey `cb0880056259`**:
    - `orthomosaic_odm.tif` (520 MB GeoTIFF at 1 cm GSD) in `data/surveys/cb0880056259/outputs/`.
    - `dsm_odm.tif` (8.8 MB) and `dtm_odm.tif` (13.1 MB) surface models.
    - `odm-model/tileset.json` hierarchical 3D Tiles reality mesh in `frontend/public/models/cb0880056259/`.
    - `frontend/public/tiles/cb0880056259/orthomosaic/`: **14,094 tiles generated down to Zoom Level 24**.
    - In `tile_service.py`, `SOURCE_RANK = {"photogrammetry_odm": 0, "direct_georeferencing": 1}` ensures AgroTwin automatically serves this survey-grade ODM layer first.

---

## 10. Hardware Telemetry & Model Training GPU Check

### Topic: Verification of Discrete NVIDIA GPU Acceleration
* **User Query / Request:** *"Can you check is the model training happening in my NVIDIA GPU or the Intel GPU or the CPU RAM only?"*
* **Live Hardware Audit Results:**
  - Active Compute Device: **NVIDIA GeForce RTX 3050 6GB Laptop GPU (CUDA)**.
  - Active Process: PID `2268` running:
    ```bash
    python.exe -m scripts.gsplat_train --survey cb0880056259 --steps 30000 --cap-max 1500000 --save-every 5000
    ```
  - **NVIDIA GPU Utilization:** **99%** (under full CUDA load).
  - **VRAM Allocated:** **2,657 MiB / 6,144 MiB (GDDR6)** on NVIDIA discrete GPU.
  - **Power Draw:** **46W / 45W** (running at 100% TDP).
  - **Temperature:** **67°C** (safe thermal zone).
  - **Intel UHD Graphics:** **0% (Idle)** — not used for training.
  - **CPU / System RAM:** ~2.2 GB RAM used strictly for frame streaming to pinned memory (`OMP_NUM_THREADS = 2`).

---

## 11. Subsequent Releases (v1.1.2 → v1.1.5)

### Topic: Mobile Fallbacks, Band Orthophoto Engine, Outside Data & UI Updates
* **Key Enhancements Across Recent Versions:**
  - **v1.1.2:** Added `npm start` / `npm run stop` scripts; replaced native map engine on mobile with `DigitalTwinWebView` fallback for full CesiumJS parity.
  - **v1.1.3:** Photogrammetric band orthophoto pipelines (`build_band_orthos.py`), GCP ground-clamping, farmer sign-in screens, and automatic detailed mapping.
  - **v1.1.4:** Ground Control Point (GCP) file upload UI, database busy-timeout adjustments (`PRAGMA busy_timeout = 60000`) for high-concurrency operations, and technical audit fixes.
  - **v1.1.5:** Outside agronomic data integration (weather, soil, Sentinel-2 satellite, county boundaries via US Census), twin mode selector, and UI optimization.

