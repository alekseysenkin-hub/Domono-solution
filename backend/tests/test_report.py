import asyncio
import json

import httpx2
import pytest
from conftest import make_client, wait_for_status
from test_pipeline import RecordingTranscriber, _import

from app.ai.interfaces import AIError, KeyEvent, Participant, ReportDraft, Segment, Transcript
from app.ai.openai_impl import OpenAIReportGenerator
from app.report import NO_SPEECH, format_time, generate_report, split_windows, transcript_lines


def seg(start: float, text: str = "x") -> Segment:
    return Segment(start=start, end=start + 1, text=text)


def transcript(*segments: Segment) -> Transcript:
    return Transcript(
        language="en", duration_s=0, provider="t", created_at="", segments=list(segments)
    )


def draft(summary: str, *times: str) -> ReportDraft:
    return ReportDraft(
        incident_summary=summary,
        key_events=[KeyEvent(time=t, description=f"event at {t}") for t in times],
        participants=[Participant(name_or_role="Officer", description="camera wearer")],
    )


class StubGenerator:
    name = "stub"

    def __init__(self, fail: bool = False):
        self.fail = fail
        self.extracts: list[tuple[str, int, int]] = []
        self.merges: list[list[ReportDraft]] = []

    async def extract(self, transcript: str, part: int, parts: int) -> ReportDraft:
        self.extracts.append((transcript, part, parts))
        if self.fail:
            raise AIError("model unavailable")
        return draft(f"part {part}", transcript.split("]")[0].lstrip("["))

    async def merge(self, partials: list[ReportDraft]) -> ReportDraft:
        self.merges.append(partials)
        return draft("merged", *(e.time for p in partials for e in p.key_events))


def run_generate(gen, t: Transcript, window: float = 900) -> tuple:
    progress: list[float] = []
    report = asyncio.run(generate_report(gen, t, [], window, asyncio.Semaphore(2), progress.append))
    return report, progress


def test_format_time_and_lines():
    assert format_time(0) == "0:00:00"
    assert format_time(3725.9) == "1:02:05"
    assert transcript_lines([seg(5, "Hello."), seg(65, "Stop.")]) == (
        "[0:00:05] Hello.\n[0:01:05] Stop."
    )


def test_split_windows_groups_by_start_and_skips_silence():
    segs = [seg(0), seg(899), seg(900), seg(2800)]  # nothing said in 1800..2700
    assert split_windows(segs, 900) == [[segs[0], segs[1]], [segs[2]], [segs[3]]]


def test_short_recording_is_one_call_without_merge():
    gen = StubGenerator()
    report, progress = run_generate(gen, transcript(seg(3, "Stop right there.")))
    assert gen.extracts == [("[0:00:03] Stop right there.", 1, 1)]
    assert gen.merges == []
    assert report.incident_summary == "part 1"
    assert report.transcript_text == "[0:00:03] Stop right there."
    assert report.generated_by == "stub"
    assert progress == [1.0]


def test_long_recording_is_drafted_per_window_then_merged_in_order():
    gen = StubGenerator()
    report, progress = run_generate(gen, transcript(seg(10), seg(1000), seg(2000)))
    assert sorted((p, n) for _, p, n in gen.extracts) == [(1, 3), (2, 3), (3, 3)]
    assert [p.incident_summary for p in gen.merges[0]] == ["part 1", "part 2", "part 3"]
    assert [e.time for e in report.key_events] == ["0:00:10", "0:16:40", "0:33:20"]
    assert report.incident_summary == "merged"
    assert progress == [0.25, 0.5, 0.75]  # 3 windows of 4 steps; merge is the last


def test_no_speech_skips_the_model():
    gen = StubGenerator()
    report, _ = run_generate(gen, transcript())
    assert gen.extracts == []
    assert report.incident_summary == NO_SPEECH
    assert report.key_events == [] and report.participants == []


def test_window_failure_surfaces_provider_error():
    with pytest.raises(AIError, match="model unavailable"):
        run_generate(StubGenerator(fail=True), transcript(seg(1), seg(1000)))


def test_report_failure_keeps_transcript_and_retry_skips_transcription(tmp_path, video_with_audio):
    with make_client(tmp_path / "data") as c:
        stt = RecordingTranscriber()
        pipeline = c.app.state.pipeline
        pipeline.transcriber_factory = lambda: stt
        pipeline.generator_factory = lambda: StubGenerator(fail=True)
        rec_id = _import(c, video_with_audio)
        rec = wait_for_status(c, rec_id, "failed")
        assert rec["error"] == "model unavailable"
        assert c.get(f"/recordings/{rec_id}/transcript").status_code == 200
        assert c.get(f"/recordings/{rec_id}/report").status_code == 404
        assert len(stt.calls) == 1

        pipeline.generator_factory = StubGenerator
        r = c.post(f"/recordings/{rec_id}/process")
        assert r.json()["status"] == "generating"
        wait_for_status(c, rec_id, "ready")
        assert len(stt.calls) == 1  # transcript reused
        report = c.get(f"/recordings/{rec_id}/report").json()
    assert report["incident_summary"] == "part 1"
    assert report["transcript_text"].startswith("[0:00:00] words from chunk_0000.mp3")
    assert report["updated_at"] is None


def test_fake_provider_produces_report(client, video_with_audio):
    rec_id = _import(client, video_with_audio)
    wait_for_status(client, rec_id, "ready")
    report = client.get(f"/recordings/{rec_id}/report").json()
    assert report["generated_by"] == "fake"
    assert "Demo report" in report["incident_summary"]
    assert report["key_events"][0]["time"] == "0:00:00"


# --- OpenAI adapter against a mocked HTTP transport ------------------------------------------


