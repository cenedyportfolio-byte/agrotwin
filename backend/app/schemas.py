from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.services.limits import HIGHEST, LOWEST


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    email: str
    name: str | None = None
    role: str
    is_active: bool = True
    created_at: datetime
    consent_version: str | None = None  # the data agreement accepted (a hash of its text)
    consent_at: datetime | None = None
    consent_required: bool = False  # a farmer who must accept the current agreement first


class AgreementOut(BaseModel):
    """The data agreement in force (agreement_service)."""
    version: str
    title: str
    text: str
    accepted: bool  # by the signed-in user, this version
    accepted_at: datetime | None = None


class AgreementAccept(BaseModel):
    version: str  # the version read: a changed agreement is read again


class AccountDelete(BaseModel):
    password: str
    confirm: str  # the word DELETE, typed


class AccountDeleteByAdmin(BaseModel):
    confirm: str  # the account's email, typed


class LoginRequest(BaseModel):
    email: str
    password: str
    # the web sign-in's "Keep this device signed in": off (a shared computer),
    # the cookie ends with the browser session instead of lasting session_days
    remember: bool = True


class LoginResponse(BaseModel):
    user: UserOut
    token: str  # the mobile app sends it as a Bearer header; the web app uses the cookie


class HandoffRedeem(BaseModel):
    code: str


class PasswordChange(BaseModel):
    current_password: str
    new_password: str


class UserCreate(BaseModel):
    email: str
    name: str | None = None
    role: str = "farmer"
    password: str


class UserUpdate(BaseModel):
    name: str | None = None
    role: str | None = None
    is_active: bool | None = None
    password: str | None = None  # an admin setting a new password (signs the user out everywhere)


class FarmOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    location_name: str | None = None
    created_at: datetime


class FieldCreate(BaseModel):
    farm_id: str | None = None
    name: str
    crop_type: str = "soybean"
    owner_id: str | None = None  # staff creating a field for a farmer


class FieldUpdate(BaseModel):
    name: str | None = None
    crop_type: str | None = None
    owner_id: str | None = None  # staff only: move the field to this farmer's farm


class FieldOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    farm_id: str
    name: str
    crop_type: str
    boundary_geojson: str | None = None
    area_hectares: float | None = None
    center_lat: float | None = None
    center_lon: float | None = None
    boundary_source: str | None = None  # None: estimated from the photos; "flight_plan"
    boundary_file: str | None = None
    created_at: datetime


class FieldSummary(FieldOut):
    owner_id: str | None = None
    owner_name: str | None = None
    latest_survey_id: str | None = None
    latest_survey_status: str | None = None
    healthy_area_percent: float | None = None
    attention_area_percent: float | None = None
    problem_area_percent: float | None = None
    analysis_method: str | None = None
    analysis_is_mock: bool | None = None
    county: str | None = None  # "Putnam County, TN" (county_service; US only)


class BoundaryFileInfo(BaseModel):
    """What was read from a flight-plan file (boundary_file_service)."""
    filename: str | None = None
    kind: str
    area_hectares: float
    notes: list[str] = []


class BoundaryFileResult(BaseModel):
    field: FieldSummary
    kind: str | None = None
    notes: list[str] = []
    rechecking: int = 0  # flights whose crop health is being checked again on the new outline


class FlightCheckItem(BaseModel):
    key: str  # height | detail | angle | front_overlap | side_overlap | coverage | sun | weather | gps | bands | days
    label: str
    status: str  # ok | warn (advice for the next flight) | info
    value: str
    target: str | None = None
    message: str | None = None


class FlightCheckOut(BaseModel):
    """How the flight was flown, from its photos' own data (flight_check_service)."""
    status: str  # good | check (something to fix next time) | unknown (no flight data)
    summary: str
    frames: int
    items: list[FlightCheckItem]
    pending: bool = False  # the flight's weather is being looked up: ask again shortly


class SurveyCreate(BaseModel):
    field_id: str
    name: str
    drone_model: str | None = None


class SurveyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    field_id: str
    name: str
    survey_date: datetime | None = None
    drone_model: str | None = None
    image_count: int
    frame_count: int = 0
    status: str
    created_at: datetime


class SurveyImageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    survey_id: str
    filename: str
    band: str
    lat: float | None = None
    lon: float | None = None
    altitude_m: float | None = None
    captured_at: datetime | None = None
    width: int | None = None
    height: int | None = None
    frame_key: str | None = None
    vegetation_fraction: float | None = None
    ndvi_mean: float | None = None
    ndre_mean: float | None = None
    gndvi_mean: float | None = None
    gimbal_yaw_deg: float | None = None
    gimbal_pitch_deg: float | None = None
    rel_altitude_m: float | None = None
    rtk_fix: str | None = None
    rtk_std_m: float | None = None


class SurveyAssetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    survey_id: str
    asset_type: str
    format: str | None = None
    bounds_geojson: str | None = None
    source: str
    public_url: str | None = None
    created_at: datetime


class GroundControlPointOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    lat: float
    lon: float
    height_m: float | None = None
    source: str
    score: float | None = None
    size_m: float | None = None
    rtk: bool | None = None


class SurveyAssetsAvailability(BaseModel):
    rgb_images: bool
    gps_metadata: bool
    multispectral: bool
    nir: bool
    red_edge: bool
    thermal: bool
    orthomosaic: bool
    model_3d: bool
    pointcloud: bool
    gnss_ppk: bool
    dsm: bool
    vector_overlays: bool = False
    detailed_map: bool = False  # an OpenDroneMap run is imported: making it again replaces it
    report: bool = False  # that run's PDF report (GET /api/surveys/{id}/report)


class CroppedMapOut(BaseModel):
    """A copy of one of the flight's maps cut along the field outline (crop_service)."""

    kind: str  # detailed | quick
    layer: str  # RGB, NIR, RED_EDGE, NDVI, ...
    filename: str  # GET /api/surveys/{id}/cropped/{filename}
    folder: str
    size_bytes: int
    made_at: datetime


class TrainingOptions(BaseModel):
    """How to cut an orthophoto into training images (training_service.Options)."""

    kind: Literal["detailed", "quick", "imported", "added"] = "detailed"
    layer: str = "RGB"
    also: tuple[str, ...] = Field((), max_length=30)  # layers cut with it, on the same squares
    area: Literal["field", "full"] = "field"
    tile_px: int = Field(1024, ge=256, le=4096)
    overlap_percent: int = Field(0, ge=0, le=50)
    format: Literal["both", "jpg", "png", "tif"] = "both"  # both: a set of JPG and one of TIFF, for each layer
    quality: int = Field(95, ge=50, le=100)
    edges: Literal["shift", "mirror"] = "shift"
    max_empty_percent: int = Field(70, ge=0, le=100)


class TrainingFlightOut(BaseModel):
    id: str
    name: str
    field_name: str | None = None
    survey_date: datetime | None = None


class TrainingOrthophotoOut(BaseModel):
    """An orthophoto added from somebody's disk (training_orthophotos)."""

    id: str  # its folder's name in data/training/
    size_bytes: int  # with the maps added to it
    added_at: datetime
    layers: list[str]  # those maps: NIR, NDVI, ...
    is_rgb: bool  # maps of the same field can be added to it


class TrainingUploadIn(BaseModel):
    filename: str
    size_bytes: int = Field(gt=0)
    # a band or an index of an orthophoto that is there already: its id, and what the map is (NIR, NDVI, ...)
    belongs_to: str | None = None
    layer: str | None = None


class TrainingUploadOut(BaseModel):
    upload_id: str
    received: int  # bytes on the server: the next piece starts here


class TrainingMapOut(BaseModel):
    kind: str
    layer: str
    width: int
    height: int
    gsd_cm: float | None = None
    picture: bool  # colours, not measurements: a JPG or PNG shows them as they are
    grid: str  # the layer whose pixels it is cut in: maps with the same one show the same squares


