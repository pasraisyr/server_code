"""Web app and worker, end to end without a GPU: the ASR step is replaced by a
fixed transcript and the LLM by FakeClient."""

import os
import tempfile

import pytest

pytest.importorskip("fastapi")
os.environ["MOM_DATA"] = tempfile.mkdtemp(prefix="mom-test-")

from docx import Document  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from mom import pipeline  # noqa: E402
from mom.transcript import Segment  # noqa: E402
from server import auth, db, store, worker  # noqa: E402
from server.app import app  # noqa: E402
from tests.test_minutes import BAD, GOOD, FakeClient  # noqa: E402

H = {"X-MoM": "1"}


def add_user(username, role="user"):
    with db.connect() as conn:
        conn.execute("INSERT OR IGNORE INTO users (username, name, pw, role, created) VALUES (?, ?, ?, ?, ?)",
                     (username, username.title(), auth.hash_password("katalaluan123"), role, db.now()))


@pytest.fixture()
def client():
    with TestClient(app) as c:
        add_user("setiausaha")
        add_user("pentadbir", "admin")
        add_user("lain")
        yield c


def login(c, username):
    c.cookies.clear()
    r = c.post("/login", data={"username": username, "password": "katalaluan123"}, follow_redirects=False)
    assert r.status_code == 303


def run_next_job(monkeypatch, reduce_outputs):
    segs = [Segment(0, 5, "Selamat pagi semua.", "Penutur 1"), Segment(5, 9, "Setuju, puan.", "Penutur 2")]
    monkeypatch.setattr(pipeline, "transcribe", lambda *a, **k: (segs, {"duration": 9.0, "diarized": True}))
    with db.connect() as conn:
        job = db.claim_job(conn)
    worker.run_job(job, client=FakeClient(reduce_outputs))
    with db.connect() as conn:
        db.finish_job(conn, job["id"])
    return job


def test_password_hash_roundtrip():
    stored = auth.hash_password("rahsia-panjang")
    assert auth.verify_password("rahsia-panjang", stored)
    assert not auth.verify_password("salah", stored)
    assert not auth.verify_password("x", "bukan-hash")


def test_login_required_and_bad_password(client):
    client.cookies.clear()
    assert client.get("/", follow_redirects=False).headers["location"] == "/login"
    assert client.get("/api/meetings/1").status_code == 401
    r = client.post("/login", data={"username": "setiausaha", "password": "salah"})
    assert "salah" in r.text


def test_prefix_from_nginx_is_used_in_links(client):
    r = client.get("/login", headers={"X-Forwarded-Prefix": "/mom"})
    assert 'href="/mom/static/app.css"' in r.text
    r = client.get("/login", headers={"X-Forwarded-Prefix": '/x"><script>'})
    assert '/x"' not in r.text and 'href="/static/app.css"' in r.text  # invalid prefix ignored


