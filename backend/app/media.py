import json
import subprocess
import sys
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
    proc = subprocess.run(cmd, capture_output=True, text=True, creationflags=_NO_WINDOW)
    if proc.returncode != 0:
        raise MediaError(f"Not a readable media file: {proc.stderr.strip() or 'ffprobe failed'}")
    data = json.loads(proc.stdout or "{}")
    types = {s.get("codec_type") for s in data.get("streams", [])}
    try:
        duration = float(data.get("format", {}).get("duration", 0))
    except ValueError:
        duration = 0.0
    return ProbeResult(duration_s=duration, has_audio="audio" in types, has_video="video" in types)
