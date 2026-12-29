"""Provider-agnostic contracts for speech-to-text, alignment, report generation and video analysis.

Implementations live in sibling modules; no provider SDK type may cross this boundary.
"""

from pathlib import Path
from typing import Protocol

from pydantic import BaseModel


class AIError(Exception):
    """A provider failure, with a message that can be shown to the user as-is."""


class Segment(BaseModel):
    start: float  # seconds
    end: float
    text: str
    speaker: str | None = None  # only from models that label speakers


class Transcript(BaseModel):
    language: str
    duration_s: float
    provider: str
    created_at: str
    segments: list[Segment]
    # Text-only STT model without (successful) alignment: segments are timed by where their
    # audio piece starts, spread over the piece by text length.
    approximate_times: bool = False
    # The local aligner that timed a text-only transcript, e.g. "whisperx/wav2vec2-base-960h".
    aligner: str | None = None


class Transcriber(Protocol):
    name: str  # recorded in transcript.json, e.g. "openai/whisper-1"
    # True if segments carry real timestamps. False: the model returns plain text, so the
    # pipeline sends short pieces of audio cut at pauses and times each piece by its offset.
    timestamps: bool
    # Optional attribute: the longest audio chunk the provider accepts in one request, if shorter
    # than Settings.chunk_seconds (the pipeline reads it with getattr).

    async def transcribe(self, audio: Path) -> list[Segment]:
        """Transcribe one audio file (at most ~25 MB). Times are relative to the file start.

        Without timestamps: one segment for the whole file, with start=end=0.
        """
        ...


class Aligner(Protocol):
    """Finds where the words of a known text are spoken in an audio file (forced alignment).

    Runs locally; used for text-only transcription models, whose text has no timestamps.
    """

    name: str  # recorded in transcript.json

    def align(self, audio: Path, text: str, pauses: list[tuple[float, float]]) -> list[Segment]:
        """Split text into sentences timed against the audio (times relative to the file).

        pauses: stretches of the file without speech (seconds), which may be skipped. Blocking
        and CPU-heavy: call it from a worker thread. Raises AlignmentError if the text could not
        be aligned.
        """
        ...


class AlignmentError(Exception):
    """Alignment failed for one piece; the pipeline then falls back to estimated times."""


# --- Report generation -------------------------------------------------------------------
# ReportDraft and its parts are also the Structured Outputs schema sent to the LLM, so every
# field is required and has no default (strict JSON schema rules).


class KeyEvent(BaseModel):
    time: str  # "H:MM:SS", copied from the transcript's time markers
    description: str


class Participant(BaseModel):
    name_or_role: str
    description: str


class ReportDraft(BaseModel):
    incident_summary: str
    key_events: list[KeyEvent]
    participants: list[Participant]


class ReportGenerator(Protocol):
    name: str  # recorded in report.json, e.g. "openai/gpt-5.4-mini"

    async def extract(self, transcript: str, part: int, parts: int) -> ReportDraft:
        """Draft a report from one transcript window (lines formatted "[H:MM:SS] text")."""
        ...

    async def merge(self, partials: list[ReportDraft]) -> ReportDraft:
        """Combine the drafts of consecutive windows into one report for the whole recording."""
        ...


# --- Video analysis ------------------------------------------------------------------------


class FrameRef(BaseModel):
    """A video frame shown to the model: index in the batch, recording time, JPEG file."""

    index: int
    time: str  # "H:MM:SS"
    path: Path


# HighlightDraft and VideoDraft are the Structured Outputs schema (all fields required).


class HighlightDraft(BaseModel):
    frame: int  # FrameRef.index of the frame that shows the moment
    importance: int  # 1 (routine) .. 5 (critical to the incident)
    description: str


class VideoDraft(BaseModel):
    highlights: list[HighlightDraft]


class VideoAnalyzer(Protocol):
    name: str  # recorded in video.json, e.g. "openai/gpt-6-luna"

    async def analyze(
        self, frames: list[FrameRef], context: str, part: int, parts: int
    ) -> list[HighlightDraft]:
        """Pick and describe the notable frames of one batch (consecutive, chronological).

        context holds the transcript lines ("[H:MM:SS] text") around the batch, maybe empty.
        """
        ...