def chat_response(content: str | None, finish_reason: str = "stop", refusal: str | None = None):
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 0,
        "model": "gpt-test",
        "choices": [
            {
                "index": 0,
                "finish_reason": finish_reason,
                "message": {"role": "assistant", "content": content, "refusal": refusal},
            }
        ],
    }


def openai_generator(handler) -> OpenAIReportGenerator:
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    return OpenAIReportGenerator(api_key="sk-test", model="gpt-test", http_client=client)


def test_openai_generator_uses_structured_outputs():
    seen = {}
    expected = draft("A man was stopped.", "0:00:03")

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.read())
        return httpx2.Response(200, json=chat_response(expected.model_dump_json()))

    result = asyncio.run(openai_generator(handler).extract("[0:00:03] Stop right there.", 1, 1))

    assert result == expected
    assert seen["url"] == "https://api.openai.com/v1/chat/completions"
    body = seen["body"]
    assert body["model"] == "gpt-test"
    fmt = body["response_format"]
    assert fmt["type"] == "json_schema" and fmt["json_schema"]["strict"] is True
    assert set(fmt["json_schema"]["schema"]["required"]) == {
        "incident_summary",
        "key_events",
        "participants",
    }
    assert body["messages"][0]["role"] == "system"
    assert "[0:00:03] Stop right there." in body["messages"][1]["content"]
    assert "the full recording" in body["messages"][1]["content"]


def test_openai_generator_merge_sends_partials():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.read())
        return httpx2.Response(200, json=chat_response(draft("merged").model_dump_json()))

    asyncio.run(openai_generator(handler).merge([draft("first"), draft("second")]))
    prompt = seen["body"]["messages"][1]["content"]
    assert prompt.index('"first"') < prompt.index('"second"')


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (chat_response(None, refusal="I can't help with that."), "declined"),
        (chat_response('{"incident_summary": "trunc', finish_reason="length"), "cut off"),
        (chat_response(None, finish_reason="content_filter"), "content filter"),
    ],
)
def test_openai_generator_failures_become_user_facing(response, message):
    gen = openai_generator(lambda request: httpx2.Response(200, json=response))
    with pytest.raises(AIError, match=message):
        asyncio.run(gen.extract("[0:00:01] hi", 1, 1))


@pytest.mark.live
def test_live_report_generation():
    """Opt-in: uv run pytest -m live (needs OPENAI_API_KEY; model from DOMONO_REPORT_MODEL)."""
    import os

    from app.config import Settings

    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        pytest.skip("OPENAI_API_KEY not set")
    gen = OpenAIReportGenerator(api_key=key, model=Settings().report_model)
    text = (
        "[0:00:00] Security, stop right there.\n"
        "[0:00:02] Sir, please put the bag down and show me your hands.\n"
        "[0:00:06] I did not take anything.\n"
        "[0:00:07] Okay, my partner is calling the manager now."
    )
    result = asyncio.run(gen.extract(text, 1, 1))
    assert result.incident_summary
    assert all(e.time.count(":") == 2 for e in result.key_events)
    assert result.participants


# --- Editing -----------------------------------------------------------------------------------


def _ready_recording(c, video) -> str:
    rec_id = _import(c, video)
    wait_for_status(c, rec_id, "ready")
    return rec_id


EDIT = {
    "incident_summary": "Edited summary.",
    "key_events": [
        {"time": " 0:00:05 ", "description": "Officer arrives."},
        {"time": "1:23", "description": "Short form time."},
    ],
    "participants": [{"name_or_role": "J. Smith (officer)", "description": "Camera wearer."}],
    "video_highlights": [],
    "transcript_text": "[0:00:00] Corrected line.",
}


def test_save_edits_persists_and_keeps_provenance(tmp_path, video_with_audio):
    data = tmp_path / "data"
    with make_client(data) as c:
        rec_id = _ready_recording(c, video_with_audio)
        before = c.get(f"/recordings/{rec_id}/report").json()
        r = c.put(f"/recordings/{rec_id}/report", json=EDIT)
        assert r.status_code == 200
        saved = r.json()
    assert saved["incident_summary"] == "Edited summary."
    assert [e["time"] for e in saved["key_events"]] == ["0:00:05", "1:23"]
    assert saved["transcript_text"] == "[0:00:00] Corrected line."
    assert saved["generated_by"] == before["generated_by"] == "fake"
    assert saved["created_at"] == before["created_at"]
    assert saved["updated_at"] is not None

    with make_client(data) as c:  # survives a restart
        assert c.get(f"/recordings/{rec_id}/report").json() == saved
        # The original transcript is untouched by report edits.
        assert "Demo transcript" in c.get(f"/recordings/{rec_id}/transcript").text


@pytest.mark.parametrize("bad_time", ["", "soon", "0:61:00", "12", "1:2"])
def test_save_rejects_bad_event_time(client, video_with_audio, bad_time):
    rec_id = _ready_recording(client, video_with_audio)
    body = {**EDIT, "key_events": [{"time": bad_time, "description": "x"}]}
    r = client.put(f"/recordings/{rec_id}/report", json=body)
    assert r.status_code == 422
    assert "is not a time" in r.json()["detail"][0]["msg"]


def test_save_requires_a_report(tmp_path, video_with_audio):
    with make_client(tmp_path / "data") as c:
        c.app.state.pipeline.generator_factory = lambda: StubGenerator(fail=True)
        rec_id = _import(c, video_with_audio)
        wait_for_status(c, rec_id, "failed")
        assert c.put(f"/recordings/{rec_id}/report", json=EDIT).status_code == 409
        assert c.put("/recordings/nope/report", json=EDIT).status_code == 404
