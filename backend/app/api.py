import asyncio

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .importer import ImportError_, run_import, validate_source
from .storage import RecordingMeta, Store

router = APIRouter()


class ImportRequest(BaseModel):
    path: str


def _store(request: Request) -> Store:
    return request.app.state.store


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
    store = _store(request)
    meta = store.create(src, size, duration)
    _spawn(request, run_import(store, meta.id))
    return meta


@router.get("/recordings")
def list_recordings(request: Request) -> list[RecordingMeta]:
    return _store(request).list()


@router.get("/recordings/{rec_id}")
def get_recording(rec_id: str, request: Request) -> RecordingMeta:
    meta = _store(request).get(rec_id)
    if meta is None:
        raise HTTPException(status_code=404, detail="Recording not found")
    return meta


@router.delete("/recordings/{rec_id}", status_code=204)
def delete_recording(rec_id: str, request: Request) -> None:
    if not _store(request).delete(rec_id):
        raise HTTPException(status_code=404, detail="Recording not found")
