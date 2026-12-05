# Dev environment notes

## Windows machine (E:\Test1\agrotwin, since 2026-09-13)

- Everything project-related stays on E:\ — temp files, package caches
  (uv/pip), compiled CUDA kernels and logs live under `.cache/` and `logs/`.
  `run.ps1` (servers) and `run_gpu.ps1` (pipeline scripts) set TEMP/TMP,
  UV_CACHE_DIR, PIP_CACHE_DIR and TORCH_EXTENSIONS_DIR accordingly; do the
  same for anything started by hand.
- The backend venv is `backend/.venv-gpu` (Python 3.11, torch cu130, gsplat,
  pycolmap, all backend requirements). Install new packages there:
  `uv pip install --python backend\.venv-gpu\Scripts\python.exe <pkg>`.
  `backend/.venv` (Python 3.14, CPU only) still works for the API alone.
  The venv lives on an HDD: a cold `import torch` can take minutes after the
  OS cache evicts it — that's slow, not hung.
- The GPU is an RTX 4060 Ti 16 GB; CUDA COLMAP 4.2 is unpacked under
  `tools/colmap/` (build_splats.py finds it automatically).
- Raw frames of the current survey are referenced in place under
  `E:\40 ft\RGB Only\Part 1..3` (1,378 DJI `_D.JPG`, RGB only, no bands).

## A stale backend can silently keep port 8000

uvicorn binds with `SO_REUSEADDR`; on Windows that lets a second uvicorn bind
`0.0.0.0:8000` while an older one still listens, and the *old* process keeps
receiving the requests — the new one starts, logs "running", and serves
nothing. Symptom: the API answers with old behaviour after a "restart".
Check `netstat -ano | findstr :8000` — every LISTENING line is a process
that can answer. The stale one is usually an orphan: uvicorn (and uv's
`python.exe` trampoline) spawn the real server as a child, so killing the
PID you started leaves a `python.exe -c "from multiprocessing..."` child
whose parent is gone and which still holds the socket. Find it with
`Get-CimInstance Win32_Process -Filter "Name='python.exe'"` (parent PID no
longer exists) and `taskkill /PID <child> /F`; the netstat owner can even be
the dead parent's PID. This is how the API served 02:30 code until 03:00 on
2026-09-18 despite two "restarts".

## run.ps1 owns both servers

