import asyncio
import re
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .ai import openai_models
from .ai.openai_models import ModelOption
from .config import Settings
from .importer import ImportError_, find_duplicate, fingerprint, run_import, validate_source
from .pipeline import TRANSCRIPT_FILE, Pipeline
from .report import REPORT_FILE, Report, ReportEdit, UnknownHighlight, apply_edit
from .storage import ACTIVE_STATUSES, RecordingMeta, Status, Store, write_json_atomic
from .video import HIGHLIGHTS_DIR

router = APIRouter()


class ImportRequest(BaseModel):
    path: str
    # False: a file that was imported before is refused with 409 (see import_recording).
    allow_duplicate: bool = False


CloudProvider = Literal["openai", "openrouter"]


class ApiKeyRequest(BaseModel):
    api_key: str | None
    provider: CloudProvider = "openai"


MODEL_ID = r"^[A-Za-z0-9][\w.:/-]{0,99}$"


class UserSettings(BaseModel):
    cloud_provider: CloudProvider
    transcription_model: str = Field(pattern=MODEL_ID)
    report_model: str = Field(pattern=MODEL_ID)
    video_model: str = Field(pattern=MODEL_ID)
    video_analysis_enabled: bool
    alignment_enabled: bool  # WhisperX timing of text-only transcripts, on this computer


class ModelCatalog(BaseModel):
    transcription: list[ModelOption]
    report: list[ModelOption]
    video: list[ModelOption]


class SettingsInfo(UserSettings):
    provider: str  # in use: "fake" (DOMONO_AI_PROVIDER=fake), else cloud_provider
    has_api_key: bool  # for cloud_provider
    models: ModelCatalog


FRAME_NAME = re.compile(r"^[\w-]+\.jpg$")
VIDEO_TYPES = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
}


def _store(request: Request) -> Store:
    return request.app.state.store


def _pipeline(request: Request) -> Pipeline:
    return request.app.state.pipeline


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _get(request: Request, rec_id: str) -> RecordingMeta:
    meta = _store(request).get(rec_id)
    if meta is None:
        raise HTTPException(status_code=404, detail="Recording not found")
    return meta


def _spawn(request: Request, coro) -> None:
    # Keep a reference so the task isn't garbage-collected mid-flight.
    tasks: set[asyncio.Task] = request.app.state.tasks
    task = asyncio.create_task(coro)
    tasks.add(task)
    task.add_done_callback(tasks.discard)


@router.post("/recordings", status_code=201)
async def import_recording(body: ImportRequest, request: Request) -> RecordingMeta:
    try:
        src, size, info = await asyncio.to_thread(
            validate_source, body.path, _settings(request).video_analysis_enabled
        )
    except ImportError_ as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    store, pipeline = _store(request), _pipeline(request)
    try:
        fp = await asyncio.to_thread(fingerprint, src, size)
    except OSError as e:
        raise HTTPException(status_code=400, detail=f"Could not read the file: {e}") from e
    if not body.allow_duplicate:
        existing = await asyncio.to_thread(find_duplicate, store, fp, size)
        if existing is not None:
            # The UI offers to open the existing recording or to import the file again.
            raise HTTPException(
                status_code=409,
                detail={
                    "message": f"This file was already imported as {existing.original_name}.",
                    "existing": existing.model_dump(mode="json"),
                },
            )
    meta = store.create(src, size, info.duration_s, info.has_audio, info.has_video, fp)

    async def import_then_process() -> None:
        if await run_import(store, meta.id):
            await pipeline.run(meta.id)

    _spawn(request, import_then_process())
    return meta


@router.get("/recordings")
def list_recordings(request: Request) -> list[RecordingMeta]:
    return _store(request).list()


@router.get("/recordings/{rec_id}")
def get_recording(rec_id: str, request: Request) -> RecordingMeta:
    return _get(request, rec_id)


@router.post("/recordings/{rec_id}/process", status_code=202)
async def process_recording(rec_id: str, request: Request) -> RecordingMeta:
    """(Re)run processing after a failure or a new API key; resumes from a saved transcript."""
    meta = _get(request, rec_id)
    if meta.status in ACTIVE_STATUSES:
        raise HTTPException(status_code=409, detail="This recording is already being processed.")
    if meta.status == Status.READY:
        # Re-running would overwrite the report, including the user's edits.
        raise HTTPException(status_code=409, detail="This recording already has a report.")
    store = _store(request)
    if not (store.dir(rec_id) / meta.video_file).is_file():
        raise HTTPException(
            status_code=409,
            detail="The video was not imported completely. Delete it and import it again.",
        )
    # Mark active before returning (no await in between), so a double click can't start two jobs.
    pipeline = _pipeline(request)
    meta = store.update(rec_id, status=pipeline.first_status(rec_id), progress=0.0, error=None)
    _spawn(request, pipeline.run(rec_id))
    return meta


