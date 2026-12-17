"""Split long transcript segments into sentence-sized ones with estimated times.

Some speech-to-text paths return very long segments: whisper-1 through OpenRouter returns about
one segment per 30 s of audio, and text-only models (`gpt-transcribe`) give one text per ~30 s
piece. The report prompt can only cite a segment's start time, so every event inside such a
segment would get the same time. Splitting at sentence ends and spreading the segment's time
over its sentences by length (speech rate is roughly constant) gives each sentence its own
time marker, accurate to a few seconds.
"""

import re

from .ai.interfaces import Segment

MAX_SEGMENT_S = 8.0  # segments at most this long are kept as they are
MIN_PIECE_CHARS = 20  # shorter sentences ("Okay.") are joined to the next one

_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")


def _sentences(text: str) -> list[str]:
    pieces: list[str] = []
    carry = ""
    for sentence in _SENTENCE_END.split(text.strip()):
        carry = f"{carry} {sentence}".strip()
        if len(carry) >= MIN_PIECE_CHARS:
            pieces.append(carry)
            carry = ""
    if carry:
        if pieces:
            pieces[-1] = f"{pieces[-1]} {carry}"
        else:
            pieces.append(carry)
    return pieces


def split_long_segments(segments: list[Segment], max_s: float = MAX_SEGMENT_S) -> list[Segment]:
    out: list[Segment] = []
    for seg in segments:
        duration = seg.end - seg.start
        pieces = _sentences(seg.text) if duration > max_s else []
        if len(pieces) < 2:
            out.append(seg)
            continue
        total = sum(len(p) for p in pieces)
        t = seg.start
        for piece in pieces:
            end = t + duration * len(piece) / total
            out.append(
                Segment(start=round(t, 2), end=round(end, 2), text=piece, speaker=seg.speaker)
            )
            t = end
        out[-1] = out[-1].model_copy(update={"end": seg.end})
    return out
