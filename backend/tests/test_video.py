"""Video analysis: frame sampling, highlight selection, the pipeline step, media routes."""

import asyncio
import base64
import json
import os
import subprocess
import time
from pathlib import Path

import httpx2
import pytest
from conftest import TOKEN, make_client, wait_for_status
from test_pipeline import RecordingTranscriber, _import
from test_report import StubGenerator, chat_response

from app import media
from app.ai.interfaces import AIError, FrameRef, HighlightDraft, Segment
from app.ai.openai_impl import OpenAIVideoAnalyzer
from app.config import find_tool
from app.media import Frame, FrameSampling
from app.video import analyze_frames, context_for, plan_parts, select_highlights


def _ffmpeg(*args: str) -> None:
    subprocess.run([find_tool("ffmpeg"), "-v", "error", "-y", *args], check=True)


ENC = ["-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-g", "10"]


@pytest.fixture(scope="session")
def static_clip(media_dir) -> Path:
    """40 s of a still, noisy scene; something appears from 12 s to 14 s."""
    out = media_dir / "static.mp4"
    _ffmpeg(
        "-f", "lavfi", "-i", "color=c=0x606870:s=320x240:r=10:d=40",
        "-f", "lavfi", "-i", "testsrc2=s=96x96:r=10:d=40",
        "-filter_complex", "[0][1]overlay=x=40:y=40:enable='between(t,12,14)',noise=alls=10:allf=t",
        *ENC, str(out),
    )  # fmt: skip
    return out


@pytest.fixture(scope="session")
def moving_clip(media_dir) -> Path:
    """20 s of a camera sweeping over a busy scene."""
    out = media_dir / "moving.mp4"
    _ffmpeg(
        "-f", "lavfi", "-i", "testsrc2=s=640x480:r=10:d=20",
        "-vf", "crop=320:240:x='160+150*sin(t/3)':y=120", *ENC, str(out),
    )  # fmt: skip
    return out


@pytest.fixture(scope="session")
def cut_clip(media_dir) -> Path:
    """Two still shots; the cut at 2.0 s is sooner than the 5 s interval."""
    out = media_dir / "cut.mp4"
    _ffmpeg(
        "-f", "lavfi", "-i", "smptebars=s=320x240:r=10:d=2",
        "-f", "lavfi", "-i", "color=c=navy:s=320x240:r=10:d=6",
        "-filter_complex", "[0][1]concat=n=2", *ENC, str(out),
    )  # fmt: skip
    return out


def sample(video: Path, out: Path, start=0.0, length=0.0, **kw) -> list[Frame]:
    frames = media.sample_frames(
        video, out, "p", start, length, FrameSampling(**kw), lambda _f: True
    )
    assert frames is not None
    return frames


def times(frames: list[Frame]) -> list[float]:
    return [round(f.time_s, 1) for f in frames]


# --- Frame sampling ---------------------------------------------------------------------------


def test_static_scene_keeps_only_changes_and_heartbeats(static_clip, tmp_path):
    frames = sample(static_clip, tmp_path)
    t = times(frames)
    assert t[0] == 0.0
    assert any(12 <= x <= 14 for x in t), t  # the brief event
    assert t == [0.0, 12.0], t  # no noise-triggered frames; the next heartbeat would be at 42 s
    assert all(f.path.is_file() for f in frames)


def test_moving_scene_keeps_one_frame_per_interval(moving_clip, tmp_path):
    t = times(sample(moving_clip, tmp_path))
    assert t == [0.0, 5.0, 10.0, 15.0], t


def test_hard_cut_is_caught_within_a_second(cut_clip, tmp_path):
    t = times(sample(cut_clip, tmp_path))
    assert t[0] == 0.0
    assert any(2.0 <= x <= 3.0 for x in t), t


def test_frames_are_downscaled_and_parts_offset(moving_clip, tmp_path):
    frames = sample(moving_clip, tmp_path, start=10.0, length=10.0, max_side=160)
    assert times(frames) == [10.0, 15.0]
    w, h = media_size(frames[0].path)
    assert max(w, h) == 160