class TrainingEnhancedOut(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    method: str  # localsr | realesrgan | bicubic (training_upscale.METHODS)
    scale: int
    made_from: str | None = Field(None, alias="from", serialization_alias="made_from")  # the set


class TrainingSetOut(BaseModel):
    name: str
    folder: str
    group: str  # sets with the same one hold the same images of different maps or file types
    made_at: datetime
    images: int
    left_out: int
    rows: int | None = None  # of the grid; None in sets from before this was kept
    columns: int | None = None
    size_bytes: int
    gsd_cm: float | None = None  # of the images
    map_gsd_cm: float | None = None  # of the map: larger when it was enlarged to the RGB map's pixels
    shift_px: float | None = None  # how far its plants are off their place in the RGB images; None: not measured
    options: TrainingOptions
    enhanced: TrainingEnhancedOut | None = None  # made larger by an AI, from another set
    stitched: dict[str, int] | None = None  # the map its pictures were put together to: its place and size
    samples: list[str]  # GET .../sets/{name}/images/{sample}


class TrainingLineOut(BaseModel):
    """The field line pictures are cut inside of (training_line)."""

    made_from: str  # photos | flight_plan | field | drawn | file
    name: str | None = None  # of the field or the file
    chosen: bool  # by somebody, or kept from the first pictures; False: found by itself
    area_hectares: float


class TrainingSourceOut(BaseModel):
    maps: list[TrainingMapOut]
    sets: list[TrainingSetOut]
    line: TrainingLineOut | None = None
    can_have_line: bool  # it has coordinates
    area: Literal["field", "full"]  # what is cut unless somebody says otherwise


class TrainingLineFieldOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    area_hectares: float | None = None


class TrainingLineOnMapOut(BaseModel):
    """The line for drawing: its rings (the outer one, then holes) as corners in
    shares of the map's width and height."""

    width: int  # of the map, in pixels
    height: int
    rings: list[list[tuple[float, float]]]
    line: TrainingLineOut | None = None
    fields: list[TrainingLineFieldOut]  # those in AgroTwin with a line on this ground


Corner = tuple[Annotated[float, Field(ge=-100, le=100)], Annotated[float, Field(ge=-100, le=100)]]


class TrainingLineIn(BaseModel):
    """A line drawn on the picture of the map (rings as in TrainingLineOnMapOut), or that of a field."""

    rings: list[Annotated[list[Corner], Field(max_length=5000)]] | None = Field(None, max_length=100)
    field_id: str | None = None


class TrainingEstimateOut(BaseModel):
    rows: int
    columns: int
    images: int
    left_out: int
    folders: list[str]  # the names of the sets this would make
    joins: str | None = None  # a set that is there already: the new ones get its images
    already: list[str]  # sets that hold these images of one of the maps


class TrainingDeletedOut(BaseModel):
    deleted: str
    files_left: int  # labels and the like, still in the folder


# ── Training OP: AI models, enhancing, labels ────────────────────────────────


class TrainingModelFileOut(BaseModel):
    """An AI model or a program Training OP can use (training_models.CATALOGUE)."""

    id: str
    name: str
    use: Literal["enhance", "label", "words", "train", "program"]
    about: str
    file: str  # its name in the folder, or in Ollama
    url: str
    size_bytes: int
    licence: str
    credit: str | None = None
    state: Literal["missing", "downloading", "ready", "damaged"]
    received_bytes: int = 0
    error: str | None = None  # why the last download ended
    problem: str | None = None  # why this computer can't use it
    get: str | None = None  # the page of the program that is missing for it
    steps: list[str] = []  # how a person gets it, where AgroTwin can't download it
    folder: str | None = None  # where that person puts the file


class TrainingShownOut(BaseModel):
    """A kind of pictures a group can be looked at in."""

    name: str  # of the set
    layer: str
    format: str
    scale: int  # how much larger its pictures are than the labels' pixels
    method: str | None = None  # the AI that made them larger
    title: str
    made_at: str


class TrainingGroupOut(BaseModel):
    """Pictures of the same squares, and how far their labels are."""

    group: str
    images: int
    size: int  # pixels of a picture's side, in which the labels are
    gsd_cm: float | None = None
    counts: dict[str, int]  # open | started | check | done
    shapes: int  # in the finished ones
    shapes_all: int
    classes: list[str]
    shown: list[TrainingShownOut]


class TrainingProjectOut(TrainingGroupOut):
    """A group, and the flight or orthophoto it is from."""

    where: Literal["flights", "orthophotos"]
    source_id: str
    source_name: str
    field_id: str | None = None  # a flight's


class TrainingEnhanceIn(BaseModel):
    method: str
    scale: Literal[2, 4] = 2
    layers: list[str] | None = Field(None, max_length=50)  # None: the photos, or all when there are none
    values: bool = False  # of bands and indices also a set with their measurements, as TIFF
    format: Literal["jpg", "png"] = "jpg"
    quality: int = Field(95, ge=50, le=100)


class TrainingMapLayerOut(BaseModel):
    """A map for the page "Map" (training_map.maps), and where it lies in the orthophoto's pixels."""

    id: str
    layer: str
    method: str | None = None  # how it was enhanced; None: a map as it is
    scale: float  # its pixels for each one of the orthophoto
    left: float
    top: float
    width: float
    height: float
    gsd_cm: float | None = None
    size_bytes: int
    version: str


Pixel = Annotated[float, Field(ge=-100_000, le=100_000)]


class TrainingShape(BaseModel):
    """A label: corners in the pixels of the picture as it was cut."""

    label: str = Field(min_length=1, max_length=60)
    type: Literal["polygon", "rectangle"] = "polygon"
    points: list[tuple[Pixel, Pixel]] = Field(min_length=3, max_length=5000)
    ai: bool = False  # drawn by a model, not looked at yet
    score: float | None = None  # how sure the model was
    more: dict[str, Any] = {}  # what another program keeps with it: sent back as it came


class TrainingLabelsOut(BaseModel):
    name: str
    shapes: list[TrainingShape]
    checked: bool
    state: str
    revision: str
    others: int  # labels of a kind AgroTwin doesn't show (circles, lines): they stay in the file


class TrainingLabelsIn(BaseModel):
    shapes: list[TrainingShape] = Field(max_length=5000)
    checked: bool
    revision: str | None = None  # of the labels this began with; None: whatever is there now


class TrainingLabelsChangedOut(BaseModel):
    """409: somebody else, or the AI, changed them meanwhile."""

    detail: str
    now: TrainingLabelsOut


class TrainingClassIn(BaseModel):
    name: str = Field(max_length=200)
    color: str
    was: str | None = None  # its name until now; None: a new one


class TrainingClassOut(BaseModel):
    name: str
    color: str
    shapes: int


class TrainingLabelImageOut(BaseModel):
    name: str
    row: int
    column: int
    x: int  # its corner in the map
    y: int
    state: Literal["open", "started", "check", "done"]
    shapes: int


class TrainingLabelsOverviewOut(BaseModel):
    group: str
    folder: str
    started: bool
    size: int
    gsd_cm: float | None = None
    shown: list[TrainingShownOut]
    classes: list[TrainingClassOut]
    counts: dict[str, int]
    images: list[TrainingLabelImageOut]


class TrainingNamesIn(BaseModel):
    names: list[str] | None = None  # of pictures; None: all


class TrainingChangedOut(BaseModel):
    changed: int


class TrainingImportOut(BaseModel):
    images: int  # that got labels
    kept: int  # that had some already
    unknown: int  # files of other pictures
    shapes: int


class TrainingProgramOut(BaseModel):
    """X-AnyLabeling (training_xany)."""

    here: bool  # the page is open on the computer where it would open
    problem: str | None = None  # why it can't be opened
    missing: bool  # because it is not on that computer yet
    ended: str | None = None  # what went wrong, when it was opened and ended by itself


class TrainingLabelsOnMapOut(BaseModel):
    classes: list[dict[str, str]]
    shapes: list[list[float]]  # [class, 1 when an AI drew it and nobody looked, x1, y1, x2, y2, ...] in the map's pixels


class TrainingOutlineIn(BaseModel):
    name: str  # of the picture
    points: list[tuple[Pixel, Pixel, Literal[0, 1]]] = Field([], max_length=50)  # 1: on the plant, 0: not part of it
    box: tuple[Pixel, Pixel, Pixel, Pixel] | None = None
    set_name: str | None = None  # the pictures that are looked at
    ai: bool = True  # False: by colour only


class TrainingOutlineOut(BaseModel):
    by: Literal["sam", "colour"]
    best: int
    outlines: list[list[tuple[float, float]]]  # the smallest first


class TrainingFindIn(BaseModel):
    how: Literal["similar", "model", "typed"]
    model: str | None = None  # "model": one of GET /api/training/learned
    text: str = Field("", max_length=300)  # "typed": what to look for, in words
    ai: Literal["sam3", "vlm", "vlm_large", "words"] | None = None  # "typed": who looks for it (training_typed.NEEDS)
    label: str | None = None  # "typed": the class its finds get; None: the first one
    confidence: float = Field(0.35, ge=0.05, le=0.95)


class TrainingFindOneIn(TrainingFindIn):
    name: str


class TrainingProjectIn(BaseModel):
    where: Literal["flights", "orthophotos"]
    source_id: str
    group: str


class TrainingLearnIn(BaseModel):
    name: str = Field(max_length=200)
    projects: list[TrainingProjectIn] = Field(min_length=1, max_length=100)
    layer: str = "RGB"  # the kind of pictures it learns from
    method: str | None = None
    scale: int = 1
    rounds: int = 100


class TrainingLearnedOut(BaseModel):
    """A model that was trained here (training_learn): its model.json."""

    name: str
    made_at: datetime
    classes: list[str]
    pictures: dict[str, Any]  # {layer, method, scale, title, gsd_cm, px}
    sources: list[dict[str, Any]]  # [{group, title, images}]
    images: dict[str, int]  # train, test, without (any weeds)
    shapes: dict[str, int]  # train, test
    own_test: bool  # False: it was tested on the pictures it learned from
    result: dict[str, float]  # precision, recall, map50, map, confidence (to use it with), rounds
    seconds: int
    base: str
    licence: str
    size_bytes: int


class DetectionZoneOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    type: str
    severity: str
    confidence: float
    geometry: dict[str, Any]
    recommended_action: str


class AnalysisResultOut(BaseModel):
    survey_id: str
    analysis_summary: dict[str, float]
    method: str  # ndvi_map | exg_map | ndvi | exg — see analysis_service
    is_mock: bool
    detections: list[DetectionZoneOut]
    # row geometry / canopy closure / weed-candidate status / detectors — see weed_service, detector_service
    metrics: dict[str, Any] = {}


class KnowledgeSource(BaseModel):
    title: str
    section: str
    snippet: str
    score: float


class MapPlaceOut(BaseModel):
    """A numbered pin for the field map's Ask AI (map_places): a place the app
    measured or the farmer typed, never one the model made up."""
    n: int  # the answer's tag [P<n>]
    kind: str  # problem | attention | weed | model | target | part | photo | point
    label: str
    detail: str
    lat: float
    lon: float
    ref_id: str | None = None  # the zone's, target's or photo's id


class AskResponseOut(BaseModel):
    question: str
    answer: str
    responder: str
    sources: list[KnowledgeSource] = []
    context_used: dict[str, Any]
    places: list[MapPlaceOut] = []  # only when asked for (the field map)


class JobQueuePlace(BaseModel):
    """Where a waiting job is in line (queue_service.position)."""
    ahead: int  # jobs running or queued before it on its queue
    wait_minutes: int | None = None  # estimate from recent jobs; None without history
    hours: str | None = None  # "8 pm–6 am": the hours detailed maps start in
    starts_at: str | None = None  # "8 pm": waiting for those hours


class ProcessingJobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    survey_id: str
    status: str
    current_step: str | None = None
    steps: list[dict[str, Any]] = []
    error_message: str | None = None
    error_detail: str | None = None  # technical; the web app shows it to staff only
    created_at: datetime | None = None
    updated_at: datetime | None = None
    queued_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    queue: JobQueuePlace | None = None  # only while it waits
    # {"percent": 0-100 of all the job's work, "step_fraction": 0-1 of the step
    # under way, "detail": "Placing the photos on the map - 340 of 850 photos"}
    progress: dict[str, Any] | None = None


class TrainingJobOut(ProcessingJobOut):
    """A job of Training OP that is not in the database (training_jobs)."""

    kind: str  # enhance | label | learn
    result: dict[str, Any] = {}


class QueueJobOut(BaseModel):
    """A job in the staff queue view (queue_service.overview)."""
    id: str
    survey_id: str
    survey_name: str | None = None
    field_id: str | None = None
    field_name: str | None = None
    owner: str | None = None
    queue: str  # quick | detailed
    kind: str  # "Field map", "Detailed map", …
    status: str
    step: str | None = None
    note: str | None = None
    photos: int = 0
    place: int | None = None  # 1 = next to start on its queue
    wait_minutes: int | None = None
    queued_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error_message: str | None = None


class QueueSettingsOut(BaseModel):
    detailed_enabled: bool
    detailed_status: str | None = None  # why on or off: "Docker is not installed", ...
    detailed_workers: int
    detailed_hours: str | None = None  # "8 pm–6 am"; None: any time
    detailed_hours_setting: str | None = None  # AGROTWIN_ODM_HOURS as written
    detailed_open_now: bool


class QueueOut(BaseModel):
    jobs: list[QueueJobOut]  # running, then waiting in the order they will run
    recent: list[QueueJobOut]  # finished in the last few days, newest first
    settings: QueueSettingsOut


class LimitsIn(BaseModel):
    """How much of the computer AgroTwin may use, in % (limits.py)."""
    ram_percent: int = Field(ge=LOWEST, le=HIGHEST)
    gpu_percent: int = Field(ge=LOWEST, le=HIGHEST)


class LimitsOut(BaseModel):
    ram_percent: int
    gpu_percent: int
    lowest: int
    highest: int
    saved: bool  # chosen on the Settings page; else the environment's (or 90%)
    ram_total_bytes: int | None  # None where the RAM can't be read
    ram_used_bytes: int | None
    gpu_name: str | None  # None without an NVIDIA GPU
    gpu_total_bytes: int | None
    gpu_used_bytes: int | None
