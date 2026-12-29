import json
import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .storage import write_json_atomic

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


# Chosen in the Settings dialog and saved to <data_dir>/settings.json; the env vars below only
# set their defaults.
USER_SETTINGS = (
    "cloud_provider",
    "transcription_model",
    "report_model",
    "video_model",
    "video_analysis_enabled",
    "alignment_enabled",
)
CLOUD_PROVIDERS = ("openai", "openrouter")
USER_SETTINGS_FILE = "settings.json"


@dataclass
class Settings:
    data_dir: Path = field(default_factory=default_data_dir)
    auth_token: str = ""
    # Pushed by Electron at startup (PUT /settings/api-key); never written to disk by the backend.
    openai_api_key: str | None = None
    openrouter_api_key: str | None = None
    # DOMONO_AI_PROVIDER=fake: offline development and demos without a key, whatever is saved.
    # openai/openrouter there only set the default of cloud_provider.
    ai_provider: str = field(default_factory=lambda: _env("DOMONO_AI_PROVIDER", "openai"))
    # Where the AI requests go: "openai" (api.openai.com) or "openrouter" (openrouter.ai, which
    # serves the same OpenAI models). Chosen in Settings.
    cloud_provider: str = field(
        default_factory=lambda: (
            p if (p := _env("DOMONO_AI_PROVIDER", "openai")) in CLOUD_PROVIDERS else "openai"
        )
    )
    # e.g. https://us.api.openai.com/v1 for US data residency projects; None = SDK default.
    openai_base_url: str | None = field(
        default_factory=lambda: os.environ.get("DOMONO_OPENAI_BASE_URL")
    )
    # None = https://openrouter.ai/api/v1; e.g. a local mock for tests.
    openrouter_base_url: str | None = field(
        default_factory=lambda: os.environ.get("DOMONO_OPENROUTER_BASE_URL")
    )
    transcription_model: str = field(
        default_factory=lambda: _env("DOMONO_TRANSCRIPTION_MODEL", "whisper-1")
    )
    # Chat model for report drafting; must support Structured Outputs.
    report_model: str = field(default_factory=lambda: _env("DOMONO_REPORT_MODEL", "gpt-5.4-mini"))
    # Vision model for key video highlights; must accept images and support Structured Outputs.
    video_model: str = field(default_factory=lambda: _env("DOMONO_VIDEO_MODEL", "gpt-6-luna"))
    # Off: no frame is ever sent to the AI provider and reports have no video highlights.
    video_analysis_enabled: bool = field(
        default_factory=lambda: _env("DOMONO_VIDEO_ANALYSIS", "1") not in ("0", "false", "off")
    )
    video_detail: str = field(default_factory=lambda: _env("DOMONO_VIDEO_DETAIL", "high"))
    # Text-only transcription models (gpt-transcribe): find each sentence's time in the audio
    # with WhisperX forced alignment, on this computer. Off: times are estimated per piece.
    alignment_enabled: bool = field(
        default_factory=lambda: _env("DOMONO_ALIGNMENT", "1") not in ("0", "false", "off")
    )
    # The alignment model (360 MB) and sentence splitter data. Packaged builds ship them and set
    # DOMONO_ALIGN_MODEL_DIR; otherwise they are downloaded here on first use.
    align_model_dir_override: str | None = field(
        default_factory=lambda: os.environ.get("DOMONO_ALIGN_MODEL_DIR")
    )
    # Frame sampling runs per part of the video, several parts at a time.
    video_part_seconds: int = 600
    video_decode_concurrency: int = field(
        default_factory=lambda: min(4, max(1, (os.cpu_count() or 2) // 2))
    )
    video_batch_frames: int = 40  # frames per vision request
    # Long recordings are drafted per window, then merged (SOW: windows for > 15 min).
    report_window_seconds: int = 900
    # 10 min of 32 kbps mono MP3 is ~2.4 MB, far below the 25 MB STT upload limit.
    chunk_seconds: int = 600
    transcribe_concurrency: int = 4  # also caps concurrent report (LLM) requests

    @property
    def provider(self) -> str:
        """The provider in use: "fake", "openai" or "openrouter"."""
        return "fake" if self.ai_provider == "fake" else self.cloud_provider

    @property
    def api_key(self) -> str | None:
        """Key of the cloud provider in use."""
        return (
            self.openrouter_api_key if self.cloud_provider == "openrouter" else self.openai_api_key
        )

    @property
    def align_model_dir(self) -> Path:
        if self.align_model_dir_override:
            return Path(self.align_model_dir_override)
        return self.data_dir / "models"

    @property
    def recordings_dir(self) -> Path:
        return self.data_dir / "recordings"

    def load_user_settings(self) -> None:
        try:
            saved = json.loads((self.data_dir / USER_SETTINGS_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(saved, dict):
            return
        for key in USER_SETTINGS:
            value = saved.get(key)
            if key == "cloud_provider" and value not in CLOUD_PROVIDERS:
                continue
            if isinstance(value, type(getattr(self, key))):
                setattr(self, key, value)

    def save_user_settings(self) -> None:
        data = {key: getattr(self, key) for key in USER_SETTINGS}
        write_json_atomic(self.data_dir / USER_SETTINGS_FILE, json.dumps(data, indent=2))
