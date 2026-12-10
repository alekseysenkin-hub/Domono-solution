"""Runs the real OpenAI SDK code path against a mocked HTTP transport (no key, no network)."""

import asyncio
import os

import httpx2
import pytest

from app.ai.interfaces import AIError
from app.ai.openai_impl import OpenAITranscriber

VERBOSE_JSON = {
    "task": "transcribe",
    "language": "english",
    "duration": 4.0,
    "text": "Stop right there. Show me your hands.",
    "segments": [
        {"id": 0, "seek": 0, "start": 0.0, "end": 1.8, "text": " Stop right there.",
         "tokens": [], "temperature": 0.0, "avg_logprob": -0.2, "compression_ratio": 1.0,
         "no_speech_prob": 0.01},
        {"id": 1, "seek": 0, "start": 1.8, "end": 3.9, "text": " Show me your hands.",
         "tokens": [], "temperature": 0.0, "avg_logprob": -0.2, "compression_ratio": 1.0,
         "no_speech_prob": 0.01},
        {"id": 2, "seek": 0, "start": 3.9, "end": 4.0, "text": "  ",
         "tokens": [], "temperature": 0.0, "avg_logprob": -0.2, "compression_ratio": 1.0,
         "no_speech_prob": 0.9},
    ],
}  # fmt: skip


def _transcriber(handler, **kw) -> OpenAITranscriber:
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    return OpenAITranscriber(api_key="sk-test", http_client=client, **kw)


@pytest.fixture
def audio(tmp_path):
    path = tmp_path / "chunk_0000.mp3"
    path.write_bytes(b"ID3 fake mp3 bytes")
    return path


def test_sends_audio_and_parses_segments(audio):
    seen = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = request.read()
        return httpx2.Response(200, json=VERBOSE_JSON)

    segments = asyncio.run(_transcriber(handler).transcribe(audio))

    assert seen["url"] == "https://api.openai.com/v1/audio/transcriptions"
    assert seen["auth"] == "Bearer sk-test"
    for part in (b"whisper-1", b"verbose_json", b"segment", b'filename="chunk_0000.mp3"',
                 b"ID3 fake mp3 bytes", b"en"):  # fmt: skip
        assert part in seen["body"]
    assert [(s.start, s.end, s.text) for s in segments] == [
        (0.0, 1.8, "Stop right there."),
        (1.8, 3.9, "Show me your hands."),
    ]


def test_bad_key_becomes_user_facing_error(audio):
    def handler(request):
        return httpx2.Response(401, json={"error": {"message": "Incorrect API key provided"}})

    with pytest.raises(AIError, match="rejected the API key"):
        asyncio.run(_transcriber(handler).transcribe(audio))


def test_network_failure_becomes_user_facing_error(audio):
    def handler(request):
        raise httpx2.ConnectError("no route to host")

    with pytest.raises(AIError, match="Could not reach OpenAI"):
        asyncio.run(_transcriber(handler, max_retries=0).transcribe(audio))


@pytest.mark.live
def test_live_transcription(tmp_path):
    """Opt-in: uv run pytest -m live (needs OPENAI_API_KEY and an ffmpeg built with flite)."""
    import subprocess

    from app.config import find_tool

    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        pytest.skip("OPENAI_API_KEY not set")
    out = tmp_path / "speech.mp3"
    proc = subprocess.run(
        [find_tool("ffmpeg"), "-v", "error", "-f", "lavfi",
         "-i", "flite=text='Stop right there. Show me your hands.'", str(out)],
    )  # fmt: skip
    if proc.returncode != 0:
        pytest.skip("ffmpeg has no flite filter")
    segments = asyncio.run(OpenAITranscriber(api_key=key).transcribe(out))
    text = " ".join(s.text for s in segments).lower()
    assert "hands" in text


def test_text_only_model_returns_one_untimed_segment(audio):
    seen = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["body"] = request.read()
        return httpx2.Response(200, json={"text": " Stop right there. "})

    t = _transcriber(handler, model="gpt-transcribe")
    assert t.timestamps is False
    segments = asyncio.run(t.transcribe(audio))
    assert b"gpt-transcribe" in seen["body"] and b"verbose_json" not in seen["body"]
    assert [(s.start, s.end, s.text) for s in segments] == [(0.0, 0.0, "Stop right there.")]


def test_diarize_model_returns_speaker_segments(audio):
    seen = {}
    diarized = {
        "task": "transcribe",
        "duration": 4.0,
        "text": "Stop. Okay.",
        "segments": [
            {"type": "transcript.text.segment", "id": "s0", "start": 0.0, "end": 1.0,
             "text": " Stop.", "speaker": "A"},
            {"type": "transcript.text.segment", "id": "s1", "start": 1.5, "end": 2.0,
             "text": "Okay.", "speaker": "B"},
        ],
    }  # fmt: skip

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["body"] = request.read()
        return httpx2.Response(200, json=diarized)

    t = _transcriber(handler, model="gpt-4o-transcribe-diarize")
    segments = asyncio.run(t.transcribe(audio))
    assert b"diarized_json" in seen["body"] and b"auto" in seen["body"]
    assert [(s.start, s.text, s.speaker) for s in segments] == [
        (0.0, "Stop.", "Speaker A"),
        (1.5, "Okay.", "Speaker B"),
    ]
