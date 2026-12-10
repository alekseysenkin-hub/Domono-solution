import csv
import json
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .config import find_tool

# Hide console windows spawned from the GUI app on Windows.
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


class MediaError(Exception):
    pass


@dataclass
class ProbeResult:
    duration_s: float
    has_audio: bool
    has_video: bool


def probe(path: Path) -> ProbeResult:
    """Read container duration and stream types; raises MediaError for unreadable files."""
    cmd = [
        find_tool("ffprobe"),
        "-v", "error",
        "-show_entries", "format=duration:stream=codec_type",
        "-of", "json",
        str(path),
    ]  # fmt: skip
    proc = subprocess.run(
        cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, creationflags=_NO_WINDOW
    )
    if proc.returncode != 0:
        raise MediaError(f"Not a readable media file: {proc.stderr.strip() or 'ffprobe failed'}")
    data = json.loads(proc.stdout or "{}")
    types = {s.get("codec_type") for s in data.get("streams", [])}
    try:
        duration = float(data.get("format", {}).get("duration", 0))
    except ValueError:
        duration = 0.0
    return ProbeResult(duration_s=duration, has_audio="audio" in types, has_video="video" in types)


def keyframe_interval(path: Path, probe_s: float = 60) -> float | None:
    """Median spacing of video key frames over the first probe_s seconds, None if unknown."""
    cmd = [
        find_tool("ffprobe"),
        "-v", "error", "-select_streams", "v:0", "-skip_frame", "nokey",
        "-show_entries", "frame=pts_time", "-read_intervals", f"%+{probe_s:g}",
        "-of", "csv=p=0",
        str(path),
    ]  # fmt: skip
    proc = subprocess.run(
        cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, creationflags=_NO_WINDOW
    )
    times = []
    for line in proc.stdout.splitlines():
        try:
            times.append(float(line.strip().strip(",")))
        except ValueError:
            continue
    gaps = sorted(b - a for a, b in zip(times, times[1:], strict=False) if b > a)
    return gaps[len(gaps) // 2] if gaps else None


def _run_ffmpeg(
    cmd: list[str],
    log_path: Path,
    duration_s: float,
    on_progress: Callable[[float], bool],
    what: str,
) -> str | None:
    """Run ffmpeg with `-progress pipe:1` and `-loglevel level+info` in cmd.

    Returns its log (stderr), or None if on_progress returned False (ffmpeg is then killed).
    stderr goes to a file: with only stdout drained, a chatty stderr pipe could block ffmpeg.
    """
    with open(log_path, "w+", encoding="utf-8", errors="replace") as err:
        with subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=err,
            text=True,
            creationflags=_NO_WINDOW,
        ) as proc:  # closes the stdout pipe on exit
            assert proc.stdout is not None
            for line in proc.stdout:
                key, _, value = line.strip().partition("=")
                if key == "out_time_us" and value.isdigit() and duration_s > 0:
                    if not on_progress(min(int(value) / 1e6 / duration_s, 1.0)):
                        proc.kill()
                        proc.wait()
                        return None
        err.seek(0)
        log = err.read()
    if proc.returncode != 0:
        errors = [ln for ln in log.splitlines() if ln.startswith("[error]")] or ["ffmpeg failed"]
        raise MediaError(f"{what} failed: {errors[-1].removeprefix('[error] ')}")
    log_path.unlink()
    return log


@dataclass
class AudioChunk:
    path: Path
    start_s: float  # offset of this chunk within the recording
    end_s: float


_AUDIO_OUT = ["-ac", "1", "-ar", "16000", "-c:a", "libmp3lame", "-b:a", "32k"]


