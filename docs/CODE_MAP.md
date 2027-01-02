# AgroTwin Code Map

This document shows which code runs each feature of AgroTwin.

It was checked against the code on branch `1.1.7g` (commit `0362cba`) on 2026-12-06. Paths are relative to the project folder. Functions are named instead of line numbers, so that the document stays correct when lines move: search for the name in the file.

## How to read this document

- **Reviewers:** read the "What it does" part of each feature. The tables are for developers.
- **Developers:** each feature's table lists the code in the order it runs, from the screen to the backend. It then says where the results are saved and which tests cover the feature. Part 5 shows how to install and run AgroTwin by hand, step by step. Part 6 lists every API route, service, script, table and setting.
- **Sequence diagrams:** [SEQUENCE_DIAGRAMS.md](SEQUENCE_DIAGRAMS.md) shows the main flows step by step: starting, signing in, uploading, the quick and detailed maps, GCPs, the field map, Ask AI, outside data and the phone app.

## Contents

1. The big picture
2. Words used in the code
3. Features
   - 3.1 Signing in
   - 3.2 Accounts and the Users page
   - 3.3 Data agreement
   - 3.4 Fields
   - 3.5 Field outline
   - 3.6 Uploading a flight
   - 3.7 Flight check and "How to fly"
   - 3.8 Quick map
   - 3.9 Detailed map (OpenDroneMap)
   - 3.10 Crop-health maps from the band cameras
   - 3.11 Ground control points (GCPs)
   - 3.12 Crop health and spots to check
   - 3.13 Weed candidates and trained detectors
   - 3.14 Map tiles
   - 3.15 Digital Twin viewer
   - 3.16 3D model and point cloud
   - 3.17 Photorealistic 3D (Gaussian splats), run by hand
   - 3.18 Importing processed data
   - 3.19 Processing queue and progress
   - 3.20 Weather, soil, satellite and county
   - 3.21 Ask AI
   - 3.22 E-mail when a map is ready
   - 3.23 Flight page and photos
   - 3.24 Dashboard, Settings and the page frame
   - 3.25 How the mobile app is built
   - 3.26 RAM and GPU limits
   - 3.27 Training OP: images for labelling
   - 3.28 Training OP: enhancing the images, and their map
   - 3.29 Training OP: labels
   - 3.30 Training OP: AI models, jobs and training
4. Setup, start and deployment
5. Running AgroTwin by hand, step by step
   - 5.1 What to install first
   - 5.2 Get the code
   - 5.3 The backend's Python environment
   - 5.4 The web app's packages
   - 5.5 The first admin account
   - 5.6 Start AgroTwin
   - 5.7 Optional: detailed maps
   - 5.8 Optional: Ask AI with a local model
   - 5.9 Your first flight
   - 5.10 Running the tests
   - 5.11 The phone app
   - 5.12 Windows
   - 5.13 Logs and common problems
6. Reference
   - 6.1 Every API route
   - 6.2 Backend modules
   - 6.3 Backend scripts
   - 6.4 Database tables
   - 6.5 Settings
   - 6.6 The data folder
   - 6.7 Tests
   - 6.8 Web pages
   - 6.9 Mobile screens
   - 6.10 Other folders and files
7. Keeping this document up to date

---

## 1. The big picture

AgroTwin turns drone photos of a crop field into maps, crop-health results and a 3D view of the field. It has five parts:

| Part | Folder | What it is |
|---|---|---|
| Web app | `frontend/` | The website people use. Next.js 16, React 19, and CesiumJS for the 3D map. Port 3000. |
| Backend API | `backend/app/` | The server that keeps accounts, fields and flights, and does the processing. Python, FastAPI, SQLite. Port 8000. |
| Background jobs | `backend/app/services/job_runner.py` | Runs inside the backend. Makes the maps and results after an upload. |
| Mobile app | `mobile/` | The phone app for farmers (Expo, React Native). It uses the same backend and shows the web app's 3D map inside the app. |
| Data folder | `data/` | The database, uploaded photos, maps, map tiles and 3D files. The setting `AGROTWIN_DATA_DIR` moves it. |

Two outside programs help:

- **OpenDroneMap** makes the detailed map. It runs in Docker on the NVIDIA GPU.
- **Ollama** runs a local AI model that writes the Ask AI answers, and Training OP's Qwen3-VL (3.29). It is optional.

How a click reaches the code:

```text
Web page (frontend/app/...)
  -> api.xxx() in frontend/lib/api.ts
  -> request to /api/...; Next.js forwards it to the backend (frontend/next.config.ts)
  -> route function in backend/app/routers/...
  -> services in backend/app/services/...
  -> database tables (backend/app/models.py) and files in data/

Phone screen (mobile/app/...)
  -> hook in mobile/features/... -> mobile/services/... -> the same /api/... routes
```

Map tiles, 3D models and splats are plain files. The web app serves them from `data/field-files/` (`frontend/lib/server/fieldFiles.ts`), after asking the backend whether the user may see that flight (`GET /api/auth/file-access`).

What happens after an upload:

```text
Upload photos
  -> Quick map job (minutes)
       field outline -> quick map and NDVI maps -> map tiles
       -> ground targets -> crop health -> "Ready"
  -> Detailed map job, started by itself (hours; only where switched on)
       OpenDroneMap -> detailed map, elevation, 3D model
       -> band camera maps -> ground targets -> crop health again
  -> Weather, soil and satellite data looked up in the background
```

Who may do what (`backend/app/auth.py`):

- There are three roles: admin, operator and farmer. "Staff" means admin or operator.
- A farmer sees only the fields of their own farm. Staff see every field.
- Every field, flight and analysis route checks this (`auth.path_access`). It also checks that a farmer has accepted the data agreement (`auth.require_consent`).
- Some actions are for staff only: imports, map rebuilds, recomputing crop health and the processing queue. Only admins manage accounts, set the RAM and GPU limits (3.26) and use Training OP (3.27 to 3.30).

## 2. Words used in the code

| Word | Meaning |
|---|---|
| Survey | A flight. The code says "survey"; the screens say "flight". |
| Field | One piece of land. It belongs to a farm (`Farm`), and a farm belongs to a farmer. |
| Frame | One shutter press. The DJI Mavic 3M takes one RGB photo and four band photos (green, red, red edge, near-infrared) at each press. |
| Quick map | A map made in minutes from each photo's GPS position and camera angle ("direct georeferencing"). |
| Detailed map | A survey-grade map made by OpenDroneMap in hours. |
| Orthophoto, orthomosaic | A map made from many photos and corrected to true scale. |
| NDVI, NDRE, GNDVI | Crop-greenness indices computed from the band photos. |
| ExG (Excess Green) | A greenness index from normal RGB photos, used when there are no band photos. |
| GCP | Ground control point: a checkerboard target on the ground whose position was measured with a GPS. |
| RTK | Centimetre-accurate GPS, on the drone or on the farmer's GPS receiver. |
| DSM, DTM | Elevation maps of the surface (with the crop) and of the bare ground. |
| Asset | A file the app made or imported for a flight: a map, its tiles, a 3D model. Table `survey_assets`. |
| Tiles | A map cut into small pictures for every zoom level, so the viewer stays fast. |
| Splats | Gaussian splats: a photo-real 3D model trained from the photos. |
| Job | One processing run. Table `processing_jobs`. |

---

## 3. Features

### 3.1 Signing in

**What it does.** People sign in with their email and password. A sign-in lasts 60 days. After too many wrong passwords, signing in is blocked for a while. Signed-out visitors who open a page are sent to the sign-in page. The front page shows the landing page to visitors and the dashboard to people who are signed in.

| Part | Code |
|---|---|
| Landing page | `frontend/app/page.tsx`, `frontend/app/welcome/page.tsx`, `frontend/components/landing/Landing.tsx` |
| Sign-in page | `frontend/app/login/page.tsx`, `frontend/components/landing/SignIn.tsx` |
| Sign-in check for pages and map files | `frontend/proxy.ts` |
| Signed-in user in the web app | `frontend/lib/useMe.ts` |
| API routes | `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/me`, `POST /api/auth/password` in `backend/app/routers/auth.py` |
| Sign-in logic | `backend/app/auth.py`: `authenticate`, `create_session`, `current_user`, `too_many_failures`, `hash_password`, `check_password_rules`. `request_token` reads the session cookie (browser) or the `Authorization: Bearer` header (mobile app). |
| Tables | `users`, `user_sessions` (`User`, `UserSession` in `backend/app/models.py`) |
| Mobile app | `mobile/app/login.tsx`, `mobile/services/auth.ts`, `mobile/providers/AuthProvider.tsx`. The token is kept in the phone's secure storage (`mobile/stores/secureStorage.ts`). |
| Settings | `AGROTWIN_SESSION_DAYS`, `AGROTWIN_SESSION_COOKIE`, `AGROTWIN_COOKIE_SECURE` |
| Tests | `backend/tests/test_auth.py` |

### 3.2 Accounts and the Users page

**What it does.** An admin creates accounts for farmers, operators and other admins. An admin can rename an account, change its role, switch it off or set a new password. Switching an account off keeps its farms and flights. Deleting an account removes its fields, flights, maps and results for good. People can also delete their own account from Settings. Setup creates the first admin.

| Part | Code |
|---|---|
| Users page (admins) | `frontend/app/users/page.tsx` |
| Menu items by role | `frontend/lib/navItems.ts` (Queue for staff, Users for admins) |
| API routes | `GET /api/users`, `POST /api/users`, `PATCH /api/users/{user_id}`, `POST /api/users/{user_id}/delete`, `GET /api/users/farmers` in `backend/app/routers/users.py` |
| Deleting your own account | `POST /api/auth/delete-account` in `backend/app/routers/auth.py`. Web: Settings page. Mobile: `mobile/app/delete-account.tsx`. |
| Deleting an account and its data | `backend/app/services/account_service.py`: `check`, `delete` |
| First admin | `backend/scripts/create_user.py` (run by `setup.sh` and `setup.ps1`) |
| Tests | `backend/tests/test_account.py` (deleting accounts), `backend/tests/test_auth.py` (who may see what) |

### 3.3 Data agreement

**What it does.** The admin can put an agreement text on the server (setting `AGROTWIN_AGREEMENT_FILE`). Farmers must then read and accept it before they can see or send any field data. When the text changes, they are asked again. Staff are never asked. Without the file, nothing is asked.

| Part | Code |
|---|---|
| Agreement page | `frontend/app/agreement/page.tsx`, `frontend/components/account/AgreementView.tsx`, `frontend/components/account/AgreementText.tsx` |
| Opening the page when the backend asks for it | `frontend/lib/api.ts` (`CONSENT_REQUIRED`) |
| API routes | `GET /api/auth/agreement`, `POST /api/auth/agreement` in `backend/app/routers/auth.py` |
| The agreement and its version | `backend/app/services/agreement_service.py`: `current`, `needs_consent` |
| The check on every field route | `require_consent` in `backend/app/auth.py` |
| Mobile app | `mobile/app/agreement.tsx`, `mobile/components/account/AgreementText.tsx`, `mobile/services/runtimeConfig.ts` |
| Tests | `backend/tests/test_account.py` |

### 3.4 Fields

**What it does.** A field is a piece of land that is flown. A farmer's new fields go into their own farm. Staff can make a field for a farmer or leave it unassigned. New fields are made on the upload page. The field page shows the latest crop health, the spots to check, the flights, the outline, the spray weather, the soil and the satellite record. US fields also show their county.

| Part | Code |
|---|---|
| Field list | `frontend/app/fields/page.tsx`, `frontend/components/dashboard/FieldCard.tsx` |
| Field page | `frontend/app/fields/[id]/page.tsx` |
| API routes | `GET /api/fields`, `POST /api/fields`, `GET`, `PATCH` and `DELETE /api/fields/{field_id}`, `GET /api/fields/{field_id}/surveys` in `backend/app/routers/fields.py` |
| Which fields a user sees | `backend/app/auth.py`: `visible_fields`, `can_see_field`, `farm_of` |
| County name | `backend/app/services/county_service.py`: `county_of` (needs the file that `backend/scripts/fetch_counties.py` downloads) |
| Tables | `farms`, `fields` |
| Mobile app | `mobile/app/(tabs)/fields.tsx`, `mobile/app/field/[id].tsx`, `mobile/features/fields/hooks.ts`, `mobile/services/fields.ts`, `mobile/components/fields/` |

### 3.5 Field outline

**What it does.** The app draws the field's outline around the photo positions and the ground targets. The farmer can add the flight-plan file instead: a DJI Pilot 2 mission (KMZ) or a KML/KMZ outline from another app. Its outline then replaces the estimate. Acres and crop-health shares are measured inside the outline.

| Part | Code |
|---|---|
| Outline card on the field page | `frontend/components/fields/OutlineCard.tsx` (mobile: `mobile/components/fields/OutlineCard.tsx`) |
| Checking the file on the upload page | `frontend/app/upload/page.tsx` with `frontend/lib/useFileCheck.ts` |
| API routes | `POST /api/fields/boundary-file/check`, `POST` and `DELETE /api/fields/{field_id}/boundary-file` in `backend/app/routers/fields.py`; `GET /api/surveys/{survey_id}/field-boundary` |
| Reading the flight-plan file | `backend/app/services/boundary_file_service.py`: `parse`, `check_near`, `flight_plan_dir` |
| Outline from the photos | `backend/app/services/survey_service.py`: `update_field_boundary_from_images`, `compute_boundary_and_area` |
| Tests | `backend/tests/test_boundary_file.py`, `backend/tests/test_gcp_service.py` (the outline that takes in the targets) |

### 3.6 Uploading a flight

**What it does.** The farmer picks a field or makes a new one and chooses the drone photos. They can also add the flight-plan file and a GCP file. Photos are sent 20 at a time, and a batch that fails is tried again a few times. If an upload stops anyway (AgroTwin restarted, or the connection was lost for too long), pressing Upload again with the same photos carries on in the same flight: the photos that already arrived are not sent again. The Upload button turns grey as soon as it is pressed, so a double click can't start two uploads. Processing starts by itself when the upload is finished.

The web upload page (`frontend/app/upload/page.tsx`) makes these calls in order:

1. `api.createField()` for a new field: `POST /api/fields`
2. `unfinishedUpload()` in the upload page looks for a flight of this field whose upload stopped part-way. That is a flight that is still `PENDING` or `UPLOADING`, has no job started, and already holds some of the chosen photos. It uses `GET /api/fields/{field_id}/surveys`, `GET /api/surveys/{survey_id}/job` and `GET /api/surveys/{survey_id}/images`. When it finds one, the upload carries on there, and only the photos it lacks are sent. Otherwise `api.createSurvey()` makes the flight: `POST /api/surveys` (`create_survey`).
3. `api.uploadSurveyImages()`, 20 photos at a time (`UPLOAD_BATCH_SIZE`): `POST /api/surveys/{survey_id}/images` (`upload_survey_images`)
4. `api.attachBoundaryFile()` when there is a flight plan: `POST /api/fields/{field_id}/boundary-file`
5. `api.uploadGcpFile()` when there is a GCP file: `POST /api/surveys/{survey_id}/gcp-file`
6. `api.triggerProcessing()`: `POST /api/surveys/{survey_id}/process` (see 3.8)

| Part | Code |
|---|---|
| Saving each photo | `upload_survey_images` in `backend/app/routers/surveys.py`, with `storage_service.survey_dir` and `storage_service.unique_path` |
| Reading GPS, time and camera angles from the photo | `backend/app/services/metadata_service.py`: `extract_image_metadata`, `read_dji_xmp` |
| Grouping the RGB and band photos of one shutter press | `backend/app/services/survey_service.py`: `classify_uploaded_file`, `classify_dji_file`, `camera_fields` |
| GCP file fields on the upload page | `frontend/components/surveys/GcpFileFields.tsx` |
| Registering DJI folders from a drive without copying them | `survey_service.ingest_images_from_directory`, used by `backend/scripts/seed_from_real_data.py` and `backend/scripts/ingest_40ft_rgb.py` |
| Tables | `surveys`, `survey_images` |
| Saved in | `data/surveys/<survey id>/rgb/` |
| Mobile app | `mobile/app/upload/index.tsx`, `mobile/features/upload/useUploadFlow.ts`, `mobile/features/upload/pickers.ts`, `mobile/components/upload/` |

### 3.7 Flight check and "How to fly"

**What it does.** The app reads from the photos how the flight was flown and says what to change next time. It checks the height and ground detail, the camera angle, the front and side overlap, the sun's height, GPS and RTK, whether the band photos are there, and the dates. With a flight-plan outline, it checks how much of the field the photos cover. It also shows the weather during the flight. It is advice only and never stops processing. The "How to fly" page explains how to fly a field for AgroTwin.

