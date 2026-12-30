"""Teams poller: imports new meeting recordings as meetings and queues them.

    python -m server.teams            # every MOM_GRAPH_POLL_MINUTES (systemd mom-graph)
    python -m server.teams --once     # one pass, for testing

For each active organiser on the Pentadbir page it lists that person's
recordings from the last MOM_GRAPH_LOOKBACK_DAYS, and for each one not seen
before: downloads the MP4, reads the subject, times and attendance report,
keeps Teams' own transcript if there is one (for speaker names), creates the
meeting owned by the organiser's mapped user and queues a process job.

A download that fails is retried on the next pass; the meeting row is only
created once the file is complete, so the list never shows a half-import.
Polling instead of Graph change notifications: no inbound endpoint to open.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import shutil
import signal
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from mom.graph import GraphClient, GraphError, Recording

from . import db, settings, store

log = logging.getLogger("mom.teams")
MYT = timezone(timedelta(hours=8))  # Malaysia has no daylight saving
MONTHS = ["Januari", "Februari", "Mac", "April", "Mei", "Jun", "Julai", "Ogos",
          "September", "Oktober", "November", "Disember"]
STAGING = settings.DATA_DIR / "teams-staging"
_stop = False


def _on_signal(signum: int, _frame: Any) -> None:
    global _stop
    log.info("signal %d: stopping after this pass", signum)
    _stop = True


def malay_date(dt: datetime) -> str:
    dt = dt.astimezone(MYT)
    return f"{dt.day} {MONTHS[dt.month - 1]} {dt.year}"


def malay_time(dt: datetime) -> str:
    dt = dt.astimezone(MYT)
    h = dt.hour
    part = "pagi" if h < 12 else "tengah hari" if h < 14 else "petang" if h < 19 else "malam"
    h12 = h if h <= 12 else h - 12
    return f"{h12 or 12}.{dt.minute:02d} {part}"


def meeting_info(meeting: dict[str, Any], rec: Recording, attendees: list[str], organiser: str,
                 several: bool) -> dict[str, Any]:
    title = meeting.get("subject") or "Mesyuarat Teams"
    if several:  # recording stopped and restarted: one meeting per recording
        title += f" (rakaman {malay_time(rec.start)})"
    span = malay_time(rec.start) + (f" – {malay_time(rec.end)}" if rec.end else "")
    return store.clean_info({
        "title": title,
        "date": malay_date(rec.start),
        "time": span,
        "place": "Microsoft Teams",
        "chair": organiser,
        "present": attendees,
    })


def _imported(conn: Any, rec: Recording) -> bool:
    return conn.execute("SELECT 1 FROM teams_imports WHERE teams_meeting = ? AND recording = ?",
                        (rec.meeting_id, rec.id)).fetchone() is not None


def import_recording(g: GraphClient, source: dict[str, Any], user: dict[str, Any], rec: Recording,
                     several: bool) -> int:
    """Download one recording and create its meeting; returns the meeting id."""
    uid = user["id"]
    meeting = g.meeting(uid, rec.meeting_id)
    try:
        attendees = g.attendees(uid, rec.meeting_id)
    except GraphError as exc:  # report not ready yet; the secretary can fill it in
        log.warning("attendance for %s: %s", rec.meeting_id[:12], exc)
        attendees = []
    try:
        vtt, vtt_start = g.transcript_vtt(uid, rec.meeting_id, rec.start)
    except GraphError as exc:
        log.warning("transcript for %s: %s", rec.meeting_id[:12], exc)
        vtt, vtt_start = "", None

    staging = STAGING / hashlib.sha1(f"{rec.meeting_id}/{rec.id}".encode()).hexdigest()[:16]
    staging.mkdir(parents=True, exist_ok=True)
    try:
        size = g.download(uid, rec, staging / "media.mp4", settings.MAX_UPLOAD_MB * 2**20)
        if vtt:
            (staging / "teams.vtt").write_text(vtt, encoding="utf-8")
            offset = (rec.start - vtt_start).total_seconds() if vtt_start else 0.0
            (staging / "teams.json").write_text(json.dumps({"vtt_offset": offset}), encoding="utf-8")
        info = meeting_info(meeting, rec, attendees, user.get("displayName", ""), several)
        with db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if _imported(conn, rec):  # another pass got there first
                    conn.execute("ROLLBACK")
                    return 0
                cur = conn.execute(
                    "INSERT INTO meetings (title, info, media, owner, created, updated) VALUES (?, ?, ?, ?, ?, ?)",
                    (info["title"], json.dumps(info, ensure_ascii=False), "media.mp4", source["owner"],
                     db.now(), db.now()))
                meeting_id = int(cur.lastrowid)
                folder = store.folder(meeting_id)
                folder.mkdir(parents=True, exist_ok=True)
                for f in staging.iterdir():
                    f.replace(folder / f.name)
                conn.execute("INSERT INTO teams_imports (teams_meeting, recording, source, meeting, created) "
                             "VALUES (?, ?, ?, ?, ?)", (rec.meeting_id, rec.id, source["id"], meeting_id, db.now()))
                db.enqueue(conn, meeting_id, "process")
                db.audit(conn, "teams", "import rakaman Teams", meeting_id,
                         f"{source['upn']} ({size / 2**20:.0f} MB, {len(attendees)} hadir)")
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        log.info("imported %s → meeting %d (%.1f MB)", info["title"], meeting_id, size / 2**20)
        return meeting_id
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def poll_source(g: GraphClient, source: dict[str, Any]) -> int:
    """One organiser; returns how many recordings were imported. Errors are
    stored on the source for the Pentadbir page, then the next one is tried."""
    imported = 0
    error = ""
    try:
        user = g.user(source["upn"])
        since = datetime.now(timezone.utc) - timedelta(days=settings.GRAPH_LOOKBACK_DAYS)
        recs = g.recordings(user["id"], since)
        per_meeting: dict[str, int] = {}
        for r in recs:
            per_meeting[r.meeting_id] = per_meeting.get(r.meeting_id, 0) + 1
        for rec in recs:
            if _stop:
                break
            with db.connect() as conn:
                if _imported(conn, rec):
                    continue
            if rec.end is None:  # still recording or still processing in Teams
                continue
            try:
                if import_recording(g, source, user, rec, per_meeting[rec.meeting_id] > 1):
                    imported += 1
            except Exception as exc:  # noqa: BLE001 — keep going; retried next pass
                log.exception("recording %s of %s", rec.id[:12], source["upn"])
                error = _describe(exc)
    except Exception as exc:  # noqa: BLE001
        log.exception("source %s", source["upn"])
        error = _describe(exc)
    with db.connect() as conn:
        conn.execute("UPDATE teams_sources SET checked = ?, error = ? WHERE id = ?",
                     (db.now(), error, source["id"]))
    return imported


def _describe(exc: Exception) -> str:
    text = str(exc)
    if "application access policy" in text.lower():
        text = "Polisi akses aplikasi Teams belum diberikan kepada penganjur ini. " + text
    return text[:500]


def poll_once(g: GraphClient) -> int:
    with db.connect() as conn:
        sources = [dict(r) for r in conn.execute("SELECT * FROM teams_sources WHERE active = 1 ORDER BY id")]
    return sum(poll_source(g, s) for s in sources if not _stop)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Import Teams recordings into MoM")
    parser.add_argument("--once", action="store_true", help="one pass, then exit")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)
    db.init()
    shutil.rmtree(STAGING, ignore_errors=True)  # partial downloads from a previous run
    g = GraphClient.from_env()
    log.info("Teams poller ready: every %g min, last %d days", settings.GRAPH_POLL_MINUTES,
             settings.GRAPH_LOOKBACK_DAYS)
    try:
        while True:
            n = poll_once(g)
            if n:
                log.info("pass done: %d imported", n)
            if args.once or _stop:
                return 0
            deadline = time.time() + settings.GRAPH_POLL_MINUTES * 60
            while time.time() < deadline and not _stop:
                time.sleep(1)
            if _stop:
                return 0
    finally:
        g.close()


if __name__ == "__main__":
    raise SystemExit(main())