`run.ps1` stops the frontend when the backend exits and vice versa (its
`finally` block, which kills both process *trees*), so never kill one of the
two by PID to "restart" it — the other goes down with it. In `dev` mode the
backend runs under `python -m watchfiles … app`, which restarts the whole
uvicorn process whenever a `.py` file under `backend/app/` changes (edits
under `backend/scripts/` deliberately don't); the frontend hot-reloads too.
uvicorn's own `--reload` was dropped on 2026-09-18: on Windows it restarts
its worker with CTRL_C_EVENT, which never stopped the worker in the hidden
console the backend runs in, and the reloader then waited forever after the
first change. To restart everything, stop the launcher and run
`.\run.ps1 dev -Lan` again.

## exFAT drive can't hold symlinks

The source imagery lives on `/media/cdev/Personal1/...` which is exFAT.
`node_modules` and Python venvs rely on symlinks and will fail there
(`EPERM: operation not permitted, symlink`). That's why this project's code
lives at `~/Development/agrotwin` (ext4) instead of under
`/media/cdev/Personal1/Development/Agro/`. Raw drone images stay on the
external drive and are referenced by absolute path — nothing is duplicated.

This matches the precedent already set by the `CesiumSplatData` project
(same machine, same issue, documented in its own README).

## Linux setup installs everything, from a plain terminal (2026-12-05)

`./run.sh` on a new Linux machine runs `./setup.sh`, which now installs what
used to be manual. The list is in `linux/README.md` §1. Choices that aren't
obvious from the code:

- **PyTorch build.** setup reads PyTorch's index
  (`download.pytorch.org/whl/torch/` and `.../torchvision/`). It takes the
  newest CUDA build that has both wheels for this Python and is no newer than
  the driver's CUDA version. A fixed table pinned new machines to `cu130`,
  while torch 2.15 exists only for `cu132`, and a future GPU needs the newest
  build.
  - If a CUDA Toolkit is already installed, builds of its major version come
    first, because gsplat compiles with that nvcc.
  - Compute capability below 7.5 skips CUDA 13, which dropped those GPUs.
  - The venv check runs a sum on the GPU, not only
    `torch.cuda.is_available()`: a build without the GPU's architecture
    reports "yes" there and then fails every kernel. When the preferred build
    fails that check, setup installs the newest one instead.
  - `cu134` had torch but no torchvision wheels at the time of writing, so it
    is skipped.
- **CUDA Toolkit** comes from NVIDIA's CUDA apt repository, matching PyTorch's
  CUDA version. `/etc/apt/preferences.d/agrotwin-cuda-toolkit` pins every
  driver package from that repository to -1. Otherwise `apt upgrade` would
  replace Ubuntu's driver with NVIDIA's, and the prebuilt kernel module would
  stop matching it. Checked in a fresh ubuntu:22.04: `cuda-toolkit-13-0`
  installs 160 packages, and the driver candidate stays Ubuntu's.
- **Python and Node.js** never need sudo. A missing Python 3.11–3.13 comes
  from uv (`uv python install 3.12`; Ubuntu 22.04 has only 3.10). Node.js is
  the newest LTS tarball (SHA-256 checked) in `~/.local/share/agrotwin/node`.
  `run.sh` puts both on PATH; a systemd service's PATH lacks them.
- **Docker group.** `usermod -aG docker` counts from the next login. `run.sh`
  re-runs itself under `sg docker` (guarded by `AGROTWIN_SG`), so detailed
  maps work in the session that ran setup.
- **Service.** `/etc/systemd/system/agrotwin.service` runs `run.sh` with
  `AGROTWIN_SERVICE=1`. That variable is used instead of systemd's
  `INVOCATION_ID`, which a terminal launched from a desktop app can inherit.
  Inside the service `run.sh` never starts setup, because setup asks questions
  and uses sudo; it exits, and `StartLimitBurst` stops the restarts. Started by
  hand while the service runs, `run.sh` only prints the addresses.
- **uv's cache on exFAT.** uv links files inside its own cache. With
  `UV_CACHE_DIR` on the exFAT drive every install failed with "failed to
  symlink ... Operation not permitted", so the GPU extras (gsplat, pycolmap,
  ultralytics) had never been installed on the Linux laptop. Without symlink
  support, setup now uses `~/.cache/uv`.
- **Node.js 26 needs `libatomic.so.1`** (`readelf -d`: Node 20, 22 and 24 do
  not). Rocky Linux 8 on TnTech's cluster has no libatomic and no sudo, so the
  downloaded Node 26 failed with "error while loading shared libraries". setup
  runs `node -v` on each download and falls back to the previous LTS line.
  `run.sh` treats a node that cannot start as missing.
- **Slurm clusters** (`sbatch` on PATH): setup turns off sudo installs and the
  service, and skips the Docker steps when there is no Docker.
  - On the login node (no `SLURM_JOB_ID`, no GPU), both scripts print an
    `srun` command for a GPU partition (interactive GPU partitions first, from
    `sinfo`) and stop. Otherwise setup builds the CPU venv and run.sh starts
    servers where clusters forbid them.
  - In a job, `run.sh` prints the SSH tunnel command.
  - TnTech's cluster (seen 2026-12-05): Rocky 8.10, partitions `gpu-interactive`
    (4 h) and `gpu-warp` (7 days), 2× A100 per node, no Docker or Apptainer on
    the login node.
- setup.sh's functions can be sourced for tests: everything after the
  `BASH_SOURCE` guard is the setup itself.

## Map files live in `data/field-files`, not `frontend/public` (2026-12-03)

A flight's map tiles (200,000+ files), 3D models and splats are written to
`data/field-files/{tiles,models,splats}/<survey_id>/` (`settings.field_files_dir`,
which follows `AGROTWIN_DATA_DIR`; `AGROTWIN_FIELD_FILES_DIR` moves just them).
The web app serves them at `/tiles/`, `/models/`, `/splats/` through
`frontend/lib/server/fieldFiles.ts`, after the API's `/api/auth/file-access`
says the user may see that flight. nginx does the same on the server.

They used to be in `frontend/public`. On the exFAT drive, every tool that
walks that folder file by file took minutes:

- `next start` lists all of `public/` before it answers its first request.
  The app printed "Ready" and then answered nothing for 2+ minutes. Files
  made after the start were not served until a restart either.
- Tailwind's automatic source scan ignores the parent `.gitignore`. It ran
  for 8 minutes, then the postcss worker crashed. `app/globals.css` now has
  `@import "tailwindcss" source(none)` plus `@source` lines for `app`,
  `components` and `lib`.
