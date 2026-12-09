import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

TOKEN = "test-token"


@pytest.fixture
def client(tmp_path):
    app = create_app(Settings(data_dir=tmp_path, auth_token=TOKEN))
    with TestClient(app, headers={"X-Auth-Token": TOKEN}) as c:
        yield c
