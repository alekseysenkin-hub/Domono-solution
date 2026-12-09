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


def _env(name: str, default: str) -> str:
    return os.environ.get(name) or default


@dataclass
class Settings:
    data_dir: Path = field(default_factory=default_data_dir)
    auth_token: str = ""
    # Pushed by Electron at startup (PUT /settings/api-key); never written to disk by the backend.
    openai_api_key: str | None = None
    # "openai", or "fake" for offline development and demos without a key.
    ai_provider: str = field(default_factory=lambda: _env("DOMONO_AI_PROVIDER", "openai"))
    # e.g. https://us.api.openai.com/v1 for US data residency projects; None = SDK default.
    openai_base_url: str | None = field(
        default_factory=lambda: os.environ.get("DOMONO_OPENAI_BASE_URL")
    )
    transcription_model: str = field(
        default_factory=lambda: _env("DOMONO_TRANSCRIPTION_MODEL", "whisper-1")
    )
    # Chat model for report drafting; must support Structured Outputs.
    report_model: str = field(default_factory=lambda: _env("DOMONO_REPORT_MODEL", "gpt-5.4-mini"))
    # Long recordings are drafted per window, then merged (SOW: windows for > 15 min).
    report_window_seconds: int = 900
    # 10 min of 32 kbps mono MP3 is ~2.4 MB, far below the 25 MB STT upload limit.
    chunk_seconds: int = 600
    transcribe_concurrency: int = 4  # also caps concurrent report (LLM) requests

    @property
    def recordings_dir(self) -> Path:
        return self.data_dir / "recordings"
