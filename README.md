# AgroTwin

Your Field. Your Digital Twin. Your Insights.

A local-first agricultural digital twin: drone survey frames (DJI Mavic 3
Multispectral) in, an interactive 2D/3D twin of the field out — orthomosaic,
vegetation indices, measured crop-health zones, terrain, Gaussian splats and
a farmer-friendly assistant — all on one laptop, no cloud.

```
frontend/   Next.js 16 (App Router) + TypeScript + Tailwind v4 + shadcn/ui + CesiumJS
mobile/     Expo (React Native) farmer app — same FastAPI backend, Cesium twin via WebView
backend/    FastAPI + SQLAlchemy (SQLite) + rasterio / shapely / numpy / OpenCV / PyTorch
data/       local storage: uploads, quick-mosaic outputs, manual imports, caches, splat workspaces
docs/       PHASE_STATUS.md (what is real, what is not), DEV_NOTES.md (environment quirks)
scripts/    (in backend/scripts) photogrammetry, splat training, tiling, ingestion
```

## Run it

Windows, from this folder:

```powershell
npm start          # backend + frontend (dev servers); Ctrl-C stops both
npm run start:lan  # same, reachable from phones on the LAN (mobile app)
npm run stop       # stops them, even if started from another window
```

`npm start` says so and exits if AgroTwin is already running. These call
`run.ps1`, which also runs directly: `.\run.ps1 dev`, or `.\run.ps1` for a
production build served once built.

Linux, from a plain terminal (no desktop needed):

```bash
./run.sh           # or ./run.sh dev
```

The first start runs `./setup.sh` by itself. It installs what is missing (with
sudo on Ubuntu / Debian and their derivatives): system packages, the NVIDIA
driver, Python 3.12 and Node.js LTS when the system has none that fit, the CUDA
PyTorch build that suits the GPU, the CUDA Toolkit, Docker with the NVIDIA
Container Toolkit, and the OpenDroneMap image. It then asks for the first admin
account, and whether AgroTwin should run in the background and start at boot
(systemd). Details and options: [linux/README.md](linux/README.md).