def test_upload_process_edit_export(client, monkeypatch):
    login(client, "setiausaha")
    assert client.post("/api/meetings", json={"title": "Ujian"}).status_code == 403  # no CSRF header
    mid = client.post("/api/meetings", headers=H, json={
        "title": "Mesyuarat Ujian", "chair": "Puan Idayu", "present": "Encik A\nEncik B\n", "num_speakers": "2",
    }).json()["id"]
    assert client.put(f"/api/meetings/{mid}/media?name=a.exe", headers=H, content=b"x").status_code == 415
    r = client.put(f"/api/meetings/{mid}/media?name=rakaman.mp4", headers=H, content=b"\0" * 1000)
    assert r.status_code == 200 and r.json()["bytes"] == 1000
    assert client.get(f"/api/meetings/{mid}").json()["job"]["state"] == "queued"
    # Editing while a job is queued is refused.
    assert client.post(f"/api/meetings/{mid}/jobs", headers=H, json={"kind": "process"}).status_code == 409

    run_next_job(monkeypatch, [BAD, GOOD])  # first reduce has Indonesian words, the retry fixes them
    m = client.get(f"/api/meetings/{mid}").json()
    assert m["has_transcript"] and m["has_minutes"] and m["duration"] == 9.0
    assert m["info"]["present"] == ["Encik A", "Encik B"] and m["info"]["num_speakers"] == 2

    # Transcript: rename a speaker, fix a word, drop an empty segment.
    t = client.get(f"/api/meetings/{mid}/transcript").json()
    t["segments"][1]["text"] = "Setuju, Puan Pengerusi."
    t["segments"].append({"start": 9, "end": 10, "text": "  ", "speaker": "Penutur 1"})
    r = client.put(f"/api/meetings/{mid}/transcript", headers=H,
                   json={"segments": t["segments"], "speaker_names": {"Penutur 1": "Puan Idayu"}})
    assert r.json()["segments"] == 2
    txt = client.get(f"/meetings/{mid}/transkrip.txt").text
    assert "Puan Idayu: Selamat pagi" in txt and "Puan Pengerusi" in txt

    # Minutes: an edit that brings back an Indonesian word is flagged.
    minutes = client.get(f"/api/meetings/{mid}/minutes").json()["minutes"]
    minutes["ringkasan"] = "Rapat membahas jadwal."
    r = client.put(f"/api/meetings/{mid}/minutes", headers=H, json={"minutes": minutes})
    assert {h["word"] for h in r.json()["semakan"]["perkataan_indonesia"]} >= {"rapat", "jadwal"}

    # Details changed after generation still reach the .docx.
    client.put(f"/api/meetings/{mid}/info", headers=H, json={"number": "Bil. 9/2026"})
    r = client.get(f"/meetings/{mid}/minit.docx")
    assert r.status_code == 200
    path = store.folder(mid) / "check.docx"
    path.write_bytes(r.content)
    text = "\n".join(p.text for p in Document(path).paragraphs)
    assert "Bil. 9/2026" in text and "Encik B" in text

    # Regenerate from the edited transcript uses the speaker names.
    assert client.post(f"/api/meetings/{mid}/jobs", headers=H, json={"kind": "minutes"}).status_code == 200
    fake = FakeClient([GOOD])
    with db.connect() as conn:
        job = db.claim_job(conn)
    worker.run_job(job, client=fake)
    assert "Puan Idayu: Selamat pagi" in fake.calls[0][0][1]["content"]


def test_meetings_are_private_to_owner_and_admin(client):
    login(client, "setiausaha")
    mid = client.post("/api/meetings", headers=H, json={"title": "Sulit"}).json()["id"]
    login(client, "lain")
    assert client.get(f"/api/meetings/{mid}").status_code == 404
    assert "Sulit" not in client.get("/").text
    assert client.get("/api/users").status_code == 403
    login(client, "pentadbir")
    assert client.get(f"/api/meetings/{mid}").status_code == 200
    assert client.delete(f"/api/meetings/{mid}", headers=H).json() == {"ok": True}
    assert client.get(f"/api/meetings/{mid}").status_code == 404


def test_admin_users_glossary_audit(client):
    login(client, "pentadbir")
    assert client.post("/api/users", headers=H, json={"username": "baru", "name": "Baru", "password": "pendek"}).status_code == 422
    uid = client.post("/api/users", headers=H, json={"username": "baru", "name": "Baru", "password": "katalaluan123"}).json()["id"]
    assert client.put(f"/api/users/{uid}", headers=H, json={"active": False}).json() == {"ok": True}
    me = next(u for u in client.get("/api/users").json() if u["username"] == "pentadbir")
    assert client.put(f"/api/users/{me['id']}", headers=H, json={"role": "user"}).status_code == 409
    assert client.put("/api/glossary", headers=H, json={"text": "# komen\nPTPTN\nSSPN-i\n"}).json() == {"entries": 2}
    actions = [a["action"] for a in client.get("/api/audit").json()]
    assert "kemas kini glosari" in actions and "cipta pengguna" in actions


def test_worker_marks_interrupted_jobs_failed(client):
    login(client, "setiausaha")
    mid = client.post("/api/meetings", headers=H, json={"title": "Terganggu"}).json()["id"]
    with db.connect() as conn:
        db.enqueue(conn, mid, "minutes")
        db.claim_job(conn)
        assert db.fail_orphans(conn) >= 1
        assert db.latest_job(conn, mid)["state"] == "failed"
