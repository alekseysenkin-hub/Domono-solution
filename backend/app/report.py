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


class VideoHighlight(BaseModel):
    time: str  # "H:MM:SS"
    time_s: float
    description: str
    frame: str  # JPEG file name in the recording's highlights/ folder


class HighlightEdit(BaseModel):
    frame: str  # must be one of the report's highlights; time and image can't be changed
    description: str


class Report(BaseModel):
    """The saved report: the four SOW sections, video highlights and provenance."""

    incident_summary: str
    key_events: list[KeyEvent]
    participants: list[Participant]
    video_highlights: list[VideoHighlight] = []  # reports saved before video analysis have none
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
    video_highlights: list[HighlightEdit]
    transcript_text: str

    @field_validator("key_events")
    @classmethod
    def _times_look_like_timestamps(cls, events: list[KeyEvent]) -> list[KeyEvent]:
        for e in events:
            if not TIME_RE.match(e.time.strip()):
                raise ValueError(f'"{e.time}" is not a time like 0:01:23 or 1:23')
        return [KeyEvent(time=e.time.strip(), description=e.description) for e in events]


class UnknownHighlight(ValueError):
    pass


def apply_edit(report: Report, edit: ReportEdit) -> Report:
    """Apply the user's edits. Highlights can only be removed or have their text changed."""
    known = {h.frame: h for h in report.video_highlights}
    highlights = []
    for h in edit.video_highlights:
        if h.frame not in known:
            raise UnknownHighlight(f"Unknown video highlight: {h.frame}")
        highlights.append(known[h.frame].model_copy(update={"description": h.description}))
    highlights.sort(key=lambda h: h.time_s)
    now = datetime.now(UTC).isoformat(timespec="seconds")
    return report.model_copy(
        update={**dict(edit), "video_highlights": highlights, "updated_at": now}
    )


def format_time(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def transcript_lines(segments: list[Segment]) -> str:
    return "\n".join(
        f"[{format_time(s.start)}] {s.speaker + ': ' if s.speaker else ''}{s.text}"
        for s in segments
    )


def split_windows(segments: list[Segment], window_seconds: float) -> list[list[Segment]]:
    """Group segments by the window their start falls in; windows without speech are dropped."""
    windows: dict[int, list[Segment]] = {}
    for seg in segments:
        windows.setdefault(int(seg.start // window_seconds), []).append(seg)
    return [windows[k] for k in sorted(windows)]


async def generate_report(
    generator: ReportGenerator,
    transcript: Transcript,
    highlights: list[VideoHighlight],
    window_seconds: float,
    slots: asyncio.Semaphore,
    on_progress: Callable[[float], None],
) -> Report:
    # The model sees the video highlights as "(video)" lines among the speech.
    seen = [
        Segment(start=h.time_s, end=h.time_s, text=f"(video) {h.description}") for h in highlights
    ]
    lines = sorted([*transcript.segments, *seen], key=lambda s: s.start)
    windows = split_windows(lines, window_seconds)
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
        video_highlights=highlights,
        transcript_text=transcript_lines(transcript.segments),
        generated_by=generator.name,
        created_at=datetime.now(UTC).isoformat(timespec="seconds"),
    )