def media_size(path: Path) -> tuple[int, int]:
    out = subprocess.run(
        [find_tool("ffprobe"), "-v", "error", "-show_entries", "stream=width,height",
         "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    w, h = out.strip().split(",")
    return int(w), int(h)


def test_sampling_can_be_aborted(moving_clip, tmp_path):
    frames = media.sample_frames(
        moving_clip, tmp_path, "p", 0, 20, FrameSampling(), lambda _f: False
    )
    assert frames is None


def test_keyframe_interval(moving_clip, video_with_audio):
    assert media.keyframe_interval(moving_clip) == pytest.approx(1.0, abs=0.15)  # -g 10 at 10 fps


def test_plan_parts_folds_short_tail():
    assert plan_parts(1500, 600) == [(0, 600), (600, 600), (1200, 300)]
    assert plan_parts(1202, 600) == [(0, 600), (600, 602)]
    assert plan_parts(17, 600) == [(0, 17)]
    assert plan_parts(0, 600) == [(0.0, 0.0)]


def test_pause_cuts_prefer_pauses_and_cap_length():
    sizes = media.PieceSizes(target=30, min=15, max=45)
    assert media.pause_cuts([], 100, sizes) == [30, 60]
    assert media.pause_cuts([(20, 21), (29, 30), (70, 71)], 100, sizes) == [29.5, 70.5]
    assert media.pause_cuts([(1, 2)], 40, sizes) == []
    # A pause 1 s before the end is not used: the last piece would be a sliver.
    assert media.pause_cuts([(44.5, 45.5)], 46, sizes) == [30]
    # The longer pause wins over the one nearer the target (a breath vs a gap between people
    # talking); pauses of 1.5 s or more are equally good, and then the nearer one wins.
    assert media.pause_cuts([(17, 17.4), (25, 27), (33, 33.3)], 60, sizes) == [26]
    assert media.pause_cuts([(17, 20), (28, 30), (33, 33.3)], 60, sizes) == [29]


def test_chunk_cuts_fold_a_short_tail():
    assert media.chunk_cuts(1800, 600) == [600, 1200]
    assert media.chunk_cuts(600.02, 600) == []  # was a 2-ms second chunk, which OpenAI rejects
    assert media.chunk_cuts(1229, 600) == [600]  # 29 s tail joins the previous piece
    assert media.chunk_cuts(1230, 600) == [600, 1200]
    assert media.chunk_cuts(3.05, 1) == [1, 2]  # tests use 1-s chunks: tail limit is 1/4 chunk


# --- Highlight selection ----------------------------------------------------------------------


def frame(t: float) -> Frame:
    return Frame(Path(f"f{t}.jpg"), t)


def pick(t: float, importance: int, text: str = "something") -> tuple[Frame, HighlightDraft]:
    return frame(t), HighlightDraft(frame=1, importance=importance, description=text)


def test_selection_ranks_spaces_and_sorts():
    picks = [pick(t, 1) for t in range(0, 3600, 60)] + [pick(1805, 5), pick(1810, 4)]
    chosen = select_highlights(picks, 3600)
    t = [f.time_s for f, _ in chosen]
    assert len(t) == 12  # one per 5 minutes
    assert t == sorted(t)
    assert 1805 in t and 1810 not in t  # too close to a more important one
    assert all(b - a >= 20 for a, b in zip(t, t[1:], strict=False))


def test_selection_spreads_equal_importance_over_the_recording():
    # 4 h with a top-rated pick every 2 minutes: the 24 kept must cover all of it.
    picks = [pick(t, 5) for t in range(0, 14400, 120)]
    t = [f.time_s for f, _ in select_highlights(picks, 14400)]
    assert len(t) == 24
    assert t[0] == 0 and t[-1] == 14280
    assert max(b - a for a, b in zip(t, t[1:], strict=False)) <= 14400 / 16


def test_selection_on_short_clip_and_empty_descriptions():
    chosen = select_highlights([pick(0, 3), pick(5, 3, " "), pick(10, 3)], 17)
    assert [f.time_s for f, _ in chosen] == [0, 10]


class StubAnalyzer:
    name = "stub-vision"

    def __init__(self, fail: bool = False, delay: float = 0.0):
        self.fail, self.delay = fail, delay
        self.batches: list[tuple[list[FrameRef], str, int, int]] = []

    async def analyze(self, frames, context, part, parts):
        self.batches.append((frames, context, part, parts))
        await asyncio.sleep(self.delay)
        if self.fail:
            raise AIError("vision unavailable")
        return [
            HighlightDraft(frame=frames[0].index, importance=3, description=f"start {part}"),
            HighlightDraft(frame=0, importance=5, description="invented"),
            HighlightDraft(frame=len(frames) + 1, importance=5, description="invented"),
        ]


def test_frames_are_batched_with_context_and_invalid_picks_dropped():
    frames = [frame(t) for t in range(0, 500, 5)]  # 100 frames
    segments = [Segment(start=0, end=1, text="hello"), Segment(start=400, end=401, text="later")]
    analyzer = StubAnalyzer()
    progress: list[float] = []
    picks = asyncio.run(
        analyze_frames(analyzer, frames, segments, 40, asyncio.Semaphore(2), progress.append)
    )
    assert [len(b[0]) for b in analyzer.batches] == [40, 40, 20]
    assert sorted(b[2] for b in analyzer.batches) == [1, 2, 3]
    first = next(b for b in analyzer.batches if b[2] == 1)
    assert first[0][0].index == 1 and first[0][0].time == "0:00:00"
    assert "hello" in first[1] and "later" not in first[1]
    assert [f.time_s for f, _ in picks] == [0, 200, 400]  # only the valid picks
    assert progress[-1] == 1.0


def test_context_is_limited():
    segs = [Segment(start=i, end=i + 1, text="x" * 200) for i in range(200)]
    assert context_for(segs, 0, 200).endswith("[...]")


# --- Pipeline -----------------------------------------------------------------------------------


def test_fake_end_to_end_with_highlights(tmp_path, moving_clip):
    data = tmp_path / "data"
    with make_client(data) as c:
        rec_id = _import(c, moving_clip)  # no audio: video only
        wait_for_status(c, rec_id, "ready")
        rec_dir = data / "recordings" / rec_id
        transcript = c.get(f"/recordings/{rec_id}/transcript").json()
        report = c.get(f"/recordings/{rec_id}/report").json()
        video = json.loads((rec_dir / "video.json").read_text())
        frame_r = c.get(f"/recordings/{rec_id}/frames/{report['video_highlights'][0]['frame']}")

    assert transcript["provider"] == "none" and transcript["segments"] == []
    highlights = report["video_highlights"]
    # Key frames every second: the fast key-frame-only decode is used. FakeVideoAnalyzer picks
    # every 4th frame.
    assert highlights[0]["time"] == "0:00:00"
    assert video["frames_sampled"] >= 4 and video["analyzer"] == "fake"
    assert report["incident_summary"].startswith("[Demo report")  # drafted from video lines
    assert frame_r.status_code == 200 and frame_r.headers["content-type"] == "image/jpeg"
    names = sorted(p.name for p in (rec_dir / "highlights").iterdir())
    assert names == [h["frame"] for h in highlights] and names[0] == "h001.jpg"
    assert not (rec_dir / "frames").exists()


def test_video_lines_reach_the_report_model(tmp_path, moving_clip):
    with make_client(tmp_path / "data") as c:
        gen = StubGenerator()
        c.app.state.pipeline.generator_factory = lambda: gen
        rec_id = _import(c, moving_clip)
        wait_for_status(c, rec_id, "ready")
    assert gen.extracts[0][0].startswith("[0:00:00] (video) [Demo highlight")


def test_disabled_video_analysis_sends_no_frames(tmp_path, video_with_audio):
    data = tmp_path / "data"
    with make_client(data, video_analysis_enabled=False) as c:

        def no_analyzer():
            raise AssertionError("analyzer must not be built")

        c.app.state.pipeline.analyzer_factory = no_analyzer
        rec_id = _import(c, video_with_audio)
        wait_for_status(c, rec_id, "ready")
        report = c.get(f"/recordings/{rec_id}/report").json()
    assert report["video_highlights"] == []
    rec_dir = data / "recordings" / rec_id
    assert not (rec_dir / "highlights").exists() and not (rec_dir / "video.json").exists()


def test_parts_are_sampled_in_parallel_with_offsets(tmp_path, moving_clip):
    with make_client(tmp_path / "data", video_part_seconds=5, video_decode_concurrency=4) as c:
        analyzer = StubAnalyzer()
        c.app.state.pipeline.analyzer_factory = lambda: analyzer
        rec_id = _import(c, moving_clip)
        wait_for_status(c, rec_id, "ready")
    starts = {int(r.time[-2:]) // 5 * 5 for b in analyzer.batches for r in b[0]}
    assert starts == {0, 5, 10, 15}  # every part contributed, at its own offset


def test_analysis_failure_then_retry_skips_transcription(tmp_path, video_with_audio):
    with make_client(tmp_path / "data") as c:
        stt = RecordingTranscriber()
        c.app.state.pipeline.transcriber_factory = lambda: stt
        c.app.state.pipeline.analyzer_factory = lambda: StubAnalyzer(fail=True)
        rec_id = _import(c, video_with_audio)
        rec = wait_for_status(c, rec_id, "failed")
        assert rec["error"] == "vision unavailable"
        assert len(stt.calls) == 1

        c.app.state.pipeline.analyzer_factory = StubAnalyzer
        r = c.post(f"/recordings/{rec_id}/process")
        assert r.json()["status"] == "analyzing"
        wait_for_status(c, rec_id, "ready")
        assert len(stt.calls) == 1  # transcript reused
        report = c.get(f"/recordings/{rec_id}/report").json()
    assert report["video_highlights"][0]["description"] == "start 1"


def test_delete_during_analysis_stops_job(tmp_path, moving_clip):
    data = tmp_path / "data"
    with make_client(data) as c:
        c.app.state.pipeline.analyzer_factory = lambda: StubAnalyzer(delay=0.5)
        rec_id = _import(c, moving_clip)
        wait_for_status(c, rec_id, "analyzing")
        assert c.delete(f"/recordings/{rec_id}").status_code == 204
        time.sleep(0.8)
        assert not (data / "recordings" / rec_id).exists()


def test_restart_marks_interrupted_analysis_failed(tmp_path, moving_clip):
    data = tmp_path / "data"
    with make_client(data) as c:
        c.app.state.pipeline.analyzer_factory = lambda: StubAnalyzer(delay=0.5)
        rec_id = _import(c, moving_clip)
        wait_for_status(c, rec_id, "analyzing")
    with make_client(data) as c:
        assert c.get(f"/recordings/{rec_id}").json()["status"] == "failed"


# --- Editing highlights -------------------------------------------------------------------------


def _edit(report: dict, highlights: list[dict]) -> dict:
    keys = ("incident_summary", "key_events", "participants", "transcript_text")
    return {**{k: report[k] for k in keys}, "video_highlights": highlights}


def test_highlights_can_be_edited_and_removed(tmp_path, moving_clip):
    data = tmp_path / "data"
    with make_client(data) as c:
        c.app.state.pipeline.analyzer_factory = StubAnalyzer
        rec_id = _import(c, moving_clip)
        wait_for_status(c, rec_id, "ready")
        report = c.get(f"/recordings/{rec_id}/report").json()
        hl = report["video_highlights"]
        assert len(hl) == 1
        frames_dir = data / "recordings" / rec_id / "highlights"

        body = _edit(report, [{"frame": hl[0]["frame"], "description": "Edited."}])
        saved = c.put(f"/recordings/{rec_id}/report", json=body).json()
        assert saved["video_highlights"] == [{**hl[0], "description": "Edited."}]

        bad = _edit(report, [{"frame": "../meta.json", "description": "x"}])
        r = c.put(f"/recordings/{rec_id}/report", json=bad)
        assert r.status_code == 422 and "Unknown video highlight" in r.json()["detail"]

        saved = c.put(f"/recordings/{rec_id}/report", json=_edit(report, [])).json()
        assert saved["video_highlights"] == []
        assert not (frames_dir / hl[0]["frame"]).exists()


# --- Media routes -------------------------------------------------------------------------------


def test_video_route_supports_range_and_query_token(tmp_path, video_with_audio):
    with make_client(tmp_path / "data") as c:
        rec_id = _import(c, video_with_audio)
        wait_for_status(c, rec_id, "ready")
        url = f"/recordings/{rec_id}/video"
        size = video_with_audio.stat().st_size

        full = c.get(url)
        assert full.status_code == 200 and full.headers["content-type"] == "video/mp4"
        assert len(full.content) == size

        part = c.get(url, headers={"Range": "bytes=0-99"})
        assert part.status_code == 206 and len(part.content) == 100

        bare = {"X-Auth-Token": ""}
        assert c.get(url, headers=bare).status_code == 401
        assert c.get(f"{url}?token=wrong", headers=bare).status_code == 401
        assert c.get(f"{url}?token={TOKEN}", headers=bare).status_code == 200
        path = c.get(f"/recordings/{rec_id}/video-file").json()["path"]
        assert Path(path).is_file() and Path(path).is_absolute()
        assert (
            c.get(f"/recordings/{rec_id}/video-file?token={TOKEN}", headers=bare).status_code == 401
        )
        # The query token works only for media routes.
        assert c.get(f"/recordings/{rec_id}?token={TOKEN}", headers=bare).status_code == 401


def test_frame_route_rejects_bad_names(tmp_path, moving_clip):
    with make_client(tmp_path / "data") as c:
        rec_id = _import(c, moving_clip)
        wait_for_status(c, rec_id, "ready")
        assert c.get(f"/recordings/{rec_id}/frames/meta.json").status_code == 404
        assert c.get(f"/recordings/{rec_id}/frames/..%2Fmeta.json").status_code == 404
        assert c.get(f"/recordings/{rec_id}/frames/h999.jpg").status_code == 404
        assert c.get("/recordings/nope/frames/h001.jpg").status_code == 404


# --- Settings -----------------------------------------------------------------------------------


def test_settings_are_saved_and_reloaded(tmp_path):
    data = tmp_path / "data"
    with make_client(data) as c:
        s = c.get("/settings").json()
        assert s["video_model"] == "gpt-6-luna" and s["video_analysis_enabled"] is True
        assert [m["id"] for m in s["models"]["video"]][0] == "gpt-6-luna"
        assert "whisper-1" in [m["id"] for m in s["models"]["transcription"]]
        assert s["cloud_provider"] == "openai"
        body = {
            "cloud_provider": "openrouter",
            "transcription_model": "gpt-transcribe",
            "report_model": "gpt-6-sol",
            "video_model": "my-custom:model-1",
            "video_analysis_enabled": False,
            "alignment_enabled": False,
        }
        assert c.put("/settings", json=body).status_code == 200
        bad = {**body, "video_model": "bad model id"}
        assert c.put("/settings", json=bad).status_code == 422
        assert c.put("/settings", json={**body, "cloud_provider": "acme"}).status_code == 422
    assert json.loads((data / "settings.json").read_text()) == body
    with make_client(data) as c:
        s = c.get("/settings").json()
        assert {k: s[k] for k in body} == body
        assert c.app.state.settings.report_model == "gpt-6-sol"
        # DOMONO_AI_PROVIDER=fake wins over the saved provider.
        assert s["provider"] == "fake"


# --- OpenAI vision adapter ----------------------------------------------------------------------


def test_openai_analyzer_sends_jpeg_frames_with_structured_outputs(tmp_path):
    jpg = tmp_path / "a.jpg"
    jpg.write_bytes(b"\xff\xd8 fake jpeg")
    seen = {}
    answer = {"highlights": [{"frame": 1, "importance": 4, "description": "A man waves."}]}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["body"] = json.loads(request.read())
        return httpx2.Response(200, json=chat_response(json.dumps(answer)))

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    analyzer = OpenAIVideoAnalyzer(api_key="sk-test", model="gpt-6-luna", http_client=client)
    refs = [FrameRef(index=1, time="0:00:05", path=jpg)]
    result = asyncio.run(analyzer.analyze(refs, "[0:00:04] Hello there.", 1, 1))

    assert result == [HighlightDraft(frame=1, importance=4, description="A man waves.")]
    body = seen["body"]
    assert body["model"] == "gpt-6-luna"
    fmt = body["response_format"]
    assert fmt["type"] == "json_schema" and fmt["json_schema"]["strict"] is True
    content = body["messages"][1]["content"]
    assert "[0:00:04] Hello there." in content[0]["text"]
    assert content[1] == {"type": "text", "text": "Frame 1 at 0:00:05"}
    image = content[2]["image_url"]
    assert image["detail"] == "high"
    assert image["url"] == "data:image/jpeg;base64," + base64.b64encode(jpg.read_bytes()).decode()
    assert "never guess identities" in body["messages"][0]["content"]


@pytest.mark.live
def test_live_video_analysis(tmp_path, moving_clip):
    """Opt-in: uv run pytest -m live (needs OPENAI_API_KEY)."""
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        pytest.skip("OPENAI_API_KEY not set")
    frames = sample(moving_clip, tmp_path)[:2]
    refs = [FrameRef(index=i + 1, time=f"0:00:{f.time_s:02.0f}", path=f.path)
            for i, f in enumerate(frames)]  # fmt: skip
    result = asyncio.run(
        OpenAIVideoAnalyzer(api_key=key, model="gpt-6-luna").analyze(refs, "", 1, 1)
    )
    assert result and all(1 <= h.frame <= 2 and h.description for h in result)
