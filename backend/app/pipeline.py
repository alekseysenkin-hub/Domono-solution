"""Processing job for one recording.

    audio -> transcript.json ─┐
    video frames ─────────────┴─> video.json (key highlights) -> report.json

Frame sampling (CPU-bound ffmpeg) runs in the background while the audio is transcribed
(network-bound); the vision step then uses the transcript as context. A re-run reuses an
existing transcript.json and video.json, so a failed later step doesn't repeat earlier ones.
"""

import asyncio
import logging
import shutil
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime

from pydantic import BaseModel

from . import media
from .ai import make_aligner, make_report_generator, make_transcriber, make_video_analyzer
from .ai.interfaces import (
    AIError,
    Aligner,
    AlignmentError,
    ReportGenerator,
    Segment,
    Transcriber,
    Transcript,
    VideoAnalyzer,
)
from .config import Settings
from .report import REPORT_FILE, VideoHighlight, format_time, generate_report
from .segments import split_long_segments
from .storage import RecordingMeta, Status, Store, write_json_atomic
from .video import (
    HIGHLIGHTS_DIR,
    VIDEO_FILE,
    VideoAnalysis,
    analysis_result,
    analyze_frames,
    plan_parts,
    select_highlights,
)

log = logging.getLogger(__name__)

TRANSCRIPT_FILE = "transcript.json"
SAMPLING_SHARE = 0.3  # of the "analyzing" progress bar, while frames are still being sampled
# Text-only transcription models get the audio in pieces cut at pauses. With alignment, longer
# pieces give the speech model more context (names, half sentences) and let every cut fall in a
# real pause: 15-45 s pieces often had no pause in reach and were cut mid-word. Without it, short
# pieces keep the estimated times close.
ALIGNED_PIECES = media.PieceSizes(target=120.0, min=60.0, max=180.0)
ESTIMATED_PIECES = media.PieceSizes(target=30.0, min=15.0, max=45.0)


class _Cancelled(Exception):
    """The recording was deleted while its job was running."""


@dataclass
class _Transcribed:
    segments: list[Segment] = field(default_factory=list)
    aligned: int = 0  # text-only pieces timed by the aligner
    estimated: int = 0  # ... and pieces whose times were estimated (no aligner, or it failed)


