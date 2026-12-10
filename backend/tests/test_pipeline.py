import asyncio
import time
from pathlib import Path

from conftest import make_client, wait_for_status

from app.ai.fake_impl import FakeReportGenerator, FakeVideoAnalyzer
from app.ai.interfaces import AIError, Segment


class RecordingTranscriber:
    """Returns one segment per chunk and tracks how many calls overlap."""

    name = "test"
    timestamps = True

    def __init__(self, delay: float = 0.0, fail_on: int | None = None):
        self.delay, self.fail_on = delay, fail_on
        self.calls: list[str] = []
        self.active = self.max_active = 0

    async def transcribe(self, audio: Path) -> list[Segment]:
        self.calls.append(audio.name)
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(self.delay)
            if self.fail_on is not None and len(self.calls) > self.fail_on:
                raise AIError("provider exploded")
            return [Segment(start=0.1, end=0.5, text=f"words from {audio.name}")]
        finally:
            self.active -= 1


def _import(c, video: Path) -> str:
    r = c.post("/recordings", json={"path": str(video)})
    assert r.status_code == 201
    return r.json()["id"]


def test_chunks_are_transcribed_and_offset_into_recording_time(tmp_path, video_with_audio):
    data = tmp_path / "data"
    with make_client(data, chunk_seconds=1) as c:
        fake = RecordingTranscriber()
        c.app.state.pipeline.transcriber_factory = lambda: fake
        rec_id = _import(c, video_with_audio)
        assert c.get(f"/recordings/{rec_id}/transcript").status_code == 404
        wait_for_status(c, rec_id, "ready")
        transcript = c.get(f"/recordings/{rec_id}/transcript").json()

    segs = transcript["segments"]
    assert transcript["provider"] == "test"
    assert len(segs) == len(fake.calls) >= 3  # 3 s of audio in 1 s chunks
    # Chunk k starts at ~k seconds (MP3 frames make it ~1.008 s); output keeps chunk order.
    for k, seg in enumerate(segs):
        assert abs(seg["start"] - (k * 1.0 + 0.1)) < 0.1, segs
        assert seg["text"] == f"words from chunk_{k:04d}.mp3"
    # Intermediate audio is removed after the job.
    assert not (data / "recordings" / rec_id / "audio").exists()


def test_fake_provider_end_to_end(client, video_with_audio):
    rec_id = _import(client, video_with_audio)
    wait_for_status(client, rec_id, "ready")
    transcript = client.get(f"/recordings/{rec_id}/transcript").json()
    assert transcript["provider"] == "fake"
    assert transcript["segments"][0]["start"] == 0
    assert "Demo transcript" in transcript["segments"][0]["text"]


def test_missing_key_fails_then_retry_succeeds(tmp_path, video_with_audio):
    with make_client(tmp_path / "data", ai_provider="openai") as c:
        settings = c.get("/settings").json()
        assert (settings["provider"], settings["has_api_key"]) == ("openai", False)
        rec_id = _import(c, video_with_audio)
        rec = wait_for_status(c, rec_id, "failed")
        assert "No OpenAI API key" in rec["error"]

        assert c.put("/settings/api-key", json={"api_key": "  sk-test  "}).status_code == 204
        assert c.get("/settings").json()["has_api_key"] is True
        assert c.app.state.settings.openai_api_key == "sk-test"

        c.app.state.pipeline.transcriber_factory = RecordingTranscriber
        c.app.state.pipeline.generator_factory = FakeReportGenerator
        c.app.state.pipeline.analyzer_factory = FakeVideoAnalyzer
        r = c.post(f"/recordings/{rec_id}/process")
        assert r.status_code == 202
        assert r.json()["status"] == "extracting"
        assert r.json()["error"] is None
        wait_for_status(c, rec_id, "ready")

        assert c.put("/settings/api-key", json={"api_key": None}).status_code == 204
        assert c.get("/settings").json()["has_api_key"] is False


