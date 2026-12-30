"""GPU worker: takes queued jobs from SQLite one at a time.

    python -m server.worker

  process   media → transcript.json → minutes.json
  minutes   transcript.json (as edited in the UI) → minutes.json

Models are loaded per job and freed after it, so between jobs the worker
holds no GPU memory and voice_chat keeps the whole headroom.
"""

from __future__ import annotations

import json
import logging
import signal
import time
from typing import Any

from mom import minutes as minutes_mod
from mom import graph, pipeline, transcript

from . import db, settings, store

log = logging.getLogger("mom.worker")
_stop = False


def _on_signal(signum: int, _frame: Any) -> None:
    global _stop
    log.info("signal %d: stopping after the current job", signum)
    _stop = True


def run_minutes(meeting_id: int, info: dict[str, Any], progress: pipeline.Progress, client: Any = None) -> None:
    segments = transcript.load(store.transcript_path(meeting_id))
    record = pipeline.write_minutes(
        segments,
        store.meeting_of(info),
        lang=info["lang"],
        agenda=info["agenda"],
        speaker_names=info["speaker_names"],
        glossary=minutes_mod.load_glossary(settings.GLOSSARY_PATH),
        client=client,
        progress=progress,
    )
    store.write_json(store.minutes_path(meeting_id), record)


def teams_speaker_names(meeting_id: int, segments: list[transcript.Segment]) -> dict[str, str]:
    """Penutur N → name from Teams' own transcript, saved by the Teams import
    (server/teams.py). {} for uploads and meetings without transcription."""
    folder = store.folder(meeting_id)
    vtt = folder / "teams.vtt"
    if not vtt.exists():
        return {}
    meta = store.read_json(folder / "teams.json") or {}
    names = graph.speaker_names(segments, graph.parse_vtt(vtt.read_text(encoding="utf-8")),
                                offset=float(meta.get("vtt_offset", 0.0)))
    log.info("meeting %d: Teams transcript named %d speaker(s)", meeting_id, len(names))
    return names


def run_job(job: dict[str, Any], client: Any = None) -> None:
    meeting_id = job["meeting"]
    with db.connect() as conn:
        row = db.meeting_row(conn, meeting_id)
    if row is None:
        raise RuntimeError("mesyuarat telah dipadam")
    info = store.clean_info(row["info"])

    def progress(stage: str) -> None:
        with db.connect() as conn:
            db.set_stage(conn, job["id"], stage)

    if job["kind"] == "process":
        if not row["media"]:
            raise RuntimeError("tiada fail rakaman")
        segments, meta = pipeline.transcribe(
            store.folder(meeting_id) / row["media"],
            diarize=info["diarize"],
            num_speakers=info["num_speakers"],
            progress=progress,
        )
        if not segments:
            raise RuntimeError("tiada ucapan dikesan dalam rakaman")
        path = store.transcript_path(meeting_id)
        transcript.save(segments, path.with_suffix(".json.tmp"), **meta)
        path.with_suffix(".json.tmp").replace(path)
        names = teams_speaker_names(meeting_id, segments)
        with db.connect() as conn:
            conn.execute("UPDATE meetings SET duration = ?, updated = ? WHERE id = ?",
                         (meta["duration"], db.now(), meeting_id))
            # Re-read: the details may have been edited while this job ran.
            current = db.meeting_row(conn, meeting_id)
            if names and current and not current["info"].get("speaker_names"):
                info = store.clean_info({**current["info"], "speaker_names": names})
                conn.execute("UPDATE meetings SET info = ? WHERE id = ?",
                             (json.dumps(info, ensure_ascii=False), meeting_id))
    elif job["kind"] != "minutes":
        raise RuntimeError(f"unknown job kind {job['kind']!r}")
    run_minutes(meeting_id, info, progress, client)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)
    db.init()
    with db.connect() as conn:
        if n := db.fail_orphans(conn):
            log.warning("marked %d interrupted job(s) as failed", n)
    log.info("worker ready (data %s)", settings.DATA_DIR)

    while not _stop:
        with db.connect() as conn:
            job = db.claim_job(conn)
        if job is None:
            time.sleep(settings.WORKER_POLL_SECONDS)
            continue
        t0 = time.time()
        log.info("job %d: %s meeting %d", job["id"], job["kind"], job["meeting"])
        error = ""
        try:
            run_job(job)
        except Exception as exc:  # noqa: BLE001 — record it, keep serving the queue
            log.exception("job %d failed", job["id"])
            error = f"{type(exc).__name__}: {exc}"[:2000]
        with db.connect() as conn:
            db.finish_job(conn, job["id"], error)
            db.audit(conn, "worker", f"job {job['kind']} {'gagal' if error else 'selesai'}",
                     job["meeting"], error or f"{time.time() - t0:.0f}s")
        log.info("job %d %s in %.0fs", job["id"], "failed" if error else "done", time.time() - t0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
