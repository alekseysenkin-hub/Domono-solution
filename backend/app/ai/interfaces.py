"""Provider-agnostic contracts for speech-to-text (and, later, report generation).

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


class Transcript(BaseModel):
    language: str
    duration_s: float
    provider: str
    created_at: str
    segments: list[Segment]


class Transcriber(Protocol):
    name: str  # recorded in transcript.json, e.g. "openai/whisper-1"

    async def transcribe(self, audio: Path) -> list[Segment]:
        """Transcribe one audio file (at most ~25 MB). Times are relative to the file start."""
        ...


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
