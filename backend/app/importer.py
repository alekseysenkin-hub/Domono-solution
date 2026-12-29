import asyncio
import hashlib
import shutil
from pathlib import Path

from . import media
from .storage import RecordingMeta, Status, Store

CHUNK = 8 * 1024 * 1024
PERSIST_EVERY = 0.05  # write meta.json to disk at most every 5% of progress
SAMPLE = 4 * 1024 * 1024  # bytes read from each of the start, middle and end for a fingerprint


class ImportError_(Exception):
    """User-facing validation failure (bad path, not media, no audio)."""


def validate_source(path_str: str, video_analysis: bool) -> tuple[Path, int, media.ProbeResult]:
    path = Path(path_str)
    if not path.is_file():
        raise ImportError_(f"File not found: {path_str}")
    try:
        info = media.probe(path)
    except media.MediaError as e:
        raise ImportError_(str(e)) from e
    if not info.has_audio:
        if not info.has_video:
            raise ImportError_("The file has no audio or video track.")
        if not video_analysis:
            raise ImportError_(
                "The file has no audio track, so it cannot be transcribed. Turn on Video "
                "analysis in Settings to import recordings without sound."
            )
    return path, path.stat().st_size, info


def fingerprint(path: Path, size: int) -> str:
    """Identify a file's content from its size and 4 MiB at its start, middle and end.

    Reading the whole file would take minutes for a 4-hour recording on a USB drive, before the
    copy reads it all again; 12 MiB takes a moment. Camera files that differ yet match in exact
    size and all three samples (the MP4 index sits at the start or end, the media in the middle)
    are not a realistic case, and the user can still import a flagged file anyway.
    """
    h = hashlib.sha256(f"{size}\n".encode())
    offsets = [0] if size <= 3 * SAMPLE else [0, (size - SAMPLE) // 2, size - SAMPLE]
    with open(path, "rb") as f:
        for offset in offsets:
            f.seek(offset)
            h.update(f.read(SAMPLE if len(offsets) > 1 else size))
    return h.hexdigest()


def find_duplicate(store: Store, fp: str, size: int) -> RecordingMeta | None:
    """An existing recording with the same content (see fingerprint), preferring a ready one."""
    matches = []
    for meta in store.list():  # newest first
        if meta.size_bytes != size:
            continue
        if meta.fingerprint is None:  # imported before fingerprints: use the stored copy
            copy = store.dir(meta.id) / meta.video_file
            if meta.status == Status.IMPORTING or not copy.is_file():
                continue
            try:
                meta.fingerprint = fingerprint(copy, size)
            except OSError:
                continue
            store.update(meta.id, fingerprint=meta.fingerprint)
        if meta.fingerprint == fp:
            matches.append(meta)
    return next((m for m in matches if m.status == Status.READY), None) or next(iter(matches), None)


def _copy_with_progress(store: Store, rec_id: str, src: Path, dst: Path, total: int) -> bool:
    """Copy src→dst via a .part file. Returns False if the recording was deleted meanwhile."""
    part = dst.with_suffix(dst.suffix + ".part")
    copied, last_persisted = 0, 0.0
    completed = False
    with open(src, "rb") as fin, open(part, "wb") as fout:
        while buf := fin.read(CHUNK):
            fout.write(buf)
            copied += len(buf)
            progress = copied / total if total else 1.0
            persist = progress - last_persisted >= PERSIST_EVERY
            if store.update(rec_id, persist=persist, progress=progress) is None:
                break
            if persist:
                last_persisted = progress
        else:
            completed = True
    # Both renaming and deleting must happen after the files are closed: Windows refuses to
    # rename or delete an open file (sharing violation).
    if completed:
        part.replace(dst)
        return True
    # Deleted mid-copy; the open .part file may have blocked the folder delete, so finish it here.
    part.unlink(missing_ok=True)
    shutil.rmtree(dst.parent, ignore_errors=True)
    return False


async def run_import(store: Store, rec_id: str) -> bool:
    """Copy the source video into the recording folder. True if it is ready for processing."""
    meta = store.get(rec_id)
    if meta is None:
        return False
    dst = store.dir(rec_id) / meta.video_file
    try:
        done = await asyncio.to_thread(
            _copy_with_progress, store, rec_id, Path(meta.source_path), dst, meta.size_bytes
        )
    except OSError as e:
        store.update(rec_id, status=Status.FAILED, error=f"Copy failed: {e}")
        return False
    return done and store.update(rec_id, status=Status.IMPORTED, progress=1.0) is not None
