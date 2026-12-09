import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

APP_DIR_NAME = "DomonoReports"


def default_data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / APP_DIR_NAME


def find_tool(name: str) -> str:
    """Locate ffmpeg/ffprobe: DOMONO_FFMPEG_DIR (bundled copy when packaged), then PATH."""
    exe = name + (".exe" if sys.platform == "win32" else "")
    bundled = os.environ.get("DOMONO_FFMPEG_DIR")
    if bundled and (Path(bundled) / exe).is_file():
        return str(Path(bundled) / exe)
    found = shutil.which(name)
    if not found:
        raise RuntimeError(f"{name} not found (set DOMONO_FFMPEG_DIR or add it to PATH)")
    return found


@dataclass
class Settings:
    data_dir: Path = field(default_factory=default_data_dir)
    auth_token: str = ""
    openai_api_key: str | None = None

    @property
    def recordings_dir(self) -> Path:
        return self.data_dir / "recordings"