class Pipeline:
    def __init__(self, store: Store, settings: Settings):
        self.store = store
        self.settings = settings
        # Tests swap these out; production builds the providers from settings on every run,
        # so a key or model chosen in Settings applies to the next Retry.
        self.transcriber_factory: Callable[[], Transcriber] = lambda: make_transcriber(settings)
        self.generator_factory: Callable[[], ReportGenerator] = lambda: make_report_generator(
            settings
        )
        self.analyzer_factory: Callable[[], VideoAnalyzer] = lambda: make_video_analyzer(settings)
        self.aligner_factory: Callable[[], Aligner | None] = lambda: make_aligner(settings)
        self.frame_sampling = media.FrameSampling()
        # Shared by all recordings so several imports don't multiply concurrent work.
        self._stt_slots = asyncio.Semaphore(settings.transcribe_concurrency)
        self._llm_slots = asyncio.Semaphore(settings.transcribe_concurrency)
        self._decode_slots = asyncio.Semaphore(settings.video_decode_concurrency)
        self._align_slot = asyncio.Semaphore(1)  # alignment uses every core by itself

    def has_transcript(self, rec_id: str) -> bool:
        return (self.store.dir(rec_id) / TRANSCRIPT_FILE).is_file()

    def has_video_analysis(self, rec_id: str) -> bool:
        return (self.store.dir(rec_id) / VIDEO_FILE).is_file()

    def wants_video(self, meta: RecordingMeta) -> bool:
        return self.settings.video_analysis_enabled and meta.has_video

    def first_status(self, rec_id: str) -> Status:
        """The status a (re)run starts in."""
        meta = self.store.get(rec_id)
        if meta is None:
            return Status.FAILED
        if not self.has_transcript(rec_id) and meta.has_audio:
            return Status.EXTRACTING
        if self.wants_video(meta) and not self.has_video_analysis(rec_id):
            return Status.ANALYZING
        return Status.GENERATING

    def _set(self, rec_id: str, *, persist: bool = True, **changes) -> None:
        if self.store.update(rec_id, persist=persist, **changes) is None:
            raise _Cancelled

    def _meta(self, rec_id: str) -> RecordingMeta:
        meta = self.store.get(rec_id)
        if meta is None:
            raise _Cancelled
        return meta

    async def run(self, rec_id: str) -> None:
        rec_dir = self.store.dir(rec_id)
        stop = threading.Event()  # tells running ffmpeg frame sampling to quit
        sampling: asyncio.Task | None = None
        try:
            meta = self._meta(rec_id)
            # Build every provider first: a missing key fails before any work is done.
            generator = self.generator_factory()
            transcript = self._load(rec_id, TRANSCRIPT_FILE, Transcript)
            analysis = self._load(rec_id, VIDEO_FILE, VideoAnalysis)
            transcriber = (
                self.transcriber_factory() if transcript is None and meta.has_audio else None
            )
            analyzer = (
                self.analyzer_factory() if analysis is None and self.wants_video(meta) else None
            )

            aligner = (
                self.aligner_factory()
                if transcriber is not None and not transcriber.timestamps
                else None
            )

            if analyzer is not None:
                sampling = asyncio.create_task(self._sample(rec_id, meta, stop))
            if transcript is None:
                if transcriber is not None:
                    transcript = await self._transcript(rec_id, transcriber, aligner)
                else:
                    transcript = self._save_transcript(rec_id, "none", [])
            if analyzer is not None and sampling is not None:
                analysis = await self._analyze(rec_id, analyzer, sampling, transcript)
            highlights = analysis.highlights if analysis is not None else []
            await self._report(rec_id, generator, transcript, highlights)
        except _Cancelled:
            # The delete may have left files behind: on Windows a file still open by this job
            # (ffmpeg reading the video) can't be removed. Everything is closed now.
            await self._stop_sampling(stop, sampling)
            shutil.rmtree(rec_dir, ignore_errors=True)
        except (AIError, media.MediaError) as e:
            self.store.update(rec_id, status=Status.FAILED, error=str(e))
        except Exception as e:
            log.exception("processing %s failed", rec_id)
            self.store.update(rec_id, status=Status.FAILED, error=f"Unexpected error: {e}")
        finally:
            await self._stop_sampling(stop, sampling)
            # Intermediates; a retry makes them again.
            shutil.rmtree(rec_dir / "audio", ignore_errors=True)
            shutil.rmtree(rec_dir / "frames", ignore_errors=True)

    def _load[T: BaseModel](self, rec_id: str, name: str, model: type[T]) -> T | None:
        path = self.store.dir(rec_id) / name
        if not path.is_file():
            return None
        return model.model_validate_json(path.read_text(encoding="utf-8"))

    @staticmethod
    async def _stop_sampling(stop: threading.Event, sampling: asyncio.Task | None) -> None:
        stop.set()
        if sampling is None:
            return
        if not sampling.done():
            await asyncio.wait([sampling])  # ffmpeg must exit before its files are deleted
        if not sampling.cancelled():
            sampling.exception()  # retrieved: a failure here was already reported elsewhere

    # --- audio ---------------------------------------------------------------------------

    async def _transcript(
        self, rec_id: str, transcriber: Transcriber, aligner: Aligner | None
    ) -> Transcript:
        audio_dir = self.store.dir(rec_id) / "audio"
        chunk_s = self.settings.chunk_seconds
        sizes = ALIGNED_PIECES if aligner is not None else ESTIMATED_PIECES
        if limit := getattr(transcriber, "max_chunk_seconds", None):
            chunk_s = min(chunk_s, limit)
            sizes = media.PieceSizes(
                min(sizes.target, limit), min(sizes.min, limit / 2), min(sizes.max, limit)
            )
        chunks = await self._extract(rec_id, audio_dir, transcriber.timestamps, chunk_s, sizes)
        result = await self._transcribe(rec_id, transcriber, chunks, aligner)
        transcript = self._save_transcript(
            rec_id,
            transcriber.name,
            result.segments,
            approximate=not transcriber.timestamps and (aligner is None or result.estimated > 0),
            aligner=aligner.name if aligner is not None and result.aligned > 0 else None,
        )
        self._set(rec_id, status=Status.TRANSCRIBED, progress=1.0)
        return transcript

    def _save_transcript(
        self,
        rec_id: str,
        provider: str,
        segments: list[Segment],
        approximate: bool = False,
        aligner: str | None = None,
    ) -> Transcript:
        transcript = Transcript(
            approximate_times=approximate,
            aligner=aligner,
            language="en",
            duration_s=self._meta(rec_id).duration_s,
            provider=provider,
            created_at=datetime.now(UTC).isoformat(timespec="seconds"),
            segments=segments,
        )
        write_json_atomic(
            self.store.dir(rec_id) / TRANSCRIPT_FILE, transcript.model_dump_json(indent=2)
        )
        return transcript

    async def _extract(
        self,
        rec_id: str,
        audio_dir,
        timestamps: bool,
        chunk_seconds: int,
        sizes: media.PieceSizes,
    ) -> list[media.AudioChunk]:
        self._set(rec_id, status=Status.EXTRACTING, progress=0.0, error=None)
        meta = self._meta(rec_id)
        shutil.rmtree(audio_dir, ignore_errors=True)

        def on_progress(fraction: float) -> bool:
            return self.store.update(rec_id, persist=False, progress=fraction) is not None

        video = self.store.dir(rec_id) / meta.video_file
        if timestamps:
            chunks = await asyncio.to_thread(
                media.extract_audio,
                video,
                audio_dir,
                chunk_seconds,
                meta.duration_s,
                on_progress,
            )
        else:
            chunks = await asyncio.to_thread(
                media.extract_audio_at_pauses,
                video,
                audio_dir,
                sizes,
                meta.duration_s,
                on_progress,
            )
        if chunks is None:
            raise _Cancelled
        return chunks

    async def _transcribe(
        self,
        rec_id: str,
        transcriber: Transcriber,
        chunks: list[media.AudioChunk],
        aligner: Aligner | None,
    ) -> _Transcribed:
        """Transcribe the chunks in parallel; with an aligner, align each text-only piece as soon
        as its text arrives (one at a time, while the other pieces are still transcribing)."""
        self._set(rec_id, status=Status.TRANSCRIBING, progress=0.0)
        align = aligner is not None and not transcriber.timestamps
        steps = len(chunks) * (2 if align else 1)
        done = 0
        result = _Transcribed()

        def step() -> None:
            nonlocal done
            done += 1
            self._set(rec_id, persist=False, progress=done / steps)

        async def one(chunk: media.AudioChunk) -> list[Segment]:
            async with self._stt_slots:
                if self.store.get(rec_id) is None:
                    raise _Cancelled
                segments = await transcriber.transcribe(chunk.path)
            step()
            t0 = chunk.start_s
            if transcriber.timestamps:
                # Chunk-relative times -> recording times.
                return split_long_segments(
                    [
                        s.model_copy(update={"start": s.start + t0, "end": s.end + t0})
                        for s in segments
                    ]
                )
            # Text only: one text for the whole piece (nothing, if the piece has no speech).
            text = " ".join(t for s in segments if (t := s.text.strip()))
            found = await self._align(rec_id, aligner, chunk, text) if align and text else None
            if align:
                step()
            if found is not None:
                result.aligned += 1
                return [
                    s.model_copy(update={"start": s.start + t0, "end": s.end + t0}) for s in found
                ]
            if not text:
                return []
            result.estimated += 1
            return split_long_segments([Segment(start=t0, end=chunk.end_s, text=text)])

        try:
            # TaskGroup cancels the remaining chunks as soon as one fails.
            async with asyncio.TaskGroup() as tg:
                tasks = [tg.create_task(one(c)) for c in chunks]
        except BaseExceptionGroup as eg:
            cancelled = eg.subgroup(_Cancelled)
            raise (cancelled.exceptions[0] if cancelled else eg.exceptions[0]) from None
        result.segments = [seg for t in tasks for seg in t.result()]
        return result

    async def _align(
        self, rec_id: str, aligner: Aligner, chunk: media.AudioChunk, text: str
    ) -> list[Segment] | None:
        """Sentence segments timed within the chunk, or None if alignment failed (the caller then
        estimates the times; a failed alignment never fails the recording)."""
        async with self._align_slot:
            if self.store.get(rec_id) is None:
                raise _Cancelled
            try:
                return await asyncio.to_thread(aligner.align, chunk.path, text, chunk.pauses)
            except AlignmentError as e:
                log.warning("aligning %s of %s failed: %s", chunk.path.name, rec_id, e)
            except Exception:
                log.exception("aligning %s of %s failed", chunk.path.name, rec_id)
        return None

    # --- video ---------------------------------------------------------------------------

    async def _sample(
        self, rec_id: str, meta: RecordingMeta, stop: threading.Event
    ) -> list[media.Frame]:
        """Sample candidate key frames, several parts of the video at a time."""
        rec_dir = self.store.dir(rec_id)
        frames_dir = rec_dir / "frames"
        video = rec_dir / meta.video_file
        shutil.rmtree(frames_dir, ignore_errors=True)

        sampling = self.frame_sampling
        # With frequent key frames, decoding only those is several times faster and loses
        # nothing at a 5 s interval.
        gop = await asyncio.to_thread(media.keyframe_interval, video)
        if gop is not None and gop <= sampling.interval_s / 2 + 0.05:
            sampling = replace(sampling, keyframes_only=True)

        parts = plan_parts(meta.duration_s, self.settings.video_part_seconds)
        done = [0.0] * len(parts)
        total = sum(length for _, length in parts) or 1.0

        def on_progress(i: int, fraction: float) -> bool:
            done[i] = fraction * parts[i][1]
            current = self.store.get(rec_id)
            if current is None or stop.is_set():
                return False
            if current.status == Status.ANALYZING:
                progress = SAMPLING_SHARE * sum(done) / total
                self.store.update(rec_id, persist=False, progress=progress)
            return True

        async def part(i: int, start: float, length: float) -> list[media.Frame]:
            async with self._decode_slots:
                if stop.is_set() or self.store.get(rec_id) is None:
                    raise _Cancelled
                frames = await asyncio.to_thread(
                    media.sample_frames,
                    video,
                    frames_dir,
                    f"p{i:03d}",
                    start,
                    length,
                    sampling,
                    lambda f: on_progress(i, f),
                )
            if frames is None:
                raise _Cancelled
            return frames

        try:
            async with asyncio.TaskGroup() as tg:
                tasks = [tg.create_task(part(i, s, n)) for i, (s, n) in enumerate(parts)]
        except BaseExceptionGroup as eg:
            cancelled = eg.subgroup(_Cancelled)
            raise (cancelled.exceptions[0] if cancelled else eg.exceptions[0]) from None
        return [f for t in tasks for f in t.result()]

    async def _analyze(
        self,
        rec_id: str,
        analyzer: VideoAnalyzer,
        sampling: asyncio.Task,
        transcript: Transcript,
    ) -> VideoAnalysis:
        self._set(rec_id, status=Status.ANALYZING, progress=0.0, error=None)
        frames = await sampling
        self._set(rec_id, persist=False, progress=SAMPLING_SHARE)
        picks = await analyze_frames(
            analyzer,
            frames,
            transcript.segments,
            self.settings.video_batch_frames,
            self._llm_slots,
            lambda f: self._set(
                rec_id, persist=False, progress=SAMPLING_SHARE + (1 - SAMPLING_SHARE) * f
            ),
        )
        meta = self._meta(rec_id)
        duration = meta.duration_s or (frames[-1].time_s if frames else 0.0)
        chosen = select_highlights(picks, duration)

        rec_dir = self.store.dir(rec_id)
        out_dir = rec_dir / HIGHLIGHTS_DIR
        shutil.rmtree(out_dir, ignore_errors=True)
        out_dir.mkdir()
        highlights = []
        for n, (frame, draft) in enumerate(chosen, 1):
            name = f"h{n:03d}.jpg"
            shutil.copyfile(frame.path, out_dir / name)
            highlights.append(
                VideoHighlight(
                    time=format_time(frame.time_s),
                    time_s=round(frame.time_s, 2),
                    description=draft.description.strip(),
                    frame=name,
                )
            )
        analysis = analysis_result(analyzer, len(frames), highlights)
        self._set(rec_id, persist=False)  # deleted meanwhile? then don't write into the folder
        write_json_atomic(rec_dir / VIDEO_FILE, analysis.model_dump_json(indent=2))
        return analysis

    # --- report --------------------------------------------------------------------------

    async def _report(
        self,
        rec_id: str,
        generator: ReportGenerator,
        transcript: Transcript,
        highlights: list[VideoHighlight],
    ) -> None:
        self._set(rec_id, status=Status.GENERATING, progress=0.0, error=None)
        report = await generate_report(
            generator,
            transcript,
            highlights,
            self.settings.report_window_seconds,
            self._llm_slots,
            lambda fraction: self._set(rec_id, persist=False, progress=fraction),
        )
        self._set(rec_id, persist=False)  # deleted meanwhile? then don't write into the folder
        write_json_atomic(self.store.dir(rec_id) / REPORT_FILE, report.model_dump_json(indent=2))
        self._set(rec_id, status=Status.READY, progress=1.0, error=None)