def extract_audio(
    video: Path,
    out_dir: Path,
    chunk_seconds: int,
    total_s: float,
    on_progress: Callable[[float], bool],
) -> list[AudioChunk] | None:
    """Extract the first audio track as mono 16 kHz 32 kbps MP3, split into chunk_seconds parts.

    The video stream is dropped here: only these audio files are ever sent to the STT provider.
    on_progress receives 0..1 and returns False to abort; the function then returns None.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    chunk_list = out_dir / "chunks.csv"
    if total_s > 0:
        cuts = chunk_cuts(total_s, chunk_seconds)
        # Without cuts: one piece (segment_time longer than any recording).
        split = ["-segment_times", ",".join(f"{c:.3f}" for c in cuts)] if cuts else [
            "-segment_time", str(10**6)]  # fmt: skip
    else:  # unknown length: plain fixed-size pieces
        split = ["-segment_time", str(chunk_seconds)]
    cmd = [
        find_tool("ffmpeg"),
        "-loglevel", "level+error", "-nostdin", "-y",
        "-i", str(video),
        "-map", "0:a:0", "-vn", "-sn", "-dn", *_AUDIO_OUT,
        "-f", "segment", *split, "-reset_timestamps", "1",
        "-segment_list", str(chunk_list), "-segment_list_type", "csv",
        "-progress", "pipe:1", "-nostats",
        str(out_dir / "chunk_%04d.mp3"),
    ]  # fmt: skip
    log_path = out_dir / "ffmpeg.log"
    if _run_ffmpeg(cmd, log_path, total_s, on_progress, "Audio extraction") is None:
        return None
    return _read_chunk_list(out_dir, chunk_list)


def chunk_cuts(total_s: float, chunk_seconds: float) -> list[float]:
    """Cut points every chunk_seconds; a short last piece stays in the one before it.

    A recording just over a multiple of chunk_seconds (600.02 s) would otherwise end in a
    piece of a few milliseconds: OpenAI rejects audio under 0.1 s, and Whisper tends to invent
    text ("Thank you.") for a fraction of a second of sound.
    """
    min_tail = min(30.0, chunk_seconds / 4)
    cuts: list[float] = []
    cut = float(chunk_seconds)
    while total_s - cut >= min_tail:
        cuts.append(cut)
        cut += chunk_seconds
    return cuts


def _read_chunk_list(out_dir: Path, chunk_list: Path) -> list[AudioChunk]:
    chunks = []
    with open(chunk_list, newline="", encoding="utf-8") as f:
        for name, start, end in csv.reader(f):
            chunks.append(AudioChunk(out_dir / name, float(start), float(end)))
    return chunks


_SILENCE_RE = re.compile(r"silence_(start|end): ([-\d.]+)")


def pause_cuts(
    silences: list[tuple[float, float]], total_s: float, target_s: float, max_s: float
) -> list[float]:
    """Cut points about every target_s seconds, in the middle of a pause where possible.

    A piece is never longer than max_s; without a pause in reach the cut falls at target_s.
    """
    mids = sorted((a + b) / 2 for a, b in silences)
    cuts: list[float] = []
    last = 0.0
    while total_s - last > max_s:
        want = last + target_s
        # Never cut so late that the last piece would be a sliver (see chunk_cuts).
        near = [
            m for m in mids if last + target_s / 2 <= m <= min(last + max_s, total_s - target_s / 2)
        ]
        cut = min(near, key=lambda m: abs(m - want)) if near else want
        cuts.append(cut)
        last = cut
    return cuts


def extract_audio_at_pauses(
    video: Path,
    out_dir: Path,
    target_s: float,
    max_s: float,
    total_s: float,
    on_progress: Callable[[float], bool],
) -> list[AudioChunk] | None:
    """Like extract_audio, but in short pieces cut at pauses in speech.

    For transcription models without timestamps: each piece is timed by its offset, so short
    pieces keep the times close, and cutting at pauses avoids splitting words.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    full = out_dir / "full.mp3"
    cmd = [
        find_tool("ffmpeg"),
        "-loglevel", "level+info", "-nostdin", "-y",
        "-i", str(video),
        "-map", "0:a:0", "-vn", "-sn", "-dn",
        "-af", "silencedetect=noise=-35dB:duration=0.3", *_AUDIO_OUT,
        "-progress", "pipe:1", "-nostats",
        str(full),
    ]  # fmt: skip
    log = _run_ffmpeg(cmd, out_dir / "ffmpeg.log", total_s, on_progress, "Audio extraction")
    if log is None:
        return None
    silences, start = [], None
    for kind, value in _SILENCE_RE.findall(log):
        if kind == "start":
            start = float(value)
        elif start is not None:
            silences.append((start, float(value)))
            start = None

    cuts = pause_cuts(silences, total_s, target_s, max_s)
    if not cuts:
        piece = out_dir / "chunk_0000.mp3"
        full.replace(piece)
        return [AudioChunk(piece, 0.0, total_s)]
    chunk_list = out_dir / "chunks.csv"
    cmd = [
        find_tool("ffmpeg"),
        "-loglevel", "level+error", "-nostdin", "-y",
        "-i", str(full), "-c", "copy",
        "-f", "segment", "-segment_times", ",".join(f"{c:.3f}" for c in cuts),
        "-reset_timestamps", "1",
        "-segment_list", str(chunk_list), "-segment_list_type", "csv",
        "-progress", "pipe:1", "-nostats",
        str(out_dir / "chunk_%04d.mp3"),
    ]  # fmt: skip
    _run_ffmpeg(cmd, out_dir / "split.log", 0, lambda _f: True, "Audio splitting")
    full.unlink()
    return _read_chunk_list(out_dir, chunk_list)