| Part | Code |
|---|---|
| Card on the flight page | `frontend/components/surveys/FlightCheckCard.tsx` (mobile: `mobile/components/surveys/FlightCheckCard.tsx`) |
| API route | `GET /api/surveys/{survey_id}/flight-check` (`get_flight_check`) |
| The checks | `backend/app/services/flight_check_service.py`: `check`, `sun_elevation_deg`, `photo_utc` |
| Weather during the flight | `backend/app/services/weather_service.py`: `flight_weather` (see 3.20) |
| Limits (defaults) | `AGROTWIN_FLIGHT_MAX_HEIGHT_FT` (200), `AGROTWIN_FLIGHT_MAX_GSD_CM` (2.0), `AGROTWIN_FLIGHT_MIN_FRONT_OVERLAP` (70 %), `AGROTWIN_FLIGHT_MIN_SIDE_OVERLAP` (65 %), `AGROTWIN_FLIGHT_MAX_TILT_DEG` (10), `AGROTWIN_FLIGHT_MIN_SUN_DEG` (30), `AGROTWIN_FLIGHT_MIN_COVERAGE` (97 %), `AGROTWIN_FLIGHT_MAX_WIND_MPH` (15) |
| How to fly page | `frontend/app/flight-guide/page.tsx`, `mobile/app/flight-guide.tsx` |
| Tests | `backend/tests/test_flight_check.py`, `backend/tests/test_outside_data.py` (the weather line) |

### 3.8 Quick map

**What it does.** A few minutes after the upload, the app makes a map of the whole field on the GPU. It places each photo by its GPS (RTK) position and camera angle. When the band photos are there, it also makes NDVI, NDRE and GNDVI maps. It then cuts the maps into tiles, looks for ground targets and checks the crop health. After that, the detailed map starts by itself where it is switched on (3.9), and the weather, soil and satellite data are looked up (3.20).

The job is `run_full_pipeline` in `backend/app/services/processing_service.py`. Its steps, with the names shown on screen (`STEP_LABELS`):

| Step | Shown as | Code |
|---|---|---|
| `images_uploaded`, `metadata_extracted` | Photos received; Reading where each photo was taken | Already done during the upload (3.6) |
| `processing_field` | Drawing the field outline | `survey_service.update_field_boundary_from_images` |
| `generating_orthomosaic` | Building the field map | `_build_mosaics_and_tiles`: `mosaic_service.build_quick_mosaics` (`build_rgb_mosaic`, `build_index_mosaics`), then `tile_service.build_survey_tiles`, then `build_photogrammetry_products`. Until there is a detailed map, that last one only looks for ground targets (`gcp_service.detect_and_store`). |
| `ai_analysis` | Checking crop health | `analysis_service.analyze_survey` (3.12) |
| `digital_twin_ready` | Ready | `notify_service.map_ready` sends the e-mail (3.22) |

When the job has finished, `_run` in `backend/app/services/job_runner.py` calls `_queue_detailed_map` and `_look_up_outside_data`.

| Part | Code |
|---|---|
| Start button and progress on the flight page | `frontend/app/surveys/[id]/page.tsx`, `frontend/components/surveys/ProcessingProgress.tsx`, `frontend/lib/hooks/useProcessingJob.ts` (asks for the progress every 2 seconds) |
| API routes | `POST /api/surveys/{survey_id}/process` (`trigger_processing`). Staff: `POST /api/surveys/{survey_id}/mosaic` (`rebuild_mosaic`, which runs `run_mosaic_job`). |
| Placing the photos | `backend/app/services/mosaic_service.py`: `parse_dewarp` (DJI lens data), `image_heading_deg`, `utm_epsg_for`, `_GpuCompositor` (draws the map in GPU memory) |
| GPU helpers | `backend/app/services/gpu.py`: `cuda_torch`, `prefetch`, `release_gpu_memory`, `gpu_can_hold` (the GPU share: 3.26) |
| Saved in | `data/results/<date>_<user>_<number>_<flight name>/` (6.6): `orthomosaic_quick.tif`, `ndvi_quick.tif`, `ndre_quick.tif`, `gndvi_quick.tif`. Tiles: `data/field-files/tiles/<survey id>/`. |
| Tests | `backend/tests/test_mosaic_service.py`, `test_quick_tiles.py`, `test_progress.py`, `test_db_locks.py` |

### 3.9 Detailed map (OpenDroneMap)

**What it does.** Makes the survey-grade map with OpenDroneMap (true photogrammetry), in Docker on the NVIDIA GPU. It takes hours. It starts by itself after every quick map, on machines where detailed maps are switched on. It also makes the elevation maps and the 3D model. The quick map stays until the detailed map is finished. A run that was cut off carries on where it stopped. It may use only the RAM left under the limit when it starts (3.26).

The job is `run_detailed_pipeline` in `backend/app/services/processing_service.py`:

| Step | Shown as | Code |
|---|---|---|
| `odm_prepare` | Getting the photos ready | `odm_service.run_folder`, `odm_service.prepare` (copies the photos with the DJI MakerNote hidden: `copy_for_odm`) |
| `odm_reconstruction` | 3D reconstruction of the field (the long part) | `odm_service.odm_args`, `odm_service.run` (starts Docker: `docker_command`), `odm_service.promote_run` |
| `odm_import` | Drawing the detailed map | `odm_service.import_run`: orthophoto, DSM and DTM; the 3D model (`backend/scripts/tile_mesh.py`) and point cloud (`backend/scripts/tile_points.py`); map tiles. Then `drop_photo_copies` and `drop_old_run`. |
| `odm_bands` | Lining up the crop-health camera | `build_photogrammetry_products`: band maps (3.10), ground targets and the GCP file (3.11) |
| `detailed_analysis` | Checking crop health on the detailed map | `analysis_service.analyze_survey` |
| `detailed_ready` | Detailed map ready | `notify_service.map_ready` |

| Part | Code |
|---|---|
| Button on the flight page | `api.makeDetailedMap()` in `frontend/app/surveys/[id]/page.tsx`. Mobile: `mobile/services/processing.ts`, `mobile/features/processing/hooks.ts`. |
| What the flight has so far | `GET /api/surveys/{survey_id}/availability`, `frontend/components/surveys/AvailabilityChecklist.tsx` |
| API route | `POST /api/surveys/{survey_id}/detailed` (`make_detailed_map`) |
| Queueing | `job_runner.enqueue_detailed`. It starts by itself from `job_runner._queue_detailed_map` when `odm_service.wants_detailed_map` says so. |
| Switched on or off | `odm_service.detailed_maps_status` and `docker_gpu_check`, checked when the backend starts (`backend/app/main.py`) |
| Getting a machine ready | `backend/scripts/odm_ready.py` (run by `setup.sh` and `setup.ps1`) |
| Importing a run made elsewhere | `backend/scripts/import_odm.py` |
| Settings | `AGROTWIN_ODM_ENABLED`, `AGROTWIN_ODM_IMAGE` (`opendronemap/odm:gpu` on an NVIDIA machine), `AGROTWIN_ODM_GPUS`, `AGROTWIN_ODM_MIN_PHOTOS` (20), `AGROTWIN_ODM_TIMEOUT_HOURS` (12), `AGROTWIN_ODM_WORKERS` (1), `AGROTWIN_ODM_HOURS`, `AGROTWIN_ODM_BUILD_3D`, `AGROTWIN_ODM_REPORT` (on) |
| The report (PDF) | OpenDroneMap's `report.pdf`, kept as `odm_report.pdf` with the maps: `odm_service.can_report`, `_import_report`, `report_asset`. `GET /api/surveys/{survey_id}/report`; the "Map report" button in `frontend/app/surveys/[id]/page.tsx`. If only the report fails, the map is kept. |
| Saved in | `data/surveys/<survey id>/odm/` (the OpenDroneMap project, with its log `agrotwin_odm.log`). Maps, in `data/results/<date>_<user>_<number>_<flight name>/` (6.6): `orthomosaic_odm.tif`, `dsm_odm.tif`, `dtm_odm.tif`. 3D: `data/field-files/models/<survey id>/odm-model/` and `odm-points/`. |
| Tests | `backend/tests/test_odm_service.py` |

### 3.10 Crop-health maps from the band cameras

**What it does.** The DJI Mavic 3M has four band cameras (green, red, red edge and near-infrared) next to its RGB camera. AgroTwin corrects their brightness with the calibration data in each photo and turns them into NDVI, NDRE and GNDVI maps. The quick map places them by GPS. After a detailed map, they are placed again on OpenDroneMap's camera positions, on the GPU, so they line up with the detailed photo map. Single-band maps and a false-colour map are made too. The photo viewer also shows the index of one photo.

| Part | Code |
|---|---|
| Index maths and brightness calibration | `backend/app/services/multispectral_service.py`: `compute_ndvi`, `compute_ndre`, `compute_gndvi`, `load_band`, `band_calibration` |
| Quick index maps | `mosaic_service.build_index_mosaics` |
| Band maps on the detailed map | `backend/app/services/band_ortho_service.py`: `build_band_orthos`, `calibrate_rig`, `captures_for`, `odm_geometry`, `check_gcps_in_bands` |
| Camera and surface geometry on the GPU | `backend/app/services/camera_model.py`: `BrownCamera`, `SurfaceModel`, `solve_rotation`, `phase_correlate` |
| One photo's index, one band photo | `GET /api/surveys/{survey_id}/frames/{frame_key}/index/{index}`, `GET /api/surveys/{survey_id}/images/{image_id}/display` |
| Run by hand | `backend/scripts/build_band_orthos.py` |
| Viewer layers | `ndvi`, `ndre`, `gndvi`, `bandGreen`, `bandRed`, `bandRedEdge`, `bandNir`, `falseColor` (`frontend/lib/digitalTwinStore.ts`, `frontend/components/cesium/LayerControls.tsx`) |
| Saved in | `data/results/<date>_<user>_<number>_<flight name>/` (6.6), with the quality report `band_ortho_qa.json`. Tiles: `data/field-files/tiles/<survey id>/`. |
| Tests | `backend/tests/test_band_ortho.py`, `backend/tests/test_camera_model.py` |

#### Cropped copies for datasets

**What it does.** After each map, the app also saves copies cut along the field outline (the green line on the field map), for making datasets such as the weed-detection one. The full maps, the field map and the crop-health percentages don't change. Each flight is cut along its own outline: around its photo positions and its ground targets (RTK points too), or the flight plan's area when the field has one (3.5). On the flight page, staff see a small picture of each copy and download the files one by one, or all of them in one ZIP. To cut a map into small images for labelling, see 3.27.

| Part | Code |
|---|---|
| Cutting | `backend/app/services/crop_service.py`: `crop_survey`, `crop_raster`, `crop_after_map`, `out_of_date`. The line: `survey_service.flight_outline`. |
| When | At the end of every job that makes or moves a map (`processing_service._analyze_and_crop`), and when a field with cropped flights gets a new outline (`run_analysis_job`). Flights from before this: with the button (`run_crop_job`). |
| Pictures | `crop_service.preview`: made with the copy, or when somebody looks at one that has none yet. Kept in `data/cache/asset_previews/`. |
| The ZIP | `crop_service.archive_files` and `backend/app/services/zip_stream.py`. It is made while it is sent, so it takes no space on the server. |
| Card on the flight page (staff) | `frontend/components/surveys/CroppedMapsCard.tsx` |
| API routes (staff) | `POST /api/surveys/{survey_id}/crop`, `GET /api/surveys/{survey_id}/cropped`, `GET /api/surveys/{survey_id}/cropped.zip`, `GET /api/surveys/{survey_id}/cropped/{filename}`, `GET /api/surveys/{survey_id}/cropped/{filename}/preview` |
| Setting | `AGROTWIN_CROP_MAPS` (on). The copies take about half as much disk space again as the maps. |
| Saved in | `Cropped_Detailed/` and `Cropped_Quick/` in the flight's maps folder (6.6): `RGB_Detailed.tif`, `NIR_Detailed.tif`, `NDVI_Quick.tif` and so on, with `boundary.geojson`, the line. They aren't survey assets, so the viewer never shows them. |
| Not in the quick map | The single bands (green, red, red edge, near-infrared): only the detailed map has them. |
| Tests | `backend/tests/test_crop_service.py` |

### 3.11 Ground control points (GCPs)

**What it does.** GCPs are black-and-white checkerboard targets laid on the field. The app finds them in the map by itself and shows them in the viewer. The farmer can upload the targets' measured positions: a CSV from a GPS receiver, or an OpenDroneMap `gcp_list.txt`. The app then moves the detailed map onto those positions and shows how far each point was off, before and after. Removing the file puts the map back where it was made.

| Part | Code |
|---|---|
| GCP card on the flight page | `frontend/components/surveys/GcpCard.tsx`, `frontend/components/surveys/GcpFileFields.tsx` |
| Targets in the viewer | `frontend/components/cesium/GcpLayer.tsx`, `frontend/components/cesium/GcpPanel.tsx` |
| API routes | `POST /api/surveys/gcp-file/check`, `POST` and `DELETE /api/surveys/{survey_id}/gcp-file`, `GET /api/surveys/{survey_id}/gcp-check`, `GET /api/surveys/{survey_id}/gcps` |
| Finding the targets | `backend/app/services/gcp_service.py`: `find_targets`, `detect_in_orthophoto`, `detect_and_store`, `refine_target` |
| Reading the GCP file | `backend/app/services/gcp_file_service.py`: `parse`, `check_near`, `attach` |
| Moving the map onto the points | `backend/app/services/gcp_correction_service.py`: `match`, `fit`, `align`, `restore`, `load_report`. The job is `run_gcp_job` in `processing_service.py`. |
| GCP file given to OpenDroneMap | `odm_service.farmer_gcp_list` |
| Run by hand | `backend/scripts/detect_gcps.py` (option `--readings ../cordinate/gcp_readings.csv`) |
| Table | `ground_control_points` |
| Mobile app | `mobile/components/gcp/GcpCard.tsx`, `mobile/components/gcp/GcpFileFields.tsx`, `mobile/components/map/GcpSheet.tsx`, `mobile/features/gcp/hooks.ts`, `mobile/services/gcp.ts` |
| Tests | `backend/tests/test_gcp_service.py`, `backend/tests/test_gcp_file.py` |

### 3.12 Crop health and spots to check

**What it does.** The app splits the field into 5 m squares and measures how much of each square is covered by plants. Each square is compared with the best-grown part of the same field (its top 10 %):

- healthy: at least 80 % of that,
- needs attention: 50 to 80 %,
- problem: below 50 %.

Places that need attention become "spots to check", with their size and where they are in the field. NDVI is used when the band photos exist. Otherwise the Excess Green index of the RGB photos is used. Without a map, the app takes one measurement per photo. It measures plant cover only: it does not name weeds, diseases or pests.

| Part | Code |
|---|---|
| Crop health page (all fields) | `frontend/app/analysis/page.tsx` |
| On the dashboard and field page | `frontend/components/dashboard/HealthBar.tsx`, `frontend/components/dashboard/SpotList.tsx`, `frontend/lib/hooks/useFieldAnalyses.ts`. Acres and plain words: `frontend/lib/farm.ts`. |
| In the viewer | Layers `problemZones`, `cropDensity` and `vegetationMask`: `frontend/components/cesium/DetectionLayer.tsx`, `frontend/components/cesium/DetectionPanel.tsx` |
| API routes | `GET /api/analysis/{survey_id}` (`get_analysis`). Staff: `POST /api/analysis/{survey_id}/recompute` (runs `run_analysis_job`). |
| The measurement | `backend/app/services/analysis_service.py`: `analyze_survey`, `analyze_from_raster`, `tier_cover`. Suggested actions for each kind of spot: `SAFE_ACTIONS`. |
| Greenness of RGB photos, on the GPU | `backend/app/services/vision_service.py`: `analyze_images_vegetation` |
| Tables | `analysis_results`, `detection_zones` |
| Mobile app | `mobile/app/analysis/[surveyId].tsx`, `mobile/features/analysis/zones.ts`, `mobile/components/analysis/` |
| Tests | No test checks the tiers directly. `backend/tests/test_db_locks.py` checks that the analysis does not block other users. |

### 3.13 Weed candidates and trained detectors

**What it does.** When the crop rows can be told apart, the app measures the row spacing and direction and how closed the canopy is. Plants growing between the rows are marked as "weed candidates" for someone to check on foot. A trained model (for example YOLO) can be added under `data/models/` to look for weeds, diseases or pests. None is installed by default. The models Training OP downloads and trains (3.30) are kept apart from these: they never run on a flight by themselves.

| Part | Code |
|---|---|
| Rows, canopy and weed candidates | `backend/app/services/weed_service.py`: `analyze_rows`, `write_vegetation_mask`. Called from `analysis_service._extra_measurements`. |
| Trained models | `backend/app/services/detector_service.py`: `list_detectors`, `run_detectors`, `status`. YOLO runner: `backend/app/services/detectors/ultralytics_runner.py`. |
| API route | `GET /api/analysis/detectors` |
| On screen | Viewer layer `weedAreas`; "AI models" in Settings; the Crop health page |
| Tests | `backend/tests/test_weed_service.py` |

### 3.14 Map tiles

