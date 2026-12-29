"""Per-recording folders under <data_dir>/recordings/<id>/ with a meta.json describing state."""

import os
import shutil
import threading
import uuid
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel


class Status(StrEnum):
    IMPORTING = "importing"
    IMPORTED = "imported"
    EXTRACTING = "extracting"  # ffmpeg: video -> audio chunks
    TRANSCRIBING = "transcribing"  # STT on the chunks
    TRANSCRIBED = "transcribed"  # transcript saved; the next steps have not finished
    ANALYZING = "analyzing"  # video frames sampled and described (key video highlights)
    GENERATING = "generating"  # LLM drafting the report
    READY = "ready"  # transcript and report saved
    FAILED = "failed"


# A job is running for these: every status but the two final ones (import, transcription and
# report generation run as one job). Keep in sync with ACTIVE in frontend/.../types.ts.
ACTIVE_STATUSES = set(Status) - {Status.READY, Status.FAILED}


class RecordingMeta(BaseModel):
    id: str
    original_name: str
    source_path: str
    video_file: str
    size_bytes: int
    duration_s: float
    has_audio: bool = True  # meta.json files from before video analysis had both
    has_video: bool = True
    imported_at: str
    status: Status
    progress: float = 0.0  # 0..1 within the current status
    error: str | None = None
    # importer.fingerprint of the file; None in meta.json files from before duplicate detection
    # (filled in from the stored copy the first time a same-size file is imported).
    fingerprint: str | None = None


def write_json_atomic(path: Path, data: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(data, encoding="utf-8")
    os.replace(tmp, path)


class Store:
    """Thread-safe access to recordings. In-memory cache is authoritative; meta.json mirrors it."""

    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._items: dict[str, RecordingMeta] = {}
        self._load()

    def _load(self) -> None:
        for meta_path in self.root.glob("*/meta.json"):
            try:
                meta = RecordingMeta.model_validate_json(meta_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if meta.status in ACTIVE_STATUSES:
                # The app was closed or crashed mid-job; nothing is running for it anymore.
                meta.status = Status.FAILED
                meta.error = "Interrupted: the application was closed during processing."
                self._persist(meta)
            self._items[meta.id] = meta

    def dir(self, rec_id: str) -> Path:
        return self.root / rec_id

    def _persist(self, meta: RecordingMeta) -> None:
        write_json_atomic(self.dir(meta.id) / "meta.json", meta.model_dump_json(indent=2))

    def create(
        self,
        source: Path,
        size_bytes: int,
        duration_s: float,
        has_audio: bool = True,
        has_video: bool = True,
        fingerprint: str | None = None,
    ) -> RecordingMeta:
        rec_id = uuid.uuid4().hex[:12]
        self.dir(rec_id).mkdir(parents=True)
        meta = RecordingMeta(
            id=rec_id,
            original_name=source.name,
            source_path=str(source),
            video_file="video" + source.suffix.lower(),
            size_bytes=size_bytes,
            duration_s=duration_s,
            has_audio=has_audio,
            has_video=has_video,
            imported_at=datetime.now(UTC).isoformat(timespec="seconds"),
            status=Status.IMPORTING,
            fingerprint=fingerprint,
        )
        with self._lock:
            self._items[rec_id] = meta
            self._persist(meta)
        return meta.model_copy()

    def get(self, rec_id: str) -> RecordingMeta | None:
        with self._lock:
            meta = self._items.get(rec_id)
            return meta.model_copy() if meta else None

    def list(self) -> list[RecordingMeta]:
        with self._lock:
            items = [m.model_copy() for m in self._items.values()]
        return sorted(items, key=lambda m: m.imported_at, reverse=True)

    def update(self, rec_id: str, *, persist: bool = True, **changes) -> RecordingMeta | None:
        with self._lock:
            meta = self._items.get(rec_id)
            if meta is None:  # deleted while a job was running
                return None
            for key, value in changes.items():
                setattr(meta, key, value)
            if persist:
                self._persist(meta)
            return meta.model_copy()

    def delete(self, rec_id: str) -> bool:
        with self._lock:
            if self._items.pop(rec_id, None) is None:
                return False
        shutil.rmtree(self.dir(rec_id), ignore_errors=True)
        return True
