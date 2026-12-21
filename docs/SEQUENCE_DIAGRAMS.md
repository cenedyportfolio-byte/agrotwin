# AgroTwin Sequence Diagrams

This document shows, step by step, how the parts of AgroTwin work together in its main flows: who calls whom, in what order, and what comes back.

It goes with the [Code Map](CODE_MAP.md). The Code Map says which code runs each feature; this document shows the order it runs in. Section numbers such as "Code Map 3.8" point to the feature there.

The diagrams were checked against the code on branch `1.1.7g` (commit `0362cba`) on 2026-12-07. Functions are named instead of line numbers: search for the name in the file.

## How to read the diagrams

The diagrams are written in [Mermaid](https://mermaid.js.org/). They are text inside this file, so they can be changed like the rest of it.

- **Seeing them as pictures:** GitHub and GitLab draw them by themselves. In VS Code, install the "Markdown Preview Mermaid Support" extension. For a PDF, use a converter that supports Mermaid, such as the VS Code "Markdown PDF" extension, or pandoc with `mermaid-filter`.
- **Boxes along the top** are the parts taking part: a page, a file, a service, a program.
- **Solid arrows** are calls or requests. **Dashed arrows** are answers. An arrow with an open head starts something in the background and doesn't wait for it.
- **Numbers** on the arrows give the order of the steps.
- **Frames:** `alt` shows one of several cases, `opt` a step that happens only sometimes, `loop` a step that repeats, and `par` steps that happen at the same time.
- **The web app's forwarding:** the browser sends every `/api/...` request to the web app, which forwards it to the backend (`frontend/next.config.ts`). Most diagrams draw the request straight to the backend to stay short.

## Contents

1. The parts and how they talk
2. Starting AgroTwin
3. Signing in on the website
4. The checks on every API request
5. Uploading a flight
6. The quick map
7. A processing job's states
8. The detailed map (OpenDroneMap)
9. Adding a GCP file
10. Opening the field map
11. Ask AI
12. Weather, soil and satellite data
13. The phone app: signing in and opening the map
14. Keeping the diagrams up to date

---

## 1. The parts and how they talk

**What it shows.** The programs AgroTwin is made of and the requests between them (Code Map 1). Pages, map files and API requests take different paths through the web app.

```mermaid
flowchart LR
  subgraph People
    Browser["Web browser"]
    Phone["Phone app<br/>mobile/ (Expo)"]
  end
  subgraph Web ["Web app: frontend/ (Next.js, port 3000)"]
    Gate["Sign-in gate<br/>proxy.ts"]
    Pages["Pages<br/>frontend/app/"]
    Forward["API forwarding<br/>next.config.ts"]
    Files["Map files<br/>lib/server/fieldFiles.ts"]
  end
  subgraph Backend ["Backend: backend/app/ (FastAPI, port 8000)"]
    Routers["Routers<br/>routers/"]
    Services["Services<br/>services/"]
    Jobs["Job runner threads<br/>services/job_runner.py"]
  end
  DB[("SQLite<br/>data/agrotwin.db")]
  Disk[("Photos and maps<br/>data/surveys/, data/field-files/")]
  ODM["OpenDroneMap<br/>Docker, on the GPU"]
  Ollama["Ollama<br/>local AI model"]
  Outside["Open-Meteo, USDA soil,<br/>Sentinel-2 (Earth Search)"]

  Browser -- "pages" --> Gate --> Pages
  Gate -- "/tiles/, /models/, /splats/" --> Files
  Browser -- "/api/..." --> Forward --> Routers
  Files -- "GET /api/auth/file-access" --> Routers
  Files --> Disk
  Phone -- "/api/... with a Bearer token" --> Routers
  Phone -- "the 3D map, inside a WebView" --> Gate
  Routers --> Services
  Routers -- "queue a job" --> Jobs --> Services
  Services --> DB
  Services --> Disk
  Services --> ODM
  Services --> Ollama
  Services --> Outside
```

Worth knowing:

- `proxy.ts` only checks that a session cookie exists. The backend checks the session itself, and what the user may see, on every request (diagram 4).
- Processing runs in threads inside the backend process. There is no separate worker program.

---

## 2. Starting AgroTwin

**What it shows.** What `./run.sh` does on Linux, and what the backend does when it starts (Code Map 4.1). `run.ps1` does the same on Windows.

```mermaid
sequenceDiagram
  autonumber
  actor Admin
  participant Run as run.sh
  participant Setup as setup.sh
  participant Py as Backend Python<br/>.venv-gpu
  participant API as Backend<br/>app/main.py
  participant JR as job_runner
  participant ODS as odm_service
  participant Docker
  participant Web as Web app<br/>Next.js

  Admin->>Run: ./run.sh (production) or ./run.sh dev
  opt the agrotwin background service already runs
    Run-->>Admin: prints the addresses and stops
  end
  opt on a Slurm cluster's login node
    Run-->>Admin: prints the srun command for a GPU node and stops
  end
  Run->>Run: picks the Python whose PyTorch sees the GPU
  opt something is missing
    Run->>Setup: ./setup.sh
    Setup-->>Run: installed
  end
  Run->>Run: adds the NVIDIA libraries to LD_LIBRARY_PATH
  opt no CUDA Toolkit of PyTorch's CUDA version (nvcc)
    Run-->>Admin: a note: splat training needs it, run ./setup.sh once
  end
  Run->>Py: python -m scripts.relocate_paths
  Note right of Py: stored file paths follow<br/>the project folder
  Run->>Run: looks for Ollama on port 11435, then 11434
  Run->>API: uvicorn app.main:app --host 0.0.0.0 --port 8000<br/>(dev adds --reload)
  API->>API: on_startup(): init_db()
  API->>JR: recover_interrupted_jobs()
  JR-->>API: unfinished jobs marked FAILED,<br/>detailed maps queued again
  API-)ODS: detailed_maps_status(wait=False)
  ODS-)Docker: docker info, then docker run --gpus all ... nvidia-smi -L
  Docker--)ODS: the GPU is seen, or not: detailed maps on or off
  alt production
    Run->>Web: next build (when the source changed), then next start -H 0.0.0.0
  else dev
    Run->>Web: next dev -H 0.0.0.0
  end
  Run-->>Admin: the addresses to open (port 3000)
  Note over Admin,Web: Ctrl-C stops both servers
```

Worth knowing:

- The Docker check runs in the background, so the backend answers at once. A "no" is checked again every 5 minutes (`RECHECK_S`), for example while Docker Desktop is still starting. A "yes" holds until the backend restarts. `AGROTWIN_ODM_ENABLED` skips the check.
- `recover_interrupted_jobs` marks jobs that were running when the backend stopped as failed, so the page offers "Try again". Detailed maps are queued again instead: OpenDroneMap carries on where it stopped.

---

## 3. Signing in on the website

**What it shows.** A signed-out visitor opens a page, signs in, and lands on the page they wanted (Code Map 3.1).

```mermaid
sequenceDiagram
  autonumber
  actor P as Person
  participant B as Browser
  participant G as proxy.ts<br/>sign-in gate
  participant S as Sign-in page<br/>SignIn.tsx
  participant R as routers/auth.py
  participant A as auth.py
  participant DB as SQLite<br/>users, user_sessions

  P->>B: opens /dashboard
  B->>G: GET /dashboard
  G-->>B: no agrotwin_session cookie:<br/>redirect to /login?next=/dashboard
  P->>S: e-mail, password, "remember me"
  S->>R: api.login(): POST /api/auth/login
  R->>A: too_many_failures(email)
  alt 8 wrong passwords in the last 15 minutes
    R-->>S: 429 "Too many wrong passwords"
  else not blocked
    R->>A: authenticate(db, email, password)
    A->>DB: the user with this e-mail
    A->>A: verify_password() with scrypt,<br/>also for an unknown e-mail
    alt wrong e-mail or password, or the account is switched off
      R->>A: record_failure(email)
      R-->>S: 401 "Wrong email or password"
    else correct
      R->>A: clear_failures(email), then create_session(db, user)
      A->>DB: a user_sessions row with the token's SHA-256
      R-->>B: the user and the token,<br/>plus the cookie agrotwin_session (httpOnly)
      S->>B: window.location.assign(next)
      B->>G: GET /dashboard, with the cookie
      G-->>B: the page
      B->>R: GET /api/auth/me (useMe.ts)
      R->>A: current_user(): request_token() reads the cookie
      A->>DB: the session by the token's SHA-256: not expired, account active
      R-->>B: the user: name, role, consent_required
    end
  end
```

Worth knowing:

- The database keeps only the SHA-256 of each token, so a copy of the database can't be used to sign in.
- A sign-in lasts 60 days (`AGROTWIN_SESSION_DAYS`). Without "remember me", the cookie ends when the browser closes.
- The count of wrong passwords is kept in the backend's memory. A restart clears it.
- A 401 from a wrong password does not send the page back to the sign-in page (`NO_SIGN_IN_REDIRECT` in `frontend/lib/api.ts`). Every other 401 does.

---

## 4. The checks on every API request

**What it shows.** What happens to a request for field data, for example when the field page asks for a field. It shows the three checks that the fields, flights and analysis routers make on every request, and how the data agreement is accepted (Code Map 3.3).

```mermaid
sequenceDiagram
  autonumber
  participant Page as Web page
  participant Api as lib/api.ts<br/>request()
  participant N as Next.js<br/>/api forwarding
  participant R as Router<br/>e.g. routers/fields.py
  participant A as auth.py
  participant S as Services
  participant DB as SQLite

  Page->>Api: api.getField(id)
  Api->>N: GET /api/fields/{field_id}, with the cookie
  N->>R: the same request, to AGROTWIN_API_URL
  R->>A: current_user(): the session from the cookie or the Bearer header
  alt no valid session
    R-->>Api: 401 "Please sign in"
    Api->>Page: toSignIn(): /login?next=this page
  else signed in
    R->>A: path_access(): visible_field() or visible_survey()
    alt another farmer's field or flight
      R-->>Api: 404 "Field not found"
    else may see it
      R->>A: require_consent(): user.consent_required
      alt a farmer who has not accepted the current agreement
        R-->>Api: 403 "Accept the data agreement first ..."
        Api->>Page: toAgreement(): /agreement?next=this page
        Page->>R: GET /api/auth/agreement (AgreementView.tsx)
        R-->>Page: the text and its version
        Page->>R: POST /api/auth/agreement with the version
        R->>DB: users.consent_version and consent_at
        Page->>Page: back to the page in next
      else accepted, staff, or no agreement on this server
        R->>S: the route's work
        S->>DB: reads and writes
        S-->>R: the result
        R-->>Api: 200 and JSON
        Api-->>Page: the data
      end
    end
  end
```

Worth knowing:

- The checks are attached to the whole router (`dependencies=[Depends(auth.path_access), Depends(auth.require_consent)]` in `fields.py`, `surveys.py` and `analysis.py`), so a new route gets them too.
- Another farmer's field answers 404, not 403, so nobody can find out which fields exist.
- The phone app reacts the same way: `mobile/services/apiClient.ts` signs out on a 401 and opens the agreement on that 403.

---

## 5. Uploading a flight

**What it shows.** The upload page's calls, in order (Code Map 3.6).

```mermaid
sequenceDiagram
  autonumber
  actor F as Farmer
  participant U as Upload page<br/>app/upload/page.tsx
  participant R as Backend<br/>routers/fields.py, surveys.py
  participant M as metadata_service<br/>survey_service
  participant DB as SQLite
  participant Disk as data/surveys/<br/>{survey_id}/rgb/

  F->>U: field or "+ A new field", crop, photos,<br/>maybe a flight plan and a GCP file
  F->>U: presses Upload
  U->>U: the button turns grey at once (startedRef, phase "preparing")
  opt a flight plan or GCP file was chosen
    U->>R: POST /api/fields/boundary-file/check<br/>POST /api/surveys/gcp-file/check
    R-->>U: what the file holds, or what is wrong with it
  end
  opt a new field
    U->>R: api.createField(): POST /api/fields
    R->>DB: a fields row, in the farmer's farm (farm_of)
    R-->>U: the field
  end
  opt an existing field
    U->>R: unfinishedUpload(): GET /api/fields/{field_id}/surveys,<br/>then for each PENDING or UPLOADING flight<br/>GET .../job and GET .../images
    R-->>U: a flight whose upload stopped part-way<br/>and holds some of these photos, or none
  end
  alt such a flight was found
    U->>U: carries on in it, without the photos it already has
  else none
    U->>R: api.createSurvey(): POST /api/surveys
    R->>DB: a surveys row and its job (create_job), both PENDING
    R-->>U: the survey
  end
  loop 20 photos at a time (UPLOAD_BATCH_SIZE)
    U->>R: api.uploadSurveyImages(): POST /api/surveys/{survey_id}/images
    loop each photo of the batch
      alt already received (same name and size)
        R->>R: skips it
      else a new photo
        R->>Disk: saves the file
        R->>M: extract_image_metadata(): GPS, time, camera angles
        R->>M: classify_uploaded_file(): shutter press and band
        R->>DB: a survey_images row
      end
    end
    R->>DB: image_count, survey_date, status UPLOADING
    R-->>U: the photos received
  end
  alt no photo has a GPS position
    U-->>F: "These photos have no GPS position ..." and stops
  else some photos have a GPS position
    opt a flight plan
      U->>R: api.attachBoundaryFile(): POST /api/fields/{field_id}/boundary-file
    end
    opt a GCP file
      U->>R: api.uploadGcpFile(): POST /api/surveys/{survey_id}/gcp-file (diagram 9)
    end
    U->>R: api.triggerProcessing(): POST /api/surveys/{survey_id}/process
    R-->>U: the queued job (diagram 6)
    U->>F: opens the flight page, /surveys/{survey_id}
  end
```

Worth knowing:

- A batch that fails is sent again after 2, 5, 15 and 30 seconds (`sendBatch`). An answer that refuses the files (4xx) is not retried.
- If the upload stops anyway, pressing Upload again with the same photos carries on in the same flight (`unfinishedUpload`), and only the missing photos are sent. A flight counts as unfinished while it is `PENDING` or `UPLOADING` and no job has started. DJI file names carry the time each photo was taken, so a matching name means the same flight.
- The button turns grey as soon as it is pressed, so a double click can't start two uploads into two flights.
- The flight plan and the GCP file go in before processing starts, so the maps use them. If one can't be used, the flight page says why (`outline_error`, `gcp_error`).

---

## 6. The quick map

**What it shows.** The quick-map job, from the start request to "Ready", while the flight page shows the progress (Code Map 3.8 and 3.19).

```mermaid
sequenceDiagram
  autonumber
  participant FP as Flight page<br/>useProcessingJob.ts
  participant R as routers/surveys.py
  participant JR as job_runner<br/>quick-map thread
  participant PS as processing_service<br/>run_full_pipeline
  participant SV as Services
  participant DB as SQLite
  participant NT as notify_service

  FP->>R: POST /api/surveys/{survey_id}/process
  R->>JR: enqueue(db, survey, STEPS, run_full_pipeline)
  JR->>DB: the job QUEUED (processing_service.queue)
  JR-)JR: submit(): the job id goes to the "quick" pool (1 thread)
  R-->>FP: the job
  par the flight page asks every 2 seconds
    loop while isJobActive(job)
      FP->>R: GET /api/surveys/{survey_id}/job
      R->>DB: latest_job, job_progress, queue_service.position
      R-->>FP: status, steps, percent, place in line
    end
  and the worker thread
    JR->>PS: _run(): processing_service.start(), then run_full_pipeline()
    alt every step works
      PS->>DB: steps images_uploaded and metadata_extracted done<br/>(the photos were read during the upload)
      PS->>SV: survey_service.update_field_boundary_from_images()
      PS->>DB: step processing_field done
      PS->>SV: mosaic_service.build_quick_mosaics()<br/>RGB, NDVI, NDRE, GNDVI on the GPU
      PS->>SV: tile_service.build_survey_tiles()
      PS->>SV: build_photogrammetry_products():<br/>gcp_service.detect_and_store()
      PS->>DB: step generating_orthomosaic done
      PS->>SV: analysis_service.analyze_survey()
      PS->>DB: step ai_analysis done, survey COMPLETED
      PS->>DB: step digital_twin_ready done, job COMPLETED
      PS->>NT: map_ready(survey, detailed=False)
      JR->>JR: _queue_detailed_map() (diagram 8)
      JR->>JR: _look_up_outside_data() (diagram 12)
    else a step fails
      JR->>DB: mark_failed(): the flight's problem in plain words,<br/>or UNEXPECTED_FAILURE. Survey FAILED.
    end
  end
  FP->>FP: the job has ended: reloads the survey, photos,<br/>maps, availability and outline
```

Worth knowing:

- The progress bar's percent comes from `STEP_WEIGHTS`: building the map is about 81 % of a quick map. Inside a step, `progress.report` gives the live share and the line under the bar, such as "Placing the photos on the map - 340 of 850 photos".
- The "quick" pool has one thread, so quick maps run one at a time and never wait behind a detailed map.
- While more of the computer's RAM is in use than the limit allows, `progress.report` holds the job and the line under the bar says "Waiting for free memory". After 2 minutes the job fails with a message that says why (Code Map 3.26).
- The e-mail is sent only when a mail server is set up, and a failed e-mail never fails the job (Code Map 3.22).
- Staff can rebuild the map (`POST .../mosaic`, `run_mosaic_job`) or recompute the crop health (`POST /api/analysis/{survey_id}/recompute`, `run_analysis_job`). Those jobs take the same path, with fewer steps.

---

## 7. A processing job's states

**What it shows.** The `status` of a row in `processing_jobs`, and what changes it.

```mermaid
stateDiagram-v2
  [*] --> PENDING: POST /api/surveys (create_job)
  PENDING --> UPLOADING: the first photos arrive
  PENDING --> QUEUED: process (job_runner.enqueue)
  UPLOADING --> QUEUED: process (job_runner.enqueue)
  QUEUED --> Working: a worker thread starts it
  QUEUED --> FAILED: staff take it out of the line
  state Working {
    [*] --> PROCESSING
    PROCESSING --> GENERATING_ORTHOMOSAIC: step generating_orthomosaic
    GENERATING_ORTHOMOSAIC --> GENERATING_ANALYSIS: step ai_analysis
    GENERATING_ANALYSIS --> PROCESSING: step digital_twin_ready
  }
  Working --> COMPLETED: the last step is done
  Working --> FAILED: an error, or the backend restarted
  COMPLETED --> [*]
  FAILED --> [*]
```

Worth knowing:

- The states inside "Working" are those of the quick map (`STEP_STATUS`). Detailed-map and GCP jobs stay `PROCESSING` from start to end.
- "Try again" after `FAILED` makes a new job. A failed job is never started again.
- A detailed map waiting for its hours (`AGROTWIN_ODM_HOURS`) stays `QUEUED`.
- `queue_service.cancel` stops only a `QUEUED` job: the staff Queue page, `POST /api/queue/{job_id}/cancel`.

---

## 8. The detailed map (OpenDroneMap)

**What it shows.** How the detailed map is queued after a quick map, and how OpenDroneMap runs in Docker (Code Map 3.9).

```mermaid
sequenceDiagram
  autonumber
  participant JR as job_runner
  participant QS as queue_service
  participant PS as processing_service<br/>run_detailed_pipeline
  participant ODS as odm_service
  participant D as Docker<br/>OpenDroneMap image
  participant SV as Services
  participant DB as SQLite
  participant NT as notify_service

  JR->>ODS: _queue_detailed_map(): wants_detailed_map(survey)?
  Note right of ODS: yes when detailed maps are on,<br/>the flight has no detailed map yet,<br/>and 20 or more photos have GPS
  alt no
    ODS-->>JR: nothing to do
  else yes
    JR->>DB: enqueue_detailed(): a new job, QUEUED
    JR-)JR: submit() to the "detailed" pool (AGROTWIN_ODM_WORKERS threads)
    loop until in_hours(), checked every 60 s
      JR->>QS: in_hours()? Only when AGROTWIN_ODM_HOURS is set
    end
    JR->>PS: run_detailed_pipeline(db, job)
    PS->>ODS: run_folder(): carry on a cut-off run, or start clean
    PS->>ODS: prepare(): copies of the photos, DJI MakerNote hidden
    PS->>DB: step odm_prepare done
    PS->>ODS: odm_args(), then run()
    ODS->>ODS: ram_for_map(): the RAM left under the limit.<br/>Under 2 GB: stop with a message
    ODS->>D: docker run --rm --gpus all --memory (that RAM)<br/>-v project:/datasets/code ...
    loop each OpenDroneMap stage (hours in all)
      D-->>ODS: log lines, also written to agrotwin_odm.log
      ODS->>PS: on_stage(i, n, words)
      PS->>DB: step note "... (stage i of n)" for the progress bar
    end
    alt OpenDroneMap made the map
      D-->>ODS: exit code 0 and odm_orthophoto.tif
      PS->>ODS: promote_run()
      PS->>DB: step odm_reconstruction done
      PS->>ODS: import_run(): orthophoto, DSM, DTM,<br/>3D model, point cloud, map tiles
      PS->>ODS: drop_photo_copies(), drop_old_run()
      PS->>DB: step odm_import done
      PS->>SV: build_photogrammetry_products(): band maps on<br/>ODM's cameras, their tiles, targets, GCP line-up
      PS->>DB: step odm_bands done
      PS->>SV: analysis_service.analyze_survey() on the detailed map
      PS->>DB: steps detailed_analysis and detailed_ready done
      PS->>NT: map_ready(survey, detailed=True)
    else it failed, or ran longer than AGROTWIN_ODM_TIMEOUT_HOURS
      ODS-->>JR: an error. Too little overlap, or running out of<br/>RAM or GPU memory, gives a FlightProblem.
      JR->>DB: mark_failed(): DETAILED_FAILURE. The quick map stays.
    end
  end
```

Worth knowing:

- The quick map stays on screen until the detailed map is ready. A run that fails leaves the current maps untouched.
- The container is named `agrotwin-odm-{survey_id}`, so it can be found with `docker ps`.
- The container may use only the RAM that was left under the limit when it started (Code Map 3.26). If it needs more, Docker stops it (exit 137) and the message says it ran out of memory. Docker can't limit its GPU memory.
- Exit code 125 means Docker itself could not start the container, usually because Docker can't reach the GPU. The message then names the NVIDIA Container Toolkit.
- Staff can start a detailed map by hand: `POST /api/surveys/{survey_id}/detailed` (`make_detailed_map`) calls `enqueue_detailed` too.

---

## 9. Adding a GCP file

**What it shows.** The farmer adds the measured positions of the ground targets on the flight page. The map is then moved onto them (Code Map 3.11).

```mermaid
sequenceDiagram
  autonumber
  actor F as Farmer
  participant C as GCP card<br/>GcpCard.tsx
  participant R as routers/surveys.py<br/>upload_gcp_file
  participant GF as gcp_file_service
  participant DB as SQLite
  participant JR as job_runner<br/>run_gcp_job
  participant GC as gcp_correction_service
  participant AS as analysis_service

  F->>C: chooses a CSV or gcp_list.txt
  C->>R: POST /api/surveys/{survey_id}/gcp-file (dry_run true)
  R->>GF: parse(), check_near(): are the points near the photos?
  R-->>C: format, coordinate system, the points,<br/>or 422 with what is wrong
  F->>C: RTK or handheld, then confirms
  C->>R: POST /api/surveys/{survey_id}/gcp-file
  R->>GF: parse(), check_near()
  R->>DB: replaces the flight's "surveyed" ground_control_points
  R->>R: keeps the file and gcp.json in data/surveys/{survey_id}/gcp/
  alt the flight has a map that can be moved (correctable)
    R->>JR: enqueue(GCP_STEPS, run_gcp_job)
    R-->>C: queued true
    JR->>GC: restore(): the map as it was made
    JR->>GC: align(): onto the surveyed points,<br/>with the error before and after
    JR->>AS: analyze_survey() again
  else no detailed or imported map yet
    R-->>C: queued false
    Note right of R: a later detailed map uses the file:<br/>odm_service.farmer_gcp_list()
  end
```

Worth knowing:

- "Correctable" maps are detailed maps and imported maps saved as GeoTIFF (`CORRECTABLE_SOURCES`). The quick map is placed by GPS and is not moved.
- Removing the file (`DELETE /api/surveys/{survey_id}/gcp-file`) runs the same job, which puts the map back where it was made.

---

## 10. Opening the field map

**What it shows.** What the Digital Twin page loads, and how a map tile reaches the viewer after the access check (Code Map 3.14 and 3.15).

```mermaid
sequenceDiagram
  autonumber
  actor P as Person
  participant DT as Digital Twin page<br/>digital-twin/page.tsx
  participant C as CesiumJS layers<br/>SurveyImageryLayer.tsx
  participant R as Backend routers
  participant FF as Web app file routes<br/>lib/server/fieldFiles.ts
  participant Disk as data/field-files/

  P->>DT: "Open field map"
  DT->>R: GET /api/fields/{field_id}<br/>GET /api/fields/{field_id}/surveys
  R-->>DT: the field (latest_survey_id) and its flights
  DT->>DT: the flight: ?survey= in the address, else the latest
  par loaded at the same time
    DT->>R: GET /api/surveys/{survey_id}/assets
  and
    DT->>R: GET /api/surveys/{survey_id}/images
  and
    DT->>R: GET /api/analysis/{survey_id}
  and
    DT->>R: GET /api/surveys/{survey_id}/gcps
  and
    DT->>R: GET /api/surveys/{survey_id}/job (useProcessingJob)
  end
  DT->>DT: selectViewerAssets(): the file for each layer,<br/>the detailed map before the quick map
  DT->>C: the layers that are switched on
  C->>FF: GET /tiles/{survey_id}/{layer}/tilemeta.json
  FF->>R: GET /api/auth/file-access<br/>X-Original-URI and the cookie
  alt this user may see the flight
    R-->>FF: 204 (remembered for a minute)
    FF->>Disk: reads the file
    FF-->>C: tilemeta.json: zoom levels, bounds, format
    loop each tile the view needs
      C->>FF: GET /tiles/{survey_id}/{layer}/{z}/{x}/{y}.webp or .png
      FF->>Disk: reads the tile
      FF-->>C: the tile
    end
  else not signed in, or another farmer's flight
    R-->>FF: 401 or 403
    FF-->>C: 401, or 404 so the flight looks missing
  end
```

Worth knowing:

- `proxy.ts` first checks that a session cookie exists. A request without one gets 401 before `fieldFiles.ts` runs.
- When a layer has no tiles, the viewer shows one picture of the map instead: `GET /api/surveys/{survey_id}/assets/{asset_id}/preview`.
- The 3D Twin and Photorealistic views load 3D Tiles the same way, from `/models/{survey_id}/...` and `/splats/{survey_id}/tileset.json`.
- On the university server, nginx serves these files and asks the same `GET /api/auth/file-access` (`deploy/nginx/agrotwin.conf`).
- Photo maps are cut into `.webp` tiles and the other maps into `.png` tiles (`tile_service`). `tilemeta.json` says which.

---

## 11. Ask AI

**What it shows.** How a question becomes an answer, with Ollama or with the built-in template, and how the field map's Ask AI gets numbered pins (Code Map 3.21).

```mermaid
sequenceDiagram
  autonumber
  actor F as Farmer
  participant AI as Ask AI page<br/>app/ask-ai/page.tsx,<br/>or the field map's AskMapPanel
  participant R as routers/analysis.py<br/>ask_assistant
  participant P as map_places
  participant L as llm_service
  participant RAG as rag_service
  participant KB as backend/app/knowledge/<br/>18 notes
  participant O as Ollama

  F->>AI: picks a flight, types a question
  AI->>R: POST /api/analysis/{survey_id}/ask
  R->>R: the flight's latest analysis_results row
  R->>L: build_field_context(survey, field, result)
  Note right of L: the measured results, the field's previous flight,<br/>and the weather, soil and satellite data already kept
  opt from the field map: places true
    R->>P: candidates(survey, field, result, question)
    P-->>R: the places this flight measured: spots, weeds, targets,<br/>the field's parts, photos and coordinates named in the question
    R->>P: pick_for_question(question, places)
    P-->>R: the places the question asks for
  end
  R->>L: answer_question(question, context, places, picks)
  L->>RAG: search(question, k=5)
  RAG->>KB: the notes' index, built again when a note changes
  RAG-->>L: the best-matching passages (BM25 score)
  opt the flight has crop-health results (analysis_available)
    L->>O: GET /api/tags on AGROTWIN_OLLAMA_BASE_URL,<br/>then ports 11435 and 11434 (_resolve_ollama)
    O-->>L: the installed models
    L->>O: POST /api/generate: rules, field context, passages,<br/>the numbered places (prompt_text), question
    O-->>L: the answer, with tags like [P3] for places
  end
  alt Ollama answered
    L-->>R: the answer, responder "ollama:" + model, the sources
  else no Ollama, no results, or Ollama failed
    L->>L: _template_answer() and the two best passages;<br/>with places, it points to the picks (describe)
    L-->>R: the answer, responder "template", the sources
  end
  opt from the field map
    R->>P: resolve(answer, places, picks)
    P-->>R: tags numbered 1, 2, 3 in order, unknown ones dropped,<br/>missing picks added, and the pins
  end
  R-->>AI: question, answer, responder, sources, context_used, places
  AI-->>F: the answer (lib/markdown.tsx) and its sources
  opt the field map
    AI-->>F: a numbered pin per place (PlaceLayer); a number or pin flies the map there
  end
```

Worth knowing:

- The backend finds Ollama on its own port 11434 too, so no setting is needed on one machine. `AGROTWIN_OLLAMA_BASE_URL` is for Ollama on another machine or port.
- It uses `AGROTWIN_OLLAMA_MODEL` (`llama3.2:3b`) when it is installed, else a model with the same first name, else the first one installed.
- Ask AI never looks anything up on the internet: the weather, soil and satellite data are what diagram 12 already kept.
- A pin only goes where the flight measured something, or where the question named a photo or typed coordinates: the model picks from the numbered list and never writes coordinates.

---

## 12. Weather, soil and satellite data

**What it shows.** The lookups that start after a quick map, and how the field page's cards get their data (Code Map 3.20).

```mermaid
sequenceDiagram
  autonumber
  participant JR as job_runner<br/>_look_up_outside_data
  participant SVC as weather_service<br/>soil_service<br/>satellite_service
  participant X as external_data<br/>3 background threads
  participant OUT as Open-Meteo, USDA soil,<br/>Earth Search (Sentinel-2)
  participant DB as SQLite
  participant FR as routers/fields.py
  participant FP as Field page cards<br/>SprayWeatherCard, SoilCard,<br/>SatelliteCard

  JR->>SVC: flight_weather(survey), soil(field), timeline(field)
  SVC->>X: start("weather:" + survey id, lookup_flight)
  SVC->>X: start("soil:" + field id, lookup)
  SVC->>X: start("satellite:" + field id, lookup)
  Note right of X: nothing starts when AGROTWIN_EXTERNAL_DATA=false<br/>or the same lookup already runs
  par in the background, once
    X->>OUT: the weather at the flight's time and place (about 5 km)
    OUT-->>X: wind, gusts, cloud, temperature, rain
    X->>DB: surveys.weather_json
  and
    X->>OUT: the soil in a box a little larger than the field
    OUT-->>X: soil units
    X->>DB: fields.soil_json
  and
    X->>OUT: this season's Sentinel-2 passes over the field
    OUT-->>X: the field's greenness on each clear pass
    X->>DB: fields.satellite_json
  end
  FP->>FR: GET /api/fields/{field_id}/soil and /satellite
  FR->>SVC: soil(field), timeline(field)
  SVC-->>FP: the kept answer, or "fetching" while a lookup runs
  FP->>FR: GET /api/fields/{field_id}/spray-weather
  FR->>SVC: weather_service.spray_forecast(lat, lon)
  alt asked in the last 30 minutes for this place
    SVC-->>FP: the kept forecast
  else not asked lately
    SVC->>OUT: the next 48 hours from Open-Meteo
    OUT-->>SVC: hourly weather
    SVC-->>FP: each hour good, marginal, bad or night, and the spray windows
  end
```

Worth knowing:

- Only what a lookup needs leaves the server: a position rounded to about 5 km for the weather, and a box around the field for the soil and the satellites. The field's outline, name and farmer are never sent.
- A lookup that failed is tried again after 6 hours (`RETRY_AFTER`).
- The spray forecast is the one lookup a page waits for. It is kept in memory for 30 minutes per rounded position.

---

## 13. The phone app: signing in and opening the map

**What it shows.** How the phone app signs in with a token, and how the 3D map, a web page inside the app, gets its own sign-in (Code Map 3.15 and 3.25).

```mermaid
sequenceDiagram
  autonumber
  actor F as Farmer
  participant App as Phone app<br/>AuthProvider, apiClient.ts
  participant SS as Secure storage<br/>authStore
  participant R as Backend<br/>routers/auth.py
  participant WV as WebView<br/>DigitalTwinWebView.tsx
  participant H as Web app<br/>app/auth/handoff/route.ts
  participant DT as Digital Twin page

  F->>App: e-mail and password (app/login.tsx)
  App->>R: POST /api/auth/login (services/auth.ts)
  R-->>App: the user and the token
  App->>SS: setSession(token, user)
  Note over App,R: later calls send "Authorization: Bearer" + the token.<br/>A 401 signs the app out (setUnauthorizedHandler).
  F->>App: opens a flight's map
  App->>R: POST /api/auth/handoff, with the token
  R-->>App: a one-time code, valid 60 s, kept in the backend's memory
  App->>WV: opens /auth/handoff with the code and next = the map page
  WV->>H: GET /auth/handoff
  H->>R: POST /api/auth/handoff/redeem with the code
  alt the code is valid and unused
    R-->>H: a new session for the WebView
    H-->>WV: the cookie agrotwin_session and a redirect to next
    WV->>DT: /fields/{field_id}/digital-twin (diagram 10)
    DT-)App: messages through hostBridge.ts and digitalTwinBridge.ts
  else expired or used already
    H-->>WV: a redirect to /login
  end
```

Worth knowing:

- A WebView keeps its own cookies, so it can't use the app's token. The one-time code turns the app's sign-in into a cookie sign-in for the WebView.
- Codes live in the backend's memory, which works with one backend process. Several processes would need a shared store.
- The phone app calls the backend directly (`EXPO_PUBLIC_API_URL`, port 8000), not through the web app.

---

## 14. Keeping the diagrams up to date

When a flow changes, change its diagram in the same commit, and check:

- The names on the arrows are still in the code (search for each one).
- The steps in diagrams 6 and 8 match `STEPS` and `DETAILED_STEPS` in `backend/app/services/processing_service.py`.
- The states in diagram 7 match `STEP_STATUS` and `WORKER_STATUSES`.
- The checks in diagram 4 match the `dependencies` of the routers in `backend/app/routers/`.
- The diagram still draws: paste it into a Mermaid viewer. Inside a Mermaid diagram, avoid `;` and `#` in text: Mermaid reads them as syntax.
