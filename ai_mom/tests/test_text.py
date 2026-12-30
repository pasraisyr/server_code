from mom import indonesian
from mom.asr import clean
from mom.diarize import spans_from_turns
from mom.transcript import Segment, chunk_segments, fmt_ts, label_speakers, merge_consecutive, render


def test_fmt_ts():
    assert fmt_ts(0) == "00:00:00"
    assert fmt_ts(3725.4) == "01:02:05"


def test_label_speakers_in_order_of_first_speech():
    segs = [Segment(0, 1, "a", "SPEAKER_03"), Segment(1, 2, "b", "SPEAKER_00"),
            Segment(2, 3, "c", "SPEAKER_03"), Segment(3, 4, "d", "")]
    assert [s.speaker for s in label_speakers(segs)] == ["Penutur 1", "Penutur 2", "Penutur 1", ""]


def test_merge_consecutive_respects_speaker_and_gap():
    segs = [Segment(0, 1, "satu", "A"), Segment(1.5, 2, "dua", "A"),
            Segment(10, 11, "tiga", "A"), Segment(11, 12, "empat", "B")]
    merged = merge_consecutive(segs)
    assert [(m.text, m.speaker) for m in merged] == [("satu dua", "A"), ("tiga", "A"), ("empat", "B")]
    unlabelled = [Segment(0, 1, "satu"), Segment(1, 2, "dua")]
    assert len(merge_consecutive(unlabelled)) == 2


def test_render_uses_speaker_names():
    segs = [Segment(65, 70, "Selamat pagi.", "Penutur 1")]
    assert render(segs, {"Penutur 1": "Pengerusi"}) == "[00:01:05] Pengerusi: Selamat pagi."
    assert render([Segment(0, 1, "x")]) == "[00:00:00] x"


def test_chunk_by_time_and_chars():
    segs = [Segment(i * 60, i * 60 + 50, "x" * 10, "A") for i in range(40)]
    assert [len(c) for c in chunk_segments(segs, minutes=15, max_chars=10_000)] == [15, 15, 10]
    assert [len(c) for c in chunk_segments(segs, minutes=999, max_chars=55)] == [5] * 8


def test_spans_merge_split_and_drop():
    turns = [(0.0, 5.0, "A"), (5.5, 10.0, "A"), (10.0, 10.2, "B"), (11.0, 71.0, "B")]
    spans = spans_from_turns(turns, merge_gap=0.8, max_len=28, min_len=0.4)
    assert spans[0] == (0.0, 10.0, "A")
    assert [s[2] for s in spans] == ["A", "B", "B", "B"]  # 0.2 s cough dropped, 60 s split in 3
    assert all(e - s <= 28 for s, e, _ in spans)


def test_clean_drops_hallucinations_keeps_speech():
    assert clean("Terima kasih kerana menonton.") == ""
    assert clean("okey okey okey okey okey okey") == ""
    assert clean(" Mesyuarat bersetuju. ") == "Mesyuarat bersetuju."


def test_indonesian_detector():
    hits = {h.word: h for h in indonesian.find("Rapat bisa diadakan di kantor. Kualitas data. Rumah  sakit.")}
    assert set(hits) == {"rapat", "bisa", "kantor", "kualitas", "rumah sakit"}
    assert hits["kualitas"].suggestion == "kualiti"
    assert indonesian.find("Mesyuarat boleh diadakan di pejabat. Kualiti data baik.") == []
    # Word boundaries: Malay words containing a listed word are not hits.
    assert indonesian.find("kebisaan pembaharuan") == []
