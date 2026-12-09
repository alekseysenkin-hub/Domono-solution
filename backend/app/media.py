import csv
import json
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


@dataclass
class AudioChunk:
    path: Path
    start_s: float  # offset of this chunk within the recording
    end_s: float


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
    cmd = [
        find_tool("ffmpeg"),
        "-v", "error", "-nostdin", "-y",
        "-i", str(video),
        "-map", "0:a:0", "-vn", "-sn", "-dn",
        "-ac", "1", "-ar", "16000", "-c:a", "libmp3lame", "-b:a", "32k",
        "-f", "segment", "-segment_time", str(chunk_seconds), "-reset_timestamps", "1",
        "-segment_list", str(chunk_list), "-segment_list_type", "csv",
        "-progress", "pipe:1", "-nostats",
        str(out_dir / "chunk_%04d.mp3"),
    ]  # fmt: skip
    # stderr goes to a file: with only stdout drained, a chatty stderr pipe could block ffmpeg.
    err_path = out_dir / "ffmpeg.log"
    with open(err_path, "w+", encoding="utf-8", errors="replace") as err:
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
                if key == "out_time_us" and value.isdigit() and total_s > 0:
                    if not on_progress(min(int(value) / 1e6 / total_s, 1.0)):
                        proc.kill()
                        proc.wait()
                        return None
        if proc.returncode != 0:
            err.seek(0)
            detail = err.read().strip().splitlines()[-1:] or ["ffmpeg failed"]
            raise MediaError(f"Audio extraction failed: {detail[0]}")

    chunks = []
    with open(chunk_list, newline="", encoding="utf-8") as f:
        for name, start, end in csv.reader(f):
            chunks.append(AudioChunk(out_dir / name, float(start), float(end)))
    return chunks
