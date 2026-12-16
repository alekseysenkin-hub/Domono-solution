"""OpenRouter: the OpenAI adapter pointed at openrouter.ai with the same models (mocked HTTP)."""

import asyncio
import json
from pathlib import Path

import httpx2
import pytest
from conftest import _ffmpeg, make_client, wait_for_status
from test_report import chat_response

from app.ai import make_report_generator, make_transcriber, make_video_analyzer
from app.ai.interfaces import AIError, FrameRef, ReportDraft, Segment
from app.ai.openai_impl import OpenAIReportGenerator, OpenAITranscriber, OpenAIVideoAnalyzer
from app.ai.openai_models import openrouter_model, timestamp_mode
from app.config import Settings

DRAFT = {"incident_summary": "A stop.", "key_events": [], "participants": []}


def _mock(handler) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(transport=httpx2.MockTransport(handler))


@pytest.fixture
def audio(tmp_path):
    path = tmp_path / "chunk_0000.mp3"
    path.write_bytes(b"ID3 fake mp3 bytes")
    return path


def _form_fields(request: httpx2.Request) -> dict[str, str]:
    """Text fields of a multipart body (the file part is skipped)."""
    boundary = request.headers["content-type"].split("boundary=")[1].encode()
    fields = {}
    for part in request.read().split(b"--" + boundary):
        head, _, value = part.partition(b"\r\n\r\n")
        if b"filename=" in head or b'name="' not in head:
            continue
        name = head.split(b'name="')[1].split(b'"')[0].decode()
        fields[name] = value.rstrip(b"\r\n").decode()
    return fields


def test_model_ids_get_the_openai_vendor_prefix():
    assert openrouter_model("gpt-6-luna") == "openai/gpt-6-luna"
    assert openrouter_model("anthropic/some-model") == "anthropic/some-model"
    assert timestamp_mode("openai/whisper-1") == "segments"
    assert timestamp_mode("openai/gpt-4o-transcribe-diarize") == "diarized"
    assert timestamp_mode("openai/gpt-transcribe") == "text"


def test_transcriber_sends_verbose_json_to_openrouter(audio):
    seen = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["url"], seen["auth"] = str(request.url), request.headers["authorization"]
        seen["fields"] = _form_fields(request)
        segment = {"id": 0, "start": 0.5, "end": 2.0, "text": " Stop right there."}
        return httpx2.Response(200, json={"text": "Stop right there.", "segments": [segment]})

    t = OpenAITranscriber(
        api_key="sk-or-test", model="whisper-1", http_client=_mock(handler), openrouter=True
    )
    segments = asyncio.run(t.transcribe(audio))

    assert seen["url"] == "https://openrouter.ai/api/v1/audio/transcriptions"
    assert seen["auth"] == "Bearer sk-or-test"
    assert seen["fields"] == {
        "model": "openai/whisper-1",
        "language": "en",
        "response_format": "verbose_json",
        "timestamp_granularities[]": "segment",
        "provider": json.dumps({"data_collection": "deny"}),
    }
    assert segments == [Segment(start=0.5, end=2.0, text="Stop right there.")]
    assert t.name == "openrouter/openai/whisper-1"
    assert t.timestamps is True and t.max_chunk_seconds == 300


def test_diarize_model_uses_openrouter_diarize_flag(audio):
    seen = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["fields"] = _form_fields(request)
        segments = [
            {"id": 0, "start": 0.0, "end": 1.0, "text": "Hello.", "speaker": 0},
            {"id": 1, "start": 1.0, "end": 2.0, "text": "Hi.", "speaker": "B"},
            {"id": 2, "start": 2.0, "end": 3.0, "text": "Hm."},
        ]
        return httpx2.Response(200, json={"text": "", "segments": segments})

    t = OpenAITranscriber(
        api_key="k", model="gpt-4o-transcribe-diarize", http_client=_mock(handler), openrouter=True
    )
    segments = asyncio.run(t.transcribe(audio))

    assert seen["fields"]["diarize"] == "true"
    assert seen["fields"]["response_format"] == "verbose_json"
    assert "chunking_strategy" not in seen["fields"]
    assert [s.speaker for s in segments] == ["Speaker A", "Speaker B", None]


def test_text_only_model_on_openrouter(audio):
    def handler(request: httpx2.Request) -> httpx2.Response:
        assert _form_fields(request)["response_format"] == "json"
        return httpx2.Response(200, json={"text": " Show me your hands. "})

    t = OpenAITranscriber(
        api_key="k", model="gpt-transcribe", http_client=_mock(handler), openrouter=True
    )
    assert asyncio.run(t.transcribe(audio)) == [
        Segment(start=0.0, end=0.0, text="Show me your hands.")
    ]
    assert t.timestamps is False


@pytest.mark.parametrize(
    ("status", "message"),
    [
        (401, "OpenRouter rejected the API key"),
        (402, "OpenRouter: not enough credits"),
        (503, "OpenRouter error 503"),
    ],
)
def test_errors_name_openrouter(audio, status, message):
    def handler(request):
        return httpx2.Response(status, json={"error": {"code": status, "message": "nope"}})

    t = OpenAITranscriber(api_key="k", http_client=_mock(handler), max_retries=0, openrouter=True)
    with pytest.raises(AIError, match=message):
        asyncio.run(t.transcribe(audio))


