"""Forced alignment with WhisperX: the only module that imports whisperx, torch or nltk.

whisperx.align runs a wav2vec2 model (torchaudio's WAV2VEC2_ASR_BASE_960H, 360 MB, English) over
the audio of each segment it is given, then CTC-aligns the segment's text to it. It looks for the
text only inside the segment's start..end, so the hints must contain the speech: the pipeline
gives it a whole piece cut at pauses (no speech crosses a cut), and whisperx splits the piece's
text into timed sentences itself.

Heavy imports and model loading happen on first use, in the worker thread that aligns.
"""

import logging
import os
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import warnings
from pathlib import Path

import numpy as np

from ..alignment import CompactTimeline, implausible
from ..config import find_tool
from .interfaces import AlignmentError, Segment

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
MODEL_FILE = "wav2vec2_fairseq_base_ls960_asr_ls960.pth"  # torchaudio's download name
NLTK_DIR = "nltk_data"  # under the model dir: tokenizers/punkt_tab/english (whisperx's splitter)
# wav2vec2 outputs one frame per 320 samples (20 ms), each computed from 400 samples.
_HOP, _FRAME = 320, 400
# The model's self-attention costs grow with the square of the input length (a 2-minute input
# runs at a third of the speed of 20-second ones and needs GBs of memory), so long audio is run
# through it in windows with some context on each side; the CTC alignment still sees the whole
# piece at once.
WINDOW_S, CONTEXT_S = 20.0, 1.0
RETRY_LOAD_AFTER_S = 300.0  # after a failed model load (e.g. offline download), retry this late


def available() -> bool:
    """True if whisperx and torch are installed."""
    from importlib.util import find_spec

    return all(find_spec(m) is not None for m in ("whisperx", "torch", "torchaudio", "nltk"))


class WhisperXAligner:
    name = "whisperx/wav2vec2-base-960h"

    def __init__(self, model_dir: Path):
        self.model_dir = model_dir
        self._lock = threading.Lock()
        self._model = None
        self._metadata: dict | None = None
        self._failed_at: float | None = None
        self._error = ""

    def align(self, audio: Path, text: str, pauses: list[tuple[float, float]]) -> list[Segment]:
        with self._lock:  # one alignment at a time: torch already uses every core
            model, metadata = self._load()
            return self._align(model, metadata, audio, text, pauses)

    # --- loading ----------------------------------------------------------------------------

    def _load(self):
        if self._model is not None:
            return self._model, self._metadata
        if self._failed_at is not None and time.monotonic() - self._failed_at < RETRY_LOAD_AFTER_S:
            raise AlignmentError(self._error)
        try:
            self._model, self._metadata = self._load_model()
        except Exception as e:
            self._failed_at = time.monotonic()
            self._error = f"The alignment model could not be loaded: {e}"
            log.exception("loading the alignment model from %s failed", self.model_dir)
            raise AlignmentError(self._error) from e
        return self._model, self._metadata

    def _load_model(self):
        self.model_dir.mkdir(parents=True, exist_ok=True)
        _use_punkt(self.model_dir / NLTK_DIR)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import torch
            import whisperx

            t0 = time.monotonic()
            # Downloads MODEL_FILE into model_dir unless it is there (packaged builds ship it).
            model, metadata = whisperx.load_align_model("en", "cpu", model_dir=str(self.model_dir))
        model.eval()
        log.info("alignment model loaded in %.1f s", time.monotonic() - t0)
        return _windowed(torch, model), metadata

    # --- aligning ---------------------------------------------------------------------------

    def _align(self, model, metadata, audio: Path, text: str, pauses) -> list[Segment]:
        import whisperx

        samples = _decode(audio)
        duration = len(samples) / SAMPLE_RATE
        timeline = CompactTimeline(duration, pauses)
        compact = np.concatenate(
            [samples[int(s.start * SAMPLE_RATE) : int(s.end * SAMPLE_RATE)] for s in timeline.spans]
            or [samples]
        )
        segment = {"start": 0.0, "end": len(compact) / SAMPLE_RATE, "text": text}
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            result = whisperx.align([segment], model, metadata, compact, "cpu")
        aligned = result["segments"]
        # On failure whisperx returns the input segment unchanged, without words.
        if not aligned or not any(s.get("words") for s in aligned):
            raise AlignmentError("the text could not be aligned to the audio")

        segments: list[Segment] = []
        doubtful = 0
        for s in aligned:
            sentence = str(s["text"]).strip()
            if not sentence:
                continue
            start, end = float(s["start"]), float(s["end"])
            if not (np.isfinite(start) and np.isfinite(end)):
                raise AlignmentError(f"no time found for {sentence!r}")
            start, end = timeline.to_piece(start), timeline.to_piece(end)
            scores = [w["score"] for w in s.get("words", []) if "score" in w]
            if implausible(sentence, start, end, float(np.mean(scores)) if scores else None):
                doubtful += 1
            segments.append(
                Segment(start=round(start, 2), end=round(max(end, start), 2), text=sentence)
            )
        if doubtful:
            log.warning(
                "%s: %d of %d sentences were not found in the audio (invented or inaudible)",
                audio.name,
                doubtful,
                len(segments),
            )
        segments.sort(key=lambda seg: seg.start)
        return segments