- `next build`'s "Running TypeScript" step took 2.5+ minutes, almost all of
  it kernel time listing the tiles. `tsconfig.json` now has
  `"exclude": ["node_modules", "public"]`, and the step takes about 4 s.

`scripts.relocate_paths`, which every start script runs, moves an older
checkout's files out of `public/` once and rewrites the stored paths.
`storage_service.resolve_path`, `SurveyAsset.public_url` and `fieldFiles.ts`
still look in `public/` second, for a machine that hasn't moved them yet.
Keep `public/` to the app's own static files (Cesium, landing pictures, icons).

The photo map keeps the quick map's tiles beside the detailed map's, so the
viewer's Layers panel can switch between **Quick** and **Detailed**: the
quick ones are in `tiles/<survey>/orthomosaic-quick`, the best map's in
`tiles/<survey>/orthomosaic` (`tile_service.KEEP_QUICK`). They're built once
and rebuilt only when the quick map is redone. An older checkout tiled both
into `orthomosaic`, so the detailed map overwrote the quick tiles; the next
tiling run rebuilds them in their own folder. Every other layer keeps only
its best source's tiles.

## GPU vs CPU: where each processing stage runs (2026-09-24)

Machine: RTX 4060 Ti 16 GB, i5-13600K (14 cores / 20 threads), survey data
on an HDD. Every heavy stage has the same shape (`app/services/gpu.py`):
read/decode on a pool of CPU threads, per-pixel math on the GPU with torch,
numpy fallback when CUDA is missing (so `backend/.venv`, CPU-only, still
works, only slower). Measured on the 1,378-frame survey `8dab5067ab14`:

| Stage | Runs on | Before | After | Output vs before |
|---|---|---|---|---|
| Quick RGB mosaic (`mosaic_service`) | GPU: undistort, warp, feathered blend on a canvas kept in VRAM; JPEG decode on 16 threads | 14.9 min | 93 s | pixel-identical (max diff 0) |
| Per-frame ExG (new frames only) | GPU math; decode on threads | 3.3 min | 19 s | identical on all 1,378 frames |
| Tile pyramid (`tile_service`) | CPU threads: warp per thread, WebP encode in a pool | 80 s | 7 s | deepest zoom byte-identical; coarser zooms now built from the lossless tiles, not re-decoded WebP (≤1 grey level mean diff) |
| exg_map cells (`analysis_service`) | GPU | 1.8 s | 0.3 s | identical cells |
| Row analysis (`weed_service`) | CPU (OpenCV/scipy) | 3.5 s | 2.8 s | identical metrics |
| Vegetation mask | reuses the row analysis' read | 1.9 s | 0.1 s | identical raster |

Added 2026-10-10 (laptop, RTX 3050 6 GB, survey cb0880056259, 230 M3M captures):

| Stage | Runs on | Time |
|---|---|---|
| Band orthophotos (`band_ortho_service`): rig calibration, per-capture fit against the photo, DSM ray casting, lens model, winner-takes-all compositing, radiometric balancing, per-band co-registration onto the photo | GPU (torch); TIF decode on 6 threads | ~4 min incl. writing, 1.5 cm grid |
| GCP target search (`gcp_service`): GCPs scanned at 2.5 cm, then the ~17 cm markers in 3000 px tiles at the orthophoto's own 0.8 cm | GPU scoring; orthophoto read on CPU | ~3.5 min (GCPs ~30 s) |
| Tile pyramids for the band/index/composite layers | CPU threads (encoding) | minutes |

The whole photo of the field is held on the GPU (2.5 cm, red + green) while
the band products are built, so per-capture checks never touch the disk;
the 1.5 cm band canvas is float16 (4 bands) + float16 off-nadir + int16
winning-capture index, ~1.8 GB. `gpu_can_hold` coarsens the grid when that
does not fit next to the 1.5 GB headroom.

What stays on the CPU, and why:

- **JPEG decode**: GeForce cards have no hardware JPEG decoder; nvJPEG
  measured no faster than libjpeg-turbo, which scales ~6x across threads.
- **WebP/PNG encode**: there is no GPU encoder; a thread pool gives ~10x.
- **Disk reads**: the mosaic is now bound by reading 1,378 JPEGs off the
  HDD. An SSD is the next speed-up there, not more GPU.
