"""Helpers for forced alignment of text-only transcripts (no torch here; see ai/whisperx_impl.py).

A text-only model (`gpt-transcribe`) returns one text per audio piece. The pieces are cut at
pauses, so a piece's text was spoken entirely inside it; the aligner then finds where each word
of that text is in the piece's audio. Long pauses are cut out of the audio first: they hold no
words, and the aligner's cost grows with the length of the audio it is given (a body-worn
camera records long stretches of silence). CompactTimeline maps times in the shortened audio
back to the piece.
"""

from dataclasses import dataclass

# Pauses at least this long are removed before alignment, keeping this much on each side so
# quiet word onsets and endings (below the pause detector's threshold) are not cut off.
SKIP_PAUSE_S = 2.0
SKIP_MARGIN_S = 0.3

# Normal English speech is about 12-20 characters per second; text "aligned" much faster than
# this with a very low score was not found in the audio (invented by the speech model, or
# drowned out by noise).
MAX_CHARS_PER_S = 35.0
MIN_SCORE = 0.2


@dataclass(frozen=True)
class Span:
    start: float  # in the piece
    end: float
    offset: float  # where this span starts in the shortened audio


class CompactTimeline:
    """The parts of a piece that are kept for alignment, and the time mapping back."""

    def __init__(self, duration: float, pauses: list[tuple[float, float]]):
        keep: list[tuple[float, float]] = []
        t = 0.0
        for a, b in sorted(pauses):
            # Margins only next to speech, not at the piece's own start and end.
            a = max(a + SKIP_MARGIN_S if a > 0 else 0.0, t)
            b = min(b - SKIP_MARGIN_S, duration) if b < duration else duration
            if b - a >= SKIP_PAUSE_S - 2 * SKIP_MARGIN_S:
                keep.append((t, a))
                t = b
        keep.append((t, duration))
        self.spans: list[Span] = []
        offset = 0.0
        for a, b in keep:
            if b - a > 0.01:
                self.spans.append(Span(a, b, offset))
                offset += b - a
        self.duration = offset  # of the shortened audio

    def to_piece(self, t: float) -> float:
        """A time in the shortened audio -> the same moment in the piece."""
        for span in reversed(self.spans):
            if t >= span.offset:
                return span.start + min(t - span.offset, span.end - span.start)
        return self.spans[0].start if self.spans else 0.0


def implausible(text: str, start: float, end: float, score: float | None) -> bool:
    """True if an aligned sentence was most likely not found in the audio."""
    rate = len(text) / max(end - start, 0.01)
    return rate > MAX_CHARS_PER_S and (score is None or score < MIN_SCORE)