Open http://localhost:3000, or from another computer the address `run.sh`
prints (API docs at http://localhost:8000/docs). Both
launchers keep temp files, package caches and logs inside this folder
(`.cache/`, `logs/`).

Backend Python: the launchers use the first Python whose torch sees a CUDA
GPU — `AGROTWIN_PYTHON` if set, then `backend/.venv-gpu`, `~/.venvs/agrotwin`
(the Linux CUDA venv when the drive's own venvs are Windows builds), then
`backend/.venv` — and say so loudly if processing would fall back to the CPU.
Dependencies: `backend/requirements.txt` (+ `requirements-gpu.txt`), `frontend/package.json`.

**On the university server** (https, sign-in, automatic detailed maps, the
offline assistant, nightly backups): follow [deploy/README.md](deploy/README.md).

## Detailed maps

Every upload first gets a **quick map** (minutes): each photo placed by its
GPS position, good enough to read the crop's health, but up to a few metres
off. Where Docker can hand the NVIDIA GPU to a container (checked when the API
starts, and every few minutes while it cannot; the reason shows on the
**Queue** page), or with `AGROTWIN_ODM_ENABLED=true`, the server then makes the
**detailed map** by itself (`AGROTWIN_ODM_ENABLED=false` keeps it off):
OpenDroneMap rebuilds the field in 3D from all the photos
in Docker (hours on CPU, less with `opendronemap/odm:gpu`), and its
orthophoto, elevation model, 3D model, the crop-health bands aligned on its
cameras, any ground targets and a fresh crop-health check replace the quick
ones. A second worker runs these one at a time (`AGROTWIN_ODM_WORKERS` for
more on a big server), so they never hold up anyone's quick map;
`AGROTWIN_ODM_HOURS=20-6` starts them only between 8 pm and 6 am (one that is
running carries on). An interrupted run resumes after a restart. Staff can
start one by hand (a flight's **Detailed Map** button); without Docker the
quick map is the result. Optional e-mail when a map is ready: `AGROTWIN_SMTP_*`.

A waiting job shows the farmer its place in line and about how long until it
starts (estimated from how long recent jobs took per photo). Staff see every
job running, waiting and recently finished on the **Queue** page, and can take
a waiting one out of the line (`queue_service`).

## Ground control points (optional)

With the photos (upload page, "Add ground control points") or later on the
flight's page, a farmer can add the surveyed positions of the checkerboard
targets they laid out: a CSV from their GPS (latitude/longitude, or
easting/northing in UTM / State Plane with its EPSG code; feet are converted)
or OpenDroneMap's `gcp_list.txt`. AgroTwin pairs each point with the target
it finds in the detailed map by itself (`gcp_file_service`,
`gcp_correction_service`):

- **Measured with RTK** (ticked): the detailed map — orthophoto, elevation,
  band and index maps — is moved onto the points (a shift, plus a small turn
  and stretch when they are spread out), by rewriting the maps'
  georeferencing, not their pixels. The original is kept, so replacing or
  removing the file restores it; points that disagree are left out and
  shown, and an implausible fit is refused. An RTK `gcp_list.txt` (targets
  already marked in the photos) is also given to OpenDroneMap itself.
- **Handheld GPS** (unticked): the points are only compared and shown —
  they are less accurate than the map.

The flight page lists every point with its target and the distance before
(and after) lining up. A file whose points are kilometres from the photos is
refused with a hint (wrong coordinate system, latitude/longitude swapped).

## Field outline from the flight plan (optional)

On the field's page — or with the photos, on the upload page — a farmer can
add the mapping mission's flight plan: the KMZ that DJI Pilot 2 saves (its
`wpmz/template.kml` holds the area drawn for the mission), or a KML/KMZ
outline from Google Earth or farm software (`boundary_file_service`). It
becomes the field's exact outline, used for every acre figure and health
share, instead of the outline estimated around the photo positions; flights
already analysed are checked again on it, and processing never redraws it.
A waypoint route, a file far from where the photos were taken, or
coordinates that are not latitude/longitude are refused with the reason.
"Use the photo outline" goes back.

## Flight check

After an upload, the flight's page shows how it was flown, measured from the
photos' own data (`flight_check_service`): the height and the ground detail
it gives, the camera angle, the front and side overlap (from the spacing of
the photos and their footprints), the sun's height, GPS/RTK, the crop-health
bands, the days the photos are from and — with a flight-plan outline — how
much of the field they cover. What falls short of the flight guide is
flagged as advice for the next flight; processing goes ahead either way. The
limits are `AGROTWIN_FLIGHT_*` (`app/config.py`).

## Weather, soil and satellite (outside data)

AgroTwin looks up a few free public sources for each field and flight, in the
background, once — an upload or a page never waits on them, and without the
internet they are simply missing (`external_data`):

- **Weather** (Open-Meteo, `weather_service`): the wind, gusts, cloud, rain
  and temperature during each flight become a line of the flight check; the
  field page shows the **spray weather** for the next two days, hour by hour
  (wind 3–10 mph, gusts under 15, no rain for 4 hours, under 85 °F, daylight —
  `AGROTWIN_SPRAY_*`), as a guide: the product label decides. Positions sent
  for weather are rounded to about 5 km. Open-Meteo's free API is for
  non-commercial use (research is fine; CC BY 4.0); set
  `AGROTWIN_OPEN_METEO_API_KEY` for their paid one.
- **County** (`county_service`): each field's US county from the Census
  Bureau's boundaries kept on the server — run `python -m
  scripts.fetch_counties` once; no outside service is asked after that.
- **Soil** (USDA soil survey, SSURGO via Soil Data Access, `soil_service`):
  the soils under the field with their share, drainage, texture, organic
  matter and pH, drawn as a map with the latest flight's spots on top, and how
  many spots lie on each soil — where they lie, never why. US fields only.
- **Satellite** (Copernicus Sentinel-2 through Element 84's Earth Search,
  `satellite_service`): the field's average NDVI on every clear pass of the
  season (every few days), with the drone flights marked — the crop's trend
  between flights. 10 m pixels: not weeds or single plants. No account needed.

Soil and satellite are sent only a box a little larger than the field; no
names or outlines leave the server. `AGROTWIN_EXTERNAL_DATA=false` switches
all of it off.

## Accounts and sign-in

Everyone signs in. Three roles:

| Role | Sees | Can also |
|---|---|---|
| **Farmer** | only the fields of their own farm | upload flights, rename their fields, change their password |
| **Operator** | every farm | give a field to a farmer, rebuild mosaics, recompute analyses, import processed data, manage the processing queue |
| **Admin** | every farm | everything an operator can, plus create / switch off / delete accounts and set new passwords (Users page), set the RAM and GPU limits (Settings) and make training images (Training OP) |

On a new server, create the first admin once, from `backend/` (the password
is asked for):

```bash
python -m scripts.create_user --email you@university.edu --name "Your Name" --role admin
```

Then sign in and add the farmers on the **Users** page; each gets a
temporary password to change under Settings. Fields made before accounts
existed belong to nobody (only staff see them): open the field and choose
its farmer, or create that farmer with `--assign-unowned`.

Sessions last 60 days (`AGROTWIN_SESSION_DAYS`). Behind https, set
`AGROTWIN_COOKIE_SECURE=true` so the sign-in cookie is never sent in clear.
The mobile app (`mobile/`) signs in with the same accounts: it sends its
session as a Bearer token, and hands it to the web map it embeds with a
one-time code (`POST /api/auth/handoff` → `/auth/handoff?code=…`).

**Data agreement.** With the agreement's text in a file on the server
(plain text or simple Markdown) and `AGROTWIN_AGREEMENT_FILE` set to it, every
farmer reads and accepts it at sign-in — on the website and in the app —
before seeing or sending any field data, and again whenever the file
changes (its version is a hash of the text). The Users page shows who has
agreed to the current version. Without the file nothing is asked; staff are
never asked.

**Deleting an account.** Anyone can delete their own account with all its
data (Settings → Delete my account, or Profile in the app: their password
and DELETE typed); an admin can delete another account from the Users page
(its email typed). This removes the farms, fields, flight plans and every
flight's uploaded photos, maps, tiles, 3D models and results
(`account_service`); photos registered in place on a drive are not touched.
It is refused while a map is being made for one of the flights, and for the
last admin. Switching an account off instead keeps everything.

## What you can do

1. **Upload a flight** (`/upload`): create a field + survey, select the
   DJI JPG/TIF files of a flight. They upload in batches (resumable), then the
   backend worker computes the field boundary, builds a georeferenced quick
   mosaic + tile pyramid and analyses vegetation. The survey page shows the
   live step-by-step progress and any failure with a retry button.
2. **Browse frames** (`/surveys/<id>`): thumbnails, full-size viewer with
   zoom/pan/fullscreen, EXIF/XMP metadata (GPS, RTK fix quality, AGL, gimbal),
   per-frame NDVI/NDRE/GNDVI previews when the multispectral bands exist.
3. **Import processed data** (same page): GeoTIFF orthomosaic / NDVI / NDRE /
   GNDVI / DSM, GeoJSON boundaries or zones, Cesium 3D Tiles (.zip) models,
   LAS/LAZ point clouds. Only georeferenced files are accepted; the error
   message says what to export instead.
4. **Digital Twin** (`/fields/<id>/digital-twin`): Field Map (2D drapes),
   3D Twin (terrain / reality mesh / imported 3D Tiles / point cloud) and
   Photorealistic (Gaussian splats) modes; simple layer names by default,
   Advanced View for NDVI/NDRE/GNDVI, elevation, point cloud, coordinates.
   With an imported OpenDroneMap run it also has the four multispectral band
   orthophotos (Green, Red, Red Edge, NIR), a false-colour (NIR·R·G) layer and
   an alignment check (NIR band over the photo) to see that they line up, and
   the ground control targets, which the field boundary is drawn around: the
   40–60 cm GCPs ("GCP N", …) and the small ~17 cm markers ("M1", "M2", …,
   labelled once you zoom in).
   Click a zone for type, severity, confidence and a safe recommended action.
   It opens on the whole globe, which turns to the field and flies down to it
   (a click skips ahead; a `?cam=` link opens straight at its view).
   Click or tap a GCP or marker for its coordinates (latitude/longitude,
   degrees-minutes-seconds, elevation) with a copy button — on a phone there
   is no cursor readout.
5. **Ask AI** (`/ask-ai`): questions answered from the survey's measured
   numbers — through a local Ollama model when one is running, otherwise by a
   template responder. The answer says which. The field map has its own
   **Ask AI** button (above the zoom buttons): the places an answer talks
   about — problem spots, weed candidates, ground targets, parts of the field —
   get numbered pins, and tapping a number flies the map there.
6. **Training OP** (`/training`, admins): from an orthophoto to labelled images
   and a trained model, such as a weed detector. It has six pages, in the order
   of the work. The orthophoto itself is never changed.
   - **Cut images** (`/training`): square images (JPG, PNG or TIFF) of a
     flight's map, or of a TIFF from your own disk. Both have the same options.
     Choose the size, the overlap, and the inside of the field line or the whole
     map; empty images are left out. The field line is a flight's own, or for a
     file from your disk that of the AgroTwin field on the same ground. **Show or
     change it** lays it on the map: drag its corners, draw a new one, take
     another field's, or read a KML, KMZ or GeoJSON file. It counts for these
     images only: the field's outline, its acres and its crop health stay as they
     are. Add the bands together with the RGB file from your disk, and AgroTwin
     makes NDVI, NDRE and GNDVI from them, as it does for a flight.
     The bands (Green, Red, Red Edge, NIR) and the vegetation indices are cut on
     the same squares as the RGB map. Their maps have larger pixels, so they are
     first enlarged to the RGB map's pixels; an index made from the RGB map alone
     has those already. All maps then give the same number of images, with the
     same names, the same size and the same ground: a label drawn on an RGB image
     fits the same image of every other map. A table on the page checks this.
     Each map gets two folders: `<orthophoto>_RGB` (JPG) and `<orthophoto>_TIF`,
     `<orthophoto>_NIR` and `<orthophoto>_NIR_TIF`, and so on. They download as
     one ZIP or one by one, with a table of where every image lies on the map.
   - **Enhance** (`/training/enhance`): makes the cut images 2 or 4 times larger
     and clearer with an open-source AI on this computer (LocalSR, or
     Real-ESRGAN for photos), or larger in the normal way. Compare them on a few
     images first. Choose the maps: the photos, the bands, the indices, or all of
     them, so that they fit each other and the labels as before. The larger
     images are sets of their own, and are put together again to one map of each
     kind. Bands and indices are measurements, and stay what was measured: the
     small pixels made of one pixel have exactly its value as their average. For
     calculations, take them also as TIFF with the values.
   - **Map** (`/training/map`): an enhanced map beside the one it was made from,
     with a line to drag between them, the squares of the images and all labels.
     A flight's enhanced maps are also layers of its Digital Twin.
   - **Annotate** (`/training/annotate`): outline the weeds in every image, with
     polygons or boxes: click the corners, draw freehand, or click on a plant and
     take the outline that is proposed. The list of classes can be changed at any
     time. The labels are kept once for all maps, as JSON (the form of
     X-AnyLabeling), YOLO TXT and COCO JSON. They download alone, or with the
     images as a dataset that is split for training and testing. Labels made in
     X-AnyLabeling, LabelMe, YOLO or COCO can be added. The AI can look for more
     plants like the outlined ones, or for what you type, such as "find weeds",
     in one image or in all of them. What it finds counts only after a person has
     checked it. On the computer AgroTwin runs on, **Label in X-AnyLabeling**
     opens the same images and labels in that program; what you change there is
     on the page, too.
   - **Train a model** (`/training/learn`): trains a small YOLO model on the
     finished images, tests it on a part of the field it has not seen, and lets
     it label the images that are left. It needs an NVIDIA GPU. The model is for
     Training OP and for download; it never runs by itself on a flight.
   - **AI models** (`/training/models`): the AI models these pages use, and the
     program X-AnyLabeling. None comes with AgroTwin or is fetched by itself: an
     admin presses Download once for each, and after that it works without
     internet. Two kinds need a step by hand, see
     [AI models of Training OP](#ai-models-of-training-op).

## Mobile application

AgroTwin has three parts: the **Python backend** (all processing), the
**web client** and the **mobile client**. Both clients read the same
`/api/*` endpoints and the same SQLite data; nothing is duplicated.

| | Web client (`frontend/`) | Mobile client (`mobile/`) |
|---|---|---|
| Audience | agronomists, GIS users, operators | farmers in the field |
| Best for | advanced visualisation, desktop workflows, large survey uploads (thousands of frames), Cesium Digital Twin | farmer dashboard, field monitoring, health analysis and attention zones, survey results, alerts-style overview, AI assistant, mobile map, Digital Twin viewing |
| Map | CesiumJS (2D drapes, 3D terrain/mesh, Gaussian splats) | the same Cesium viewer in a WebView (embedded mode hides the site chrome); the app draws its own controls over it and drives layers/camera through a message bridge — no native map SDK, no map API key |
| Uploads | batched, resumable, any size | small batches, single images, imported results; points to the web app for full flights |

Run it (details, LAN/emulator networking and troubleshooting in
[`mobile/README.md`](mobile/README.md)):

```powershell
cd mobile
copy .env.example .env      # set EXPO_PUBLIC_API_URL / EXPO_PUBLIC_WEB_VIEWER_URL to the laptop's LAN IP
npm install
npm start                   # scan the QR code with Expo Go on Android
```

For a phone to reach the servers they must listen on the LAN: start them with
`.\run.ps1 -Lan` (or `.\run.ps1 dev -Lan`), which binds `0.0.0.0` and prints
the laptop's LAN URLs to put in `mobile/.env` — see the mobile README,
section 4, for the firewall rule and emulator addresses.

## How the analysis works (and what it is not)

Vegetation cover is measured from the survey's own pixels: NDVI from the
calibrated, registered multispectral bands when they exist, the RGB Excess
Green Index otherwise. With a georeferenced mosaic the field is measured in
5 m map cells (true area shares); without one, per photo. Each cell is
compared with the cover the field's own best-developed ground reaches
(90th percentile): ≥ 80 % healthy, 50–80 % needs attention, < 50 % problem.
Zones are merged from the flagged cells and labelled only by what was
measured — bare soil, low crop density, patchy vegetation. The method is
recorded on every result and shown in the UI.

On top of the tiers, the orthomosaic is analysed for **crop rows and canopy
closure** (row spacing, bearing, share of the inter-row ground covered by
leaves). While the canopy is open enough for rows to be separable, vegetation
growing between rows is flagged as **weed candidates** for scouting; once the
canopy has closed the app says so instead of guessing. A **vegetation mask**
layer shows exactly which pixels were counted.

It is classical computer vision on real imagery, **not** a trained model:
it cannot identify weed species, disease or pests, and it never recommends
pesticides. Trained detectors plug in as manifests under `data/models/`
(Ultralytics YOLO/YOLO-seg, installed in `.venv-gpu`; see Settings) — none
ships, because that needs labelled imagery of this crop. To add one:

```
data/models/soy-weeds-v1/
    manifest.json   {"name": "soy-weeds-v1", "task": "weed_detection",
                     "framework": "ultralytics", "weights": "best.pt",
                     "labels": ["waterhemp", "palmer_amaranth"],
                     "trained_on": "…", "input_gsd_m": 0.02}
    best.pt
```

It runs on the orthomosaic during the next analysis (tiled at its own GSD,
results georeferenced and typed `soy-weeds-v1:waterhemp`). See
`docs/PHASE_STATUS.md` for the full list of what is real, what is
approximate, and what is still open.

## Assistant and knowledge base

`/ask-ai` answers from the survey's measured numbers plus a local agronomy
knowledge base (`backend/app/knowledge/*.md`: growth stages, indices,
scouting, weeds, survey practice, stress symptoms) retrieved with BM25 —
fully offline, no embedding model. A local Ollama model
(`qwen2.5:14b-instruct-q4_K_M`, see `docs/DEV_NOTES.md`) writes the answer
when one is running; otherwise a template responder does, and every answer
says which and lists its sources (web and mobile). Add or edit a Markdown
file to extend it — the index rebuilds on the next question, no restart.

## Map sources and licensing

The Cesium viewer's basemap defaults to **open data**: USGS "Imagery Only"
(USDA NAIP aerial photography, public domain) over the United States, with
EOX Sentinel-2 cloudless (CC BY 4.0) as the per-tile fallback everywhere
else. Esri World Imagery is available as an opt-in (`NEXT_PUBLIC_BASEMAP=esri`)
but its terms require an ArcGIS licence for sustained or commercial use, so it
is off by default. The global 3D terrain is Esri World Elevation 3D
(`NEXT_PUBLIC_TERRAIN=ellipsoid` disables it; the survey's own reconstructed
terrain still renders). Your own products — orthomosaic, indices, 3D
models, splats — are always served locally. Settings shows what is active.

### AI models of Training OP

None is needed: each one adds something. They come from their makers' pages on
GitHub and are checked (SHA-256) before they are used; Qwen3-VL comes through
Ollama. Your photos and labels never leave the computer, unless you set
`AGROTWIN_OLLAMA_BASE_URL` to an Ollama on another one.

| Model | What it does | Size | Licence |
|---|---|---|---|
| LocalSR Photo | Enhance | 8 MB | CC BY 4.0. Name it where you publish images made with it: "LocalSR models by Hermes Reisner (https://github.com/HerRei/localsr-models), CC BY 4.0" |
| Real-ESRGAN x4plus | Enhance | 67 MB | BSD 3-Clause |
| SAM 2.1 (small) | The outline of the plant you click on | 92 MB | Apache 2.0 |
| YOLOE-26 | Looks for plants like the outlined ones | 79 MB | AGPL-3.0 |
| Words for YOLOE-26 | With it, YOLOE-26 also finds what you type | 254 MB | Apple's licence for ML research: for research only |
| Qwen3-VL 4B | An AI that reads and sees (VLM): it finds what you type, whole sentences too, and marks it with boxes | 3.3 GB, in Ollama | Apache 2.0 |
| Qwen3-VL 8B | The same, larger and slower, for a graphics card with 12 GB or more | 6.2 GB, in Ollama | Apache 2.0 |
| SAM 3 | Finds and outlines what you type | 3.4 GB, by hand | SAM License (Meta) |
| YOLO26 nano | The start of a model of your own | 7 MB | AGPL-3.0. By the terms of its makers this covers every model trained from it, too |
| X-AnyLabeling | A program of its own with more tools for labelling | 451 MB (Linux), 358 MB (Windows) | GPL-3.0 |

All but Qwen3-VL 8B fit on a graphics card with 6 GB.

**What to expect of the AI.** Its finds are a start, not the end. This is a test on
27 images of one soybean field, in which 12 weeds had been marked roughly before,
on a laptop with an RTX 3050 (6 GB):

| It looks for | Weeds found | Other places marked | Time for an image |
|---|---|---|---|
| "find weeds", with Qwen3-VL 4B | 7 of 12 | 1 in every 3 images | 11 s |
| "find weeds", with YOLOE-26 | 7 of 12 | 2 to 3 in every image | 1 s |
| Plants like those outlined: 6 weeds, in other images | 8 of 12 | 1 in every 2 images | 0.4 s |
| The same, with "How sure it must be" at 20 % | 11 of 12 | 1 to 2 in every image | 0.4 s |

So type "find weeds" to begin with, or outline some weeds yourself. Correct what
the AI marked and press Done. With six or more weeds outlined, let it look for
plants like those in all images; with about 20 finished images, train a model of
your own. Type in English: the same request in Bengali found 4 of the 12.

**What you do by hand:**

- **Qwen3-VL** runs in Ollama, a free program. Install it from
  <https://ollama.com/download> and start it. Then press Download on the page
  "AI models". Ollama keeps the model in its own folder: `.ollama/models` in your
  user folder, or where `OLLAMA_MODELS` points to. For a computer without internet,
  copy all that is in this folder on another computer into the same one there.
- **SAM 3** is given by Meta to everybody in person, so AgroTwin can't fetch it:
  1. Make a free account on <https://huggingface.co> and open
     <https://huggingface.co/facebook/sam3>.
  2. Fill in the form there and accept Meta's licence. Wait until they have said
     yes.
  3. On the same page open "Files and versions" and download `sam3.pt`.
  4. Put it into `data/models/training/`. The page "AI models" shows the whole
     path, and sees the file when you come back to it.

AGPL-3.0 is no problem for work inside the university. Who gives software with
such a model to others, or offers it over a network, must publish the source
code too, or buy a licence from Ultralytics. The labels and the datasets are
yours: another model can be trained with them.

## Heavy pipelines (GPU, run from `backend/`)

```powershell
.\run_gpu.ps1 -m scripts.build_splats --survey <id>   # SfM -> geo-align -> 3DGS -> SPZ 3D Tiles
.\run_gpu.ps1 -m scripts.build_dense  --survey <id>   # dense cloud, DSM, textured terrain mesh
.\run_gpu.ps1 -m scripts.build_tiles  --survey <id>   # XYZ tile pyramids for the rasters
.\run_gpu.ps1 -m scripts.import_odm   --survey <id>   # bring in an OpenDroneMap run (+ the two below)
.\run_gpu.ps1 -m scripts.build_band_orthos --survey <id>  # band/index orthophotos on the ODM cameras, tiles, GCPs, analysis
.\run_gpu.ps1 -m scripts.detect_gcps --survey <id> [--readings ../cordinate/gcp_readings.csv]
```

On Linux run the same modules with the CUDA venv, e.g.
`~/.venvs/agrotwin/bin/python -m scripts.build_band_orthos --survey <id>`.

Outputs land in `data/field-files/{tiles,models,splats}/<survey_id>/` (the
web app serves them at `/tiles/`, `/models/`, `/splats/`) and are picked up by
the viewer on the next page load. They are kept out of `frontend/public`:
`next start` lists every file there before it answers, minutes for the map
tiles. An older checkout's files there are moved over once by
`scripts.relocate_paths`, which the start scripts run.

**Why the band orthophotos exist.** The quick mosaics place every frame from
its GPS position and the gimbal's reported attitude on flat ground. Checked
against OpenDroneMap on the Ditty Road flight, that is 2–4 m off (the M3M
camera looks ~7° away from the reported −90°, and the error flips between
flight lines, so a target can even appear twice). `build_band_orthos` instead
places each band frame with ODM's bundle-adjusted cameras and surface model:
it measures the band cameras' fixed rotations relative to the RGB camera
from the data, fits every capture against the photo, takes each pixel from
the one most vertical exposure (no averaging), balances brightness between
captures taken under passing cloud, then co-registers the bands onto the
photo locally (Green against the photo, each other band against Green), and
writes `band_ortho_qa.json` with the measured band-to-band, band-to-photo and
GCP offsets (bands ~0.1 cm apart, ~0.1 cm from the photo, GCPs within
1.4 cm and the small markers within 2.7 cm here).
The NDVI/NDRE/GNDVI the analysis uses then come from these bands. The
radiometry follows DJI's M3M workflow as OpenDroneMap implements it,
including the per-band `SensorGainAdjustment` (fixed 2026-10-10; NDVI was
biased before).

## Architecture notes

- The frontend never processes imagery; every heavy step is Python behind
  `POST /api/surveys/{id}/process|mosaic` and `POST /api/analysis/{id}/recompute`,
  which return `202` with a `ProcessingJob` that `GET /api/surveys/{id}/job`
  reports on. Jobs run on an in-process worker thread (`services/job_runner.py`);
  swapping in Celery/RQ means replacing `submit()`.
- Storage is local disk through `services/storage_service.py`; the database is
  SQLite (WAL) through SQLAlchemy with GeoJSON in text columns — the service
  layer is the seam for PostgreSQL/PostGIS and object storage later.
- Raw survey frames are referenced in place (absolute paths, re-rooted when
  the checkout moves); only uploads, outputs and imports live under `data/`.
- No Cesium Ion token anywhere: Esri World Imagery + Esri Terrain3D are the
  free basemap/terrain; every survey product is served locally.