@router.get("/recordings/{rec_id}/transcript")
def get_transcript(rec_id: str, request: Request) -> FileResponse:
    _get(request, rec_id)
    path = _store(request).dir(rec_id) / TRANSCRIPT_FILE
    if not path.is_file():
        raise HTTPException(status_code=404, detail="No transcript yet")
    return FileResponse(path, media_type="application/json")


@router.get("/recordings/{rec_id}/report")
def get_report(rec_id: str, request: Request) -> FileResponse:
    _get(request, rec_id)
    path = _store(request).dir(rec_id) / REPORT_FILE
    if not path.is_file():
        raise HTTPException(status_code=404, detail="No report yet")
    return FileResponse(path, media_type="application/json")


@router.put("/recordings/{rec_id}/report")
def save_report(rec_id: str, edit: ReportEdit, request: Request) -> Report:
    """Save the user's edits. Generation metadata is kept; updated_at is set."""
    meta = _get(request, rec_id)
    path = _store(request).dir(rec_id) / REPORT_FILE
    if meta.status != Status.READY or not path.is_file():
        raise HTTPException(status_code=409, detail="This recording has no report to edit yet.")
    before = Report.model_validate_json(path.read_text(encoding="utf-8"))
    try:
        report = apply_edit(before, edit)
    except UnknownHighlight as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    write_json_atomic(path, report.model_dump_json(indent=2))
    # Frames of removed highlights are deleted, so the saved report is all that's kept.
    kept = {h.frame for h in report.video_highlights}
    for h in before.video_highlights:
        if h.frame not in kept and FRAME_NAME.match(h.frame):
            (path.parent / HIGHLIGHTS_DIR / h.frame).unlink(missing_ok=True)
    return report


# <video> and <img> can't send the X-Auth-Token header, so these two routes also accept the
# token as ?token= (see main.MEDIA_PATH).


@router.get("/recordings/{rec_id}/video")
def get_video(rec_id: str, request: Request) -> FileResponse:
    """The imported video, with HTTP Range support so the player can seek."""
    meta = _get(request, rec_id)
    path = _store(request).dir(rec_id) / meta.video_file
    if not path.is_file():
        raise HTTPException(status_code=404, detail="The video has not been imported yet")
    media_type = VIDEO_TYPES.get(path.suffix.lower(), "application/octet-stream")
    return FileResponse(path, media_type=media_type)


@router.get("/recordings/{rec_id}/video-file")
def get_video_file(rec_id: str, request: Request) -> dict:
    """Where the video is stored, for Electron to open it in the OS default player."""
    meta = _get(request, rec_id)
    path = _store(request).dir(rec_id) / meta.video_file
    if not path.is_file():
        raise HTTPException(status_code=404, detail="The video has not been imported yet")
    return {"path": str(path.resolve())}


@router.get("/recordings/{rec_id}/frames/{name}")
def get_frame(rec_id: str, name: str, request: Request) -> FileResponse:
    _get(request, rec_id)
    path = _store(request).dir(rec_id) / HIGHLIGHTS_DIR / name
    if not FRAME_NAME.match(name) or not path.is_file():
        raise HTTPException(status_code=404, detail="Frame not found")
    return FileResponse(path, media_type="image/jpeg")


@router.delete("/recordings/{rec_id}", status_code=204)
def delete_recording(rec_id: str, request: Request) -> None:
    if not _store(request).delete(rec_id):
        raise HTTPException(status_code=404, detail="Recording not found")


def _settings_info(s: Settings) -> SettingsInfo:
    return SettingsInfo(
        provider=s.provider,
        has_api_key=bool(s.api_key),
        cloud_provider=s.cloud_provider,
        transcription_model=s.transcription_model,
        report_model=s.report_model,
        video_model=s.video_model,
        video_analysis_enabled=s.video_analysis_enabled,
        alignment_enabled=s.alignment_enabled,
        models=ModelCatalog(
            transcription=openai_models.TRANSCRIPTION_MODELS,
            report=openai_models.REPORT_MODELS,
            video=openai_models.VIDEO_MODELS,
        ),
    )


@router.get("/settings")
def get_settings(request: Request) -> SettingsInfo:
    return _settings_info(_settings(request))


@router.put("/settings")
def put_settings(body: UserSettings, request: Request) -> SettingsInfo:
    """Provider, models and the video analysis switch; saved to settings.json, used by the
    next run."""
    s = _settings(request)
    for key, value in body.model_dump().items():
        setattr(s, key, value)
    s.save_user_settings()
    return _settings_info(s)


@router.put("/settings/api-key", status_code=204)
def set_api_key(body: ApiKeyRequest, request: Request) -> None:
    """Electron pushes the key (decrypted from safeStorage) here; it is kept in memory only."""
    key = (body.api_key or "").strip() or None
    setattr(_settings(request), f"{body.provider}_api_key", key)
