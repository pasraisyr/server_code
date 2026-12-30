import json

from docx import Document

from mom import minutes
from mom.export_docx import render_docx
from mom.meeting import Meeting
from mom.transcript import Segment

ITEM = {
    "tajuk": "Status Sistem",
    "perbincangan": ["Mesyuarat dimaklumkan bahawa sistem akan go-live pada 1 Disember 2026."],
    "keputusan": ["Mesyuarat bersetuju dengan tarikh go-live."],
    "tindakan": [{"perkara": "Sediakan pelan ujian", "oleh": "Bahagian Teknologi Maklumat", "tarikh": "15 November 2026"}],
}
GOOD = {"ringkasan": "Mesyuarat membincangkan status sistem.", "agenda": [ITEM], "hal_lain": []}
BAD = {**GOOD, "ringkasan": "Rapat membahas jadwal sistem."}


class FakeClient:
    model = "fake"

    def __init__(self, reduce_outputs):
        self.reduce_outputs = list(reduce_outputs)
        self.calls = []

    def complete_json(self, messages, schema, max_tokens):
        self.calls.append((messages, schema))
        if schema is minutes.NOTES_SCHEMA:
            return {"topik": [ITEM]}
        return self.reduce_outputs.pop(0)


def segments(n_minutes):
    return [Segment(i * 60, i * 60 + 55, f"ayat {i}", "Penutur 1") for i in range(n_minutes)]


def test_map_reduce_one_call_per_chunk_plus_reduce():
    client = FakeClient([GOOD])
    result = minutes.generate(segments(40), Meeting(title="Mesyuarat Ujian"), client,
                              glossary=["PTPTN"], speaker_names={"Penutur 1": "Pengerusi"})
    schemas = [c[1] for c in client.calls]
    assert schemas == [minutes.NOTES_SCHEMA] * 3 + [minutes.MINUTES_SCHEMA]
    first_user = client.calls[0][0][1]["content"]
    assert "Pengerusi: ayat 0" in first_user and "- PTPTN" in first_user
    assert result["minutes"] == GOOD
    assert result["semakan"]["perkataan_indonesia"] == []


def test_indonesian_output_is_regenerated_once():
    client = FakeClient([BAD, GOOD])
    result = minutes.generate(segments(5), Meeting(title="T"), client)
    retry_messages = client.calls[-1][0]
    assert retry_messages[-2]["role"] == "assistant"
    assert "rapat → mesyuarat" in retry_messages[-1]["content"]
    assert result["minutes"] == GOOD


def test_remaining_hits_are_reported():
    result = minutes.generate(segments(5), Meeting(title="T"), FakeClient([BAD, BAD]))
    assert {h["word"] for h in result["semakan"]["perkataan_indonesia"]} == {"rapat", "jadwal"}


def test_english_skips_indonesian_check():
    client = FakeClient([BAD])
    minutes.generate(segments(5), Meeting(title="T"), client, lang="en")
    assert len(client.calls) == 2


def test_docx_contains_minutes(tmp_path):
    record = {
        "meeting": Meeting(title="Mesyuarat Ujian", date="28 Oktober 2026", chair="Encik Ali",
                           present=["Puan Siti"], secretary="Urus Setia").to_dict(),
        "lang": "ms",
        "minutes": GOOD,
    }
    path = tmp_path / "minit.docx"
    render_docx(record, path)
    doc = Document(str(path))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "MINIT MESYUARAT" in text and "MESYUARAT UJIAN" in text
    assert "1. STATUS SISTEM" in text and "Tindakan: Bahagian Teknologi Maklumat" in text
    assert "2. PENANGGUHAN" in text
    action_table = doc.tables[-1]
    assert action_table.rows[1].cells[3].text == "15 November 2026"
    json.dumps(record)  # record stays serialisable for minutes.json


def test_translated_english_terms_are_regenerated():
    segs = [Segment(0, 9, "FPS tak boleh lagi sebab masalah dengan cloud service, server pun down.", "Penutur 1")]
    awan = {**GOOD, "ringkasan": "Perkhidmatan awan dan pelayan bermasalah."}
    client = FakeClient([awan, GOOD])
    result = minutes.generate(segs, Meeting(title="T"), client)
    note = client.calls[-1][0][-1]["content"]
    assert "awan → cloud" in note and "pelayan → server" in note
    assert result["semakan"]["istilah_diterjemah"] == []


def test_malay_word_is_not_flagged_when_english_term_was_not_spoken():
    review = minutes.review({"ringkasan": "Langit berawan, awan tebal."}, "hari hujan, awan tebal", "ms")
    assert review["istilah_diterjemah"] == []
