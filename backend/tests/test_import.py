import json

from conftest import make_client, wait_for_status
from fastapi.testclient import TestClient

from app import importer
from app.storage import Store


def test_import_copies_video_and_records_metadata(client: TestClient, video_with_audio, tmp_path):
    r = client.post("/recordings", json={"path": str(video_with_audio)})
    assert r.status_code == 201
    rec = r.json()
    assert rec["original_name"] == "CAM_0001.MP4"
    assert rec["video_file"] == "video.mp4"
    assert 2.5 < rec["duration_s"] < 3.5

    rec = wait_for_status(client, rec["id"], "ready")
    assert rec["progress"] == 1.0

    rec_dir = tmp_path / "data" / "recordings" / rec["id"]
    copied = rec_dir / "video.mp4"
    assert copied.read_bytes() == video_with_audio.read_bytes()
    assert not (rec_dir / "video.mp4.part").exists()
    assert json.loads((rec_dir / "meta.json").read_text())["status"] == "ready"

    assert [x["id"] for x in client.get("/recordings").json()] == [rec["id"]]


def test_import_rejects_missing_file(client: TestClient, tmp_path):
    r = client.post("/recordings", json={"path": str(tmp_path / "nope.mp4")})
    assert r.status_code == 400
    assert "not found" in r.json()["detail"]


def test_import_rejects_non_media_file(client: TestClient, tmp_path):
    bogus = tmp_path / "notes.mp4"
    bogus.write_text("not a video")
    r = client.post("/recordings", json={"path": str(bogus)})
    assert r.status_code == 400
    assert "readable media" in r.json()["detail"]


def test_video_without_audio_needs_video_analysis(tmp_path, video_without_audio):
    with make_client(tmp_path / "data", video_analysis_enabled=False) as c:
        r = c.post("/recordings", json={"path": str(video_without_audio)})
        assert r.status_code == 400
        assert "no audio" in r.json()["detail"]
        assert "Video analysis" in r.json()["detail"]
    with make_client(tmp_path / "data2") as c:
        r = c.post("/recordings", json={"path": str(video_without_audio)})
        assert r.status_code == 201
        assert r.json()["has_audio"] is False
        assert r.json()["has_video"] is True


def test_delete_removes_folder(client: TestClient, video_with_audio, tmp_path):
    rec_id = client.post("/recordings", json={"path": str(video_with_audio)}).json()["id"]
    wait_for_status(client, rec_id, "ready")
    assert client.delete(f"/recordings/{rec_id}").status_code == 204
    assert not (tmp_path / "data" / "recordings" / rec_id).exists()
    assert client.get(f"/recordings/{rec_id}").status_code == 404
    assert client.delete(f"/recordings/{rec_id}").status_code == 404


def test_copy_stops_and_cleans_up_when_recording_deleted(tmp_path, video_with_audio):
    store = Store(tmp_path / "recordings")
    meta = store.create(video_with_audio, video_with_audio.stat().st_size, 3.0)
    rec_dir = store.dir(meta.id)
    store._items.pop(meta.id)  # deleted from the app's view; folder still on disk (Windows case)

    done = importer._copy_with_progress(
        store, meta.id, video_with_audio, rec_dir / meta.video_file, meta.size_bytes
    )

    assert done is False
    assert not rec_dir.exists()


def test_restart_marks_interrupted_import_failed(tmp_path, video_with_audio):
    data = tmp_path / "data"
    with make_client(data) as c:
        rec_id = c.post("/recordings", json={"path": str(video_with_audio)}).json()["id"]
        wait_for_status(c, rec_id, "ready")
    # Simulate a crash mid-import by rewriting the persisted status.
    meta_path = data / "recordings" / rec_id / "meta.json"
    meta = json.loads(meta_path.read_text())
    meta["status"] = "importing"
    meta_path.write_text(json.dumps(meta))

    with make_client(data) as c:
        rec = c.get(f"/recordings/{rec_id}").json()
    assert rec["status"] == "failed"
    assert "Interrupted" in rec["error"]


def test_reimporting_the_same_file_is_refused_unless_allowed(client: TestClient, video_with_audio):
    first = client.post("/recordings", json={"path": str(video_with_audio)}).json()
    wait_for_status(client, first["id"], "ready")

    r = client.post("/recordings", json={"path": str(video_with_audio)})
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["existing"]["id"] == first["id"]
    assert detail["existing"]["status"] == "ready"
    assert "already imported" in detail["message"]
    assert len(client.get("/recordings").json()) == 1

    r = client.post("/recordings", json={"path": str(video_with_audio), "allow_duplicate": True})
    assert r.status_code == 201
    assert r.json()["id"] != first["id"]
    wait_for_status(client, r.json()["id"], "ready")


def test_fingerprint_changes_with_content(video_with_audio, tmp_path):
    data = bytearray(video_with_audio.read_bytes())
    data[len(data) // 2] ^= 0xFF
    other = tmp_path / "other.mp4"
    other.write_bytes(data)
    assert importer.fingerprint(other, len(data)) != importer.fingerprint(
        video_with_audio, len(data)
    )


def test_fingerprint_samples_large_files(tmp_path, monkeypatch):
    monkeypatch.setattr(importer, "SAMPLE", 4)
    f = tmp_path / "big.bin"
    f.write_bytes(b"A" * 100)
    base = importer.fingerprint(f, 100)
    f.write_bytes(b"A" * 20 + b"B" + b"A" * 79)  # outside every sample: not seen
    assert importer.fingerprint(f, 100) == base
    f.write_bytes(b"A" * 49 + b"B" + b"A" * 50)  # inside the middle sample
    assert importer.fingerprint(f, 100) != base


def test_recordings_from_before_fingerprints_are_matched_by_their_copy(tmp_path, video_with_audio):
    data = tmp_path / "data"
    with make_client(data) as c:
        rec_id = c.post("/recordings", json={"path": str(video_with_audio)}).json()["id"]
        wait_for_status(c, rec_id, "ready")
    meta_path = data / "recordings" / rec_id / "meta.json"
    meta = json.loads(meta_path.read_text())
    del meta["fingerprint"]
    meta_path.write_text(json.dumps(meta))

    with make_client(data) as c:
        r = c.post("/recordings", json={"path": str(video_with_audio)})
        assert r.status_code == 409
        assert r.json()["detail"]["existing"]["id"] == rec_id
    assert json.loads(meta_path.read_text())["fingerprint"]