@dataclass
class FrameSampling:
    """How candidate key frames are picked from the video (see sample_frames)."""

    fps: float = 2.0  # frames decoded into the filter chain per second
    interval_s: float = 5.0  # at most one regular frame per interval
    # mpdecimate: a frame counts as "nothing happened" unless some 8x8 block differs from the
    # last kept frame by more than `hi`, or `frac` of the blocks by more than `lo` (SAD units).
    # Tuned with scripts/frame_sampling_experiment.py: camera noise stays under these, any real
    # movement goes over (64 * 12, ffmpeg's default, let noise through on small videos).
    still_hi: int = 64 * 20
    still_lo: int = 64 * 8
    still_frac: float = 0.33
    max_gap_s: float = 30.0  # heartbeat: never go longer than this without a frame
    scene_cut: float = 0.3  # a hard cut is kept after just cut_gap_s
    # Key frames are ~1 s apart, so a quick pan between two of them looks like a cut.
    scene_cut_keyframes: float = 0.5
    cut_gap_s: float = 1.0
    max_side: int = 768  # longest side of the saved JPEG
    keyframes_only: bool = False  # decode only key frames (faster, coarser)

    def filters(self) -> list[str]:
        side = self.max_side
        gap = "(t-prev_selected_t)"
        cut = self.scene_cut_keyframes if self.keyframes_only else self.scene_cut
        select = "+".join(
            [
                "isnan(prev_selected_t)",
                f"gte({gap},{self.interval_s})",
                f"gte({gap},{self.cut_gap_s})*gt(scene,{cut})",
            ]
        )
        return [
            f"fps={self.fps}",
            # Downscale so the longest side is at most max_side; never upscale.
            f"scale='if(gte(iw,ih),min({side},iw),-2)':'if(gte(iw,ih),-2,min({side},ih))'",
            f"mpdecimate=hi={self.still_hi}:lo={self.still_lo}:frac={self.still_frac}"
            f":max={max(1, round(self.max_gap_s * self.fps))}",
            f"select='{select}'",
        ]


@dataclass
class Frame:
    path: Path
    time_s: float  # position within the recording


_SHOWINFO_RE = re.compile(r"Parsed_showinfo.*\bn:\s*(\d+).*\bpts_time:([-\d.]+)")


def sample_frames(
    video: Path,
    out_dir: Path,
    prefix: str,
    start_s: float,
    duration_s: float,
    sampling: FrameSampling,
    on_progress: Callable[[float], bool],
) -> list[Frame] | None:
    """Save the key-frame candidates of one part of the video as downscaled JPEGs.

    Stretches where nothing changes are skipped: mpdecimate drops frames that look like the
    last kept one (camera noise included), except one every max_gap_s as a heartbeat. Of the
    rest, one frame per interval_s is kept, plus any hard cut (scene detection) after cut_gap_s.
    on_progress receives 0..1 and returns False to abort (the function returns None).
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    vf = ",".join([*sampling.filters(), "showinfo"])
    cmd = [
        find_tool("ffmpeg"),
        "-hide_banner", "-loglevel", "level+info", "-nostdin", "-y",
        *(["-skip_frame", "nokey"] if sampling.keyframes_only else []),
        "-ss", f"{start_s:.3f}", *(["-t", f"{duration_s:.3f}"] if duration_s > 0 else []),
        "-i", str(video),
        "-map", "0:v:0", "-an", "-sn", "-dn",
        "-vf", vf, "-fps_mode", "vfr", "-q:v", "4",
        "-progress", "pipe:1", "-nostats",
        str(out_dir / f"{prefix}_%05d.jpg"),
    ]  # fmt: skip
    log = _run_ffmpeg(cmd, out_dir / f"{prefix}.log", duration_s, on_progress, "Frame extraction")
    if log is None:
        return None

    frames = []
    for m in _SHOWINFO_RE.finditer(log):
        path = out_dir / f"{prefix}_{int(m[1]) + 1:05d}.jpg"
        if path.is_file():
            frames.append(Frame(path, start_s + max(float(m[2]), 0.0)))
    return frames