def _decode(audio: Path) -> np.ndarray:
    """The file as mono 16 kHz float32 samples, decoded by our ffmpeg (whisperx's needs PATH)."""
    cmd = [
        find_tool("ffmpeg"),
        "-nostdin", "-loglevel", "error", "-i", str(audio),
        "-f", "s16le", "-ac", "1", "-ar", str(SAMPLE_RATE), "-",
    ]  # fmt: skip
    proc = subprocess.run(
        cmd,
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode != 0:
        raise AlignmentError(f"could not read {audio.name}: {proc.stderr.decode(errors='replace')}")
    return np.frombuffer(proc.stdout, np.int16).astype(np.float32) / 32768.0


def _windowed(torch, model):
    """Wrap a torchaudio wav2vec2 model so long inputs run in windows (see WINDOW_S)."""
    window = int(WINDOW_S * SAMPLE_RATE) // _HOP * _HOP
    context = int(CONTEXT_S * SAMPLE_RATE) // _HOP * _HOP

    class Windowed(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.model = model

        def forward(self, waveform, lengths=None):
            n = waveform.shape[-1]
            if lengths is not None or n <= window + 2 * context:
                return self.model(waveform, lengths=lengths)
            frames = (n - _FRAME) // _HOP + 1  # what the model gives for the whole input
            parts = []
            for start in range(0, frames * _HOP, window):
                a, b = max(0, start - context), min(n, start + window + context)
                emissions = self.model(waveform[:, a:b])[0]
                first = (start - a) // _HOP
                count = min(window // _HOP, frames - start // _HOP)
                part = emissions[:, first : first + count]
                if part.shape[1] < count:  # the very end: repeat the last frame
                    pad = part[:, -1:].expand(-1, count - part.shape[1], -1)
                    part = torch.cat([part, pad], dim=1)
                parts.append(part)
            return torch.cat(parts, dim=1), None

    return Windowed().eval()


def _use_punkt(nltk_dir: Path) -> None:
    """Point NLTK at our copy of its English sentence splitter (whisperx splits sentences with it).

    Packaged builds ship it; a dev run downloads it once. Without this, whisperx downloads every
    language into ~/nltk_data on first use.
    """
    import nltk

    english = nltk_dir / "tokenizers" / "punkt_tab" / "english"
    if not english.is_dir():
        with tempfile.TemporaryDirectory() as tmp:
            if not nltk.download("punkt_tab", download_dir=tmp, quiet=True, raise_on_error=True):
                raise RuntimeError("the NLTK sentence splitter could not be downloaded")
            english.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(Path(tmp) / "tokenizers" / "punkt_tab" / "english", english)
    if os.name == "posix":
        # NLTK refuses data in a directory other accounts can write to.
        for path in [nltk_dir, *nltk_dir.rglob("*")]:
            mode = path.stat().st_mode
            if mode & (stat.S_IWGRP | stat.S_IWOTH):
                path.chmod(mode & ~(stat.S_IWGRP | stat.S_IWOTH))
    nltk.data.path[:] = [str(nltk_dir)]