- **Row geometry** (OpenCV rotations, scipy labelling): a few seconds,
  multi-threaded already; porting would change results for little gain.
- **API, SQLite, GeoJSON**: I/O-bound, milliseconds per request.

Knobs: `GDAL_NUM_THREADS=ALL_CPUS` is set in `app/config.py` (multi-threaded
deflate decode/encode, lossless; a full orthomosaic read went 1.0 s →
0.12 s). `gpu.GPU_HEADROOM_BYTES` keeps 1.5 GB of VRAM free and falls back
to the CPU otherwise. Ollama's model takes ~9.5 GB while loaded, so a mosaic
started right after a chat can land on the CPU path.
`tile_service.PYRAMID_RAM_BYTES` (3 GB) caps the deepest zoom kept in RAM;
past it, tiles are re-read from disk.
The Ollama LLM already runs 100% on the GPU. Gaussian-splat training
(gsplat) and COLMAP dense/matching use CUDA; bundle adjustment would need a
CUDA Ceres build (postponed with the rest of the 3D pipeline).

## Linux: which Python runs the backend (2026-10-10)

`run.sh` / `linux/run.sh` now pick the first Python whose torch sees CUDA:
`AGROTWIN_PYTHON`, `backend/.venv-gpu`, `~/.venvs/agrotwin`, `backend/.venv`.
Before, they took `backend/.venv` whenever `.venv-gpu` had no `bin/` (it is a
Windows venv on this drive), and on 2026-10-10 that was a Linux venv without
torch: every mosaic and analysis job started from the app ran on the CPU.

## Cesium: no Ion token

`components/cesium/CesiumViewer.tsx` intentionally uses no
`Cesium.Ion.defaultAccessToken`. Basemap is Esri World Imagery (aerial,
free, no key) via `UrlTemplateImageryProvider`; terrain is
`EllipsoidTerrainProvider` (flat). This mirrors the working pattern already
proven in the `Cesium tech` reference project on this machine — reuse that
pattern rather than reaching for Ion-gated features (World Terrain, OSM
Buildings, Google 3D Tiles) unless a token is explicitly provisioned later.

## The external drive has bad sectors (found 2026-09-12)

While seeding the multispectral survey, three band TIFs in
`DJI_202606031442_013_DittyRoadSoybeanfield/` were unreadable at the
hardware level — `dmesg` reported `critical medium error, dev sda` and even
`md5sum` returned `Input/output error`:

- `DJI_20260603144600_0025_MS_NIR.TIF`
- `DJI_20260603144620_0029_MS_G.TIF`
- `DJI_20260603144630_0031_MS_R.TIF`

Their sizes are correct (the copy "succeeded"), the sectors just don't read
back. PIL memory-maps uncompressed TIFFs, so a failed page-in was a SIGBUS
that killed the whole seed process with no traceback. Every image open now
goes through `multispectral_service.open_image_safely` (a plain `read()`
into memory), which turns that into a catchable `OSError`; the analysis
skips such frames and logs them, and the image endpoints return 503.

