import os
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


@dataclass
class Settings:
    data_dir: Path = field(default_factory=default_data_dir)
    auth_token: str = ""
    openai_api_key: str | None = None