def test_report_and_video_requests_go_to_openrouter(tmp_path):
    bodies = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert str(request.url) == "https://openrouter.ai/api/v1/chat/completions"
        bodies.append(json.loads(request.read()))
        if len(bodies) == 1:
            return httpx2.Response(200, json=chat_response(json.dumps(DRAFT)))
        return httpx2.Response(200, json=chat_response(json.dumps({"highlights": []})))

    gen = OpenAIReportGenerator(
        api_key="k", model="gpt-5.4-mini", http_client=_mock(handler), openrouter=True
    )
    assert asyncio.run(gen.extract("[0:00:01] Stop.", 1, 1)) == ReportDraft(**DRAFT)
    jpg = tmp_path / "a.jpg"
    jpg.write_bytes(b"\xff\xd8 fake jpeg")
    analyzer = OpenAIVideoAnalyzer(
        api_key="k", model="gpt-6-luna", http_client=_mock(handler), openrouter=True
    )
    asyncio.run(analyzer.analyze([FrameRef(index=1, time="0:00:01", path=jpg)], "", 1, 1))

    assert [b["model"] for b in bodies] == ["openai/gpt-5.4-mini", "openai/gpt-6-luna"]
    for body in bodies:
        assert body["provider"] == {"data_collection": "deny"}
        assert body["response_format"]["json_schema"]["strict"] is True
    assert bodies[1]["messages"][1]["content"][2]["image_url"]["url"].startswith(
        "data:image/jpeg;base64,"
    )


def test_openai_requests_carry_no_openrouter_options():
    seen = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["url"], seen["body"] = str(request.url), json.loads(request.read())
        return httpx2.Response(200, json=chat_response(json.dumps(DRAFT)))

    gen = OpenAIReportGenerator(api_key="k", model="gpt-5.4-mini", http_client=_mock(handler))
    asyncio.run(gen.extract("[0:00:01] Stop.", 1, 1))
    assert seen["url"] == "https://api.openai.com/v1/chat/completions"
    assert seen["body"]["model"] == "gpt-5.4-mini" and "provider" not in seen["body"]


def test_factories_pick_the_provider_and_its_key(tmp_path):
    s = Settings(data_dir=tmp_path, ai_provider="openai", cloud_provider="openrouter")
    s.openai_api_key = "sk-openai"
    with pytest.raises(AIError, match="No OpenRouter API key"):
        make_transcriber(s)
    s.openrouter_api_key = "sk-or"
    for factory in (make_transcriber, make_report_generator, make_video_analyzer):
        built = factory(s)
        assert built.openrouter and built.name.startswith("openrouter/openai/")
        assert built._client.api_key == "sk-or"
        assert str(built._client.base_url) == "https://openrouter.ai/api/v1/"
    s.cloud_provider = "openai"
    assert make_transcriber(s)._client.api_key == "sk-openai"
    s.ai_provider = "fake"
    assert make_transcriber(s).name == "fake"


def test_keys_are_kept_per_provider(tmp_path, video_with_audio):
    with make_client(tmp_path / "data", ai_provider="openai") as c:
        info = c.get("/settings").json()
        body = {k: v for k, v in info.items() if k not in ("provider", "has_api_key", "models")}
        assert c.put("/settings/api-key", json={"api_key": "sk-openai"}).status_code == 204
        assert c.put("/settings", json={**body, "cloud_provider": "openrouter"}).status_code == 200
        s = c.get("/settings").json()
        assert (s["provider"], s["has_api_key"]) == ("openrouter", False)

        rec_id = c.post("/recordings", json={"path": str(video_with_audio)}).json()["id"]
        assert "No OpenRouter API key" in wait_for_status(c, rec_id, "failed")["error"]

        key = {"api_key": " sk-or ", "provider": "openrouter"}
        assert c.put("/settings/api-key", json=key).status_code == 204
        assert c.get("/settings").json()["has_api_key"] is True
        state = c.app.state.settings
        assert (state.openai_api_key, state.openrouter_api_key) == ("sk-openai", "sk-or")
        bad = {"api_key": "x", "provider": "acme"}
        assert c.put("/settings/api-key", json=bad).status_code == 422


def test_openrouter_transcription_uses_shorter_chunks(tmp_path, media_dir):
    """Pipeline caps the chunk length at the transcriber's max_chunk_seconds."""
    video = media_dir / "long_for_openrouter.mp4"
    _ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:duration=7", "-c:a", "aac", str(video))
    calls: list[Path] = []

    class ShortChunks:
        name = "test"
        timestamps = True
        max_chunk_seconds = 3

        async def transcribe(self, path: Path) -> list[Segment]:
            calls.append(path)
            return [Segment(start=0.0, end=1.0, text=path.name)]

    with make_client(tmp_path / "data", video_analysis_enabled=False) as c:
        c.app.state.pipeline.transcriber_factory = ShortChunks
        rec_id = c.post("/recordings", json={"path": str(video)}).json()["id"]
        wait_for_status(c, rec_id, "ready")
        starts = [s["start"] for s in c.get(f"/recordings/{rec_id}/transcript").json()["segments"]]
    assert len(calls) == 3  # 7 s in 3 s chunks, not one 600 s chunk
    assert starts == pytest.approx([0.0, 3.0, 6.0], abs=0.1)
