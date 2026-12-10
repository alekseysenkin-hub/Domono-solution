"""Video analysis: sampled frames -> vision batches -> the recording's key highlights.

Provider-agnostic: works with any VideoAnalyzer from app.ai. Frame sampling itself is in
media.sample_frames; the pipeline runs it per part of the video.
"""

import asyncio
import math
from collections.abc import Callable
from datetime import UTC, datetime

from pydantic import BaseModel

from .ai.interfaces import FrameRef, HighlightDraft, Segment, VideoAnalyzer
from .media import Frame
from .report import VideoHighlight, format_time, transcript_lines

VIDEO_FILE = "video.json"
HIGHLIGHTS_DIR = "highlights"
CONTEXT_MARGIN_S = 30.0  # transcript shown around a batch
CONTEXT_MAX_CHARS = 12_000


class VideoAnalysis(BaseModel):
    """video.json: the result of the analysis step, kept so a Retry doesn't repeat it."""

    analyzer: str
    created_at: str
    frames_sampled: int
    highlights: list[VideoHighlight]


def plan_parts(duration_s: float, part_s: float) -> list[tuple[float, float]]:
    """(start, length) of each part; a short tail is folded into the previous part."""
    if duration_s <= 0:
        return [(0.0, 0.0)]
    count = max(1, math.ceil(duration_s / part_s - 0.05))
    return [(i * part_s, (duration_s if i == count - 1 else (i + 1) * part_s) - i * part_s)
            for i in range(count)]  # fmt: skip


def highlight_budget(duration_s: float) -> int:
    """About one highlight per 5 minutes, at least 4 and at most 24."""
    return min(24, max(4, round(duration_s / 300)))


def context_for(segments: list[Segment], start_s: float, end_s: float) -> str:
    near = [
        s for s in segments if start_s - CONTEXT_MARGIN_S <= s.start <= end_s + CONTEXT_MARGIN_S
    ]
    text = transcript_lines(near)
    return text if len(text) <= CONTEXT_MAX_CHARS else text[:CONTEXT_MAX_CHARS] + "\n[...]"


async def analyze_frames(
    analyzer: VideoAnalyzer,
    frames: list[Frame],
    segments: list[Segment],
    batch_size: int,
    slots: asyncio.Semaphore,
    on_progress: Callable[[float], None],
) -> list[tuple[Frame, HighlightDraft]]:
    """Send the frames in chronological batches; returns each picked frame with its draft."""
    batches = [frames[i : i + batch_size] for i in range(0, len(frames), batch_size)]
    done = 0

    async def one(n: int, batch: list[Frame]) -> list[tuple[Frame, HighlightDraft]]:
        nonlocal done
        refs = [
            FrameRef(index=i + 1, time=format_time(f.time_s), path=f.path)
            for i, f in enumerate(batch)
        ]
        context = context_for(segments, batch[0].time_s, batch[-1].time_s)
        async with slots:
            drafts = await analyzer.analyze(refs, context, n + 1, len(batches))
        done += 1
        on_progress(done / len(batches))
        # The model names frames by their label number; anything else is ignored.
        return [(batch[d.frame - 1], d) for d in drafts if 1 <= d.frame <= len(batch)]

    try:
        async with asyncio.TaskGroup() as tg:  # first failure cancels the other batches
            tasks = [tg.create_task(one(n, b)) for n, b in enumerate(batches)]
    except BaseExceptionGroup as eg:
        raise eg.exceptions[0] from None
    return [pick for t in tasks for pick in t.result()]


def select_highlights(
    picks: list[tuple[Frame, HighlightDraft]], duration_s: float
) -> list[tuple[Frame, HighlightDraft]]:
    """Keep the most important picks, spaced apart, in chronological order.

    Importance is only 1 to 5, so a long recording has many ties (a 4-hour test had far more
    than 24 frames at the top level). Within one level the pick farthest from those already
    chosen wins, so equal highlights cover the whole recording instead of its first hour.
    """
    budget = highlight_budget(duration_s)
    spacing = min(20.0, duration_s / (2 * budget)) if duration_s > 0 else 0.0
    chosen: list[tuple[Frame, HighlightDraft]] = []
    for level in range(5, 0, -1):
        left = [
            p
            for p in picks
            if max(1, min(5, p[1].importance)) == level and p[1].description.strip()
        ]
        while left and len(chosen) < budget:

            def gap(p: tuple[Frame, HighlightDraft]) -> float:
                return min((abs(p[0].time_s - c.time_s) for c, _ in chosen), default=math.inf)

            left = [p for p in left if gap(p) >= spacing]
            if not left:
                break
            # Farthest from the chosen ones; the first pick of all is the earliest.
            best = max(left, key=lambda p: (gap(p), -p[0].time_s))
            chosen.append(best)
            left.remove(best)
    return sorted(chosen, key=lambda p: p[0].time_s)


def analysis_result(
    analyzer: VideoAnalyzer, frames_sampled: int, highlights: list[VideoHighlight]
) -> VideoAnalysis:
    return VideoAnalysis(
        analyzer=analyzer.name,
        created_at=datetime.now(UTC).isoformat(timespec="seconds"),
        frames_sampled=frames_sampled,
        highlights=highlights,
    )