**What it does.** Big maps are cut into small square pictures for every zoom level, the way Google Maps works, so a map opens fast and stays sharp when zooming in. When a flight has a detailed map, the quick map's tiles are kept as well, so the two can be compared.

| Part | Code |
|---|---|
| Making tiles | `backend/app/services/tile_service.py`: `build_survey_tiles`, `build_xyz_tiles`, `zoom_for_gsd`, `fill_blank_tiles`, `survey_tiles_dir` |
| Which map wins when there are several | `backend/app/services/asset_sources.py`: `source_rank` (the detailed map beats the quick map). Web: `frontend/lib/surveyAssets.ts`. |
| Run by hand | `backend/scripts/build_tiles.py` |
| Serving the tiles | `frontend/app/tiles/[...path]/route.ts` and `frontend/lib/server/fieldFiles.ts`, after `GET /api/auth/file-access`. On the university server, nginx serves them after the same check (`deploy/nginx/agrotwin.conf`). |
| A single preview picture instead of tiles | `GET /api/surveys/{survey_id}/assets/{asset_id}/preview`; `backend/app/services/orthomosaic_service.py`: `generate_preview_png`, `extract_bounds_geojson` |
| Saved in | `data/field-files/tiles/<survey id>/<layer>/`. The kept quick map: `<layer>-quick`. |
| Tests | `backend/tests/test_quick_tiles.py` |

### 3.15 Digital Twin viewer

**What it does.** The field's map page, built on CesiumJS. It has three views:

- **Field Map:** the maps, seen from above.
- **3D Twin:** the terrain, the 3D model and the point cloud.
- **Photorealistic:** the Gaussian-splat model, when one was made (3.17).

Layers can be switched on and off: the photo map (quick or detailed), NDVI, NDRE, GNDVI, the single bands, false colour, elevation, problem zones, weed areas, crop density, the vegetation mask, photo positions, ground targets, the field outline and imported overlays. Tapping a spot shows what it is and where it is. No map-service key or Cesium Ion token is needed.

The **Ask AI** button above the zoom buttons opens a chat about the flight: a panel on the left, a sheet at the bottom on a phone. The places an answer talks about get numbered pins on the map, and tapping a number or a pin flies the map straight above that place (3.21). It is not shown inside the mobile app.

| Part | Code |
|---|---|
| Page | `frontend/app/fields/[id]/digital-twin/page.tsx` |
| Viewer, base map and terrain | `frontend/components/cesium/CesiumViewer.tsx`. Base maps: `frontend/lib/basemap.ts` (`NEXT_PUBLIC_BASEMAP` picks the source). Loading Cesium: `frontend/lib/loadCesium.ts` and `frontend/scripts/copy-cesium.mjs`. |
| Outline, photo positions, camera | `frontend/components/cesium/CesiumScene.tsx` |
| Maps (photo, indices, bands, elevation) | `frontend/components/cesium/SurveyImageryLayer.tsx` |
| 3D model and point cloud | `frontend/components/cesium/ModelLayer.tsx`. Placing them on the terrain: `frontend/lib/cesiumPlacement.ts`. |
| Splats | `frontend/components/cesium/SplatLayer.tsx` |
| Spots and weed areas | `frontend/components/cesium/DetectionLayer.tsx`, `frontend/components/cesium/DetectionPanel.tsx`, `frontend/lib/detectionTypes.ts` |
| Ground targets | `frontend/components/cesium/GcpLayer.tsx`, `frontend/components/cesium/GcpPanel.tsx` |
| Ask AI on the map | `frontend/components/cesium/AskMapPanel.tsx` (the panel), `frontend/components/cesium/PlaceLayer.tsx` (the pins and clicks on them). The pins on show: `aiPlaces` and `aiFocus` in `frontend/lib/digitalTwinStore.ts`. |
| Imported GeoJSON | `frontend/components/cesium/VectorLayer.tsx` |
| Layer menu, view buttons, zoom buttons | `frontend/components/cesium/LayerControls.tsx`, `CesiumToolbar.tsx`, `MapControls.tsx`. How close you can zoom: `frontend/lib/zoomFloor.ts`. |
| Viewer state | `frontend/lib/digitalTwinStore.ts` (`ViewMode`, `LayerKey`, `MapVersion`, Ask AI's pins) |
| Which file each layer shows | `frontend/lib/surveyAssets.ts` |
| Data it loads | `GET /api/fields/{field_id}`, `GET /api/fields/{field_id}/surveys`, `GET /api/surveys/{survey_id}/assets`, `.../images`, `.../gcps`, `GET /api/analysis/{survey_id}`; files under `/tiles/`, `/models/` and `/splats/` |
| Mobile app | The app shows this page inside itself: `mobile/app/map/[surveyId].tsx`, `mobile/app/twin/[surveyId].tsx`, `mobile/components/digitalTwin/DigitalTwinWebView.tsx`, `mobile/components/digitalTwin/TwinModeSelector.tsx`. Messages between the app and the page: `mobile/components/digitalTwin/digitalTwinBridge.ts` and `frontend/lib/hostBridge.ts`. |
| Signing in the page inside the mobile app | `POST /api/auth/handoff` gives a one-time code; `frontend/app/auth/handoff/route.ts` turns it into a sign-in with `POST /api/auth/handoff/redeem`. |
| Browser checks run by hand | `frontend/scripts/modecheck.mjs`, `zoomcheck.mjs`, `bandcheck.mjs`, `splatcheck.mjs`, `seamcheck.mjs`, `shot.mjs` |

### 3.16 3D model and point cloud

**What it does.** The detailed map also gives a textured 3D model of the field and a coloured point cloud. Both are shown in the 3D Twin view.

| Part | Code |
|---|---|
| Made during the detailed map | `odm_service.import_run` calls `build` in `backend/scripts/tile_mesh.py` and in `backend/scripts/tile_points.py` |
| Point-cloud tiling | `backend/app/services/pointcloud_service.py`: `tile_points`, `load_las`, `write_points_glb` (also used for imported LAS/LAZ files) |
| Earth coordinates | `backend/app/services/geodesy.py` |
| Another 3D model from the photos, run by hand | `backend/scripts/build_dense.py`: GPU multi-view stereo, giving a dense point cloud, a surface model and a mesh |
| Serving | `frontend/app/models/[...path]/route.ts` |
| Shown by | `frontend/components/cesium/ModelLayer.tsx` (layers `mesh` and `pointCloud`) |
| Saved in | `data/field-files/models/<survey id>/odm-model/` and `odm-points/` |
| Setting | `AGROTWIN_ODM_BUILD_3D` (on by default) |

### 3.17 Photorealistic 3D (Gaussian splats), run by hand

**What it does.** A photo-real 3D model trained from the flight's photos, shown in the Photorealistic view. It is not made automatically: staff run it by hand on a GPU machine.

| Part | Code |
|---|---|
| The whole run | `backend/scripts/build_splats.py`: camera positions with COLMAP, lined up with the RTK positions, then training, then 3D Tiles. Each stage reuses what an earlier run made. |
| Training | `backend/scripts/gsplat_train.py` (gsplat library, on the GPU) |
| Packing for the viewer | `backend/scripts/tile_splats_spz.py` (SPZ-compressed 3D Tiles) |
| Command | From `backend/`: `python -m scripts.build_splats --survey <id>`. On Windows: `.\run_gpu.ps1 -m scripts.build_splats --survey <id>`. |
| Serving | `frontend/app/splats/[...path]/route.ts` |
| Shown by | `frontend/components/cesium/SplatLayer.tsx` (view `photorealistic`) |
| Saved in | `data/field-files/splats/<survey id>/`; working files in `data/splats/<survey id>/` |
| Tests | `backend/tests/test_tile_splats_spz.py` |

### 3.18 Importing processed data

**What it does.** Staff can add maps made in other programs to a flight: GeoTIFF maps, GeoJSON shapes, 3D Tiles (as a .zip) and LAS/LAZ point clouds. Only files with real map coordinates are accepted. Otherwise the message says what to export instead.

| Part | Code |
|---|---|
| Panel on the flight page | `frontend/components/surveys/ImportAssetPanel.tsx` |
| API routes | `POST /api/surveys/{survey_id}/assets`, `GET /api/surveys/{survey_id}/assets`, `DELETE /api/surveys/{survey_id}/assets/{asset_id}`, and `GET /api/surveys/{survey_id}/assets/{asset_id}/files/{file_path}` (serves 3D Tiles and GeoJSON to the viewer) |
| Checking and saving | `backend/app/services/import_service.py`: `import_asset`. Point clouds: `pointcloud_service.tile_las`. Map bounds: `orthomosaic_service`. |
| Table | `survey_assets` |
| Saved in | `data/surveys/<survey id>/imports/<asset id>/` |
| Mobile app | `mobile/services/assets.ts`, `mobile/components/surveys/SurveyAssetList.tsx` |

### 3.19 Processing queue and progress

**What it does.** Processing jobs wait in line. Quick jobs and detailed maps have separate lines. Detailed maps can be limited to certain hours, for example at night (`AGROTWIN_ODM_HOURS`). Farmers see a progress bar, their place in line and about how long until their job starts. Staff see every job and can take a waiting job out of the line. If the backend restarts, unfinished jobs are marked as failed so that they can be started again. Detailed maps are the exception: they are queued again.

| Part | Code |
|---|---|
| Queue page (staff) | `frontend/app/queue/page.tsx`, `frontend/lib/queue.ts` |
| Progress bar | `frontend/components/surveys/ProcessingProgress.tsx`, `frontend/lib/hooks/useProcessingJob.ts` |
| API routes | `GET /api/surveys/{survey_id}/job`. Staff: `GET /api/queue`, `POST /api/queue/{job_id}/cancel`. |
| Running jobs | `backend/app/services/job_runner.py`: `enqueue`, `enqueue_detailed`, `_run`, `recover_interrupted_jobs`, `stop`. A job begins when Training OP has given the GPU's memory back (3.30). |
| Job states and steps | `backend/app/services/processing_service.py`: `create_job`, `start`, `mark_step_complete`, `mark_failed`, `job_progress`, `STEPS`, `STEP_LABELS`, `STEP_WEIGHTS` |
| Progress inside a step | `backend/app/services/progress.py`: `tracking`, `part`, `report`, `at`. Jobs wait in `report` while the computer's memory is over the limit (3.26). |
| Place in line, hours, staff view | `backend/app/services/queue_service.py`: `position`, `hours`, `overview`, `cancel` |
| Table | `processing_jobs` |
| Mobile app | `mobile/app/processing/[surveyId].tsx`, `mobile/components/processing/ProcessingProgress.tsx`, `mobile/features/processing/hooks.ts`, `mobile/services/processing.ts`, `mobile/utils/queue.ts` |
| Tests | `backend/tests/test_queue.py`, `test_progress.py`, `test_db_locks.py` |

### 3.20 Weather, soil, satellite and county

**What it does.** The app looks up outside data for each field and flight in the background, once, and keeps the answer, so pages don't wait for another server. The spray forecast is the exception: it is fetched when its card opens and kept for 30 minutes. The data:

- the weather during the flight (Open-Meteo), for the flight check;
- the spray weather for the next two days, hour by hour (good, marginal, bad or night, with the reason). It is a guide: the product label decides;
- the soil under the field (USDA soil survey), and which spots lie on which soil;
- the crop's greenness over the season from the Sentinel-2 satellites (free, no account needed);
- the US county, from a file kept on the server.

Positions sent for the weather are rounded to about 5 km, so the field itself is not given away. `AGROTWIN_EXTERNAL_DATA=false` switches all outside lookups off.

| Part | Code |
|---|---|
| Shared background lookups | `backend/app/services/external_data.py`: `start`, `get_json`, `stale`, `LookupFailed` |
| Started after the quick map | `job_runner._look_up_outside_data` |
| Weather | `backend/app/services/weather_service.py`: `flight_weather`, `lookup_flight`, `spray_forecast`, `classify_hours`, `windows`, `rounded` |
| Soil | `backend/app/services/soil_service.py`: `soil`, `fetch`, `lookup`, `spots_on_soil`, `spots_by_soil` |
| Satellite | `backend/app/services/satellite_service.py`: `timeline`, `search`, `passes`, `read_pass` |
| County | `backend/app/services/county_service.py`: `county_of`. Download the boundaries once with `backend/scripts/fetch_counties.py`. |
| API routes | `GET /api/fields/{field_id}/spray-weather`, `GET /api/fields/{field_id}/soil`, `GET /api/fields/{field_id}/satellite` |
| Cards on the field page | `frontend/components/fields/SprayWeatherCard.tsx`, `SoilCard.tsx`, `SatelliteCard.tsx` (the same names in `mobile/components/fields/`) |
| Settings | `AGROTWIN_EXTERNAL_DATA`, `AGROTWIN_WEATHER_ROUND_DEG`, `AGROTWIN_OPEN_METEO_API_KEY`, `AGROTWIN_SOIL_DATA_URL`, `AGROTWIN_STAC_URL`, `AGROTWIN_SATELLITE_MAX_CLOUD`, `AGROTWIN_COUNTIES_FILE`, and the `AGROTWIN_SPRAY_...` limits |
| Tests | `backend/tests/test_outside_data.py` |

### 3.21 Ask AI

**What it does.** The farmer asks a question about a flight in plain words. The answer uses that flight's measured results (and the field's previous flight, for comparisons). It also uses matching passages from a small built-in library of 18 farming notes about drone flights, soybeans, weeds, herbicides, scouting, vegetation indices and reading AgroTwin's results. A local AI model run by Ollama writes the answer. Without Ollama, a built-in template answers from the same data. Every answer lists its sources.

**On the field map.** The field map has its own Ask AI button (3.15). It asks with `places: true`, and the answer points to places on the map:

- The backend lists the places this flight measured (`map_places.candidates`): problem and attention spots, weed candidates, a trained model's finds, ground targets (small markers only when the question asks for markers), the field's middle, edges and corners, photos named in the question ("photo 12" or a file name) and coordinates typed in it. Each has a name and a detail, like "high severity · about 100 m² · north-west part of the field".
- The model gets them as a numbered list and writes a tag like [P3] when it talks about one. It never writes coordinates, so it cannot make up a place.
- `map_places.resolve` numbers the tags in the order they appear, drops any that are not on the list, and adds the places the question asked for (`pick_for_question`) when the answer left them out. Without Ollama the built-in answer points to the same places (`describe`).
- The answer's `places` give each pin: its number, kind, name, detail, latitude and longitude. The text's tags become clickable numbers.

| Part | Code |
|---|---|
| Ask AI page | `frontend/app/ask-ai/page.tsx`. Formatting the reply: `frontend/lib/markdown.tsx`. Who answered: `frontend/lib/assistant.ts`. |
| Ask AI on the field map | `frontend/components/cesium/AskMapPanel.tsx`, `frontend/components/cesium/PlaceLayer.tsx` (3.15) |
| API routes | `POST /api/analysis/{survey_id}/ask` (`ask_assistant`; `{"question": ..., "places": true}` adds the places), `GET /api/analysis/knowledge` |
| Writing the answer | `backend/app/services/llm_service.py`: `build_field_context`, `answer_question` |
| The places on the map | `backend/app/services/map_places.py`: `candidates`, `pick_for_question`, `prompt_text`, `describe`, `resolve` |
| Finding matching notes | `backend/app/services/rag_service.py`: `search`, `topics` |
| The library | `backend/app/knowledge/*.md` (18 files) |
| Settings | `AGROTWIN_OLLAMA_BASE_URL` (default `http://127.0.0.1:11435`), `AGROTWIN_OLLAMA_MODEL` (default `llama3.2:3b`), `AGROTWIN_OLLAMA_TIMEOUT_S`. The backend also tries ports 11435 and 11434 by itself (`_resolve_ollama`). |
| Mobile app | `mobile/app/ai/chat.tsx`, `mobile/components/ai/`, `mobile/features/ai/hooks.ts`, `mobile/services/ai.ts`, `mobile/stores/chatStore.ts` |
| Tests | `backend/tests/test_rag_service.py`, `backend/tests/test_map_places.py` |

### 3.22 E-mail when a map is ready

**What it does.** When a quick or detailed map is ready, the farmer gets an e-mail with a link to the flight. This happens only when a mail server is set up. A failed e-mail never fails the job.

| Part | Code |
|---|---|
| Sending | `backend/app/services/notify_service.py`: `map_ready`, called at the end of `run_full_pipeline` and `run_detailed_pipeline` |
| Settings | `AGROTWIN_SMTP_HOST`, `AGROTWIN_SMTP_PORT`, `AGROTWIN_SMTP_USER`, `AGROTWIN_SMTP_PASSWORD`, `AGROTWIN_SMTP_FROM`, `AGROTWIN_SMTP_STARTTLS`. The link uses `AGROTWIN_PUBLIC_URL`. |

### 3.23 Flight page and photos

**What it does.** One flight's page shows the progress, the flight check, the ground control points, imported files and the photos. It has buttons to start processing, make the detailed map and delete the flight. Staff also get buttons to rebuild the quick map and recompute the crop health. The photo viewer shows each photo, its band photos, and its NDVI, NDRE or GNDVI.

