import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings, find_tool
from app.main import create_app

TOKEN = "test-token"


def make_client(data_dir: Path, **settings) -> TestClient:
    """App with the offline fake AI provider unless a test overrides it.

    Alignment is off: the real aligner loads a 360 MB model (tests use a fake one instead).
    """
    settings = {
        "ai_provider": "fake",
        "openai_api_key": None,
        "alignment_enabled": False,
        **settings,
    }
    app = create_app(Settings(data_dir=data_dir, auth_token=TOKEN, **settings))
    return TestClient(app, headers={"X-Auth-Token": TOKEN})


@pytest.fixture
def client(tmp_path):
    with make_client(tmp_path / "data") as c:
        yield c


def _ffmpeg(*args: str) -> None:
    subprocess.run([find_tool("ffmpeg"), "-v", "error", "-y", *args], check=True)


@pytest.fixture(scope="session")
def media_dir(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("media")


@pytest.fixture(scope="session")
def video_with_audio(media_dir) -> Path:
    out = media_dir / "CAM_0001.MP4"
    _ffmpeg(
        "-f", "lavfi", "-i", "testsrc=duration=3:size=160x120:rate=10",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
        "-c:v", "libx264", "-c:a", "aac", "-shortest", str(out),
    )  # fmt: skip
    return out


@pytest.fixture(scope="session")
def video_without_audio(media_dir) -> Path:
    out = media_dir / "silent.mp4"
    _ffmpeg("-f", "lavfi", "-i", "testsrc=duration=1:size=160x120:rate=10", str(out))
    return out


def wait_for_status(client: TestClient, rec_id: str, wanted: str, timeout: float = 10) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rec = client.get(f"/recordings/{rec_id}").json()
        if rec["status"] == wanted:
            return rec
        if rec["status"] == "failed" and wanted != "failed":
            raise AssertionError(f"recording failed: {rec['error']}")
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {wanted}, last: {rec}")