def test_provider_error_fails_recording_with_its_message(tmp_path, video_with_audio):
    with make_client(tmp_path / "data", chunk_seconds=1) as c:
        c.app.state.pipeline.transcriber_factory = lambda: RecordingTranscriber(fail_on=1)
        rec_id = _import(c, video_with_audio)
        rec = wait_for_status(c, rec_id, "failed")
    assert rec["error"] == "provider exploded"


def test_concurrent_uploads_are_capped(tmp_path, video_with_audio):
    with make_client(tmp_path / "data", chunk_seconds=1, transcribe_concurrency=2) as c:
        fake = RecordingTranscriber(delay=0.1)
        c.app.state.pipeline.transcriber_factory = lambda: fake
        rec_id = _import(c, video_with_audio)
        wait_for_status(c, rec_id, "ready")
    assert fake.max_active == 2


def test_process_rejected_while_active(tmp_path, video_with_audio):
    with make_client(tmp_path / "data") as c:
        c.app.state.pipeline.transcriber_factory = lambda: RecordingTranscriber(delay=0.5)
        rec_id = _import(c, video_with_audio)
        wait_for_status(c, rec_id, "transcribing")
        r = c.post(f"/recordings/{rec_id}/process")
        assert r.status_code == 409
        wait_for_status(c, rec_id, "ready")
        r = c.post(f"/recordings/{rec_id}/process")
        assert r.status_code == 409  # would overwrite the (possibly edited) report
        assert c.post("/recordings/nope/process").status_code == 404


def test_delete_during_transcription_stops_job(tmp_path, video_with_audio):
    data = tmp_path / "data"
    with make_client(data) as c:
        c.app.state.pipeline.transcriber_factory = lambda: RecordingTranscriber(delay=0.3)
        rec_id = _import(c, video_with_audio)
        wait_for_status(c, rec_id, "transcribing")
        assert c.delete(f"/recordings/{rec_id}").status_code == 204
        time.sleep(0.6)  # let the job notice and finish
        assert not (data / "recordings" / rec_id).exists()
        assert c.get("/recordings").json() == []


def test_restart_fails_half_processed_recording_and_retry_resumes(tmp_path, video_with_audio):
    import json

    data = tmp_path / "data"
    with make_client(data) as c:
        rec_id = _import(c, video_with_audio)
        wait_for_status(c, rec_id, "ready")
    # Simulate a crash right after the transcript was saved.
    rec_dir = data / "recordings" / rec_id
    (rec_dir / "report.json").unlink()
    meta = json.loads((rec_dir / "meta.json").read_text())
    meta["status"] = "transcribed"
    (rec_dir / "meta.json").write_text(json.dumps(meta))

    with make_client(data) as c:
        assert c.get(f"/recordings/{rec_id}").json()["status"] == "failed"
        assert c.post(f"/recordings/{rec_id}/process").json()["status"] == "generating"
        wait_for_status(c, rec_id, "ready")


def test_text_only_transcriber_gets_pieces_timed_by_offset(tmp_path, video_with_audio):
    with make_client(tmp_path / "data") as c:
        fake = RecordingTranscriber()
        fake.timestamps = False
        c.app.state.pipeline.transcriber_factory = lambda: fake
        rec_id = _import(c, video_with_audio)
        wait_for_status(c, rec_id, "ready")
        transcript = c.get(f"/recordings/{rec_id}/transcript").json()
        report = c.get(f"/recordings/{rec_id}/report").json()
    # 3 s is one piece; its text spans the whole piece.
    [seg] = transcript["segments"]
    assert transcript["approximate_times"] is True
    assert seg["start"] == 0 and abs(seg["end"] - 3.0) < 0.1
    assert report["transcript_text"] == "[0:00:00] words from chunk_0000.mp3"


def test_speaker_labels_appear_in_transcript_text():
    from app.report import transcript_lines

    segs = [
        Segment(start=1, end=2, text="Stop.", speaker="Speaker A"),
        Segment(start=3, end=4, text="Ok."),
    ]
    assert transcript_lines(segs) == "[0:00:01] Speaker A: Stop.\n[0:00:03] Ok."