| Part | Code |
|---|---|
| Flights list | `frontend/app/surveys/page.tsx` |
| Flight page | `frontend/app/surveys/[id]/page.tsx` |
| Photo viewer | `frontend/components/surveys/ImageLightbox.tsx`. Band photos grouped by shutter press: `frontend/lib/frames.ts`. |
| API routes | `GET /api/surveys`, `GET /api/surveys/{survey_id}`, `DELETE /api/surveys/{survey_id}`, `GET /api/surveys/{survey_id}/images`, and `.../images/{image_id}/thumbnail`, `/file`, `/display` |
| Thumbnails | `storage_service.get_or_create_thumbnail` |
| Deleting a flight's files | `survey_service.delete_survey_files`. Photos registered in place on a drive are never deleted. |
| Mobile app | `mobile/app/(tabs)/surveys.tsx`, `mobile/app/survey/[id].tsx`, `mobile/app/gallery/[surveyId].tsx`, `mobile/components/gallery/`, `mobile/components/surveys/` |

### 3.24 Dashboard, Settings and the page frame

| Part | Code |
|---|---|
| Dashboard ("Your fields", "Spots to check", "Recent flights") | `frontend/app/dashboard/page.tsx` |
| Settings ("Your account", "This installation", "RAM and GPU limits" for admins (3.26), "Map sources", "AI models", "Delete my account") | `frontend/app/settings/page.tsx`, `frontend/components/settings/LimitsCard.tsx` |
| Page frame and menus | `frontend/components/layout/`: `AppShell.tsx`, `Sidebar.tsx`, `Topbar.tsx`, `MobileBottomNav.tsx`, `MobileNavDrawer.tsx`, `ThemeToggle.tsx`, `NotAvailable.tsx` |
| Shared buttons, cards and inputs | `frontend/components/ui/` |
| Data types shared by the pages | `frontend/lib/types.ts` |
| Times from the server | `frontend/lib/serverTime.ts` |
| Mobile app | Home: `mobile/app/(tabs)/index.tsx`. Profile: `mobile/app/(tabs)/profile.tsx`. Settings (server address, theme, connection test with `GET /api/health`): `mobile/app/settings/index.tsx`, `mobile/stores/settingsStore.ts`, `mobile/services/health.ts`. |

### 3.25 How the mobile app is built

**What it does.** A phone app for farmers. It talks to the same backend as the website and does no processing on the phone. It shows fields, flights, crop health, spots, photos and Ask AI, and it can upload small flights. The 3D map is the web app's viewer, shown inside the app.

A request goes: screen (`mobile/app/`) → hook (`mobile/features/`, TanStack Query) → service (`mobile/services/`) → `mobile/services/apiClient.ts` → backend.

| Part | Code |
|---|---|
| Screens | `mobile/app/` (Expo Router: one file per screen; tabs in `mobile/app/(tabs)/`) |
| Server address and sign-in token | `mobile/services/runtimeConfig.ts`, `mobile/stores/settingsStore.ts`, `mobile/stores/secureStorage.ts`. Example settings: `mobile/.env.example`. |
| App-wide state | `mobile/stores/` (Zustand), `mobile/providers/` |
| Error messages | `mobile/services/errors.ts` |
| Overview | `mobile/README.md` |
| Tests | `mobile/tests/` (Jest). Run `npm test` in `mobile/`. |

### 3.26 RAM and GPU limits

**What it does.** Keeps AgroTwin from using up the computer's memory, so a big flight can't freeze or restart the computer. An admin sets two limits on the Settings page, from 30 % to 95 % (90 % each by default):

- **RAM: the most of the computer's memory that may be in use**, counting every program. While more is in use, jobs wait at their next progress report (quick maps, band maps, tiles, crop health, cropped copies), and the progress bar says "Waiting for free memory". After 2 minutes the job stops with a message that says why. The quick map also makes its maps coarser when the full size would not fit in the memory that is left; the log says so. A detailed map's Docker container may use only the RAM left under the limit when it starts (`docker run --memory`). With less than 2 GB left it does not start. If it needs more, Docker stops it and the message says it ran out of memory. A running detailed map keeps the amount it started with.
- **GPU memory: AgroTwin's own share of the GPU's memory.** The quick map, band maps, crop-health checks and trained AI models in the backend may use at most this share (`torch.cuda.set_per_process_memory_fraction`). They work in smaller pieces, or on the CPU, when the GPU has less free than they need plus the rest. The detailed map runs in Docker, where GPU memory can't be limited. If it runs out, it stops with a message.

Where the memory is read: on Windows with `GlobalMemoryStatusEx`; on Linux from `/proc/meminfo` and the cgroup limit (v1 or v2, as in Slurm jobs and containers), whichever is lower; the GPU with `nvidia-smi`. On other systems the RAM limit is not checked. On Windows, Docker Desktop also has its own memory limit for all containers (`%UserProfile%\.wslconfig`).

| Part | Code |
|---|---|
| Settings card (admins) | `frontend/components/settings/LimitsCard.tsx` on `frontend/app/settings/page.tsx`. `api.getLimits`, `api.saveLimits` in `frontend/lib/api.ts`. |
| API routes (admins) | `GET /api/limits` (`get_limits`), `PUT /api/limits` (`set_limits`) in `backend/app/routers/limits.py` |
| The limits and the readings | `backend/app/services/limits.py`: `get`, `save`, `ram`, `ram_room`, `ram_over`, `gpu`, `status`. Saved in `data/limits.json`. Without that file: `AGROTWIN_MAX_RAM_PERCENT` and `AGROTWIN_MAX_GPU_PERCENT`. |
| Jobs waiting for memory | `backend/app/services/progress.py`: `report` calls `_mind_memory` (at most once a second; gives up after `MEMORY_WAIT_S`) |
| The quick map's size | `backend/app/services/mosaic_service.py`: `_pixels_that_fit`, `_grid_that_fits` |
| The GPU share | `backend/app/services/gpu.py`: `cuda_torch`, `headroom_bytes`, `gpu_can_hold`. Trained AI models: `detectors/ultralytics_runner.py` calls `cuda_torch` first. |
| The detailed map | `backend/app/services/odm_service.py`: `ram_for_map`, `docker_command(..., memory=)`, and the out-of-memory messages in `run` (exit 137, `_OUT_OF_RAM`, `_OUT_OF_GPU_MEMORY`) |
| Tests | `backend/tests/test_limits.py`, `test_odm_service.py` (`test_memory_limit`) |

### 3.27 Training OP: images for labelling

**What it does.** An admin cuts an orthophoto into square images, to label them (weeds, for example) and to train a model with. The orthophoto is one of a flight's maps, or a TIFF added from the admin's own disk; both have the same options. Its bands and vegetation indices are cut with it, on the same squares. The maps are only read: the full maps, the cropped copies (3.10) and the field map don't change.

