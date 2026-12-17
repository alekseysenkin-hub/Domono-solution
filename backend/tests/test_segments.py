from app.ai.interfaces import Segment
from app.segments import split_long_segments

STORY = (
    "Security, this is Officer Daniels at the north entrance. I see a man in a red jacket "
    "trying the door handles. Okay. Sir, can you stop right there please? "
    "Ending contact at the lot."
)


def test_long_segment_is_split_into_sentences_with_increasing_times():
    out = split_long_segments([Segment(start=60.0, end=86.0, text=STORY, speaker="Speaker A")])
    assert [s.text for s in out] == [
        "Security, this is Officer Daniels at the north entrance.",
        "I see a man in a red jacket trying the door handles.",
        "Okay. Sir, can you stop right there please?",  # short sentence joined to the next
        "Ending contact at the lot.",
    ]
    assert out[0].start == 60.0 and out[-1].end == 86.0
    assert all(a.end == b.start for a, b in zip(out, out[1:], strict=False))
    assert all(a.start < b.start for a, b in zip(out, out[1:], strict=False))
    assert {s.speaker for s in out} == {"Speaker A"}


def test_short_or_single_sentence_segments_are_kept():
    short = Segment(start=0.0, end=5.0, text="One. Two sentences here, quite short.")
    single = Segment(start=5.0, end=40.0, text="no punctuation at all in this long piece")
    assert split_long_segments([short, single]) == [short, single]
