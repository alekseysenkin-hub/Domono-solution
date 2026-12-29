import json
from pathlib import Path

import pytest
from conftest import _ffmpeg, make_client, wait_for_status

from app import media
from app.ai.interfaces import AlignmentError, Segment
from app.alignment import CompactTimeline, implausible
from app.pipeline import ALIGNED_PIECES

# --- Shortening the audio before alignment ------------------------------------------------------


def test_long_pauses_are_cut_out_and_times_map_back():
    # 30 s piece: a 10 s pause (cut, minus 0.3 s margins) and a 1 s pause (kept: too short).
    tl = CompactTimeline(30.0, [(5.0, 15.0), (20.0, 21.0)])
    assert [(s.start, s.end) for s in tl.spans] == [(0.0, 5.3), (14.7, 30.0)]
    assert tl.duration == pytest.approx(20.6)
    assert tl.to_piece(2.0) == 2.0
    assert tl.to_piece(5.3) == pytest.approx(14.7)  # the join: right after the cut pause
    assert tl.to_piece(6.3) == pytest.approx(15.7)
    assert tl.to_piece(99) == 30.0  # past the end: clamped


def test_no_pauses_keeps_everything():
    tl = CompactTimeline(12.0, [])
    assert [(s.start, s.end) for s in tl.spans] == [(0.0, 12.0)] and tl.to_piece(7) == 7


def test_pauses_at_the_edges():
    # No margin at the piece's own start and end, only next to speech.
    tl = CompactTimeline(20.0, [(0.0, 4.0), (17.0, 20.0)])
    assert [(s.start, s.end) for s in tl.spans] == [(3.7, 17.3)]
    assert tl.to_piece(0.0) == 3.7


def test_text_not_found_in_audio_is_implausible():
    sentence = "Security, this is Officer Daniels at the north entrance."  # 56 chars
    assert not implausible(sentence, 0.2, 3.4, 0.88)  # normal speech: ~18 chars/s
    assert implausible(sentence, 100.0, 101.1, 0.02)  # squeezed into a silence
    assert not implausible(sentence, 100.0, 101.1, 0.9)  # fast but clearly heard


# --- Pauses travel with the audio pieces --------------------------------------------------------


@pytest.fixture(scope="session")
def speech_gap_clip(media_dir) -> Path:
    """4 s of tone, 6 s of silence, 4 s of tone (stands in for speech, a pause, speech)."""
    out = media_dir / "gap.mp4"
    _ffmpeg(
        "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
        "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono:d=6",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
        "-filter_complex", "[0:a][1:a][2:a]concat=n=3:v=0:a=1[a]", "-map", "[a]",
        "-c:a", "aac", str(out),
    )  # fmt: skip
    return out


def test_pieces_are_cut_in_the_pause_and_carry_their_pauses(speech_gap_clip, tmp_path):
    sizes = media.PieceSizes(target=6, min=3, max=9)
    chunks = media.extract_audio_at_pauses(speech_gap_clip, tmp_path, sizes, 14.0, lambda _f: True)
    assert len(chunks) == 2
    cut = chunks[0].end_s
    assert 6.5 < cut < 7.5  # the middle of the 4..10 s pause
    assert chunks[1].start_s == pytest.approx(cut, abs=0.05)
    # Each piece knows the part of the pause inside it, in its own time.
    [(a, b)] = chunks[0].pauses
    assert a == pytest.approx(4.0, abs=0.1) and b == pytest.approx(cut, abs=0.05)
    [(a, b)] = chunks[1].pauses
    assert a == pytest.approx(0.0, abs=0.05) and b == pytest.approx(10 - cut, abs=0.1)


# --- Pipeline -----------------------------------------------------------------------------------


class TextOnlyTranscriber:
    name = "test/text-only"
    timestamps = False

    def __init__(self):
        self.calls = 0

    async def transcribe(self, audio: Path) -> list[Segment]:
        self.calls += 1
        return [Segment(start=0, end=0, text="Stop right there. Show me your hands.")]


