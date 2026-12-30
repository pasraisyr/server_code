"""Teams import (server/teams.py) against a fake Graph, and the speaker-name
mapping from Teams' own transcript."""

import os
import tempfile
from datetime import datetime, timezone

import pytest

pytest.importorskip("fastapi")
os.environ.setdefault("MOM_DATA", tempfile.mkdtemp(prefix="mom-test-"))

from mom import graph  # noqa: E402
from mom.graph import Recording  # noqa: E402
from mom.transcript import Segment  # noqa: E402
from server import db, store, teams, worker  # noqa: E402
from tests.test_server import H, add_user, client, login  # noqa: E402,F401

VTT = """WEBVTT

00:00:05.000 --> 00:00:09.500
<v Puan Idayu>Selamat pagi semua.</v>

00:00:10.000 --> 00:00:14.000
<v Encik Ahmad>Setuju, puan.</v>
"""
T0 = datetime(2026, 10, 29, 2, 52, 39, tzinfo=timezone.utc)


class FakeGraph:
    def __init__(self, recs, vtt=""):
        self.recs, self.vtt, self.downloads = recs, vtt, 0

    def user(self, upn):
        return {"id": "u1", "displayName": "Muhammad Muslim Bin. Nordin"}

    def recordings(self, user_id, since):
        return self.recs

    def meeting(self, user_id, meeting_id):
        return {"subject": "Mesyuarat Projek"}

    def attendees(self, user_id, meeting_id):
        return ["Muhammad Muslim Bin. Nordin", "Puan Idayu"]

    def transcript_vtt(self, user_id, meeting_id, near):
        return self.vtt, (T0 if self.vtt else None)

    def download(self, user_id, rec, dest, max_bytes):
        self.downloads += 1
        dest.write_bytes(b"\0" * 2048)
        return 2048


def rec(i="r1", meeting="m1", end=True):
    return Recording(i, meeting, T0, T0.replace(minute=53) if end else None, "")


def add_source(upn="m.muslim@ptptn.gov.my", owner="setiausaha"):
    with db.connect() as conn:
        uid = conn.execute("SELECT id FROM users WHERE username = ?", (owner,)).fetchone()["id"]
        conn.execute("DELETE FROM teams_sources WHERE upn = ?", (upn,))
        conn.execute("INSERT INTO teams_sources (upn, owner, created) VALUES (?, ?, ?)", (upn, uid, db.now()))
        return dict(conn.execute("SELECT * FROM teams_sources WHERE upn = ?", (upn,)).fetchone())


def test_malay_date_and_time():
    assert teams.malay_date(T0) == "29 Oktober 2026"
    assert teams.malay_time(T0) == "10.52 pagi"
    assert teams.malay_time(T0.replace(hour=6)) == "2.52 petang"
    assert teams.malay_time(T0.replace(hour=4)) == "12.52 tengah hari"


def test_import_creates_meeting_once_and_skips_unfinished(client):
    source = add_source()
    g = FakeGraph([rec("r1"), rec("r2", meeting="m2", end=False)], vtt=VTT)
    assert teams.poll_source(g, source) == 1
    assert teams.poll_source(g, source) == 0 and g.downloads == 1  # already imported; r2 still recording

    with db.connect() as conn:
        mid = conn.execute("SELECT meeting FROM teams_imports WHERE recording = 'r1'").fetchone()["meeting"]
        row = db.meeting_row(conn, mid)
        assert db.latest_job(conn, mid)["kind"] == "process"
        assert conn.execute("SELECT error FROM teams_sources WHERE id = ?", (source["id"],)).fetchone()[0] == ""
    assert row["title"] == "Mesyuarat Projek" and row["media"] == "media.mp4"
    assert row["info"]["date"] == "29 Oktober 2026" and row["info"]["time"] == "10.52 pagi – 10.53 pagi"
    assert row["info"]["present"] == ["Muhammad Muslim Bin. Nordin", "Puan Idayu"]
    assert (store.folder(mid) / "media.mp4").stat().st_size == 2048
    assert (store.folder(mid) / "teams.vtt").exists()

    # The owner sees it, marked as a Teams import; deleting it does not bring it back.
    login(client, "setiausaha")
    assert "badge teams" in client.get("/").text
    client.delete(f"/api/meetings/{mid}", headers=H)
    assert teams.poll_source(g, source) == 0 and g.downloads == 1