Action for the user: back up the drive and check it (`smartctl`, or at
minimum re-copy those three files from the drone's SD card). The three
frames are still registered; they just have no NDVI stats and their
band/index previews can't be rendered until the files are readable.

## Ollama model choice (2026-09-19)

Ollama was already installed on this machine (`C:\Users\Admin\AppData\Local\Programs\Ollama`),
running on its default port **11434** — the backend's config previously pointed at **11435**,
a mismatch that meant the assistant could never reach it even once a model was pulled. Fixed
in `backend/app/config.py`.

Model: **`qwen2.5:14b-instruct-q4_K_M`** (9.0 GB, pulled via `ollama pull`), chosen for this
machine's specs — RTX 4060 Ti (16GB VRAM, ~14GB free at idle), 32GB RAM, i5-13600K (14C/20T):
- ~9GB VRAM at Q4 leaves headroom even if a gsplat/COLMAP job is holding a few GB of the GPU.
- Qwen2.5 stays noticeably more faithful to the retrieved knowledge-base passages and the
  structured field JSON (`llm_service.build_field_context`) than smaller models — important
  since the whole point of grounding is not to have the model drift into generic answers.
- The RAG context sent per question is small (BM25 top-3 passages from an ~3,000-word
  knowledge base + compact JSON field summary), so context-window size was never the
  constraint — model quality/groundedness was, which is why 14B was worth the extra VRAM over
  8B.
- `ollama_timeout_s` raised 60s -> 90s: measured generation time for a 512-token answer on
  this model/GPU is a few seconds, well inside either value, but 90s gives margin if the GPU
  is also busy training.
- Verified end-to-end against the live survey: `POST /api/analysis/{id}/ask` returns
  `"responder": "ollama:qwen2.5:14b-instruct-q4_K_M"` with a grounded answer.

If the GPU is heavily loaded by a training job and Ollama needs to fall back to CPU, a lighter
`qwen2.5:7b-instruct-q4_K_M` or `llama3.1:8b` is the documented fallback (not installed by
default — pull it only if you hit timeouts during a long training run).

## Ultralytics (YOLO) in the GPU venv (2026-09-20)

`ultralytics` is installed in `backend/.venv-gpu` for the trained-detector
plug-in (`detector_service.py`); `requirements-gpu.txt` lists it with the
other GPU extras. Two things to know:

- It depends on `opencv-python`, which installs a second `cv2` on top of the
  `opencv-python-headless` the API uses. Keep only headless (commands in
  `requirements-gpu.txt`); both work for Ultralytics, two at once can corrupt
  `cv2`.
- It writes `settings.json` under the user profile on C: by default.
  `detector_service.py` sets `YOLO_CONFIG_DIR` to `.cache/ultralytics/`
  (and creates it — if the directory is missing Ultralytics silently falls
  back to the current working directory) before the package is first
  imported, so nothing lands on C:. Pretrained weights, if ever downloaded
  by name, go to the current working directory — download them into
  `.cache/` explicitly.

## SQLite: never hold the write lock through long work (2026-10-14)

SQLite has one writer at a time; the session takes the write lock at the first
`flush()`/`commit()` that writes and keeps it until the commit. A job that
flushes and then tiles, builds a mosaic or measures crop health for minutes
makes every other writer wait 30 s and fail with "database is locked" — the
2026-10-14 audit caught farmers' sign-ins failing that way during a
detailed-map job. Rule: do the slow work first, then write and commit; or
commit before the slow part (`SessionLocal` has autoflush off, so plain
attribute changes do not take the lock). `tests/test_db_locks.py` takes the
lock from a second connection inside each slow step and fails if it cannot.

## Detailed maps: ODM on the GPU, and DJI MakerNotes (2026-12-02)

Two things the first automatic detailed map (850-photo M3M flight, RTX 3050)
showed:

- **ODM's default feature detector runs on the CPU.** The `opendronemap/odm:gpu`
  image extracts features on the GPU (popsift, `SIFT_GPU`) only for
  `--feature-type sift`; the default, DSP-SIFT, ran at 0 % GPU on a 20-photo
  test. `odm_service.odm_args` passes `--feature-type sift` whenever
  `odm_gpus` is on; ODM then logs "Using GPU for extracting SIFT features".
- **ODM 3.6.2 stopped at "reading the photos"** on one photo of 170
  (`DJI_20260603143342_0150_D.JPG`): its exifread 3.5.1 decodes the camera's
  MakerNote and fails with `IndexError` on a field with no values (the M3M's
  MakerNote is a malformed 15-byte block). ODM needs nothing from it, so
  `odm_service.prepare` gives ODM copies whose MakerNote entry is relabelled
  as an unknown tag (`copy_for_odm`: two bytes, no re-encoding; the survey's
  own photos are never changed). Verified with ODM's own exifread and its
  dataset stage: 170 of 170 photos load. The copies are deleted once the run
  is imported.

`setup.ps1` / `setup.sh` run `python -m scripts.odm_ready`: the same Docker +
GPU check the API makes before switching detailed maps on, then a one-time
`docker pull` of the ODM image (~9 GB).

Making a finished detailed map again (2026-12-03): ODM resumes a project
by skipping each stage whose outputs exist, and `--optimize-disk-space` has
deleted what the later stages read (the undistorted photos), so a re-run in
the same folder stopped at the dense step ("failed reloading image" for every
photo; ODM's own message blames "strange values in the reconstruction").
`odm_service.run_folder` now resumes only a run that was cut off (the
`.agrotwin-odm-running` mark exists only while ODM runs) and otherwise starts
clean; next to an imported detailed map the run works in `odm-next/`, which
replaces `odm/` only once ODM has finished (`promote_run`), so the current
map stays whole meanwhile. The web app asks before replacing a detailed map.