class FakeAligner:
    name = "fake-aligner"

    def __init__(self, fail: bool = False):
        self.fail = fail
        self.calls: list[tuple[str, str, list]] = []

    def align(self, audio: Path, text: str, pauses) -> list[Segment]:
        self.calls.append((audio.name, text, pauses))
        if self.fail:
            raise AlignmentError("no luck")
        return [
            Segment(start=0.4, end=1.1, text="Stop right there."),
            Segment(start=1.5, end=2.6, text="Show me your hands."),
        ]


def _run(tmp_path, video, aligner):
    with make_client(tmp_path / "data") as c:
        stt = TextOnlyTranscriber()
        c.app.state.pipeline.transcriber_factory = lambda: stt
        c.app.state.pipeline.aligner_factory = lambda: aligner
        rec_id = c.post("/recordings", json={"path": str(video)}).json()["id"]
        wait_for_status(c, rec_id, "ready")
        return (
            c.get(f"/recordings/{rec_id}/transcript").json(),
            c.get(f"/recordings/{rec_id}/report").json(),
        )


def test_aligned_sentences_get_their_own_times(tmp_path, video_with_audio):
    aligner = FakeAligner()
    transcript, report = _run(tmp_path, video_with_audio, aligner)
    # 3 s of audio is one piece; the aligner's sentence times are used as they are.
    [(name, text, pauses)] = aligner.calls
    assert name == "chunk_0000.mp3" and text == "Stop right there. Show me your hands."
    assert isinstance(pauses, list)
    assert [(s["start"], s["text"]) for s in transcript["segments"]] == [
        (0.4, "Stop right there."),
        (1.5, "Show me your hands."),
    ]
    assert transcript["aligner"] == "fake-aligner"
    assert transcript["approximate_times"] is False
    assert report["transcript_text"].splitlines()[1] == "[0:00:01] Show me your hands."


def test_failed_alignment_falls_back_to_estimated_times(tmp_path, video_with_audio):
    transcript, _ = _run(tmp_path, video_with_audio, FakeAligner(fail=True))
    # Estimated: the piece's span shared out by text length (as without an aligner).
    assert [s["text"] for s in transcript["segments"]] == ["Stop right there. Show me your hands."]
    assert transcript["segments"][0]["start"] == 0
    assert transcript["aligner"] is None and transcript["approximate_times"] is True


def test_pieces_are_longer_with_an_aligner(tmp_path, monkeypatch, video_with_audio):
    seen = {}
    real = media.extract_audio_at_pauses

    def spy(video, out_dir, sizes, total_s, on_progress):
        seen["sizes"] = sizes
        return real(video, out_dir, sizes, total_s, on_progress)

    monkeypatch.setattr(media, "extract_audio_at_pauses", spy)
    _run(tmp_path, video_with_audio, FakeAligner())
    assert seen["sizes"] == ALIGNED_PIECES


def test_alignment_setting_is_saved(tmp_path):
    data = tmp_path / "data"
    with make_client(data) as c:
        s = c.get("/settings").json()
        body = {
            k: s[k]
            for k in json.loads(json.dumps(s))
            if k not in ("provider", "has_api_key", "models")
        }
        body["alignment_enabled"] = True
        assert c.put("/settings", json=body).status_code == 200
    assert json.loads((data / "settings.json").read_text())["alignment_enabled"] is True


# --- Windowed emissions -------------------------------------------------------------------------


def test_windowed_model_gives_the_same_frames_as_one_pass():
    torch = pytest.importorskip("torch")
    from app.ai import whisperx_impl

    class Local(torch.nn.Module):
        """Frame math of wav2vec2 (400-sample frames every 320), without attention."""

        def __init__(self):
            super().__init__()
            self.conv = torch.nn.Conv1d(1, 3, kernel_size=400, stride=320)

        def forward(self, wav, lengths=None):
            return self.conv(wav[:, None, :]).transpose(1, 2), None

    torch.manual_seed(0)
    model = Local().eval()
    wav = torch.randn(1, 16000 * 47 + 123)  # several windows and an odd tail
    windowed = whisperx_impl._windowed(torch, model)
    with torch.inference_mode():
        full, _ = model(wav)
        parts, _ = windowed(wav)
        short, _ = windowed(wav[:, : 16000 * 5])  # short input: a single pass
    assert parts.shape == full.shape
    assert torch.allclose(parts, full, atol=1e-5)
    assert short.shape[1] == (16000 * 5 - 400) // 320 + 1