def test_errors_are_stored_on_the_source(client):
    source = add_source("lain@ptptn.gov.my")

    class Denied(FakeGraph):
        def meeting(self, user_id, meeting_id):
            raise graph.GraphError(403, "forbidden", "No application access policy found for this app")

    assert teams.poll_source(Denied([rec("r9", meeting="m9")]), source) == 0
    with db.connect() as conn:
        error = conn.execute("SELECT error FROM teams_sources WHERE id = ?", (source["id"],)).fetchone()[0]
        assert not conn.execute("SELECT 1 FROM teams_imports WHERE recording = 'r9'").fetchone()
    assert error.startswith("Polisi akses aplikasi Teams")


def test_vtt_names_speakers_by_overlap():
    cues = graph.parse_vtt(VTT)
    assert [(c.speaker, c.text) for c in cues] == [("Puan Idayu", "Selamat pagi semua."), ("Encik Ahmad", "Setuju, puan.")]
    segs = [Segment(4, 9, "Selamat pagi semua.", "Penutur 1"), Segment(9.5, 14, "Setuju.", "Penutur 2")]
    assert graph.speaker_names(segs, cues) == {"Penutur 1": "Puan Idayu", "Penutur 2": "Encik Ahmad"}
    # Transcription started 3 s before the recording.
    shifted = [Segment(s.start - 3, s.end - 3, s.text, s.speaker) for s in segs]
    assert graph.speaker_names(shifted, cues, offset=3) == {"Penutur 1": "Puan Idayu", "Penutur 2": "Encik Ahmad"}
    # Two diarized voices behind one Teams identity (shared laptop): neither is named.
    one = [graph.Cue(0, 20, "Bilik Mesyuarat 1", "...")]
    assert graph.speaker_names(segs, one) == {}


def test_worker_fills_speaker_names_from_teams(client, monkeypatch):
    source = add_source("vtt@ptptn.gov.my")
    teams.poll_source(FakeGraph([rec("r5", meeting="m5")], vtt=VTT), source)
    with db.connect() as conn:
        mid = conn.execute("SELECT meeting FROM teams_imports WHERE recording = 'r5'").fetchone()["meeting"]
    segs = [Segment(4, 9, "Selamat pagi semua.", "Penutur 1"), Segment(9.5, 14, "Setuju.", "Penutur 2")]
    monkeypatch.setattr(worker.pipeline, "transcribe", lambda *a, **k: (segs, {"duration": 14.0, "diarized": True}))
    from tests.test_minutes import GOOD, FakeClient
    fake = FakeClient([GOOD])
    worker.run_job({"id": 0, "meeting": mid, "kind": "process"}, client=fake)
    with db.connect() as conn:
        assert db.meeting_row(conn, mid)["info"]["speaker_names"] == {"Penutur 1": "Puan Idayu", "Penutur 2": "Encik Ahmad"}
    assert "Puan Idayu: Selamat pagi" in fake.calls[0][0][1]["content"]


def test_admin_manages_teams_sources(client):
    login(client, "pentadbir")
    users = {u["username"]: u["id"] for u in client.get("/api/users").json()}
    assert client.post("/api/teams-sources", headers=H, json={"upn": "bukan-emel", "owner": users["setiausaha"]}).status_code == 422
    assert client.post("/api/teams-sources", headers=H, json={"upn": "a@ptptn.gov.my", "owner": 9999}).status_code == 422
    sid = client.post("/api/teams-sources", headers=H, json={"upn": "A@ptptn.gov.my", "owner": users["setiausaha"]}).json()["id"]
    assert client.post("/api/teams-sources", headers=H, json={"upn": "a@ptptn.gov.my", "owner": users["setiausaha"]}).status_code == 409
    assert client.put(f"/api/teams-sources/{sid}", headers=H, json={"active": False}).json() == {"ok": True}
    row = next(s for s in client.get("/api/teams-sources").json() if s["id"] == sid)
    assert row["upn"] == "a@ptptn.gov.my" and row["active"] == 0 and row["owner_name"] == "Setiausaha"
    assert client.delete(f"/api/teams-sources/{sid}", headers=H).json() == {"ok": True}
    login(client, "setiausaha")
    assert client.get("/api/teams-sources").status_code == 403
