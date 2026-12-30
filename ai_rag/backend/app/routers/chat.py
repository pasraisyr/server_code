"""``POST /chat`` — the streaming answer endpoint (plan 7.6).

Three invariants shape this module:

* the ``done`` frame carries a **real** ``query_log.id``, so the row is inserted before
  that frame is written, not after the response has been flushed;
* a ``query_log`` row is written for every asked question — including one that failed
  mid-stream or whose browser hung up — otherwise the review history and the
  needs-review queue silently lose the exact answers that need attention;
* the upstream completion is an httpx stream, so it is closed explicitly. When the client
  disconnects, the request task is already being cancelled and ``await`` inside the
  generator's cleanup path cannot be relied on, so the closing insert and the stream close
  are handed to detached tasks that outlive the response.

SSE framing is ``event: <name>\\ndata: <json>\\n\\n``; every payload goes through
``json.dumps``, which escapes control characters, so a chunk of Markdown containing
newlines can never break out of its ``data:`` line.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Coroutine
from dataclasses import dataclass, field
from typing import Any

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import StreamingResponse

from .. import db, schemas, security
from ..config import settings
from ..services import llm, retrieval
from ..text import normalize_question

log = logging.getLogger("rag.chat")

router = APIRouter(prefix="", tags=["chat"])

SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}

_INSERT_QUERY_LOG = """
INSERT INTO query_log
    (user_id, question, dept_ids, model, expanded, answer_md, citations, retrieved,
     curated_answer_id, latency_ms, error)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
RETURNING id
"""

# Detached cleanup tasks are kept referenced until they finish; the event loop only holds
# weak references, so dropping the handle would let them be garbage-collected mid-await.
_detached: set[asyncio.Task[Any]] = set()


def _detach(coro: Coroutine[Any, Any, Any]) -> None:
    task = asyncio.create_task(coro)
    _detached.add(task)
    task.add_done_callback(_detached.discard)


def _frame(event: str, payload: Any) -> str:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event}\ndata: {body}\n\n"


def _describe(exc: BaseException) -> str:
    detail = str(exc).strip()
    return f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__


def _resolve_model(requested: str | None) -> str:
    """Effective model name. Unknown names fall back instead of failing the request."""
    if requested and requested in settings.chat_model_list:
        return requested
    return settings.chat_model


def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


@dataclass(slots=True)
class _ChatLog:
    """Everything the ``query_log`` row needs, accumulated as the answer is produced."""

    user_id: int
    question: str
    dept_ids: list[int]
    model: str
    expanded: dict[str, str] | None = None
    citations: list[dict[str, Any]] | None = None
    retrieved: list[dict[str, Any]] | None = None
    curated_answer_id: int | None = None
    latency_ms: int | None = None
    error: str | None = None
    parts: list[str] = field(default_factory=list)

    @property
    def answer_md(self) -> str | None:
        return "".join(self.parts) or None


async def _insert(record: _ChatLog) -> int:
    return await db.fetchval(
        _INSERT_QUERY_LOG,
        record.user_id,
        record.question,
        record.dept_ids,
        record.model,
        record.expanded,
        record.answer_md,
        record.citations,
        record.retrieved,
        record.curated_answer_id,
        record.latency_ms,
        record.error,
    )


async def _insert_quietly(record: _ChatLog) -> None:
    try:
        await _insert(record)
    except Exception:  # noqa: BLE001 - detached cleanup must never raise into the loop
        log.exception("failed to record query_log row for user %s", record.user_id)


async def _aclose_quietly(stream: AsyncIterator[str]) -> None:
    aclose = getattr(stream, "aclose", None)
    if aclose is None:
        return
    try:
        await aclose()
    except Exception:  # noqa: BLE001 - the upstream socket is being abandoned anyway
        log.debug("upstream chat stream close failed", exc_info=True)


async def _events(
    user: security.CurrentUser,
    dept_ids: list[int],
    question: str,
    model: str,
    top_k: int | None,
) -> AsyncIterator[str]:
    started = time.perf_counter()
    record = _ChatLog(
        user_id=user.id, question=question, dept_ids=dept_ids, model=model
    )
    stream: AsyncIterator[str] | None = None
    persist_attempted = False
    try:
        try:
            result = await retrieval.retrieve(question, dept_ids, top_k=top_k)
            record.expanded = result.expanded
            record.citations = [
                c.model_dump(mode="json")
                for c in retrieval.to_citations(result.chunks)
            ]
            record.retrieved = [
                {
                    "chunk_id": c.chunk_id,
                    "vec_rank": c.vec_rank,
                    "fts_rank": c.fts_rank,
                    "score": round(c.score, 6),
                }
                for c in result.chunks
            ]

            best = max(result.curated, key=lambda m: m.cosine, default=None)
            pinned = [
                m
                for m in result.curated
                if m.cosine >= settings.curated_context_threshold
            ][: settings.curated_top_k]
            if best is not None and best.cosine >= settings.curated_exact_threshold:
                record.curated_answer_id = best.id
                hit = retrieval.to_curated_hits([best])[0]
                yield _frame("verified", hit.model_dump(mode="json"))

            yield _frame("citations", record.citations)

            messages = llm.build_messages(question, result.chunks, pinned)
            stream = llm.stream_chat(messages, model=model)
            async for delta in stream:
                if not delta:
                    continue
                record.parts.append(delta)
                yield _frame("token", {"t": delta})
            stream = None  # exhausted: nothing left to close
        except (asyncio.CancelledError, GeneratorExit):
            record.error = "Client disconnected before the answer completed"
            raise
        except Exception as exc:  # noqa: BLE001 - reported to the client and to the log
            record.error = _describe(exc)
            log.exception("chat failed for user %s", user.id)
            yield _frame("error", {"detail": record.error})

        record.latency_ms = _elapsed_ms(started)
        persist_attempted = True
        query_id: int | None
        try:
            query_id = await _insert(record)
        except Exception:  # noqa: BLE001 - the answer is still worth delivering
            log.exception("failed to record query_log row for user %s", user.id)
            query_id = None
            yield _frame("error", {"detail": "Failed to record this query"})
        yield _frame("done", {"query_id": query_id, "latency_ms": record.latency_ms})
    finally:
        if not persist_attempted:
            record.latency_ms = _elapsed_ms(started)
            _detach(_insert_quietly(record))
        if stream is not None:
            _detach(_aclose_quietly(stream))


@router.post("/chat", response_class=StreamingResponse)
async def chat(
    payload: schemas.ChatRequest,
    user: security.CurrentUserDep,
) -> StreamingResponse:
    """Stream an answer as SSE: ``verified?`` → ``citations`` → ``token*`` → ``done``."""
    dept_ids = await security.resolve_requested_depts(user, payload.dept_ids)
    question = normalize_question(payload.question)
    if not question:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Question is empty"
        )
    return StreamingResponse(
        _events(user, dept_ids, question, _resolve_model(payload.model), payload.top_k),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )
