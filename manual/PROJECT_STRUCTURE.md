# Project Structure

This document outlines the architecture, file organization, and module responsibilities of **AgroTwin v2** — a local-first agricultural digital twin that converts raw drone imagery into interactive 2D orthomosaics, multispectral vegetation index maps, 3D reality meshes, and Gaussian splat models.

---

## 1. Top-Level Repository Layout

```text
argoTwinv2/
|-- backend/                 # FastAPI REST API + geospatial/photogrammetry engine
|-- frontend/                # Next.js 16 web application + CesiumJS 3D viewer
|-- mobile/                  # Expo (React Native) farmer companion application
|-- Data/                    # Local asset storage, SQLite DB, survey outputs, tile cache
|-- docs/                    # Technical audit reports, phase statuses, developer notes
|-- manual/                  # Operational manuals, histories, parameters, and environment specs
|-- linux/                   # Linux workstation setup guides and conversation archives
|-- fixing/                  # Bug fix documentation and WebODM workflow notes
|-- deploy/                  # Production deployment configurations and service scripts
|-- run.sh                   # Linux/macOS unified service launcher (prod/dev modes)
|-- run.ps1                  # Windows PowerShell unified service launcher
|-- run_gpu.ps1              # Windows GPU-isolated runner with MSVC + CUDA on PATH
|-- setup.sh                 # One-time bootstrap script for dependencies and Cesium assets
|-- package.json             # Root lifecycle scripts (`npm start`, `npm run stop`)
`-- README.md                # Project overview and quick-start instructions
```

---

## 2. Backend Module Architecture (`backend/`)

The backend is built with **FastAPI**, **SQLAlchemy** (SQLite with WAL mode), and a high-performance scientific/geospatial computing stack (**NumPy**, **OpenCV**, **PyTorch**, **Shapely**, **Rasterio**, **Laspy**, **gsplat**).

```text
backend/
|-- app/
|   |-- config.py            # Application settings, path resolution, GPU device overrides
|   |-- database.py          # SQLAlchemy SQLite connection with WAL mode & busy timeout
|   |-- models.py            # Database tables (Field, Survey, Image, Asset, Analysis, User)
|   |-- schemas.py           # Pydantic validation models for API requests/responses
|   |-- main.py              # FastAPI app initialization, middleware, router mounts
|   |-- routers/
|   |   |-- auth.py          # JWT authentication, login, user registration
|   |   |-- fields.py        # Farm field boundary management & survey listing
|   |   |-- surveys.py       # Drone survey creation, upload ingestion, processing queue
|   |   |-- analysis.py      # Weed candidate retrieval, NDVI statistics, zone reports
|   |   |-- tiles.py         # XYZ tile pyramid streaming proxy
|   |   |-- models.py        # 3D model & splat asset serving endpoints
|   |   `-- chat.py          # Agronomy AI assistant chat streaming endpoint
|   |-- services/
|   |   |-- geo.py           # Coordinate reference system (CRS) transforms (WGS84 <-> UTM)
|   |   |-- gpu.py           # Hardware telemetry, GPU memory allocation & CUDA device checks
|   |   |-- image_service.py # Image decoding, EXIF/XMP parsing, thumbnail generation
|   |   |-- metadata_service.py # Drone telemetry extraction (RTK GPS, gimbal angles, pitch/roll)
|   |   |-- mosaic_service.py   # Stage 1 Direct Georeferencing mosaic builder (nadir priority)
|   |   |-- band_ortho_service.py # Multispectral band projection & vegetation indices
|   |   |-- gcp_service.py      # Ground Control Point checkerboard detection & boundary clamping
|   |   |-- pointcloud_service.py # LAZ/LAS point cloud slicing and Cesium 3D Tiles packing
|   |   |-- tile_service.py     # Hierarchical XYZ WebP pyramid generation & asset registration
|   |   |-- weed_service.py     # Crop-row Hough detection & inter-row weed clustering
|   |   |-- llm_service.py      # Local Ollama client with streaming response handling
|   |   |-- rag_service.py      # Vector search over agronomic weed & herbicide markdown docs
|   |   `-- storage_service.py  # Disk path re-rooting and survey asset organization
|   `-- knowledge/           # Agronomy reference documents for RAG indexing
|-- scripts/                 # Standalone CLI tools for photogrammetry, training, and tiling
|-- tests/                   # Pytest automated test suite
|-- requirements.txt         # Base API Python dependencies
`-- requirements-gpu.txt     # GPU, PyTorch CUDA, gsplat, and ML extras
```

### Backend Scripts Reference (`backend/scripts/`)
| Script | Function |
|--------|----------|
| `build_band_orthos.py` | Generates Green, Red, RedEdge, NIR orthophotos and NDVI/NDRE/GNDVI maps. |
| `build_dense.py` | Multi-view stereo dense point cloud and digital surface model generation. |
| `build_splats.py` | End-to-end photorealistic pipeline (COLMAP SfM -> 3DGS -> 3D Tiles). |
| `build_tiles.py` | Creates deep XYZ WebP tile pyramids for orthomosaics and index rasters. |
| `create_user.py` | Creates or updates administrative users directly in the database. |
| `detect_gcps.py` | Locates checkerboard ground targets in orthophotos and refines boundaries. |
| `fetch_counties.py` | Downloads US Census Bureau cartographic boundaries for offline geolocation. |
| `gsplat_train.py` | In-repo PyTorch trainer for 3D Gaussian Splatting over COLMAP workspaces. |
| `import_odm.py` | Ingests OpenDroneMap (ODM) photogrammetric runs into AgroTwin assets. |
| `ingest_40ft_rgb.py` | Ingestion utility for high-altitude RGB survey datasets. |
| `relocate_paths.py` | Updates stored asset paths in SQLite after moving storage volumes. |
| `seed_from_real_data.py` | Seeds SQLite database from DJI Mavic 3M flight folders on disk. |
| `tile_mesh.py` | Tiles OpenDroneMap textured meshes into LOD-based Cesium 3D Tilesets. |
| `tile_points.py` | Converts dense LAZ point clouds into colored 3D Tilesets. |
| `tile_splats_spz.py` | Packs Gaussian splat PLYs into SPZ-compressed GLB tiles for Cesium. |

---

## 3. Frontend Architecture (`frontend/`)

Built with **Next.js 16** (App Router), **TypeScript**, **Tailwind CSS v4**, and **CesiumJS**.

```text
frontend/
|-- app/
|   |-- layout.tsx           # Global root layout, fonts, and dark mode providers
|   |-- page.tsx             # Landing page and field selector
|   |-- login/               # Authentication sign-in page
|   |-- dashboard/           # Field overview, weather summary, and activity feeds
|   `-- fields/[id]/
|       |-- page.tsx         # Field details and survey history
|       `-- digital-twin/    # Interactive CesiumJS 2D/3D Digital Twin viewer page
|-- components/
|   |-- cesium/
|   |   |-- CesiumViewer.tsx # Core CesiumJS container with terrain, camera, and imagery providers
|   |   |-- MapControls.tsx  # Layer selector (RGB, NDVI, NDRE, GNDVI, DSM, Splats, Mesh)
|   |   |-- TwinModeSelector.tsx # 2D Map vs 3D Reality Mesh vs Splat Mode switcher
|   |   |-- MeasurementTool.tsx  # Interactive distance, area, and elevation profiling
|   |   `-- WeedLayer.tsx    # GeoJSON vector overlay displaying detected weed clusters
|   |-- chat/
|   |   `-- AgronomyAssistant.tsx # Slide-out offline LLM chat drawer with citation links
|   `-- ui/                  # Reusable UI primitives (buttons, dialogs, dropdowns, cards)
|-- lib/
|   |-- api.ts               # Type-safe Fetch API client for FastAPI backend communication
|   |-- coordinates.ts       # Coordinate conversion utilities (UTM, WGS84, Web Mercator)
|   `-- cesium-helpers.ts    # Camera fly-to transitions and bounding sphere calculations
|-- public/
|   |-- cesium/              # Static CesiumJS distribution assets (Workers, Assets, Widgets)
|   |-- tiles/               # Locally generated deep XYZ tile pyramids (WebP format)
|   `-- models/              # Exported 3D Tilesets (ODM reality meshes, point clouds, splats)
|-- next.config.ts           # Next.js configuration (Webpack fallback for exFAT drives)
`-- package.json             # Frontend dependencies and build scripts
```

---

## 4. Mobile Application Architecture (`mobile/`)

Built with **Expo** (React Native) for cross-platform iOS and Android deployment.

```text
mobile/
|-- App.tsx                  # Root Expo application component
|-- src/
|   |-- components/
|   |   `-- DigitalTwinWebView.tsx # Embedded WebView running the CesiumJS web viewer
|   |-- screens/
|   |   |-- FieldListScreen.tsx    # List of farmer fields with thumbnail maps
|   |   |-- FieldDetailScreen.tsx  # Field metrics, recent surveys, weather cards
|   |   `-- ScoutScreen.tsx        # GPS-guided in-field weed scouting tool
|   `-- services/
|       `-- api.ts           # Mobile REST client communicating with FastAPI backend
`-- package.json             # Expo dependencies and SDK configuration
```

---

## 5. Local Data Storage Organization (`Data/`)

All heavy binary assets, flight folders, outputs, and databases are stored in `Data/` to isolate large files from source code version control.

```text
Data/
|-- agrotwin.db              # SQLite main database (Fields, Surveys, Images, Assets, Analysis)
|-- agrotwin.db-wal          # Write-Ahead Log ensuring concurrent read/write throughput
|-- DJI_202606031411_.../    # Raw flight survey folder (Mission 012, Pass 1)
|-- DJI_202606031442_.../    # Raw flight survey folder (Mission 013, Passes 2 & 3)
|-- surveys/
|   `-- <survey_id>/
|       |-- outputs/         # Orthomosaics (TIF), DSM (TIF), NDVI (TIF), band orthos
|       |-- splats/          # Trained 3D Gaussian Splat PLY checkpoints
|       `-- colmap/          # Sparse camera poses and undistorted pinhole images
|-- tiles/                   # Intermediate tile pyramids
|-- splats/                  # Global Gaussian splat workspace
|-- pointclouds/             # Point cloud imports (LAS / LAZ)
|-- orthomosaics/            # Georeferenced orthomosaic cache
`-- models/                  # YOLO object detector weights and manifest configurations
```

---

## 6. End-to-End System Data Flow

```mermaid
flowchart TD
    A["Raw DJI Mavic 3M Imagery<br/>(RGB + Multispectral)"] --> B["Ingestion & Telemetry Extraction<br/>(metadata_service.py)"]
    
    B --> C1["STAGE 1: Quick Mosaic<br/>(Direct Georeferencing)"]
    C1 --> D1["1 cm/px Preview GeoTIFF<br/>(Nadir-Priority Blending)"]
    
    B --> C2["STAGE 2: WebODM Photogrammetry<br/>(Structure-from-Motion)"]
    C2 --> D2["Survey-Grade Orthomosaic<br/>(0.8 cm/px, Zero Ghosting)"]
    C2 --> D3["Digital Surface Model (DSM)<br/>& Textured 3D Mesh"]
    
    D2 --> E1["Band Orthophoto Engine<br/>(build_band_orthos.py)"]
    E1 --> F1["NDVI, NDRE, GNDVI Rasters"]
    
    D2 --> E2["Tile Pyramid Generator<br/>(build_tiles.py)"]
    F1 --> E2
    E2 --> G1["Deep XYZ WebP Pyramids<br/>(Zoom Levels 14–24)"]
    
    D2 --> E3["Weed & Crop-Row Analyzer<br/>(weed_service.py + YOLO)"]
    E3 --> G2["Weed Clusters & Health Zones"]
    
    C2 --> E4["3D Gaussian Splatting<br/>(gsplat_train.py)"]
    E4 --> G3["SPZ 3D Splat Tileset<br/>(KHR_gaussian_splatting)"]
    
    G1 --> H["CesiumJS 3D Twin Viewer<br/>(Web & Mobile WebView)"]
    G2 --> H
    G3 --> H
    D3 --> H
    
    I["Agronomic Knowledge Base<br/>(Soybean & Weed Markdown Docs)"] --> J["Offline RAG & Ollama LLM<br/>(llama3.2:3b / qwen2.5:3b)"]
    J --> K["Farmer AI Assistant Drawer"]
```

