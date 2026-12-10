import asyncio
import shutil
from pathlib import Path

from . import media
from .storage import Status, Store

CHUNK = 8 * 1024 * 1024
PERSIST_EVERY = 0.05  # write meta.json to disk at most every 5% of progress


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
