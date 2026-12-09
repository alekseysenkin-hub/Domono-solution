"""Report generation: transcript -> time windows -> per-window drafts -> merged report.

Provider-agnostic: works with any ReportGenerator from app.ai.
"""

import asyncio
import re
from collections.abc import Callable
from datetime import UTC, datetime

from pydantic import BaseModel, field_validator

from .ai.interfaces import (
    KeyEvent,
    Participant,
    ReportDraft,
    ReportGenerator,
    Segment,
    Transcript,
)

REPORT_FILE = "report.json"
NO_SPEECH = "No speech was detected in this recording, so no incident could be described."


class Report(BaseModel):
    """The saved report: the four SOW sections plus provenance."""

    incident_summary: str
    key_events: list[KeyEvent]
    participants: list[Participant]
    transcript_text: str
    generated_by: str
    created_at: str
    updated_at: str | None = None  # set when the user saves edits


TIME_RE = re.compile(r"^(\d+:)?[0-5]?\d:[0-5]\d$")


class ReportEdit(BaseModel):
    """The user-editable part of a report (PUT /recordings/{id}/report)."""

    incident_summary: str
    key_events: list[KeyEvent]
    participants: list[Participant]
    transcript_text: str

    @field_validator("key_events")
    @classmethod
    def _times_look_like_timestamps(cls, events: list[KeyEvent]) -> list[KeyEvent]:
        for e in events:
            if not TIME_RE.match(e.time.strip()):
                raise ValueError(f'"{e.time}" is not a time like 0:01:23 or 1:23')
        return [KeyEvent(time=e.time.strip(), description=e.description) for e in events]


def apply_edit(report: Report, edit: ReportEdit) -> Report:
    now = datetime.now(UTC).isoformat(timespec="seconds")
    return report.model_copy(update={**dict(edit), "updated_at": now})


def format_time(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def transcript_lines(segments: list[Segment]) -> str:
    return "\n".join(f"[{format_time(s.start)}] {s.text}" for s in segments)


def split_windows(segments: list[Segment], window_seconds: float) -> list[list[Segment]]:
    """Group segments by the window their start falls in; windows without speech are dropped."""
    windows: dict[int, list[Segment]] = {}
    for seg in segments:
        windows.setdefault(int(seg.start // window_seconds), []).append(seg)
    return [windows[k] for k in sorted(windows)]


async def generate_report(
    generator: ReportGenerator,
    transcript: Transcript,
    window_seconds: float,
    slots: asyncio.Semaphore,
    on_progress: Callable[[float], None],
) -> Report:
    windows = split_windows(transcript.segments, window_seconds)
    if not windows:
        draft = ReportDraft(incident_summary=NO_SPEECH, key_events=[], participants=[])
    else:
        steps = len(windows) + (1 if len(windows) > 1 else 0)  # + merge
        done = 0

        async def extract(i: int, window: list[Segment]) -> ReportDraft:
            nonlocal done
            async with slots:
                result = await generator.extract(transcript_lines(window), i + 1, len(windows))
            done += 1
            on_progress(done / steps)
            return result

        try:
            async with asyncio.TaskGroup() as tg:  # first failure cancels the other windows
                tasks = [tg.create_task(extract(i, w)) for i, w in enumerate(windows)]
        except BaseExceptionGroup as eg:
            raise eg.exceptions[0] from None
        partials = [t.result() for t in tasks]
        if len(partials) == 1:
            draft = partials[0]
        else:
            async with slots:
                draft = await generator.merge(partials)
    return Report(
        **draft.model_dump(),
        transcript_text=transcript_lines(transcript.segments),
        generated_by=generator.name,
        created_at=datetime.now(UTC).isoformat(timespec="seconds"),
    )
