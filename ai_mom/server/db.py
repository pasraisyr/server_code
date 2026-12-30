"""SQLite storage: users, meetings, the job queue and the audit log.

One GPU runs one job at a time, so a table polled by a single worker is the
whole queue; no Redis or PostgreSQL to operate. WAL mode lets the API read
while the worker writes.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator

from . import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id       INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    name     TEXT NOT NULL,
    pw       TEXT NOT NULL,
    role     TEXT NOT NULL DEFAULT 'user',      -- user | admin
    active   INTEGER NOT NULL DEFAULT 1,
    created  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meetings (
    id       INTEGER PRIMARY KEY,
    title    TEXT NOT NULL,
    info     TEXT NOT NULL,                     -- JSON, see app.MeetingInfo
    media    TEXT NOT NULL DEFAULT '',          -- file name inside the meeting folder
    duration REAL,
    owner    INTEGER NOT NULL REFERENCES users(id),
    created  TEXT NOT NULL,
    updated  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id       INTEGER PRIMARY KEY,
    meeting  INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
    kind     TEXT NOT NULL,                     -- process | minutes
    state    TEXT NOT NULL DEFAULT 'queued',    -- queued | running | done | failed
    stage    TEXT NOT NULL DEFAULT '',
    error    TEXT NOT NULL DEFAULT '',
    created  TEXT NOT NULL,
    started  TEXT,
    finished TEXT
);
CREATE INDEX IF NOT EXISTS jobs_state ON jobs(state, id);
CREATE INDEX IF NOT EXISTS jobs_meeting ON jobs(meeting, id);
-- Teams organisers whose recordings are imported (server/teams.py).
CREATE TABLE IF NOT EXISTS teams_sources (
    id       INTEGER PRIMARY KEY,
    upn      TEXT NOT NULL UNIQUE,              -- organiser's email / UPN
    owner    INTEGER NOT NULL REFERENCES users(id),
    active   INTEGER NOT NULL DEFAULT 1,
    created  TEXT NOT NULL,
    checked  TEXT,                              -- last poll that completed
    error    TEXT NOT NULL DEFAULT ''           -- last poll's error, '' when fine
);
-- One row per imported recording, kept when the meeting is deleted so a
-- deleted meeting is not imported again.
CREATE TABLE IF NOT EXISTS teams_imports (
    teams_meeting TEXT NOT NULL,                -- Graph onlineMeeting id
    recording     TEXT NOT NULL,                -- Graph recording id
    source        INTEGER REFERENCES teams_sources(id) ON DELETE SET NULL,
    meeting       INTEGER REFERENCES meetings(id) ON DELETE SET NULL,
    created       TEXT NOT NULL,
    PRIMARY KEY (teams_meeting, recording)
);
CREATE INDEX IF NOT EXISTS teams_imports_meeting ON teams_imports(meeting);
CREATE TABLE IF NOT EXISTS audit (
    id      INTEGER PRIMARY KEY,
    ts      TEXT NOT NULL,
    user    TEXT NOT NULL,
    meeting INTEGER,
    action  TEXT NOT NULL,
    detail  TEXT NOT NULL DEFAULT ''
);
"""


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def init() -> None:
    settings.MEETINGS_DIR.mkdir(parents=True, exist_ok=True)
    with connect() as db:
        db.executescript(SCHEMA)
    if not settings.GLOSSARY_PATH.exists() and settings.GLOSSARY_SEED.exists():
        settings.GLOSSARY_PATH.write_text(settings.GLOSSARY_SEED.read_text(encoding="utf-8"), encoding="utf-8")


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    db = sqlite3.connect(settings.DB_PATH, timeout=30, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA foreign_keys=ON")
    try:
        yield db
    finally:
        db.close()


def audit(db: sqlite3.Connection, user: str, action: str, meeting: int | None = None, detail: str = "") -> None:
    db.execute("INSERT INTO audit (ts, user, meeting, action, detail) VALUES (?, ?, ?, ?, ?)",
               (now(), user, meeting, action, detail))


# --- meetings -------------------------------------------------------------------
def meeting_row(db: sqlite3.Connection, meeting_id: int) -> dict[str, Any] | None:
    row = db.execute("SELECT m.*, u.name AS owner_name FROM meetings m JOIN users u ON u.id = m.owner "
                     "WHERE m.id = ?", (meeting_id,)).fetchone()
    if not row:
        return None
    out = dict(row)
    out["info"] = json.loads(out["info"])
    return out


def latest_job(db: sqlite3.Connection, meeting_id: int) -> dict[str, Any] | None:
    row = db.execute("SELECT * FROM jobs WHERE meeting = ? ORDER BY id DESC LIMIT 1", (meeting_id,)).fetchone()
    return dict(row) if row else None


def enqueue(db: sqlite3.Connection, meeting_id: int, kind: str) -> int:
    cur = db.execute("INSERT INTO jobs (meeting, kind, created) VALUES (?, ?, ?)", (meeting_id, kind, now()))
    return int(cur.lastrowid)


# --- worker side --------------------------------------------------------------------
def claim_job(db: sqlite3.Connection) -> dict[str, Any] | None:
    """Oldest queued job, marked running. BEGIN IMMEDIATE takes the write lock
    first, so two workers (should one ever be started by mistake) cannot both
    claim it."""
    db.execute("BEGIN IMMEDIATE")
    try:
        row = db.execute("SELECT * FROM jobs WHERE state = 'queued' ORDER BY id LIMIT 1").fetchone()
        if row:
            db.execute("UPDATE jobs SET state = 'running', started = ?, stage = 'Bermula' WHERE id = ?",
                       (now(), row["id"]))
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise
    return dict(row) if row else None


def set_stage(db: sqlite3.Connection, job_id: int, stage: str) -> None:
    db.execute("UPDATE jobs SET stage = ? WHERE id = ?", (stage, job_id))


def finish_job(db: sqlite3.Connection, job_id: int, error: str = "") -> None:
    db.execute("UPDATE jobs SET state = ?, error = ?, stage = ?, finished = ? WHERE id = ?",
               ("failed" if error else "done", error, "" if error else "Selesai", now(), job_id))


def fail_orphans(db: sqlite3.Connection) -> int:
    """Jobs left 'running' by a worker that died. Failed, not re-queued: a file
    that crashes the worker would otherwise crash it again on every restart."""
    cur = db.execute("UPDATE jobs SET state = 'failed', finished = ?, "
                     "error = 'Pekerja dimulakan semula semasa kerja ini berjalan. Sila cuba semula.' "
                     "WHERE state = 'running'", (now(),))
    return cur.rowcount
