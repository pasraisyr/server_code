"""MoM web app: upload, progress, transcript and minutes editors, export.

    uvicorn server.app:app --host 127.0.0.1 --port 8010

Served behind nginx at https://ai2.ptptn.gov.my/mom/ (configs/nginx-mom.conf).
nginx strips the /mom prefix and sends it as X-Forwarded-Prefix, so the same
process also works un-prefixed through an SSH tunnel.

Every state-changing /api call must carry the header `X-MoM: 1`. Browsers
cannot add custom headers to cross-site requests without a CORS preflight,
which this app never grants, so that header is the CSRF guard.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from mom import minutes as minutes_mod
from mom import transcript
from mom.transcript import Segment

from . import auth, db, settings, store

HERE = Path(__file__).resolve().parent
MEDIA_TYPES = {".mp4", ".m4a", ".mp3", ".wav", ".webm", ".ogg", ".opus", ".aac", ".flac", ".mkv", ".mov"}


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    db.init()
    yield


app = FastAPI(title="MoM", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key(),
    session_cookie="mom_session",
    max_age=settings.SESSION_HOURS * 3600,
    same_site="lax",
    https_only=settings.COOKIE_SECURE,
)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")

_PREFIX = re.compile(r"(/[A-Za-z0-9_-]+)*")


def base(request: Request) -> str:
    prefix = request.headers.get("x-forwarded-prefix", "").rstrip("/")
    return prefix if _PREFIX.fullmatch(prefix) else ""


# --- auth -----------------------------------------------------------------------
class LoginRequired(Exception):
    pass


@app.exception_handler(LoginRequired)
async def _to_login(request: Request, _: LoginRequired) -> RedirectResponse:
    return RedirectResponse(f"{base(request)}/login", status_code=303)


def _user(request: Request) -> dict[str, Any] | None:
    uid = request.session.get("uid")
    if not uid:
        return None
    with db.connect() as conn:
        row = conn.execute("SELECT id, username, name, role FROM users WHERE id = ? AND active = 1",
                           (uid,)).fetchone()
    return dict(row) if row else None


def page_user(request: Request) -> dict[str, Any]:
    user = _user(request)
    if not user:
        raise LoginRequired
    return user


def api_user(request: Request) -> dict[str, Any]:
    user = _user(request)
    if not user:
        raise HTTPException(401, "Sila log masuk semula.")
    if request.method not in ("GET", "HEAD") and request.headers.get("x-mom") != "1":
        raise HTTPException(403, "Permintaan ditolak.")
    return user


def api_admin(user: dict[str, Any] = Depends(api_user)) -> dict[str, Any]:
    if user["role"] != "admin":
        raise HTTPException(403, "Untuk pentadbir sahaja.")
    return user


# Failed logins per username: (count, first failure time). In-process only,
# which is enough for one uvicorn worker.
_failures: dict[str, tuple[int, float]] = {}
_LOCK_AFTER, _LOCK_SECONDS = 5, 300


def render(request: Request, name: str, user: dict[str, Any] | None, status: int = 200, **ctx: Any) -> HTMLResponse:
    return templates.TemplateResponse(request, name, {"base": base(request), "user": user, "status": status, **ctx},
                                      status_code=status)


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request) -> HTMLResponse:
    return render(request, "login.html", None, error="")


@app.post("/login")
async def login(request: Request) -> Any:
    form = await request.form()
    username = str(form.get("username", "")).strip().lower()
    password = str(form.get("password", ""))
    count, first = _failures.get(username, (0, 0.0))
    if count >= _LOCK_AFTER and time.time() - first < _LOCK_SECONDS:
        return render(request, "login.html", None, error="Terlalu banyak cubaan. Cuba lagi dalam 5 minit.")
    with db.connect() as conn:
        row = conn.execute("SELECT id, pw FROM users WHERE username = ? AND active = 1", (username,)).fetchone()
        ok = auth.verify_password(password, row["pw"] if row else auth.DUMMY_HASH) and row is not None
        db.audit(conn, username or "?", "log masuk" if ok else "log masuk gagal")
    if not ok:
        _failures[username] = (count + 1, first if count and time.time() - first < _LOCK_SECONDS else time.time())
        return render(request, "login.html", None, error="Nama pengguna atau kata laluan salah.")
    _failures.pop(username, None)
    request.session.clear()
    request.session["uid"] = row["id"]
    return RedirectResponse(f"{base(request)}/", status_code=303)


@app.post("/api/logout")
def logout(request: Request, user: dict[str, Any] = Depends(api_user)) -> dict[str, bool]:
    request.session.clear()
    return {"ok": True}


# --- pages ----------------------------------------------------------------------
def _visible(conn: sqlite3.Connection, user: dict[str, Any]) -> list[dict[str, Any]]:
    sql = ("SELECT m.id, m.title, m.duration, m.created, m.info, u.name AS owner_name, "
           "j.kind, j.state, j.stage, j.error, "
           "EXISTS (SELECT 1 FROM teams_imports t WHERE t.meeting = m.id) AS teams "
           "FROM meetings m JOIN users u ON u.id = m.owner "
           "LEFT JOIN jobs j ON j.id = (SELECT MAX(id) FROM jobs WHERE meeting = m.id)")
    args: tuple[Any, ...] = ()
    if user["role"] != "admin":
        sql += " WHERE m.owner = ?"
        args = (user["id"],)
    rows = [dict(r) for r in conn.execute(sql + " ORDER BY m.id DESC", args)]
    for r in rows:
        r["date"] = store.clean_info(json.loads(r.pop("info")))["date"]
    return rows


@app.get("/", response_class=HTMLResponse)
def index(request: Request, user: dict[str, Any] = Depends(page_user)) -> HTMLResponse:
    with db.connect() as conn:
        meetings = _visible(conn, user)
    active = any(m["state"] in ("queued", "running") for m in meetings)
    return render(request, "index.html", user, meetings=meetings, active=active)


@app.get("/new", response_class=HTMLResponse)
def new_page(request: Request, user: dict[str, Any] = Depends(page_user)) -> HTMLResponse:
    return render(request, "new.html", user, max_mb=settings.MAX_UPLOAD_MB,
                  accept=",".join(sorted(MEDIA_TYPES)))


@app.get("/meetings/{meeting_id}", response_class=HTMLResponse)
def meeting_page(request: Request, meeting_id: int, user: dict[str, Any] = Depends(page_user)) -> HTMLResponse:
    with db.connect() as conn:
        row = _meeting(conn, meeting_id, user)
    return render(request, "meeting.html", user, meeting=row)


@app.get("/admin", response_class=HTMLResponse)
def admin_page(request: Request, user: dict[str, Any] = Depends(page_user)) -> HTMLResponse:
    if user["role"] != "admin":
        raise HTTPException(403, "Untuk pentadbir sahaja.")
    return render(request, "admin.html", user)


@app.get("/health")
def health() -> dict[str, Any]:
    with db.connect() as conn:
        queued = conn.execute("SELECT COUNT(*) FROM jobs WHERE state IN ('queued', 'running')").fetchone()[0]
    return {"ok": True, "jobs_pending": queued}


# --- meetings API ---------------------------------------------------------------------
def _meeting(conn: sqlite3.Connection, meeting_id: int, user: dict[str, Any]) -> dict[str, Any]:
    row = db.meeting_row(conn, meeting_id)
    if row is None or (row["owner"] != user["id"] and user["role"] != "admin"):
        raise HTTPException(404, "Mesyuarat tidak dijumpai.")
    row["info"] = store.clean_info(row["info"])
    return row


def _busy(conn: sqlite3.Connection, meeting_id: int) -> bool:
    job = db.latest_job(conn, meeting_id)
    return bool(job and job["state"] in ("queued", "running"))


def _not_busy(conn: sqlite3.Connection, meeting_id: int) -> None:
    if _busy(conn, meeting_id):
        raise HTTPException(409, "Kerja sedang berjalan untuk mesyuarat ini. Tunggu sehingga selesai.")


@app.post("/api/meetings")
async def create_meeting(request: Request, user: dict[str, Any] = Depends(api_user)) -> dict[str, int]:
    info = store.clean_info(await request.json())
    if not info["title"]:
        raise HTTPException(422, "Tajuk mesyuarat diperlukan.")
    with db.connect() as conn:
        cur = conn.execute("INSERT INTO meetings (title, info, owner, created, updated) VALUES (?, ?, ?, ?, ?)",
                           (info["title"], _dumps(info), user["id"], db.now(), db.now()))
        meeting_id = int(cur.lastrowid)
        db.audit(conn, user["username"], "cipta mesyuarat", meeting_id, info["title"])
    store.folder(meeting_id).mkdir(parents=True, exist_ok=True)
    return {"id": meeting_id}


@app.put("/api/meetings/{meeting_id}/media")
async def upload_media(request: Request, meeting_id: int, name: str,
                       user: dict[str, Any] = Depends(api_user)) -> dict[str, Any]:
    """Raw request body, streamed to disk: no multipart temp copy in /tmp,
    which on ptgpu2 is far smaller than a long recording."""
    suffix = Path(name).suffix.lower()
    if suffix not in MEDIA_TYPES:
        raise HTTPException(415, f"Jenis fail {suffix or '?'} tidak disokong.")
    limit = settings.MAX_UPLOAD_MB * 2**20
    with db.connect() as conn:
        row = _meeting(conn, meeting_id, user)
        _not_busy(conn, meeting_id)
    folder = store.folder(meeting_id)
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / "upload.part"
    size = 0
    try:
        with part.open("wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"Fail melebihi had {settings.MAX_UPLOAD_MB} MB.")
                f.write(chunk)
        if size == 0:
            raise HTTPException(422, "Fail kosong.")
        if row["media"]:
            (folder / row["media"]).unlink(missing_ok=True)
        media = f"media{suffix}"
        part.replace(folder / media)
    finally:
        part.unlink(missing_ok=True)
    with db.connect() as conn:
        conn.execute("UPDATE meetings SET media = ?, updated = ? WHERE id = ?", (media, db.now(), meeting_id))
        job = db.enqueue(conn, meeting_id, "process")
        db.audit(conn, user["username"], "muat naik rakaman", meeting_id, f"{name} ({size / 2**20:.0f} MB)")
    return {"job": job, "bytes": size}


@app.get("/api/meetings/{meeting_id}")
def get_meeting(meeting_id: int, user: dict[str, Any] = Depends(api_user)) -> dict[str, Any]:
    with db.connect() as conn:
        row = _meeting(conn, meeting_id, user)
        job = db.latest_job(conn, meeting_id)
    return {
        "id": row["id"],
        "title": row["title"],
        "info": row["info"],
        "duration": row["duration"],
        "owner": row["owner_name"],
        "created": row["created"],
        "has_media": bool(row["media"]),
        "has_transcript": store.transcript_path(meeting_id).exists(),
        "has_minutes": store.minutes_path(meeting_id).exists(),
        "job": job and {k: job[k] for k in ("kind", "state", "stage", "error", "started", "finished")},
    }


@app.put("/api/meetings/{meeting_id}/info")
async def put_info(request: Request, meeting_id: int, user: dict[str, Any] = Depends(api_user)) -> dict[str, Any]:
    data = await request.json()
    with db.connect() as conn:
        row = _meeting(conn, meeting_id, user)
        # Speaker names are edited on the transcript tab; keep them unless sent.
        info = store.clean_info({**row["info"], **data})
        if not info["title"]:
            raise HTTPException(422, "Tajuk mesyuarat diperlukan.")
        conn.execute("UPDATE meetings SET title = ?, info = ?, updated = ? WHERE id = ?",
                     (info["title"], _dumps(info), db.now(), meeting_id))
        db.audit(conn, user["username"], "kemas kini butiran", meeting_id)
    return {"info": info}


@app.get("/api/meetings/{meeting_id}/transcript")
def get_transcript(meeting_id: int, user: dict[str, Any] = Depends(api_user)) -> dict[str, Any]:
    with db.connect() as conn:
        row = _meeting(conn, meeting_id, user)
    data = store.read_json(store.transcript_path(meeting_id))
    if data is None:
        raise HTTPException(404, "Transkrip belum tersedia.")
    return {**data, "speaker_names": row["info"]["speaker_names"]}


@app.put("/api/meetings/{meeting_id}/transcript")
async def put_transcript(request: Request, meeting_id: int, user: dict[str, Any] = Depends(api_user)) -> dict[str, Any]:
    body = await request.json()
    try:
        segments = [
            Segment(float(s["start"]), float(s["end"]), str(s["text"]).strip(), str(s.get("speaker", "")).strip())
            for s in body["segments"]
        ]
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(422, f"Transkrip tidak sah: {exc}") from exc
    segments = [s for s in segments if s.text]
    path = store.transcript_path(meeting_id)
    with db.connect() as conn:
        row = _meeting(conn, meeting_id, user)
        _not_busy(conn, meeting_id)
        old = store.read_json(path)
        if old is None:
            raise HTTPException(404, "Transkrip belum tersedia.")
        meta = {k: v for k, v in old.items() if k != "segments"}
        transcript.save(segments, path.with_suffix(".json.tmp"), **{**meta, "edited": db.now()})
        path.with_suffix(".json.tmp").replace(path)
        info = store.clean_info({**row["info"], "speaker_names": body.get("speaker_names", {})})
        conn.execute("UPDATE meetings SET info = ?, updated = ? WHERE id = ?", (_dumps(info), db.now(), meeting_id))
        db.audit(conn, user["username"], "sunting transkrip", meeting_id, f"{len(segments)} segmen")
    return {"segments": len(segments)}


def _clean_minutes(data: Any) -> dict[str, Any]:
    def strings(v: Any) -> list[str]:
        return [str(x).strip() for x in v or [] if str(x).strip()]

    if not isinstance(data, dict):
        raise ValueError("minit mesti objek JSON")
    return {
        "ringkasan": str(data.get("ringkasan", "")).strip(),
        "agenda": [
            {
                "tajuk": str(item.get("tajuk", "")).strip(),
                "perbincangan": strings(item.get("perbincangan")),
                "keputusan": strings(item.get("keputusan")),
                "tindakan": [
                    {k: str(t.get(k, "")).strip() for k in ("perkara", "oleh", "tarikh")}
                    for t in item.get("tindakan") or []
                    if str(t.get("perkara", "")).strip()
                ],
            }
            for item in data.get("agenda") or []
        ],
        "hal_lain": strings(data.get("hal_lain")),
    }


@app.get("/api/meetings/{meeting_id}/minutes")
def get_minutes(meeting_id: int, user: dict[str, Any] = Depends(api_user)) -> dict[str, Any]:
    with db.connect() as conn:
        _meeting(conn, meeting_id, user)
    record = store.read_json(store.minutes_path(meeting_id))
    if record is None:
        raise HTTPException(404, "Minit belum tersedia.")
    return {k: record.get(k) for k in ("minutes", "semakan", "model", "lang", "elapsed_seconds", "edited")}


@app.put("/api/meetings/{meeting_id}/minutes")
async def put_minutes(request: Request, meeting_id: int, user: dict[str, Any] = Depends(api_user)) -> dict[str, Any]:
    try:
        minutes = _clean_minutes((await request.json()).get("minutes"))
    except (AttributeError, TypeError, ValueError) as exc:
        raise HTTPException(422, f"Minit tidak sah: {exc}") from exc
    path = store.minutes_path(meeting_id)
    with db.connect() as conn:
        _meeting(conn, meeting_id, user)
        _not_busy(conn, meeting_id)
        record = store.read_json(path)
        if record is None:
            raise HTTPException(404, "Minit belum tersedia.")
        tpath = store.transcript_path(meeting_id)
        spoken = "\n".join(s.text for s in transcript.load(tpath)) if tpath.exists() else ""
        record.update(minutes=minutes, edited=db.now(), semakan=minutes_mod.review(minutes, spoken, record.get("lang", "ms")))
        store.write_json(path, record)
        db.audit(conn, user["username"], "sunting minit", meeting_id)
    return {"semakan": record["semakan"]}


@app.post("/api/meetings/{meeting_id}/jobs")
async def start_job(request: Request, meeting_id: int, user: dict[str, Any] = Depends(api_user)) -> dict[str, int]:
    kind = (await request.json()).get("kind")
    if kind not in ("process", "minutes"):
        raise HTTPException(422, "Jenis kerja tidak sah.")
    with db.connect() as conn:
        row = _meeting(conn, meeting_id, user)
        _not_busy(conn, meeting_id)
        if kind == "process" and not row["media"]:
            raise HTTPException(409, "Tiada rakaman untuk diproses.")
        if kind == "minutes" and not store.transcript_path(meeting_id).exists():
            raise HTTPException(409, "Transkrip belum tersedia.")
        job = db.enqueue(conn, meeting_id, kind)
        db.audit(conn, user["username"], "proses semula" if kind == "process" else "jana semula minit", meeting_id)
    return {"job": job}


@app.delete("/api/meetings/{meeting_id}")
def delete_meeting(meeting_id: int, user: dict[str, Any] = Depends(api_user)) -> dict[str, bool]:
    with db.connect() as conn:
        row = _meeting(conn, meeting_id, user)
        job = db.latest_job(conn, meeting_id)
        if job and job["state"] == "running":
            raise HTTPException(409, "Kerja sedang berjalan. Padam selepas ia selesai.")
        conn.execute("DELETE FROM jobs WHERE meeting = ?", (meeting_id,))
        conn.execute("DELETE FROM meetings WHERE id = ?", (meeting_id,))
        db.audit(conn, user["username"], "padam mesyuarat", meeting_id, row["title"])
    store.remove(meeting_id)
    return {"ok": True}


# --- downloads ------------------------------------------------------------------------
def _filename(title: str, suffix: str) -> str:
    stem = re.sub(r"[^\w\-]+", "_", title, flags=re.UNICODE).strip("_")[:80] or "minit"
    return f"{stem}{suffix}"


@app.get("/meetings/{meeting_id}/media")
def get_media(meeting_id: int, user: dict[str, Any] = Depends(page_user)) -> FileResponse:
    with db.connect() as conn:
        row = _meeting(conn, meeting_id, user)
    if not row["media"]:
        raise HTTPException(404, "Tiada rakaman.")
    return FileResponse(store.folder(meeting_id) / row["media"])


@app.get("/meetings/{meeting_id}/minit.docx")
def get_docx(meeting_id: int, user: dict[str, Any] = Depends(page_user)) -> FileResponse:
    from mom.export_docx import render_docx

    with db.connect() as conn:
        row = _meeting(conn, meeting_id, user)
        db.audit(conn, user["username"], "muat turun .docx", meeting_id)
    record = store.read_json(store.minutes_path(meeting_id))
    if record is None:
        raise HTTPException(404, "Minit belum tersedia.")
    # Meeting details as they are now, not as they were when the LLM ran.
    record["meeting"] = store.meeting_of(row["info"]).to_dict()
    path = store.folder(meeting_id) / "minit.docx"
    logo = settings.LOGO_PATH if settings.LOGO_PATH.exists() else None
    render_docx(record, path, logo=logo)
    return FileResponse(path, filename=_filename(row["title"], ".docx"),
                        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")


@app.get("/meetings/{meeting_id}/transkrip.txt")
def get_transcript_txt(meeting_id: int, user: dict[str, Any] = Depends(page_user)) -> PlainTextResponse:
    with db.connect() as conn:
        row = _meeting(conn, meeting_id, user)
    if not store.transcript_path(meeting_id).exists():
        raise HTTPException(404, "Transkrip belum tersedia.")
    text = transcript.render(transcript.load(store.transcript_path(meeting_id)), row["info"]["speaker_names"])
    name = _filename(row["title"], "_transkrip.txt")
    return PlainTextResponse(text + "\n", headers={"Content-Disposition": f'attachment; filename="{name}"'})


# --- admin API ----------------------------------------------------------------------
@app.get("/api/users")
def list_users(_: dict[str, Any] = Depends(api_admin)) -> list[dict[str, Any]]:
    with db.connect() as conn:
        return [dict(r) for r in conn.execute("SELECT id, username, name, role, active, created FROM users ORDER BY id")]


def _check_password(password: str) -> None:
    if len(password) < 10:
        raise HTTPException(422, "Kata laluan mesti sekurang-kurangnya 10 aksara.")


@app.post("/api/users")
async def create_user(request: Request, admin: dict[str, Any] = Depends(api_admin)) -> dict[str, int]:
    body = await request.json()
    username = str(body.get("username", "")).strip().lower()
    name = str(body.get("name", "")).strip()
    role = "admin" if body.get("role") == "admin" else "user"
    if not re.fullmatch(r"[a-z0-9._-]{3,40}", username) or not name:
        raise HTTPException(422, "Nama pengguna (3–40 aksara: a-z 0-9 . _ -) dan nama penuh diperlukan.")
    _check_password(str(body.get("password", "")))
    with db.connect() as conn:
        try:
            cur = conn.execute("INSERT INTO users (username, name, pw, role, created) VALUES (?, ?, ?, ?, ?)",
                               (username, name, auth.hash_password(body["password"]), role, db.now()))
        except sqlite3.IntegrityError as exc:
            raise HTTPException(409, "Nama pengguna sudah wujud.") from exc
        db.audit(conn, admin["username"], "cipta pengguna", detail=f"{username} ({role})")
    return {"id": int(cur.lastrowid)}


@app.put("/api/users/{user_id}")
async def update_user(request: Request, user_id: int, admin: dict[str, Any] = Depends(api_admin)) -> dict[str, bool]:
    body = await request.json()
    changes: dict[str, Any] = {}  # column -> value; column names are fixed here, never from input
    if str(body.get("name", "")).strip():
        changes["name"] = str(body["name"]).strip()
    if body.get("role") in ("user", "admin"):
        changes["role"] = body["role"]
    if "active" in body:
        changes["active"] = 1 if body["active"] else 0
    if body.get("password"):
        _check_password(str(body["password"]))
        changes["pw"] = auth.hash_password(str(body["password"]))
    if not changes:
        raise HTTPException(422, "Tiada perubahan.")
    if user_id == admin["id"] and (changes.get("role") == "user" or changes.get("active") == 0):
        raise HTTPException(409, "Anda tidak boleh membuang akses pentadbir anda sendiri.")
    notes = ["kata laluan" if k == "pw" else f"{k}={v}" for k, v in changes.items()]
    with db.connect() as conn:
        sets = ", ".join(f"{k} = ?" for k in changes)
        conn.execute(f"UPDATE users SET {sets} WHERE id = ?", (*changes.values(), user_id))
        target = conn.execute("SELECT username FROM users WHERE id = ?", (user_id,)).fetchone()
        db.audit(conn, admin["username"], "kemas kini pengguna",
                 detail=f"{target['username'] if target else user_id}: {', '.join(notes)}")
    return {"ok": True}


@app.get("/api/glossary")
def get_glossary(_: dict[str, Any] = Depends(api_admin)) -> dict[str, str]:
    path = settings.GLOSSARY_PATH
    return {"text": path.read_text(encoding="utf-8") if path.exists() else ""}


@app.put("/api/glossary")
async def put_glossary(request: Request, admin: dict[str, Any] = Depends(api_admin)) -> dict[str, int]:
    text = str((await request.json()).get("text", ""))
    settings.GLOSSARY_PATH.write_text(text.rstrip() + "\n", encoding="utf-8")
    entries = [ln for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
    with db.connect() as conn:
        db.audit(conn, admin["username"], "kemas kini glosari", detail=f"{len(entries)} istilah")
    return {"entries": len(entries)}


# Teams organisers whose recordings server/teams.py imports.
_UPN = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _owner_id(conn: sqlite3.Connection, value: Any) -> int:
    row = conn.execute("SELECT id FROM users WHERE id = ? AND active = 1", (value,)).fetchone()
    if not row:
        raise HTTPException(422, "Pilih pengguna aktif sebagai pemilik mesyuarat yang diimport.")
    return int(row["id"])


@app.get("/api/teams-sources")
def list_teams_sources(_: dict[str, Any] = Depends(api_admin)) -> list[dict[str, Any]]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT s.*, u.name AS owner_name, (SELECT COUNT(*) FROM teams_imports i WHERE i.source = s.id) "
            "AS imported FROM teams_sources s JOIN users u ON u.id = s.owner ORDER BY s.upn")
        return [dict(r) for r in rows]


@app.post("/api/teams-sources")
async def create_teams_source(request: Request, admin: dict[str, Any] = Depends(api_admin)) -> dict[str, int]:
    body = await request.json()
    upn = str(body.get("upn", "")).strip().lower()
    if not _UPN.fullmatch(upn):
        raise HTTPException(422, "Masukkan alamat e-mel penganjur Teams yang sah.")
    with db.connect() as conn:
        owner = _owner_id(conn, body.get("owner"))
        try:
            cur = conn.execute("INSERT INTO teams_sources (upn, owner, created) VALUES (?, ?, ?)",
                               (upn, owner, db.now()))
        except sqlite3.IntegrityError as exc:
            raise HTTPException(409, "Penganjur ini sudah disenaraikan.") from exc
        db.audit(conn, admin["username"], "tambah penganjur Teams", detail=upn)
    return {"id": int(cur.lastrowid)}


@app.put("/api/teams-sources/{source_id}")
async def update_teams_source(request: Request, source_id: int,
                              admin: dict[str, Any] = Depends(api_admin)) -> dict[str, bool]:
    body = await request.json()
    with db.connect() as conn:
        row = conn.execute("SELECT upn FROM teams_sources WHERE id = ?", (source_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Penganjur tidak dijumpai.")
        if "owner" in body:
            conn.execute("UPDATE teams_sources SET owner = ? WHERE id = ?", (_owner_id(conn, body["owner"]), source_id))
        if "active" in body:
            conn.execute("UPDATE teams_sources SET active = ? WHERE id = ?", (1 if body["active"] else 0, source_id))
        db.audit(conn, admin["username"], "kemas kini penganjur Teams",
                 detail=f"{row['upn']}: {', '.join(k for k in ('owner', 'active') if k in body)}")
    return {"ok": True}


@app.delete("/api/teams-sources/{source_id}")
def delete_teams_source(source_id: int, admin: dict[str, Any] = Depends(api_admin)) -> dict[str, bool]:
    """Stops future imports; meetings already imported stay."""
    with db.connect() as conn:
        row = conn.execute("SELECT upn FROM teams_sources WHERE id = ?", (source_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Penganjur tidak dijumpai.")
        conn.execute("DELETE FROM teams_sources WHERE id = ?", (source_id,))
        db.audit(conn, admin["username"], "buang penganjur Teams", detail=row["upn"])
    return {"ok": True}


@app.get("/api/audit")
def get_audit(limit: int = 300, _: dict[str, Any] = Depends(api_admin)) -> list[dict[str, Any]]:
    with db.connect() as conn:
        rows = conn.execute("SELECT a.*, m.title FROM audit a LEFT JOIN meetings m ON m.id = a.meeting "
                            "ORDER BY a.id DESC LIMIT ?", (max(1, min(limit, 2000)),))
        return [dict(r) for r in rows]


@app.exception_handler(HTTPException)
async def _http_error(request: Request, exc: HTTPException) -> Any:
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
    return render(request, "error.html", _user(request), status=exc.status_code, message=exc.detail)


def _dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False)