- **The same squares in every map:** the RGB map gives the pixels. The band cameras have a quarter of the RGB camera's pixels, so the maps of the bands (Green, Red, Red Edge, NIR) and the indices calculated from them (NDVI, NDRE, GNDVI) are coarser: 1.5 cm per pixel and not 1.0 cm, for example. They are enlarged to the RGB map's pixels while they are read (`band_tiles.on_grid`, cubic), then cut. An index made from the RGB map alone has those pixels already and is read as it is. An image then has the same name and size and shows the same ground in every folder, so a label drawn on one fits them all. The method is that of `band_tiles.py`, the script of the project's professor.
- **One decision for all maps:** a square that is too empty in one map is left out of all. A map cut later with the same settings gets exactly the images that are there, so labels made earlier fit it too (`_names`, `_squares`). False color and the height maps are cut in their own pixels and don't match the others (`ALONE`).
- **The check:** the page shows for every map the number of images (counted in the folder), the grid, the image size, the ground an image shows, and how far the plants lie from their place in the RGB images. That distance is measured on up to 200 squares by comparing the outlines of the plants (`_shifts`, `band_tiles.shift_px`); above 1 pixel the page warns. Below the table the same square is shown in every map.
- **Choices:** the maps; the part inside the field line or the whole map; the image size (1024 pixels to start with, the size AgroTwin's own detector looks at a map in); the overlap; the file type; how empty an image may be. The page says about how many images that makes, and in which folders, before anything is cut.
- **The field line:** a flight has the line of its cropped copies (3.10). An orthophoto from a disk gets the line of the AgroTwin field on the same ground whose shape is most like the map (`training_line.fields`). For both, the admin can choose another one on a picture of the map: drag its corners, draw a new one, take that of another field, or read a KML, KMZ or GeoJSON file, such as the `boundary.geojson` next to AgroTwin's cropped maps. The chosen line is saved as `boundary.geojson` next to the images and counts for them only: the field's outline, acres and crop health don't change. For a file from a disk, the first cut inside a line that was found by itself saves it too (`keep`), so that maps cut later get the same squares.
- **What is cut first** (`first_area`): the inside of the line when there is one. For a line that was found by itself on a file from a disk: what the newest images there were cut from, or the whole map when it ends at such a line already. So a cropped copy is not cut a second time.
- **Indices of files from a disk:** NDVI, NDRE and GNDVI are made from the bands that were added, on the NIR map's pixels and with the bands' scale factors (`training_orthophotos.make_index`). The page asks for them after the bands are added, and has a button for orthophotos added before. An index that was added as a file is kept.
- **Folders:** one for each map and file type, named after the orthophoto: `<orthophoto>_RGB` (JPG, for labelling) and `<orthophoto>_TIF` (TIFF) for the RGB map, `<orthophoto>_NIR` and `<orthophoto>_NIR_TIF` for a band or an index. Both types are made in one run unless only one is chosen (`_PNG` for PNG). Images of the quick map have that in their names: `<orthophoto>_Quick_RGB`. Inside, `images/` holds the images, so that labelling tools and YOLO find their `labels/` folder beside it.
- **Edges:** the images cover all of the map. Where the last one of a row or column would stick out, it is moved back inside, or filled up with a mirror image of its own pixels.
- **Empty images** are left out. Empty is what the map's transparency, mask or "no data" value says, and what lies outside the outline, so dark soil and shadows are not empty. Only a file with none of these is judged by colour: plain black or plain white.
- **Where an image lies:** `tiles.csv` has each image's place in the map, in pixels and in coordinates. `dataset.json` has the settings. TIFF images also carry their own position and keep all the map's values, with the scale factor of a band: an NDVI calculated without it is wrong. As JPG or PNG, bands, indices and heights are grey pictures, stretched once for the whole map; `black_white` in `dataset.json` says which values are black and white.
- **Nothing is written over:** cutting again makes `..._RGB_2` and `..._TIF_2`. Folders with the same number hold the same pieces under the same names, also when they were made at different times (`_fingerprint`, `_names`), so a label made on a JPG fits the TIFF and the other maps. When some of the maps were cut with these settings before, the page says so and offers to leave them out: the others then get their names. Deleting a set deletes the images it was made with; labels saved in its folder stay. Deleting the flight deletes everything in its folder.

| Part | Code |
|---|---|
| Page (admins) | `frontend/app/training/page.tsx`. Training OP's six pages share the heading and the tabs of `frontend/app/training/layout.tsx`, and stand in the menu under Training OP (`TRAINING_PAGES` in `frontend/lib/navItems.ts`, `components/layout/NavPages.tsx`). In `frontend/components/training/`: `TrainingImages.tsx` (the form and the job), `FieldLine.tsx` and `LineEditor.tsx` (the field line, and changing it on the map), `AddedOrthophotos.tsx` (files from a disk), `FilePlan.tsx` (what each of those files is), `TrainingSets.tsx` (the images made, the check). The maps' names: `frontend/lib/trainingLayers.ts`. |
| Cutting | `backend/app/services/training_service.py`: `flight`, `check`, `estimate`, `make`, `_names`, `_grid`, `where_seen` |
| The field line | `backend/app/services/training_line.py`: `fields`, `first_area`, `picture`, `on_picture`, `draw`, `read`, `take`, `keep`, `forget`. Which line counts: `training_service.Source.line`. Files are read by `boundary_file_service.parse` (3.5). |
| Bands and indices on the RGB map's pixels | `backend/app/services/band_tiles.py`: `on_grid`, `same_pixels`, `shift_px`; `training_service._grid_layer`, `_opened` |
| Orthophotos from a disk | `backend/app/services/training_orthophotos.py`: `begin`, `add_piece`, `finish`, `cancel`, `make_index`, `delete_layer`, `start`. The RGB orthophoto and the maps of the same field are chosen together, or the maps are added later; the page guesses from its name what a file is (`guessLayer`). A map of another place, or without coordinates, is refused. The page sends a file in pieces of 32 MB (`api.addTrainingOrthophoto`), so it can be of any size, and carries on where it stopped when the connection breaks. |
| Jobs | For a flight: a job in the quick line (`processing_service.run_training_job`, step `training_tiles`), so a map is never cut while it is being made again. Files from a disk are cut one at a time on a thread of their own; those jobs are kept in memory, not in the database (`training_jobs`, 3.30). |
| The ZIP | `training_service.archive_files` and `zip_stream.py` (`hold_open=False`: a set can have thousands of files). `together` puts all folders with the same images into one. |
| API routes (admins) | `backend/app/routers/training.py`, listed in 6.1 |
| Saved in | `Training/` in the flight's maps folder, or `data/training/<name>/` for a file from a disk (6.6). One set: `<orthophoto>_RGB/images/<orthophoto>_r003_c005.jpg`, `tiles.csv`, `dataset.json`. The chosen line: `boundary.geojson`. |
| Tests | `backend/tests/test_training_service.py`, `test_training_bands.py`, `test_training_line.py` |

### 3.28 Training OP: enhancing the images, and their map

**What it does.** Makes the cut images 2 or 4 times larger and clearer with an open-source AI that runs on this computer, and puts them together again to one larger map of each kind. It is there to see small weeds better, and to try whether a model learns more from such images. The admin chooses the maps: the photos, the bands, the indices, or all of them. The orthophoto and the images that are there are only read.

- **Three ways** (`training_upscale.METHODS`): LocalSR (fast, stays close to the photo; also without a GPU, slowly, where PyTorch is installed), Real-ESRGAN (sharper to look at, but it paints details that are not in the photo; about 12 times slower; needs a GPU), and normal enlarging (bicubic), which adds nothing. Both networks make an image 4 times larger; for 2 times that is halved again.
- **Compare first:** on the page, click on a place of an image to see that part as it is, enlarged normally, and by each AI that is on the computer. Nothing is saved.
- **Bands and indices stay what was measured** (`Enlarger.values`): of each pixel, the mean of the small pixels made of it is its own value, and the network only says how it is spread over them. So they can be enhanced with LocalSR or in the normal way. Real-ESRGAN paints details of its own, and is refused for them (`Method.paints`).
- **Also with the values:** on request, a band or an index gets a second set, as TIFF with the numbers (`<orthophoto>_NDVI_TIF_LocalSR_x2/`), next to the pictures for looking and labelling.
- **The result** is a set like the others for each map: `<orthophoto>_RGB_LocalSR_x2/` with the same images under the same names, and `stitched.tif`, all of them in one map with coordinates. An image shows the same ground as the one it was made from, so the labels fit both (3.29), and all maps enlarged as many times fit on each other. A folder shows up only when it is complete; when the job is stopped, those that are complete stay.
- **No lines between the images:** the network also sees what lies around an image, from the images next to it (`Pictures.read`, `Enlarger.around`).
- **The page Map** shows an enhanced map beside the one it was made from, with a line to drag between them, the squares of the images and the labels. Its tiles are drawn when somebody looks (`training_map.tile`), in the orthophoto's own pixels, so a map without coordinates works too. A band or an index has the same black and white as in the cut images (`levels`), so that both sides can be compared.
- **In the Digital Twin**, each enhanced map of a flight is a layer of its own over the map, such as "Enhanced: LocalSR (AI) 2×" or "Enhanced: NIR, LocalSR (AI) 2×" (admins). It is for looking only: crop health is measured on the original.

| Part | Code |
|---|---|
| Pages (admins) | `frontend/app/training/enhance/page.tsx` with `components/training/Enhance.tsx`; `frontend/app/training/map/page.tsx` with `MapCompare.tsx` and `PhotoMap.tsx` (the map itself, drawn on a canvas). Which images a page works on: `ImagesChooser.tsx`, `useImages.ts`. |
| Enlarging one image | `backend/app/services/training_upscale.py`: `Enlarger`, `Enlarger.values` (bands and indices), `enlarge_plainly`. The network of LocalSR: `training_pulse.py` (by Hermes Reisner, MIT licence, unchanged). |
| All images, and the map of them | `backend/app/services/training_enhance.py`: `compare`, `check`, `make`, `layers`, `source_of`, `Pictures`, `_write_values`, `_one_map` |
| Tiles | `backend/app/services/training_map.py`: `maps`, `tile`; `web_meta` and `web_tile` for the Digital Twin |
| In the Digital Twin | `frontend/lib/enhancedMaps.ts`, `frontend/app/fields/[id]/digital-twin/page.tsx`, `enhancedMap` in `components/cesium/CesiumViewer.tsx`, `LayerControls.tsx` and `SurveyImageryLayer.tsx` |
| API routes (admins) | `backend/app/routers/training_labels.py`, listed in 6.1 |
| Tests | `backend/tests/test_training_enhance.py`; with the real networks: `test_training_networks.py` |

### 3.29 Training OP: labels

**What it does.** An admin outlines the weeds in the cut images, by hand and with the help of AI. The page Annotate shows the field with the state of every image, and opens one image after the other on the whole screen.

- **Drawing:** polygons (click the corners, or draw freehand) and boxes; corners can be moved, added and removed, and a part can be added to a label or cut away from it. Undo and redo. Keys for everything (press `?`). It also works with a finger on a phone or tablet.
- **AI outline:** click on a plant, and its outline is proposed (`training_ai.outline`): by SAM 2.1 when that model is there, else by the green around the click. Shift + click adds a part, a right click takes one away, and a box drawn around it catches a large plant. When it isn't clear what is meant - a leaf or the plant - the keys + and − make the outline larger or smaller.
- **One label for all maps:** a label belongs to a square of the field. The editor can show the photo, the enhanced photo, each band and each index of the same square, and the label lies on the plant in all of them. Its corners are kept in the pixels of the image as it was cut; for an enhanced image they are multiplied (`_scaled`).
- **Done:** an image counts when a person says "Done", also when there is no weed in it. Only those get into YOLO and COCO: an image nobody looked at would teach a model that there is nothing in it.
- **The AI looks for more** (`label_all`, `find`): for plants like those that are outlined (YOLOE-26, `Similar`), for what somebody types (`training_typed.Typed`), or with a model that was trained here (`Trained`). Its finds are shown apart ("To check"), never replace what a person drew, and count only after "Done". YOLOE finds plants well, but can't tell a weed from the crop; so the finds are weighed by the colour and texture of their leaves against the other plants in the outlined images (`_Leaves`).
- **Typing what to look for**, such as "find weeds" (`training_typed`). One of these AIs does it, and the admin chooses which:
  - **Qwen3-VL** (4B or 8B), an AI that reads and sees (VLM), in Ollama. It answers with boxes; SAM 2.1 then draws the outlines when it is there. The question names what is wanted, and says how weeds differ from the crop and that they aren't everywhere (`Typed._question`): without that it drew one box round the whole picture. What is typed in other letters than English ones is quoted in the question as it is. How sure it is of a box comes from the numbers it writes and from the box's place in the answer, because what it sees best comes first (`_boxes`, `_by_place`). The answer is ended when nothing sure enough can follow, or when the model only repeats itself (`_is_stuck`).
  - **SAM 3** outlines by itself what a few English words name (`training_sam3`).
  - **YOLOE-26** with "Words for YOLOE-26", the part that understands English words. It hardly knows the word "weed", so it is told others for it, and rows of the crop as what isn't wanted (`SAME_AS`, `CROP_ROW`).

  SAM 3 and YOLOE take names of things, so these are taken out of the sentence (`asked_for`): "find the weeds, not the soybeans" looks for "weeds", and leaves out what looks more like "soybeans". The field's crop counts as not wanted when somebody asks for weeds, and a find without green leaves loses its sureness then: these AIs also take heaps of straw and bare soil for weeds (`_less_sure_without_green`). An image is looked at in parts that share an edge, each of them enlarged, because small weeds are seen better so. Finds get the class chosen under "Mark it as". How much they find is in the [README](../README.md) ("AI models of Training OP").
- **Saved by itself** a moment after each change. When somebody else or the AI changed the same image meanwhile, both are kept (`revision`, `Changed`; `saver.ts`).
- **A label file that can't be read** (damaged, or the disk has a problem) is not taken for an image without labels: the editor says so and names the file, and nothing is written over it (`Labels.broken`, `Project.readable`).
- **The files** are in `<orthophoto>_Labels/` next to the images: `json/` (the form of X-AnyLabeling and LabelMe; these count), and written from them `yolo/`, `coco.json` and `classes.txt`. What AgroTwin doesn't know in these files stays as it is.
- **In X-AnyLabeling** (`training_xany`): "Open in X-AnyLabeling" starts that program with the same images and the same JSON files, so nothing is copied. What was changed there is on the page when its window is active again, and YOLO's and COCO's files are written anew (`Project.catch_up`). It opens on the screen of the computer AgroTwin runs on, so the button is only on a page that is open there. Used is the one downloaded on the page AI models, else one that is installed. On Windows the download is its setup, which the first press runs. When the program ends by itself, the page says so, with the last line of its messages (`ended`). On Linux it gets the system's own C++ library when that is newer than the one it brings along: else it can't use the graphics driver (`_newer_cpp`).
- **Download:** the labels alone, or a dataset: the finished images of one map with their labels as YOLO (polygons or boxes), COCO and JSON, split into images to train and to test with (`dataset`). The test images are whole patches of the field (`split`), because an image next to a training image shows the same plants.
- **Import:** labels from X-AnyLabeling, LabelMe, YOLO (with `classes.txt`) and COCO, also as a ZIP (`bring_in`).
- The labels stay when the images are deleted, and belong to them again when the same images are cut again.

| Part | Code |
|---|---|
| Page (admins) | `frontend/app/training/annotate/page.tsx`, and in `frontend/components/training/annotate/`: `Annotate.tsx` (the overview, the AI run), `Editor.tsx` (one image), `Stage.tsx` (the drawing on it), `EditorParts.tsx` (its tools and lists), `ClassList.tsx`, `FindHow.tsx` and `useFind.ts` (what the AI looks for, and with which model), `LabelFiles.tsx` (download, import, X-AnyLabeling), `saver.ts`, `shapes.ts`, `geometry.ts` |
| The labels | `backend/app/services/training_labels.py`: `Project`, `Shape`, `Labels`, `yolo_lines`, `coco`, `split`, `dataset`, `bring_in`, `without_doubles` |
| What somebody types | `backend/app/services/training_typed.py`: `Wish`, `asked_for`, `check`, `Typed`; `training_sam3.py`: `Sam3`; `ollama.py`: `look`; `clip_words.py`: `numbers` (splits words as SAM 3 and YOLOE know them; the list of pieces is `backend/app/assets/clip_words.txt.gz`) |
| In X-AnyLabeling | `backend/app/services/training_xany.py`: `problem`, `start`, `ended` |
| With AI | `backend/app/services/training_ai.py`: `outline`, `find`, `label_all`, `Similar`, `Trained`, `_Leaves`. The models leave the graphics card when nobody used them for 5 minutes (`KEEP_LOADED_S`), or when something else needs it (`free`). YOLOE is told what to look for only when that changes (`look_for`), because Ultralytics copies the whole model each time. |
| API routes (admins) | `backend/app/routers/training_labels.py`, listed in 6.1 |
| Tests | `backend/tests/test_training_labels.py`, `test_training_ai.py`, `test_training_typed.py`, `test_training_xany.py`, `test_training_routes.py`; with the real networks: `test_training_networks.py` |

### 3.30 Training OP: AI models, jobs and training

**What it does.** The page AI models fetches the models the other pages use, and the program X-AnyLabeling. The page Train a model makes a YOLO model from the finished images, which then labels the rest.

- **Nothing is fetched by itself.** AgroTwin works without the models, and without internet once they are there. A file is downloaded when an admin presses Download, from its makers' page on GitHub, in the version named in `training_models.CATALOGUE`. It is used only when its SHA-256 is the expected one. A broken download goes on where it stopped. On a computer without internet the file can be copied into `data/models/training/` by hand.
- **Two kinds are different.** Qwen3-VL is fetched, kept and run by Ollama (`ollama.pull`; 5.8). SAM 3 is given by Meta to everybody in person, so the page shows how to get it (`ModelFile.steps`) and where to put it; `training_sam3` looks whether the file holds SAM 3. The licences are in the [README](../README.md) ("AI models of Training OP").
- **What they need:** PyTorch and, for all but the two that enhance, Ultralytics 8.4 or newer. `setup.sh` and `setup.ps1` install both; on a computer set up before this was added, run setup once more. Qwen3-VL needs only Ollama, and X-AnyLabeling brings along what it needs. The page says so where something is missing (`package_problem`).
- **Training** (`training_learn`): starts from YOLO26n-seg, on the finished images of one or more orthophotos. Small parts of large images are used when the graphics card has little memory (`SIDES`), and as many images at once as fit in it. A fifth of the images, in whole patches of the field, is kept back to test the model. The page shows how many weeds it found there and how many of its finds were right, and says when the test was too small to mean much.
- **As a process of its own:** it gives back all memory at its end, and can be stopped at any time. It ends by itself when AgroTwin does.
- **The model** is in `data/models/training/<name>/`: `best.pt`, for Ultralytics YOLO on any computer, and `model.json`, which says what it learned from. It only looks at images of the kind it knows, and sees them as large as those (`Trained`).
- **One job at a time** (`training_jobs`): enhancing, labelling and training wait in line, and can be stopped on the page. Cutting has a line of its own. **The map of a flight goes first:** these jobs wait while one is made, and `job_runner` begins it only when they have given the GPU's memory back (`make_room`), because the crop-health maps get finer with more free memory. Ollama is told to unload Qwen3-VL as well (`training_typed.unload`). A training is ended for that time, and goes on from its last round. Clicks on the Annotate page are worked out by the processor meanwhile. With 12 GB of GPU memory or more, the jobs also run beside OpenDroneMap, and leave 6 GB of it free (`gpu_room`); they then wait only for the quick map and for the steps after OpenDroneMap.
- **While a job works with images**, they, their flight, its field and its farmer's account can't be deleted (`check_unused`).
- A restart of the backend ends these jobs and forgets them; nothing half-made is left.

| Part | Code |
|---|---|
| Pages (admins) | `frontend/app/training/learn/page.tsx` with `components/training/Learn.tsx`; `frontend/app/training/models/page.tsx` with `ModelFiles.tsx`; a running job: `JobPanel.tsx` |
| The model files | `backend/app/services/training_models.py`: `CATALOGUE`, `listing`, `download`, `cancel`, `need`, `delete`, `package_problem`; those in Ollama: `ollama.py`: `pull`, `delete` |
| Jobs | `backend/app/services/training_jobs.py`: `start`, `stop`, `report`, `check_unused`; who gets the GPU: `flight_on_gpu`, `make_room`, `gpu_room` |
| Training | `backend/app/services/training_learn.py`: `check`, `learn`, `_Set` (the images and labels as YOLO wants them), `_in_own_process`, `_main` (the process), `models`, `model`, `delete` |
| API routes (admins) | `backend/app/routers/training_models.py`, listed in 6.1 |
| Tests | `backend/tests/test_training_models.py`, `test_training_jobs.py`, `test_training_learn.py`, `test_training_routes.py`; with the real networks: `test_training_networks.py` |

---

## 4. Setup, start and deployment

These files do the setup and start automatically. Part 5 shows the same steps by hand.

### 4.1 Linux

| File | What it does |
|---|---|
| `setup.sh` | One command installs everything a Linux machine needs: system packages, the NVIDIA driver, Python (through uv), Node.js, CUDA PyTorch with the GPU extras, the CUDA Toolkit, Docker with GPU support for detailed maps, the web app's packages, the first admin, and a service that starts AgroTwin at boot. On a Slurm cluster it installs only into the home folder; on the login node it prints the `srun` command that runs it on a GPU node. Options: `--cpu-only`, `--skip-odm`, `--no-system-install`, `--service`, `--no-service`. |
| `run.sh` | Starts AgroTwin: production by default, `./run.sh dev` for development. It runs `setup.sh` first when something is missing, and prints the addresses to open. It also says when the CUDA Toolkit that splat training needs (3.17) is missing, and how to get it. On a Slurm cluster it explains how to run on a GPU node and how to reach it. |
| `linux/run.sh` | A second Linux launcher kept in `linux/`. `setup.sh` and the guides use `run.sh` in the project folder. |
| `linux/README.md` | The Linux setup guide. |

### 4.2 Windows

| File | What it does |
|---|---|
| `setup.ps1` | One-time setup: the GPU Python environment `backend\.venv-gpu` with CUDA PyTorch and the GPU extras (or the CPU environment `.venv` with `-CpuOnly`), the web app's packages, the first admin and the detailed-map check. |
| `run.ps1` | Starts AgroTwin: production by default, `dev` for development, `-Lan` so phones can connect, `stop` to stop it. |
| `run_gpu.ps1` | Runs a backend script in the GPU environment with CUDA and the MSVC compiler on the PATH (needed by gsplat). |
| `package.json` | `npm start`, `npm run start:lan` and `npm run stop` call `run.ps1`. |

### 4.3 University server (`deploy/`)

| File | What it does |
|---|---|
| `deploy/README.md` | How to install AgroTwin on the university server. |
| `deploy/agrotwin.env.example` | Example settings file. |
| `deploy/systemd/agrotwin-api.service`, `deploy/systemd/agrotwin-web.service` | Start the backend and the web app at boot. |
| `deploy/systemd/agrotwin-backup.service`, `deploy/systemd/agrotwin-backup.timer`, `deploy/backup.sh` | A nightly copy of the database. |
| `deploy/nginx/agrotwin.conf`, `deploy/nginx/agrotwin-proxy.conf` | nginx with https in front of the app. It serves map files after asking the backend (`GET /api/auth/file-access`). |

### 4.4 Helpers used by setup and start

| File | What it does |
|---|---|
| `backend/scripts/odm_ready.py` | Gets OpenDroneMap in Docker ready on the GPU. |
| `backend/scripts/create_user.py` | Makes the first admin, or sets a new password for an account. |
| `backend/scripts/relocate_paths.py` | Fixes the file paths stored in the database after the project moved to another disk or machine. `run.sh` and `run.ps1` run it at every start. `storage_service.resolve_path` also fixes paths while the app runs. |
| `frontend/scripts/copy-cesium.mjs` | Copies the Cesium library files into `frontend/public/cesium` (on `npm install`, `npm run dev` and `npm run build`). |
| `backend/app/config.py` | All settings and their defaults. |
| `backend/app/services/gpu.py` | Finds the GPU and loads the NVIDIA libraries. |

---

## 5. Running AgroTwin by hand, step by step

`setup.sh` and `run.sh` (on Windows, `setup.ps1` and `run.ps1`) do everything in this part by themselves. Follow these steps to see what each one does, or where the automatic setup can't be used. The steps follow what those scripts do.

Start every command in the project folder, unless the step says otherwise.

### 5.1 What to install first

| Tool | Version | Needed for |
|---|---|---|
| git | Any | Getting the code |
| Python | 3.11, 3.12 or 3.13, with `venv` (on Ubuntu and Debian, also the `python3-venv` package) | The backend |
| Node.js | 20 or newer, with npm | The web app |
| NVIDIA driver | `nvidia-smi` must work | Processing on the GPU. Without it, everything runs on the CPU, more slowly. |
| Docker Engine and the NVIDIA Container Toolkit (on Windows, Docker Desktop) | — | Detailed maps (optional, 5.7) |
| Ollama | — | Ask AI with a local AI model, and Training OP's Qwen3-VL (optional, 5.8) |
| CUDA Toolkit | The major version of the PyTorch build (12.x for `cu128`) | Only Gaussian splats, which are made by hand (3.17) |

Disk space: PyTorch with its GPU libraries is a download of several GB, and the OpenDroneMap image is about 9 GB. The photos and maps need room too.

### 5.2 Get the code

```bash
git clone <repository address> argoTwinv2
cd argoTwinv2
```

### 5.3 The backend's Python environment

The backend runs in its own Python environment (a "venv") in `backend/.venv-gpu`, where `run.sh` looks for it. If the project is on a drive that can't hold symbolic links (exFAT, common on USB drives), make it in your home folder instead, where `run.sh` looks too: run `python3.12 -m venv ~/.venvs/agrotwin` in place of the `venv` command below, and use `~/.venvs/agrotwin/bin/python` wherever this part says `.venv-gpu/bin/python`.

**Choose the PyTorch build.** At the top right, `nvidia-smi` shows the newest CUDA version the driver supports. It is called "CUDA Version", or "CUDA UMD Version" on newer drivers. Pick the build for it, as `setup.ps1` does:

| Driver's CUDA version | PyTorch build |
|---|---|
| 13.0 or newer | `cu130` |
| 12.8 or 12.9 | `cu128` |
| 12.6 or 12.7 | `cu126` |
| 12.4 or 12.5 | `cu124` |
| 12.1 to 12.3 | `cu121` |
| 11.8 or 12.0 | `cu118` |

Two exceptions, both from `setup.sh`:

- CUDA 13 dropped GPUs with compute capability below 7.5, such as the GTX 10 series and the Titan V. For them, pick `cu128` or older. `nvidia-smi --query-gpu=compute_cap --format=csv` shows your GPU's compute capability.
- If a CUDA Toolkit is installed (only Gaussian splats need it, 3.17), pick a build of the toolkit's major version; `nvcc --version` shows it. gsplat compiles its GPU code with that toolkit, and it must be the major version PyTorch was built with.

`setup.sh` reads the list of builds from download.pytorch.org, so it may pick a build newer than `cu130` when the driver runs it.

**Make the environment and install the packages:**

```bash
cd backend
python3.12 -m venv .venv-gpu
.venv-gpu/bin/python -m pip install --upgrade pip
.venv-gpu/bin/python -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cu130
.venv-gpu/bin/python -m pip install -r requirements-gpu.txt
.venv-gpu/bin/python -m pip uninstall -y opencv-python
.venv-gpu/bin/python -m pip install --force-reinstall --no-deps opencv-python-headless
```

What the commands do:

- `python3.12 -m venv .venv-gpu` makes the environment. Use whichever Python 3.11 to 3.13 you have.
- The first `pip install` updates pip.
- The second installs the CUDA build of PyTorch from PyTorch's own download site. Replace `cu130` with your build. This is a download of several GB.
- The third installs the backend's packages (`requirements.txt`, which `requirements-gpu.txt` includes) and the GPU extras: gsplat, pycolmap and ultralytics. The PyTorch already installed meets the `torch>=2.4` in that file, so pip keeps it.
- The last two fix a clash. ultralytics also installs `opencv-python`, but the backend uses `opencv-python-headless`, and both provide the `cv2` module. They remove the first and repair the second, as `setup.sh` does.

**Check that PyTorch can use the GPU:**

```bash
.venv-gpu/bin/python -c "import torch; print(torch.cuda.get_device_name(0), float((torch.ones(8, device='cuda') * 2).sum()))"
```

It must print your GPU's name and `16.0`. The small sum on the GPU matters: a PyTorch build made without your GPU's architecture still says the GPU is available, then fails at every calculation on it (`setup.sh` checks the same way).

**If the check shows an error,** first check that `nvidia-smi` works. Then install the next older build over this one, and the backend's packages again:

```bash
.venv-gpu/bin/python -m pip install --force-reinstall torch torchvision --index-url https://download.pytorch.org/whl/cu128
.venv-gpu/bin/python -m pip install -r requirements-gpu.txt
```

Without `--force-reinstall`, pip would keep the PyTorch that is already there. Then run the check again.

**Without an NVIDIA GPU,** make a CPU environment in `backend/.venv` instead, with only the backend's packages. Then use `.venv/bin/python` wherever this part says `.venv-gpu/bin/python`.

```bash
cd backend
python3.12 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
```

### 5.4 The web app's packages

```bash
cd frontend
npm ci
```

This also copies the Cesium library into `frontend/public/cesium` (`frontend/scripts/copy-cesium.mjs`). npm 12 may warn that it blocked an install script of `unrs-resolver`; the web app still builds without it.

On a drive without symbolic links (exFAT), `setup.sh` uses these commands instead:

```bash
cd frontend
npm ci --no-bin-links --ignore-scripts
node scripts/copy-cesium.mjs
```

### 5.5 The first admin account

```bash
cd backend
.venv-gpu/bin/python -m scripts.create_user --email you@example.com --name "Your Name" --role admin
```

It asks for the password twice (at least 8 characters). It creates the database, `data/agrotwin.db`, when there isn't one yet. After this, the admin makes the other accounts on the **Users** page.

### 5.6 Start AgroTwin

Use two terminals.

**Terminal 1, the backend:**

```bash
cd backend
NV_LIBS=$(.venv-gpu/bin/python -c "import glob,site;print(':'.join(p for sp in site.getsitepackages() for p in sorted(glob.glob(f'{sp}/nvidia/*/lib'))))")
export LD_LIBRARY_PATH="$NV_LIBS${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
.venv-gpu/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

The two middle lines add the NVIDIA libraries inside the environment to the library path, as `run.sh` does, so that PyTorch finds cuDNN. With the CPU environment, leave them out.

The backend is ready when it prints `Application startup complete`. The API's own documentation is then at <http://localhost:8000/docs>. While you change backend code, add `--reload` to the last command: the backend then restarts by itself when a file changes.

**Terminal 2, the web app.** For development (it reloads when you change the code):

```bash
cd frontend
npm run dev
```

Or the way it runs in production:

```bash
cd frontend
npm run build
npm start
```

Open <http://localhost:3000> and sign in with the admin account. Ctrl-C stops each one.

**From phones or other computers:** let both listen on the network, with `--host 0.0.0.0` for the backend and `npm run dev -- -H 0.0.0.0` or `npm start -- -H 0.0.0.0` for the web app. Then open `http://<this computer's address>:3000`.

**Settings you may need.** Set them in the terminal before the command, for example `export AGROTWIN_DATA_DIR=/srv/agrotwin-data`. All the others are in 6.5.

| Variable | Use it when | Set it for |
|---|---|---|
| `AGROTWIN_DATA_DIR` | The data should be in another folder (6.6) | The backend, `create_user` and the web app |
| `AGROTWIN_API_URL` | The backend isn't at `http://127.0.0.1:8000` | `npm run build` and `npm start`, or `npm run dev` |
| `AGROTWIN_OLLAMA_BASE_URL` | Ollama runs on another machine, or on a port other than 11435 or 11434 (5.8) | The backend |
| `AGROTWIN_ODM_ENABLED=false` | Detailed maps should stay off | The backend |

### 5.7 Optional: detailed maps

Detailed maps run OpenDroneMap in Docker, on the GPU. These steps come from the help text in `backend/scripts/odm_ready.py`.

First install Docker Engine (<https://docs.docker.com/engine/install/>) and the NVIDIA Container Toolkit (<https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html>). Then let Docker use the GPU, and add yourself to the `docker` group:

```bash
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker
sudo usermod -aG docker $USER
```

Log out and in again, so that the group counts. Then check, and download the OpenDroneMap image once (about 9 GB):

```bash
cd backend
.venv-gpu/bin/python -m scripts.odm_ready
```

It checks what the backend checks before it switches detailed maps on: Docker runs and gives the GPU to a container. With `--check`, it only checks.

Then restart the backend: it checks Docker when it starts. From then on, a detailed map starts by itself after every quick map.

### 5.8 Optional: Ask AI with a local model

Install Ollama (<https://ollama.com/download>), then download the model:

```bash
ollama pull llama3.2:3b
```

Nothing else is needed on the same machine. The backend tries `AGROTWIN_OLLAMA_BASE_URL` (default port 11435), then ports 11435 and 11434, where Ollama listens by default (`_resolve_ollama` in `backend/app/services/llm_service.py`). It uses `llama3.2:3b` when that is installed, else another installed model. For Ollama on another machine, set the address before starting the backend (terminal 1 in 5.6):

```bash
export AGROTWIN_OLLAMA_BASE_URL=http://<that machine's address>:11434
```

Without Ollama, Ask AI still answers, from a built-in template. It does the same for a flight without crop-health results yet.

Training OP's Qwen3-VL (3.29) runs in the same Ollama. It is downloaded on the page AI models, not here. Ask AI doesn't take it for its answers while another model is there.

### 5.9 Your first flight

1. Open <http://localhost:3000> and sign in.
2. Open **Upload** in the menu. Under **Field**, choose **+ A new field**, then type a **Field name** and choose the **Crop**.
3. Under **Photos**, choose the drone photos: the RGB photos (`..._D.JPG`) and, for crop-health maps, the band photos (`..._MS_G.TIF`, `_MS_R.TIF`, `_MS_RE.TIF`, `_MS_NIR.TIF`). Click **Upload**.
4. The flight's page (under **Flights**) shows the progress. A quick map takes minutes: a note in `backend/app/services/processing_service.py` gives about 11 minutes for an 850-photo flight on an RTX 3050. A detailed map takes hours.
5. Open the field from **Fields** and click **Open field map** for the Digital Twin viewer (3.15). **Crop health** (**Health** on a phone) shows the results, and **Ask AI** answers questions about the flight.

### 5.10 Running the tests

**Backend,** every test file:

```bash
cd backend
for t in tests/test_*.py; do .venv-gpu/bin/python -m tests.$(basename "$t" .py) || echo "FAILED: $t"; done
```

One file: `.venv-gpu/bin/python -m tests.test_auth`.

**Web app:** `npm run lint` also scans the Cesium library copied into `frontend/public/cesium`, so it reports thousands of problems from that. To check only AgroTwin's own code:

```bash
cd frontend
npm run lint -- app components lib proxy.ts
```

On 2026-12-06 this still reported 48 problems (47 errors, most of them about the `any` type), so it doesn't pass yet.

**Mobile app:** `npm test` in `mobile/`, after `npm install`.

### 5.11 The phone app

These steps are a summary of `mobile/README.md`:

1. Start the backend with `--host 0.0.0.0` and the web app with `-H 0.0.0.0` (5.6).
2. `cd mobile`, then `npm install`.
3. Copy `.env.example` to `.env`. Set `EXPO_PUBLIC_API_URL=http://<this computer's address>:8000` and `EXPO_PUBLIC_WEB_VIEWER_URL=http://<this computer's address>:3000`.
4. `npm start`, then scan the QR code with the Expo Go app on the phone.

More detail, and help with connection problems: `mobile/README.md`.

### 5.12 Windows

These commands come from `setup.ps1` and `run.ps1`. In PowerShell, from the project folder:

```powershell
cd backend
py -3.12 -m venv .venv-gpu
.venv-gpu\Scripts\python -m pip install --upgrade pip
.venv-gpu\Scripts\python -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cu130
.venv-gpu\Scripts\python -m pip install -r requirements-gpu.txt
.venv-gpu\Scripts\python -m pip uninstall -y opencv-python
.venv-gpu\Scripts\python -m pip install --force-reinstall --no-deps opencv-python-headless
.venv-gpu\Scripts\python -m scripts.create_user --email you@example.com --name "Your Name" --role admin
cd ..\frontend
npm ci
```

Then start it in two PowerShell windows:

```powershell
cd backend
.venv-gpu\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

```powershell
cd frontend
npm run dev
```

Differences from Linux:

- Choose the PyTorch build as in 5.3. `setup.ps1` also never picks a build newer than an installed CUDA Toolkit.
- The two library-path lines of 5.6 are for Linux only.
- To restart the backend when the code changes, `run.ps1 dev` uses `watchfiles`, not `--reload`: in the hidden window `run.ps1` starts the backend in, uvicorn's own reloader waited forever.
- Detailed maps need Docker Desktop (<https://www.docker.com/products/docker-desktop/>) with its default WSL 2 engine, and it must be running. Then run `.venv-gpu\Scripts\python -m scripts.odm_ready` in `backend`.
- The Ollama app for Windows listens on port 11434, where the backend finds it by itself (5.8). For Ollama on another machine, run `$env:AGROTWIN_OLLAMA_BASE_URL = "http://<that machine's address>:11434"` before starting the backend.
- `setup.ps1` and `run.ps1` also keep temporary files and package caches inside the project (`.cache\`). That isn't needed when you install by hand.

### 5.13 Logs and common problems

Started by hand, each server prints its log in its own terminal. `run.ps1` writes them to `logs\backend.log`, `logs\backend.err.log`, `logs\frontend.log` and `logs\frontend.err.log`. A detailed map's OpenDroneMap log is `data/surveys/<survey id>/odm/agrotwin_odm.log`.

| Problem | What to do |
|---|---|
| The PyTorch check in 5.3 shows an error | There's no working driver, or the PyTorch build doesn't fit this driver or GPU. Follow "If the check shows an error" in 5.3. |
| `address already in use` | Another AgroTwin, or an old backend, still has port 8000 or 3000. `ss -ltnp` shows which process: stop it, or use other ports. For the backend, add `--port 8010`, and set `AGROTWIN_API_URL=http://127.0.0.1:8010` for the web app (5.6). For the web app, `npm start -- -p 3010`. |
| Errors about `cv2` after installing | Both OpenCV packages are installed: repeat the last two install commands of 5.3. |
| `npm ci` fails with symbolic-link errors | The project is on an exFAT drive: use the exFAT commands in 5.4. |
| Detailed maps stay off | From `backend/`, `.venv-gpu/bin/python -m scripts.odm_ready --check` says why: Docker isn't running, your user isn't in the `docker` group, or the NVIDIA Container Toolkit is missing. |
| Ask AI answers from the template | Ollama can't be reached, has no model (`ollama list`), or the flight has no crop-health results yet. See 5.8. |
| Photos or maps are missing after moving the project | From `backend/`, `.venv-gpu/bin/python -m scripts.relocate_paths` points the stored paths at the new place. |

---

## 6. Reference

### 6.1 Every API route

There are 84 routes. They are all under `/api`.

Access rules: the `fields`, `surveys` and `analysis` routes need a signed-in user who may see that field and, for farmers, an accepted data agreement. The `queue` routes are for staff, the `limits` and `training` routes for admins. The `users` and `auth` routes check access route by route.

**`backend/app/routers/auth.py`**

| Route | Function | Feature |
|---|---|---|
| `POST /api/auth/login` | `login` | 3.1 |
| `POST /api/auth/logout` | `logout` | 3.1 |
| `GET /api/auth/me` | `me` | 3.1 |
| `POST /api/auth/password` | `change_password` | 3.1 |
| `GET /api/auth/file-access` | `file_access` | 3.14 |
| `POST /api/auth/handoff` | `handoff` | 3.15 |
| `POST /api/auth/handoff/redeem` | `redeem_handoff` | 3.15 |
| `GET /api/auth/agreement` | `get_agreement` | 3.3 |
| `POST /api/auth/agreement` | `accept_agreement` | 3.3 |
| `POST /api/auth/delete-account` | `delete_account` | 3.2 |

**`backend/app/routers/users.py`**

| Route | Function | Feature |
|---|---|---|
| `GET /api/users` | `list_users` | 3.2 |
| `POST /api/users` | `create_user` | 3.2 |
| `PATCH /api/users/{user_id}` | `update_user` | 3.2 |
| `POST /api/users/{user_id}/delete` | `delete_user` | 3.2 |
| `GET /api/users/farmers` | `list_farmers` | 3.2 |

**`backend/app/routers/fields.py`**

| Route | Function | Feature |
|---|---|---|
| `GET /api/fields` | `list_fields` | 3.4 |
| `POST /api/fields` | `create_field` | 3.4 |
| `GET /api/fields/{field_id}` | `get_field` | 3.4 |
| `PATCH /api/fields/{field_id}` | `update_field` | 3.4 |
| `DELETE /api/fields/{field_id}` | `delete_field` | 3.4 |
| `GET /api/fields/{field_id}/surveys` | `list_field_surveys` | 3.4 |
| `POST /api/fields/boundary-file/check` | `check_boundary_file` | 3.5 |
| `POST /api/fields/{field_id}/boundary-file` | `attach_boundary_file` | 3.5 |
| `DELETE /api/fields/{field_id}/boundary-file` | `remove_boundary_file` | 3.5 |
| `GET /api/fields/{field_id}/spray-weather` | `get_spray_weather` | 3.20 |
| `GET /api/fields/{field_id}/soil` | `get_soil` | 3.20 |
| `GET /api/fields/{field_id}/satellite` | `get_satellite` | 3.20 |

**`backend/app/routers/surveys.py`**

| Route | Function | Feature |
|---|---|---|
| `GET /api/surveys` | `list_surveys` | 3.23 |
| `POST /api/surveys` | `create_survey` | 3.6 |
| `GET /api/surveys/{survey_id}` | `get_survey` | 3.23 |
| `DELETE /api/surveys/{survey_id}` | `delete_survey` | 3.23 |
| `POST /api/surveys/{survey_id}/images` | `upload_survey_images` | 3.6 |
| `GET /api/surveys/{survey_id}/images` | `list_survey_images` | 3.23 |
| `GET /api/surveys/{survey_id}/images/{image_id}/thumbnail` | `get_image_thumbnail` | 3.23 |
| `GET /api/surveys/{survey_id}/images/{image_id}/file` | `get_image_file` | 3.23 |
| `GET /api/surveys/{survey_id}/images/{image_id}/display` | `get_image_display` | 3.10 |
| `GET /api/surveys/{survey_id}/frames/{frame_key}/index/{index}` | `get_frame_index_preview` | 3.10 |
| `POST /api/surveys/{survey_id}/process` | `trigger_processing` | 3.8 |
| `POST /api/surveys/{survey_id}/mosaic` | `rebuild_mosaic` | 3.8 |
| `POST /api/surveys/{survey_id}/detailed` | `make_detailed_map` | 3.9 |
| `GET /api/surveys/{survey_id}/availability` | `get_survey_availability` | 3.9 |
| `GET /api/surveys/{survey_id}/report` | `get_detailed_map_report` | 3.9 |
| `POST /api/surveys/{survey_id}/crop` | `crop_maps` | 3.10 |
| `GET /api/surveys/{survey_id}/cropped` | `list_cropped_maps` | 3.10 |
| `GET /api/surveys/{survey_id}/cropped.zip` | `download_cropped_maps` | 3.10 |
| `GET /api/surveys/{survey_id}/cropped/{filename}` | `download_cropped_map` | 3.10 |
| `GET /api/surveys/{survey_id}/cropped/{filename}/preview` | `preview_cropped_map` | 3.10 |
| `GET /api/surveys/{survey_id}/job` | `get_latest_job` | 3.19 |
| `GET /api/surveys/{survey_id}/flight-check` | `get_flight_check` | 3.7 |
| `POST /api/surveys/gcp-file/check` | `check_gcp_file` | 3.11 |
| `POST /api/surveys/{survey_id}/gcp-file` | `upload_gcp_file` | 3.11 |
| `DELETE /api/surveys/{survey_id}/gcp-file` | `delete_gcp_file` | 3.11 |
| `GET /api/surveys/{survey_id}/gcp-check` | `get_gcp_check` | 3.11 |
| `GET /api/surveys/{survey_id}/gcps` | `list_ground_control_points` | 3.11 |
| `GET /api/surveys/{survey_id}/field-boundary` | `get_field_boundary` | 3.5 |
| `POST /api/surveys/{survey_id}/assets` | `upload_survey_asset` | 3.18 |
| `GET /api/surveys/{survey_id}/assets` | `list_survey_assets` | 3.15, 3.18 |
| `GET /api/surveys/{survey_id}/assets/{asset_id}/preview` | `get_asset_preview` | 3.14 |
| `GET` and `HEAD /api/surveys/{survey_id}/assets/{asset_id}/files/{file_path}` | `get_asset_file` | 3.18 |
| `DELETE /api/surveys/{survey_id}/assets/{asset_id}` | `delete_survey_asset` | 3.18 |

**`backend/app/routers/analysis.py`**

| Route | Function | Feature |
|---|---|---|
| `GET /api/analysis/{survey_id}` | `get_analysis` | 3.12 |
| `POST /api/analysis/{survey_id}/recompute` | `recompute_analysis` | 3.12 |
| `GET /api/analysis/detectors` | `list_detectors` | 3.13 |
| `POST /api/analysis/{survey_id}/ask` (with `places: true` from the field map) | `ask_assistant` | 3.21 |
| `GET /api/analysis/knowledge` | `list_knowledge` | 3.21 |

**`backend/app/routers/queue.py`** (staff only)

| Route | Function | Feature |
|---|---|---|
| `GET /api/queue` | `get_queue` | 3.19 |
| `POST /api/queue/{job_id}/cancel` | `cancel_job` | 3.19 |

**`backend/app/routers/limits.py`** (admins only)

| Route | Function | Feature |
|---|---|---|
| `GET /api/limits` | `get_limits` | 3.26 |
| `PUT /api/limits` | `set_limits` | 3.26 |

**`backend/app/routers/training.py`** (admins only). `{where}` is `flights` or `orthophotos` (files from a disk).

| Route | Function | Feature |
|---|---|---|
| `GET /api/training/flights` | `list_flights` | 3.27 |
| `GET /api/training/orthophotos` | `list_orthophotos` | 3.27 |
| `POST /api/training/uploads` | `begin_upload` | 3.27 |
| `POST /api/training/uploads/{upload_id}?offset=` | `add_piece` | 3.27 |
| `POST /api/training/uploads/{upload_id}/finish` | `finish_upload` | 3.27 |
| `DELETE /api/training/uploads/{upload_id}` | `cancel_upload` | 3.27 |
| `DELETE /api/training/orthophotos/{source_id}` | `delete_orthophoto` | 3.27 |
| `DELETE /api/training/orthophotos/{source_id}/layers/{layer}` | `delete_layer` | 3.27 |
| `POST /api/training/orthophotos/{source_id}/layers/{layer}` | `make_index` | 3.27 |
| `GET /api/training/{where}/{source_id}` | `get_source` | 3.27 |
| `GET /api/training/{where}/{source_id}/job` | `get_job` | 3.27 |
| `GET /api/training/{where}/{source_id}/line` | `get_line` | 3.27 |
| `GET /api/training/{where}/{source_id}/line/picture` | `get_line_picture` | 3.27 |
| `PUT /api/training/{where}/{source_id}/line` | `set_line` | 3.27 |
| `POST /api/training/{where}/{source_id}/line/file` | `set_line_from_file` | 3.27 |
| `DELETE /api/training/{where}/{source_id}/line` | `forget_line` | 3.27 |
| `POST /api/training/{where}/{source_id}/estimate` | `estimate_images` | 3.27 |
| `POST /api/training/{where}/{source_id}/sets` | `make_set` | 3.27 |
| `GET /api/training/{where}/{source_id}/sets/{name}/download?together=` | `download_set` | 3.27 |
| `GET /api/training/{where}/{source_id}/sets/{name}/images/{file}` | `get_image` | 3.27 |
| `DELETE /api/training/{where}/{source_id}/sets/{name}` | `delete_set` | 3.27 |

**`backend/app/routers/training_labels.py`** (admins only): what is done with the images of one orthophoto, all sets with the same squares together. `{images}` stands for `/api/training/{where}/{source_id}/groups/{group}`.

| Route | Function | Feature |
|---|---|---|
| `GET {images}/jobs/{kind}` | `get_job` | 3.30 |
| `GET {images}/compare?name=&layer=&method=&scale=` | `compare` | 3.28 |
| `POST {images}/enhance` | `enhance` | 3.28 |
| `GET {images}/maps` | `list_maps` | 3.28 |
| `GET {images}/maps/{map_id}/tiles/{zoom}/{column}/{row}` | `get_tile` | 3.28 |
| `GET {images}/maps/{map_id}/web/tilemeta.json` | `get_web_meta` | 3.28 |
| `GET {images}/maps/{map_id}/web/{zoom}/{column}/{row}.webp` | `get_web_tile` | 3.28 |
| `GET {images}/labels` | `get_labels_overview` | 3.29 |
| `GET {images}/labels/images/{name}` | `get_labels` | 3.29 |
| `PUT {images}/labels/images/{name}` | `save_labels` | 3.29 |
| `PUT {images}/labels/classes` | `set_classes` | 3.29 |
| `POST {images}/labels/finish` | `finish` | 3.29 |
| `DELETE {images}/labels/ai` | `drop_ai_labels` | 3.29 |
| `GET {images}/labels/map` | `get_labels_on_map` | 3.29 |
| `POST {images}/labels/import` | `import_labels` | 3.29 |
| `GET {images}/labels/download` | `download_labels` | 3.29 |
| `GET {images}/labels/x-anylabeling` | `get_x_anylabeling` | 3.29 |
| `POST {images}/labels/x-anylabeling` | `open_x_anylabeling` | 3.29 |
| `GET {images}/dataset?set=&val_percent=&boxes=` | `download_dataset` | 3.29 |
| `POST {images}/outline` | `outline` | 3.29 |
| `POST {images}/find` | `find` | 3.29 |
| `POST {images}/label-all` | `label_all` | 3.29 |

**`backend/app/routers/training_models.py`** (admins only)

| Route | Function | Feature |
|---|---|---|
| `GET /api/training/models` | `list_models` | 3.30 |
| `POST /api/training/models/{model_id}/download` | `download_model` | 3.30 |
| `DELETE /api/training/models/{model_id}/download` | `cancel_download` | 3.30 |
| `DELETE /api/training/models/{model_id}` | `delete_model` | 3.30 |
| `GET /api/training/projects` | `list_projects` | 3.30 |
| `GET /api/training/learned` | `list_learned` | 3.30 |
| `GET /api/training/learned/job` | `get_learn_job` | 3.30 |
| `POST /api/training/learned` | `learn` | 3.30 |
| `GET /api/training/learned/{name}/download` | `download_learned` | 3.30 |
| `DELETE /api/training/learned/{name}` | `delete_learned` | 3.30 |
| `POST /api/training/jobs/{job_id}/stop` | `stop_job` | 3.30 |

**`backend/app/routers/health.py`**

| Route | Function | Feature |
|---|---|---|
| `GET /api/health` | `health` | Answers when the backend is running (the mobile app's connection test) |

### 6.2 Backend modules

Core files in `backend/app/`:

| File | What it does |
|---|---|
| `main.py` | Starts the API: adds the routers, marks interrupted jobs, checks whether detailed maps are on. |
| `config.py` | All settings (`AGROTWIN_...`) with their defaults, the data folder paths, and whether there is an NVIDIA GPU. |
| `database.py` | The SQLite connection. Creates the tables, and adds new columns at start (there is no migration tool). |
| `models.py` | The database tables (6.4). |
| `schemas.py` | The shapes of API requests and answers (Pydantic). |
| `auth.py` | Passwords, sessions, roles, who may see which field, and the mobile app's hand-off code. |

Services in `backend/app/services/`:

| File | What it does | Feature |
|---|---|---|
| `account_service.py` | Deletes an account and all its data. | 3.2 |
| `agreement_service.py` | The data agreement and its version. | 3.3 |
| `analysis_service.py` | Crop health: 5 m cells, tiers and spots. | 3.12 |
| `asset_sources.py` | Which source wins when several make the same layer. | 3.14 |
| `band_ortho_service.py` | Band and index maps on the detailed map's cameras, on the GPU. | 3.10 |
| `band_tiles.py` | Training OP: the bands and indices enlarged to the RGB map's pixels, and how far off they lie. | 3.27 |
| `boundary_file_service.py` | The field outline from a flight-plan file (KMZ, KML) or a GeoJSON file. | 3.5, 3.27 |
| `camera_model.py` | Camera lens model, rotations and surface model, on the GPU. | 3.10 |
| `clip_words.py` | Training OP: splits English words as SAM 3 and YOLOE were taught them. | 3.29 |
| `county_service.py` | The US county of a position. | 3.20 |
| `crop_service.py` | Copies of the maps cut along the field outline, for datasets. | 3.10 |
| `detector_service.py` | Where trained detector models plug in. | 3.13 |
| `detectors/ultralytics_runner.py` | Runs a YOLO model over the map. | 3.13 |
| `external_data.py` | Shared background lookups of outside data. | 3.20 |
| `flight_check_service.py` | How the flight was flown. | 3.7 |
| `gcp_correction_service.py` | Moves the detailed map onto the measured points. | 3.11 |
| `gcp_file_service.py` | Reads GCP files. | 3.11 |
| `gcp_service.py` | Finds the checkerboard targets in the map. | 3.11 |
| `geodesy.py` | Earth coordinate conversions for the 3D viewer. | 3.16 |
| `gpu.py` | GPU helpers and AgroTwin's share of the GPU's memory. | 3.8, 3.26 |
| `import_service.py` | Imports processed files. | 3.18 |
| `job_runner.py` | Runs jobs in the background. | 3.19 |
| `limits.py` | How much RAM and GPU memory AgroTwin may use, and how much is in use now. | 3.26 |
| `llm_service.py` | Ask AI answers, from Ollama or the template. | 3.21 |
| `map_places.py` | Ask AI on the field map: the places an answer may point to, and its tags turned into pins. | 3.21 |
| `metadata_service.py` | Reads GPS, time and camera data from the photos. | 3.6 |
| `mosaic_service.py` | The quick map. | 3.8 |
| `multispectral_service.py` | NDVI, NDRE, GNDVI and band calibration. | 3.10 |
| `notify_service.py` | E-mail when a map is ready. | 3.22 |
| `odm_service.py` | The detailed map with OpenDroneMap. | 3.9 |
| `ollama.py` | Talks to Ollama: which models it has, fetching one, questions about a picture. | 3.29, 3.30 |
| `orthomosaic_service.py` | Map bounds and preview pictures. | 3.14 |
| `pointcloud_service.py` | Point clouds to 3D Tiles. | 3.16 |
| `processing_service.py` | Job states, steps and the processing pipelines. | 3.8, 3.9, 3.19 |
| `progress.py` | Live progress inside a step; jobs wait there while memory is over the limit. | 3.19, 3.26 |
| `queue_service.py` | Place in line, detailed-map hours, the staff queue view. | 3.19 |
| `rag_service.py` | Searches the farming notes. | 3.21 |
| `results_service.py` | Names each flight's results folder and says where its maps are. | 6.6 |
| `satellite_service.py` | Sentinel-2 greenness over the season. | 3.20 |
| `soil_service.py` | The USDA soil under the field. | 3.20 |
| `storage_service.py` | Files on disk: safe writes, paths, thumbnails. `move` renames, and on Windows tries again while another program holds the file. | 3.6, 3.23 |
| `survey_service.py` | Photos into flights, the outline from the photos, deleting a flight's files. | 3.5, 3.6 |
| `tile_service.py` | Map tiles. | 3.14 |
| `training_ai.py` | Training OP: the outline of a plant somebody clicked on, and looking for more plants in all images. | 3.29 |
| `training_enhance.py` | Training OP: makes the images larger and clearer, and puts them together to one map. | 3.28 |
| `training_jobs.py` | Training OP: its jobs in memory, one after the other; a flight's map goes first. | 3.30 |
| `training_labels.py` | Training OP: the labels of the images, as JSON, YOLO and COCO; datasets; labels from other programs. | 3.29 |
| `training_learn.py` | Training OP: trains a YOLO model on the labels, in a process of its own. | 3.30 |
| `training_line.py` | Training OP: the field line the images are cut inside, and choosing another one. | 3.27 |
| `training_map.py` | Training OP: the orthophoto and the enhanced maps as tiles, drawn when somebody looks. | 3.28 |
| `training_models.py` | Training OP: the AI models that can be downloaded, and checking their files. | 3.30 |
| `training_orthophotos.py` | Training OP: orthophotos added from a disk, their indices, and the jobs that cut them. | 3.27 |
| `training_pulse.py` | Training OP: the network of LocalSR (by Hermes Reisner, MIT licence). | 3.28 |
| `training_sam3.py` | Training OP: runs SAM 3, which outlines what a few words name. | 3.29 |
| `training_service.py` | Training OP: cuts an orthophoto into square images for labelling. | 3.27 |
| `training_typed.py` | Training OP: looks for what somebody typed, such as "find weeds". | 3.29 |
| `training_upscale.py` | Training OP: makes one image 2 or 4 times larger, with an AI or without. | 3.28 |
| `training_xany.py` | Training OP: opens the images and labels in X-AnyLabeling. | 3.29 |
| `vision_service.py` | Greenness of RGB photos. | 3.12 |
| `weather_service.py` | Flight weather and spray weather. | 3.20 |
| `weed_service.py` | Crop rows, canopy and weed candidates. | 3.13 |
| `zip_stream.py` | One ZIP of several files, made while it is sent. | 3.10, 3.27 |

### 6.3 Backend scripts

Run them from `backend/` with the backend's Python, as modules, for example `python -m scripts.build_tiles --survey <id>`.

| Script | What it does | How it runs |
|---|---|---|
| `build_band_orthos.py` | Band maps on the detailed map, then their tiles and the analysis. | By hand (the detailed-map job does the same by itself) |
| `build_dense.py` | GPU multi-view stereo: dense point cloud, surface model, mesh. | By hand |
| `build_splats.py` | The whole splat model run. | By hand |
| `build_tiles.py` | Map tiles for a flight. | By hand |
| `create_user.py` | Makes an account or sets a new password. | `setup.sh`, `setup.ps1`, or by hand |
| `detect_gcps.py` | Finds the targets, redraws the outline and checks the band maps. | By hand |
| `fetch_counties.py` | Downloads the US county boundaries once. | By hand |
| `gsplat_train.py` | Trains the splat model. | Called by `build_splats.py` |
| `import_odm.py` | Imports an OpenDroneMap run made elsewhere. | By hand |
| `ingest_40ft_rgb.py` | One-off import of one RGB-only flight. | By hand, once |
| `odm_ready.py` | Gets detailed maps ready on this machine. | `setup.sh`, `setup.ps1` |
| `relocate_paths.py` | Fixes stored file paths after a move. | `run.sh`, `run.ps1`, `setup.sh`, `setup.ps1` |
| `seed_from_real_data.py` | Fills the database from DJI flights on disk. | By hand |
| `tile_mesh.py` | The 3D model to 3D Tiles. | Called by the detailed-map job |
| `tile_points.py` | The point cloud to 3D Tiles. | Called by the detailed-map job |
| `tile_splats_spz.py` | The splat model to compressed 3D Tiles. | Called by `build_splats.py` |

### 6.4 Database tables

The database is the SQLite file `data/agrotwin.db`. Tables are defined in `backend/app/models.py`.

| Table | Class | Holds | Feature |
|---|---|---|---|
| `users` | `User` | Accounts and roles | 3.1, 3.2 |
| `user_sessions` | `UserSession` | Sign-ins | 3.1 |
| `farms` | `Farm` | A farmer's farm | 3.4 |
| `fields` | `Field` | Fields, outlines, and the soil and satellite records | 3.4, 3.5, 3.20 |
| `surveys` | `Survey` | Flights, and the weather during each flight | 3.6, 3.20 |
| `survey_images` | `SurveyImage` | Each photo, with its GPS, time, camera data and crop measurement | 3.6, 3.12 |
| `survey_assets` | `SurveyAsset` | Each map, tile set, 3D model or imported file of a flight | 3.8 to 3.18 |
| `ground_control_points` | `GroundControlPoint` | Targets found in the map | 3.11 |
| `processing_jobs` | `ProcessingJob` | Processing runs and their steps | 3.19 |
| `analysis_results` | `AnalysisResult` | Crop-health results | 3.12 |
| `detection_zones` | `DetectionZone` | Spots to check and weed candidates | 3.12, 3.13 |

### 6.5 Settings

Every setting in `backend/app/config.py` can be set with an environment variable: `AGROTWIN_` plus the setting's name in capitals. For example, `odm_hours` is `AGROTWIN_ODM_HOURS`. On the university server they go in the settings file (`deploy/agrotwin.env.example`).

| Group | Settings | Feature |
|---|---|---|
| Data folder | `AGROTWIN_DATA_DIR` moves everything; `AGROTWIN_DATABASE_URL`; the folder settings (`..._DIR`) | 6.6 |
| Sign-in | `AGROTWIN_SESSION_DAYS` (60), `AGROTWIN_SESSION_COOKIE`, `AGROTWIN_COOKIE_SECURE`, `AGROTWIN_CORS_ORIGINS` | 3.1 |
| Data agreement | `AGROTWIN_AGREEMENT_FILE` | 3.3 |
| Detailed map | `AGROTWIN_ODM_ENABLED`, `AGROTWIN_ODM_IMAGE`, `AGROTWIN_ODM_GPUS`, `AGROTWIN_ODM_MIN_PHOTOS`, `AGROTWIN_ODM_TIMEOUT_HOURS`, `AGROTWIN_ODM_WORKERS`, `AGROTWIN_ODM_HOURS`, `AGROTWIN_ODM_BUILD_3D`, `AGROTWIN_ODM_REPORT` | 3.9, 3.19 |
| Cropped copies of the maps | `AGROTWIN_CROP_MAPS` | 3.10 |
| RAM and GPU limits | `AGROTWIN_MAX_RAM_PERCENT` (90), `AGROTWIN_MAX_GPU_PERCENT` (90), from 30 to 95. The values saved on the Settings page win. | 3.26 |
| Flight check | `AGROTWIN_FLIGHT_...` | 3.7 |
| Outside data | `AGROTWIN_EXTERNAL_DATA`, `AGROTWIN_WEATHER_ROUND_DEG`, `AGROTWIN_OPEN_METEO_API_KEY`, `AGROTWIN_SOIL_DATA_URL`, `AGROTWIN_STAC_URL`, `AGROTWIN_SATELLITE_MAX_CLOUD`, `AGROTWIN_COUNTIES_FILE`, `AGROTWIN_SPRAY_...` | 3.20 |
| Ask AI | `AGROTWIN_OLLAMA_BASE_URL`, `AGROTWIN_OLLAMA_MODEL`, `AGROTWIN_OLLAMA_TIMEOUT_S` | 3.21 |
| E-mail | `AGROTWIN_SMTP_...`, `AGROTWIN_PUBLIC_URL` | 3.22 |

The web app reads a few of its own:

| Variable | What it does | File |
|---|---|---|
| `AGROTWIN_API_URL` | Where the backend is (default `http://127.0.0.1:8000`) | `frontend/next.config.ts`, `frontend/lib/server/fieldFiles.ts` |
| `AGROTWIN_DATA_DIR`, `AGROTWIN_FIELD_FILES_DIR` | Where the map files are | `frontend/lib/server/fieldFiles.ts` |
| `AGROTWIN_DEV_ORIGINS` | Extra addresses allowed in development | `frontend/next.config.ts` |
| `NEXT_PUBLIC_BASEMAP` | Which base map the viewer uses | `frontend/lib/basemap.ts` |

### 6.6 The data folder

By default this is `data/` in the project folder. `AGROTWIN_DATA_DIR` moves it.

```text
data/
  agrotwin.db                      the database
  limits.json                      the RAM and GPU limits saved on the Settings page (3.26)
  results/<date>_<user>_<number>_<flight name>/
                                   a flight's maps: *_quick.tif, *_odm.tif, band maps, odm_report.pdf
    Cropped_Detailed/, Cropped_Quick/   copies cut along the field outline (3.10)
    Training/<orthophoto>_RGB/, <orthophoto>_TIF/, <orthophoto>_NIR/, <orthophoto>_NIR_TIF/, ...
                                   square images for labelling, tiles.csv, dataset.json (3.27)
    Training/boundary.geojson      the field line chosen for them, when it is not the flight's own
    Training/<orthophoto>_RGB_LocalSR_x2/   the enhanced images, and stitched.tif: all of them in one map (3.28)
    Training/<orthophoto>_Labels/  the labels: json/, yolo/, coco.json, classes.txt (3.29)
  surveys/<survey id>/
    rgb/                           uploaded photos
    outputs/                       maps of flights made before results/ existed
    odm/                           the OpenDroneMap project of the detailed map
    imports/<asset id>/            imported files
  training/<name>/                 an orthophoto added from a disk (<name>.tif), its bands and indices
                                   (<name>_NIR.tif, ...), boundary.geojson (the field line), and the images cut
                                   from them, enhanced images and labels (3.27 to 3.29)
  field-files/
    tiles/<survey id>/<layer>/     map tiles
    models/<survey id>/            3D model and point cloud
    splats/<survey id>/            splat models
  cache/                           thumbnails, previews and reduced maps (made again when needed)
  models/                          trained detector models (none by default)
    training/                      Training OP: the downloaded AI models, and <name>/ for each one trained here (3.30)
  reference/us_counties.json.gz    US county boundaries
  splats/<survey id>/              splat training work files
```

**Results folders** look like `2026-06-03_rahman_001_100ft`: the day of the flight, who added it, a number counted per user and day, and the flight's name. The folder is made when the flight's first job starts (`results_service.ensure_folder`) and keeps its name afterwards, also when the flight is renamed. Flights that already had maps in `surveys/<survey id>/outputs/` keep them there.

Photos from DJI mission folders on a drive are registered where they are, not copied. `AGROTWIN_RAW_DATA_ROOT` points to those folders.

### 6.7 Tests

**Backend.** Each file in `backend/tests/` runs on its own. From `backend/`, with the backend's Python: `python -m tests.test_auth`.

| Test file | What it checks | Feature |
|---|---|---|
| `test_account.py` | Data agreement; deleting your own account; an admin deleting an account | 3.2, 3.3 |
| `test_auth.py` | Passwords, sessions, wrong-password limit, who sees what | 3.1, 3.2 |
| `test_band_ortho.py` | Band map geometry and brightness | 3.10 |
| `test_boundary_file.py` | Reading flight-plan files and GeoJSON outlines | 3.5, 3.27 |
| `test_camera_model.py` | GPU camera geometry | 3.10 |
| `test_db_locks.py` | Long jobs do not block other users | 3.8, 3.12, 3.19 |
| `test_flight_check.py` | The flight check | 3.7 |
| `test_crop_service.py` | The cropped copies: pixels, outline, jobs, pictures, ZIP, API; the full maps stay as they were | 3.10 |
| `test_gcp_file.py` | Reading GCP files; moving a map onto the points | 3.11 |
| `test_gcp_service.py` | Finding targets; the outline that takes them in | 3.5, 3.11 |
| `test_gpu.py` | Loading the GPU's libraries doesn't change how the processor calculates | 3.26 |
| `test_limits.py` | The RAM and GPU limits: saved and default values, reading the memory (also in Slurm jobs), the GPU share, the quick map's size, jobs waiting for memory, who may change them | 3.26 |
| `test_mosaic_service.py` | Quick map geometry | 3.8 |
| `test_odm_service.py` | The detailed-map job, without running Docker; its memory limit and out-of-memory messages | 3.9, 3.26 |
| `test_outside_data.py` | Weather, spray weather, soil, satellite and county, with recorded answers | 3.20 |
| `test_progress.py` | The progress bar's numbers | 3.19 |
| `test_queue.py` | Detailed-map hours, place in line, the staff view, cancelling | 3.19 |
| `test_quick_tiles.py` | Keeping the quick map's tiles beside the detailed map | 3.14 |
| `test_map_places.py` | Ask AI on the field map: the places, the ones a question asks for, tags to pins, the model's prompt, who may ask | 3.21 |
| `test_rag_service.py` | Searching the farming notes | 3.21 |
| `test_results_folder.py` | The results folders' names and numbers; the detailed map's PDF report | 3.9, 6.6 |
| `test_storage_paths.py` | Stored paths after the project moves | 4.4 |
| `test_tile_splats_spz.py` | The splat file writer | 3.17 |
| `test_training_ai.py` | Training OP: the outline from a click, looking for more plants, runs over all images, models that know other images; with stand-ins for the networks | 3.29 |
| `test_training_bands.py` | Training OP: the bands and indices on the same squares as the RGB map, on a made-up field with plants at known places; enlarging, one decision for all maps, maps cut or added later, a map that lies off, grey pictures | 3.27 |
| `test_training_enhance.py` | Training OP: the enhanced images and their map lie where the photo does, without lines between them; comparing, stopping, tiles, maps without coordinates | 3.28 |
| `test_training_jobs.py` | Training OP: jobs in line, stopping them, errors, a flight's map goes first and finds the GPU free, what a job uses can't be deleted | 3.30 |
| `test_training_labels.py` | Training OP: labels fit every map; YOLO, COCO and JSON say the same; two people at once; the dataset's split; labels from other programs | 3.29 |
| `test_training_learn.py` | Training OP: what a model learns from, the test images, the process and its end, going on after a flight's map; with a stand-in for the training | 3.30 |
| `test_training_line.py` | Training OP: the field line of a flight and of an orthophoto from a disk, with the same images from both; drawing it, files, a field's line, what is refused; indices made from added bands | 3.27 |
| `test_training_models.py` | Training OP: downloading the model files from a web server on this computer: broken connections, wrong files, stopping, files copied by hand | 3.30 |
| `test_training_networks.py` | Training OP with the real AI models, where their files are on the computer (1 to 2 minutes, GPU); what is missing is left out, nothing is downloaded. `AGROTWIN_TEST_MODELS` names another folder with the files. | 3.28 to 3.30 |
| `test_training_routes.py` | Training OP: every address is for admins only; labels, ZIPs, jobs, maps and models over the web | 3.28 to 3.30 |
| `test_training_service.py` | Training OP: every part of the map gets into an image, positions, edges, the outline, empty images, layers, the JPG and TIFF folders and their names, labels kept, the ZIP, orthophotos from a disk, who may use it | 3.27 |
| `test_weed_service.py` | Rows, canopy and weed candidates | 3.13 |

`training_field.py` is not a test: it makes the small field with weeds that the tests of 3.28 to 3.30 use.

**Mobile app.** Jest tests in `mobile/tests/`. Run `npm test` in `mobile/`.

**Web app.** There are no automatic tests. The browser checks in `frontend/scripts/` are run by hand, and `npm run lint` checks the code style.

### 6.8 Web pages

| Address | File | What it shows | Who |
|---|---|---|---|
| `/` | `frontend/app/page.tsx` | The landing page, or the dashboard when signed in | Everyone |
| `/welcome` | `frontend/app/welcome/page.tsx` | The landing page | Everyone |
| `/login` | `frontend/app/login/page.tsx` | Sign in | Everyone |
| `/agreement` | `frontend/app/agreement/page.tsx` | The data agreement | Signed in |
| `/dashboard` | `frontend/app/dashboard/page.tsx` | Fields, spots to check, recent flights | Signed in |
| `/fields` | `frontend/app/fields/page.tsx` | All fields | Signed in |
| `/fields/<id>` | `frontend/app/fields/[id]/page.tsx` | One field | Signed in |
| `/fields/<id>/digital-twin` | `frontend/app/fields/[id]/digital-twin/page.tsx` | The 3D viewer | Signed in |
| `/surveys` | `frontend/app/surveys/page.tsx` | All flights | Signed in |
| `/surveys/<id>` | `frontend/app/surveys/[id]/page.tsx` | One flight | Signed in |
| `/upload` | `frontend/app/upload/page.tsx` | Upload a flight | Signed in |
| `/analysis` | `frontend/app/analysis/page.tsx` | Crop health of all fields | Signed in |
| `/ask-ai` | `frontend/app/ask-ai/page.tsx` | Ask AI | Signed in |
| `/flight-guide` | `frontend/app/flight-guide/page.tsx` | How to fly | Signed in |
| `/settings` | `frontend/app/settings/page.tsx` | Account and installation settings; the RAM and GPU limits (admins) | Signed in |
| `/queue` | `frontend/app/queue/page.tsx` | The processing queue | Staff |
| `/training` | `frontend/app/training/page.tsx` | Training OP, Cut images: orthophotos cut into images for labelling | Admins |
| `/training/enhance` | `frontend/app/training/enhance/page.tsx` | Training OP, Enhance: images made larger and clearer | Admins |
| `/training/map` | `frontend/app/training/map/page.tsx` | Training OP, Map: the enhanced map beside the orthophoto, with the labels | Admins |
| `/training/annotate` | `frontend/app/training/annotate/page.tsx` | Training OP, Annotate: outlining the weeds, by hand and with AI | Admins |
| `/training/learn` | `frontend/app/training/learn/page.tsx` | Training OP, Train a model | Admins |
| `/training/models` | `frontend/app/training/models/page.tsx` | Training OP, AI models: what is on this computer, and downloading | Admins |
| `/users` | `frontend/app/users/page.tsx` | Accounts | Admins |

File routes (not pages): `/tiles/...`, `/models/...` and `/splats/...` (`frontend/app/tiles/[...path]/route.ts` and the two like it), and `/auth/handoff` (`frontend/app/auth/handoff/route.ts`).

### 6.9 Mobile screens

| Screen | File | Feature |
|---|---|---|
| Start (decides where to go) | `mobile/app/index.tsx` | 3.1 |
| Sign in | `mobile/app/login.tsx` | 3.1 |
| Data agreement | `mobile/app/agreement.tsx` | 3.3 |
| Home tab | `mobile/app/(tabs)/index.tsx` | 3.24 |
| Fields tab | `mobile/app/(tabs)/fields.tsx` | 3.4 |
| Flights tab | `mobile/app/(tabs)/surveys.tsx` | 3.23 |
| Profile tab | `mobile/app/(tabs)/profile.tsx` | 3.24 |
| One field | `mobile/app/field/[id].tsx` | 3.4 |
| One flight | `mobile/app/survey/[id].tsx` | 3.23 |
| Crop health of a flight | `mobile/app/analysis/[surveyId].tsx` | 3.12 |
| Photos | `mobile/app/gallery/[surveyId].tsx` | 3.23 |
| Field map | `mobile/app/map/[surveyId].tsx` | 3.15 |
| Digital twin | `mobile/app/twin/[surveyId].tsx` | 3.15 |
| Processing progress | `mobile/app/processing/[surveyId].tsx` | 3.19 |
| Upload | `mobile/app/upload/index.tsx` | 3.6 |
| Ask AI | `mobile/app/ai/chat.tsx` | 3.21 |
| Settings | `mobile/app/settings/index.tsx` | 3.24 |
| How to fly | `mobile/app/flight-guide.tsx` | 3.7 |
| Delete account | `mobile/app/delete-account.tsx` | 3.2 |
| Page not found | `mobile/app/+not-found.tsx` | |

### 6.10 Other folders and files

| Folder or file | What it holds |
|---|---|
| `docs/` | Developer notes (`DEV_NOTES.md`), status reports, a technical audit, and this document |
| `manual/` | Older manuals: project structure, command and chat history, model commands |
| `linux/` | The Linux setup guide and its history |
| `fixing/` | Notes on fixes and the WebODM workflow |
| `cordinate/` | GPS readings of the ground targets taken in the field (`gcp_readings.csv` and photos of the GPS screen) |
| `README.md` | Project overview and quick start |
| `DESIGN.md` | Visual design rules |
| `MOBILE_INTEGRATION_PLAN.md` | The plan for the mobile app |
| `EXTERNAL_HDD_README.md` | Notes for the copy on the external drive |
| `*.zip` | Archived copies: the manual, the mobile design hand-off and the landing page |

---

## 7. Keeping this document up to date

When a feature is added or changed, update its section in part 3 and the lists in part 6. When one of the main flows changes, update its diagram in [SEQUENCE_DIAGRAMS.md](SEQUENCE_DIAGRAMS.md) too. These commands help check the lists against the code, from the project folder:

- API routes: `grep -n "@router\." backend/app/routers/*.py`
- Web API calls: `grep -n "^  [a-zA-Z]*: (" frontend/lib/api.ts`
- Web pages: `git ls-files "frontend/app/*page.tsx"`
- Mobile screens: `git ls-files "mobile/app/*.tsx"`
- Tables: `grep -n "__tablename__" backend/app/models.py`
- Settings: `grep -nE "^    [a-z_]+: " backend/app/config.py`
