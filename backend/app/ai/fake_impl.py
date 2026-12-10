"""Offline stand-in used by tests and by DOMONO_AI_PROVIDER=fake (no key, no network)."""

import asyncio
from pathlib import Path

from .. import media
from .interfaces import FrameRef, HighlightDraft, KeyEvent, Participant, ReportDraft, Segment

SEGMENT_SECONDS = 5.0


class FakeTranscriber:
    name = "fake"
    timestamps = True

    async def transcribe(self, audio: Path) -> list[Segment]:
        duration = (await asyncio.to_thread(media.probe, audio)).duration_s
        segments, t, n = [], 0.0, 1
        while t < duration:
            end = min(t + SEGMENT_SECONDS, duration)
            text = f"[Demo transcript, no speech recognition was run] Sentence {n} of this part."
            segments.append(Segment(start=t, end=end, text=text))
            t, n = end, n + 1
        return segments


class FakeReportGenerator:
    """Builds a placeholder report from the first lines of each window, without any AI."""

    name = "fake"

    async def extract(self, transcript: str, part: int, parts: int) -> ReportDraft:
        events = []
        for line in transcript.splitlines()[:3]:
            time, _, text = line.partition("] ")
            events.append(KeyEvent(time=time.lstrip("["), description=text))
        return ReportDraft(
            incident_summary=f"[Demo report, no AI was used] Summary of part {part} of {parts}.",
            key_events=events,
            participants=[
                Participant(
                    name_or_role="Security officer (camera wearer)",
                    description="Placeholder participant from the demo generator.",
                )
            ],
        )

    async def merge(self, partials: list[ReportDraft]) -> ReportDraft:
        return ReportDraft(
            incident_summary=" ".join(p.incident_summary for p in partials),
            key_events=[e for p in partials for e in p.key_events],
            participants=partials[0].participants,
        )


class FakeVideoAnalyzer:
    """Marks every fourth frame (at least one per batch) as a highlight, without any AI."""

    name = "fake"

    async def analyze(
        self, frames: list[FrameRef], context: str, part: int, parts: int
    ) -> list[HighlightDraft]:
        return [
            HighlightDraft(
                frame=f.index,
                importance=1 + f.index % 5,
                description=f"[Demo highlight, no AI was used] Camera frame at {f.time}.",
            )
            for f in frames[::4]
        ]
