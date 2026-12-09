import asyncio

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .config import Settings
from .importer import ImportError_, run_import, validate_source
from .pipeline import TRANSCRIPT_FILE, Pipeline
from .report import REPORT_FILE, Report, ReportEdit, apply_edit
from .storage import ACTIVE_STATUSES, RecordingMeta, Status, Store, write_json_atomic

router = APIRouter()


class ImportRequest(BaseModel):
    path: str


class ApiKeyRequest(BaseModel):
    api_key: str | None


class SettingsInfo(BaseModel):
    provider: str
    has_api_key: bool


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
        src, size, duration = await asyncio.to_thread(validate_source, body.path)
    except ImportError_ as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    store, pipeline = _store(request), _pipeline(request)
    meta = store.create(src, size, duration)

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
    report = apply_edit(Report.model_validate_json(path.read_text(encoding="utf-8")), edit)
    write_json_atomic(path, report.model_dump_json(indent=2))
    return report


@router.delete("/recordings/{rec_id}", status_code=204)
def delete_recording(rec_id: str, request: Request) -> None:
    if not _store(request).delete(rec_id):
        raise HTTPException(status_code=404, detail="Recording not found")


@router.get("/settings")
def get_settings(request: Request) -> SettingsInfo:
    s = _settings(request)
    return SettingsInfo(provider=s.ai_provider, has_api_key=bool(s.openai_api_key))


@router.put("/settings/api-key", status_code=204)
def set_api_key(body: ApiKeyRequest, request: Request) -> None:
    """Electron pushes the key (decrypted from safeStorage) here; it is kept in memory only."""
    _settings(request).openai_api_key = (body.api_key or "").strip() or None
