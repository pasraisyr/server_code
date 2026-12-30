"""Ingestion + crawl worker (``python -m app.worker``).

One process, one item at a time, in a strict priority order: a pending document is always
taken before a due web source, so a 500-page crawl never starves an editor's upload. Never
more than one Docling conversion at any moment — see ``services/ingest.py`` for why that is
a correctness requirement and not just a resource decision.

Nothing here may raise out of the loop: every document and every source is wrapped, the
failure is written to that row, and the loop continues. Rows left in ``processing`` (or runs
left ``running``) by a crash are reset at startup. SIGINT/SIGTERM finish the current item,
then close the pool — systemd's default ``KillMode=control-group`` sends SIGTERM, and
cutting a conversion mid-transaction is what leaves the stuck rows in the first place.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
from typing import Any

from . import db
from .config import settings
from .services import embeddings, ingest, scraper
from .services.ingest import Ingestor

log = logging.getLogger("rag.worker")

_CLAIM_DOCUMENT_SQL = """
UPDATE documents SET status = 'processing', error_message = NULL, updated_at = now()
WHERE id = (SELECT id FROM documents WHERE status = 'pending'
            ORDER BY upload_datetime FOR UPDATE SKIP LOCKED LIMIT 1)
RETURNING id, dept_id, title, original_filename, filepath, mime_type, origin, source_url
"""

# Every column resolve_seeds() reads must be listed here. menu_label and seed_urls are
# easy to forget and fail silently: a menu source claimed without its label resolves to
# the seed page alone and the run still reports success.
_CLAIM_SOURCE_SQL = """
SELECT id, url, title, description, dept_id, mode, menu_label, seed_urls,
       max_depth, max_pages,
       include_patterns, exclude_patterns, follow_documents, schedule, created_by
  FROM web_sources
 WHERE is_enabled AND next_run_at <= now()
 ORDER BY next_run_at
   FOR UPDATE SKIP LOCKED
 LIMIT 1
"""

# Lease so a long crawl is not re-claimed on the next tick; _finish_run overwrites it with
# the real schedule when the run ends.
_LEASE_SOURCE_SQL = """
UPDATE web_sources
   SET next_run_at = now() + interval '1 hour', last_status = 'running', updated_at = now()
 WHERE id = $1
"""


def _configure_logging() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        stream=sys.stdout,
        format="%(asctime)s %(levelname)-7s %(name)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


async def _reset_stuck_rows() -> None:
    documents = await db.execute(
        "UPDATE documents SET status = 'pending', updated_at = now() WHERE status = 'processing'"
    )
    runs = await db.execute(
        """
        UPDATE web_source_runs
           SET status = 'failed', finished_at = now(),
               error = coalesce(error, 'worker restarted during this run')
         WHERE status = 'running'
        """
    )
    log.info("startup reset: documents %s, web_source_runs %s", documents, runs)


async def _ingest_next(ingestor: Ingestor) -> bool:
    """Claim and ingest one pending document. Returns False when none is pending."""
    row = await db.fetchrow(_CLAIM_DOCUMENT_SQL)
    if row is None:
        return False
    doc: dict[str, Any] = dict(row)
    document_id = int(doc["id"])
    log.info("document %s claimed (%s)", document_id, doc["original_filename"])
    try:
        await ingestor.ingest(doc)
    except Exception as exc:  # noqa: BLE001 - one bad document must not stop the worker
        log.exception("document %s ingestion crashed", document_id)
        try:
            await ingest.mark_failed(document_id, f"{type(exc).__name__}: {exc}")
        except Exception:  # noqa: BLE001 - database may be down; the reset handles it
            log.exception("document %s could not be marked failed", document_id)
    return True


async def _claim_source() -> tuple[dict[str, Any], int] | None:
    async with db.transaction() as conn:
        row = await conn.fetchrow(_CLAIM_SOURCE_SQL)
        if row is None:
            return None
        source_id = int(row["id"])
        await conn.execute(_LEASE_SOURCE_SQL, source_id)
        run_id = await conn.fetchval(
            "INSERT INTO web_source_runs (web_source_id) VALUES ($1) RETURNING id",
            source_id,
        )
    return dict(row), int(run_id)


async def _crawl_next() -> bool:
    """Claim and crawl one due web source. Returns False when none is due."""
    claimed = await _claim_source()
    if claimed is None:
        return False
    source, run_id = claimed
    log.info("web source %s claimed for run %s (%s)", source["id"], run_id, source["url"])
    try:
        await scraper.run_web_source(source, run_id)
    except Exception as exc:  # noqa: BLE001 - one unreachable URL must not stop the worker
        log.exception("web source %s run %s crashed", source["id"], run_id)
        try:
            await scraper.abandon_run(source, run_id, f"{type(exc).__name__}: {exc}")
        except Exception:  # noqa: BLE001
            log.exception("web source %s run %s could not be closed", source["id"], run_id)
    return True


async def _loop(ingestor: Ingestor, stop: asyncio.Event) -> None:
    poll = max(0.1, settings.worker_poll_seconds)
    while not stop.is_set():
        try:
            worked = await _ingest_next(ingestor)
            if not worked and not stop.is_set():
                worked = await _crawl_next()
        except Exception:  # noqa: BLE001 - claim queries themselves can fail transiently
            log.exception("worker tick failed")
            worked = False
        if worked:
            continue
        try:
            await asyncio.wait_for(stop.wait(), timeout=poll)
        except TimeoutError:
            pass


def _install_signal_handlers(loop: asyncio.AbstractEventLoop, stop: asyncio.Event) -> None:
    def request_stop(signame: str) -> None:
        if not stop.is_set():
            log.info("%s received; finishing the current item then exiting", signame)
        stop.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, request_stop, sig.name)
        except NotImplementedError:  # pragma: no cover - non-POSIX
            signal.signal(sig, lambda *_args, _s=sig: request_stop(_s.name))


async def _amain() -> None:
    await db.create_pool()
    try:
        await _reset_stuck_rows()
        stop = asyncio.Event()
        _install_signal_handlers(asyncio.get_running_loop(), stop)
        # Model loading takes tens of seconds; off the loop so signals still land.
        ingestor: Ingestor = await asyncio.to_thread(Ingestor)
        if stop.is_set():
            return
        log.info("worker started (poll=%.1fs)", settings.worker_poll_seconds)
        await _loop(ingestor, stop)
    finally:
        await embeddings.aclose()
        await db.close_pool()
        log.info("worker stopped")


def main() -> None:
    _configure_logging()
    try:
        asyncio.run(_amain())
    except KeyboardInterrupt:  # pragma: no cover - handled via signal handler normally
        log.info("interrupted")


if __name__ == "__main__":
    main()
