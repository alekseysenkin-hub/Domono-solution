"""Processing job for one recording:
extract audio -> transcribe chunks -> transcript.json -> draft report -> report.json.

A re-run reuses an existing transcript.json, so a failed report step doesn't repeat STT.
"""

import asyncio
import logging
import shutil
from collections.abc import Callable
from datetime import UTC, datetime

from . import media
from .ai import make_report_generator, make_transcriber
from .ai.interfaces import AIError, ReportGenerator, Segment, Transcriber, Transcript
from .config import Settings
from .report import REPORT_FILE, generate_report
from .storage import Status, Store, write_json_atomic

log = logging.getLogger(__name__)

TRANSCRIPT_FILE = "transcript.json"


class _Cancelled(Exception):
    """The recording was deleted while its job was running."""


class Pipeline:
    def __init__(self, store: Store, settings: Settings):
        self.store = store
        self.settings = settings
        # Tests swap this out; production builds the provider from settings on every run,
        # so a key entered in Settings applies to the next Retry.
        self.transcriber_factory: Callable[[], Transcriber] = lambda: make_transcriber(settings)
        self.generator_factory: Callable[[], ReportGenerator] = lambda: make_report_generator(
            settings
        )
        # Shared by all recordings so several imports don't multiply concurrent requests.
        self._stt_slots = asyncio.Semaphore(settings.transcribe_concurrency)
        self._llm_slots = asyncio.Semaphore(settings.transcribe_concurrency)

    def has_transcript(self, rec_id: str) -> bool:
        return (self.store.dir(rec_id) / TRANSCRIPT_FILE).is_file()

    def first_status(self, rec_id: str) -> Status:
        """The status a (re)run starts in."""
        return Status.GENERATING if self.has_transcript(rec_id) else Status.EXTRACTING

    def _set(self, rec_id: str, *, persist: bool = True, **changes) -> None:
        if self.store.update(rec_id, persist=persist, **changes) is None:
            raise _Cancelled

    async def run(self, rec_id: str) -> None:
        rec_dir = self.store.dir(rec_id)
        audio_dir = rec_dir / "audio"
        try:
            # Build both providers first: a missing key fails before any work is done.
            generator = self.generator_factory()
            if self.has_transcript(rec_id):
                transcript = Transcript.model_validate_json(
                    (rec_dir / TRANSCRIPT_FILE).read_text(encoding="utf-8")
                )
            else:
                transcript = await self._transcript(rec_id, self.transcriber_factory())
            await self._report(rec_id, generator, transcript)
        except _Cancelled:
            # The delete may have left files behind: on Windows a file still open by this job
            # (ffmpeg reading the video) can't be removed. Everything is closed now.
            shutil.rmtree(rec_dir, ignore_errors=True)
        except (AIError, media.MediaError) as e:
            self.store.update(rec_id, status=Status.FAILED, error=str(e))
        except Exception as e:
            log.exception("processing %s failed", rec_id)
            self.store.update(rec_id, status=Status.FAILED, error=f"Unexpected error: {e}")
        finally:
            # Audio is an intermediate; a retry extracts it again.
            shutil.rmtree(audio_dir, ignore_errors=True)

    async def _transcript(self, rec_id: str, transcriber: Transcriber) -> Transcript:
        audio_dir = self.store.dir(rec_id) / "audio"
        chunks = await self._extract(rec_id, audio_dir)
        segments = await self._transcribe(rec_id, transcriber, chunks)
        meta = self.store.get(rec_id)
        if meta is None:
            raise _Cancelled
        transcript = Transcript(
            language="en",
            duration_s=meta.duration_s,
            provider=transcriber.name,
            created_at=datetime.now(UTC).isoformat(timespec="seconds"),
            segments=segments,
        )
        write_json_atomic(
            self.store.dir(rec_id) / TRANSCRIPT_FILE, transcript.model_dump_json(indent=2)
        )
        self._set(rec_id, status=Status.TRANSCRIBED, progress=1.0)
        return transcript

    async def _report(self, rec_id: str, generator: ReportGenerator, transcript: Transcript):
        self._set(rec_id, status=Status.GENERATING, progress=0.0, error=None)
        report = await generate_report(
            generator,
            transcript,
            self.settings.report_window_seconds,
            self._llm_slots,
            lambda fraction: self._set(rec_id, persist=False, progress=fraction),
        )
        self._set(rec_id, persist=False)  # deleted meanwhile? then don't write into the folder
        write_json_atomic(self.store.dir(rec_id) / REPORT_FILE, report.model_dump_json(indent=2))
        self._set(rec_id, status=Status.READY, progress=1.0, error=None)

    async def _extract(self, rec_id: str, audio_dir) -> list[media.AudioChunk]:
        self._set(rec_id, status=Status.EXTRACTING, progress=0.0, error=None)
        meta = self.store.get(rec_id)
        if meta is None:
            raise _Cancelled
        shutil.rmtree(audio_dir, ignore_errors=True)

        def on_progress(fraction: float) -> bool:
            return self.store.update(rec_id, persist=False, progress=fraction) is not None

        chunks = await asyncio.to_thread(
            media.extract_audio,
            self.store.dir(rec_id) / meta.video_file,
            audio_dir,
            self.settings.chunk_seconds,
            meta.duration_s,
            on_progress,
        )
        if chunks is None:
            raise _Cancelled
        return chunks

    async def _transcribe(
        self, rec_id: str, transcriber: Transcriber, chunks: list[media.AudioChunk]
    ) -> list[Segment]:
        self._set(rec_id, status=Status.TRANSCRIBING, progress=0.0)
        done = 0

        async def one(chunk: media.AudioChunk) -> list[Segment]:
            nonlocal done
            async with self._stt_slots:
                if self.store.get(rec_id) is None:
                    raise _Cancelled
                segments = await transcriber.transcribe(chunk.path)
            done += 1
            self._set(rec_id, persist=False, progress=done / len(chunks))
            # Chunk-relative times -> recording times.
            t0 = chunk.start_s
            return [Segment(start=s.start + t0, end=s.end + t0, text=s.text) for s in segments]

        try:
            # TaskGroup cancels the remaining chunks as soon as one fails.
            async with asyncio.TaskGroup() as tg:
                tasks = [tg.create_task(one(c)) for c in chunks]
        except BaseExceptionGroup as eg:
            cancelled = eg.subgroup(_Cancelled)
            raise (cancelled.exceptions[0] if cancelled else eg.exceptions[0]) from None
        return [seg for t in tasks for seg in t.result()]
