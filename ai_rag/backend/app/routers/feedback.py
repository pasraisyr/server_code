"""Feedback capture and the review surfaces behind it (plan 7.8, 9.1 and 9.2).

Two rules are enforced here and nowhere else:

* **Scope** — a query is visible when its ``dept_ids`` array *overlaps* the caller's
  department scope (``&&``). The overlap is evaluated by Postgres inside every statement,
  never by filtering rows in Python, so a query belonging to another department cannot be
  read, rated or counted.
* **Who may rate** — a viewer may rate only the queries it asked; an editor or admin may
  rate anything inside its departments. Ratings are per user (``UNIQUE (query_id,
  user_id)``), so an editor's verdict updates its own row and never overwrites the
  original user's.

``GET /queries`` and ``GET /feedback/queue`` return the same row shape (``QueryLogOut``);
the queue is just the filter "latest rating is wrong or partial and nothing has been
curated from it yet", ordered oldest-first so nothing rots.
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Literal

import asyncpg
from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel

from .. import db, schemas, security

router = APIRouter(prefix="", tags=["feedback"])

RatingFilter = Literal["up", "down", "partial", "unrated", "any"]
CuratedFilter = Literal["yes", "no"]

# UI filter value -> answer_feedback.rating. ``unrated`` is handled separately (IS NULL).
_RATING_BY_FILTER: dict[str, str] = {
    "up": "correct",
    "down": "wrong",
    "partial": "partial",
}


class AnswerFeedbackAck(BaseModel):
    query_id: int
    rating: schemas.Rating


class ChunkFeedbackAck(BaseModel):
    query_id: int
    chunk_id: int
    verdict: schemas.Verdict


_ANSWER_GUARD_SQL = """
SELECT q.user_id
FROM query_log q
WHERE q.id = $1 AND q.dept_ids && $2::int[]
"""

_CHUNK_GUARD_SQL = """
SELECT q.user_id, COALESCE(q.citations @> $3::jsonb, false) AS cited
FROM query_log q
WHERE q.id = $1 AND q.dept_ids && $2::int[]
"""

_UPSERT_ANSWER_SQL = """
INSERT INTO answer_feedback (query_id, user_id, rating, comment)
VALUES ($1, $2, $3, $4)
ON CONFLICT (query_id, user_id) DO UPDATE
   SET rating = EXCLUDED.rating,
       comment = EXCLUDED.comment,
       created_at = now()
"""

_UPSERT_CHUNK_SQL = """
INSERT INTO chunk_feedback (query_id, chunk_id, user_id, verdict)
VALUES ($1, $2, $3, $4)
ON CONFLICT (query_id, chunk_id, user_id) DO UPDATE
   SET verdict = EXCLUDED.verdict,
       created_at = now()
"""

# One correlated lateral aggregates every rating of a query: the count and the newest
# verdict in a single pass. ``array_agg(...)[1]`` yields NULL for an unrated query, which
# is exactly what the ``unrated`` filter tests.
_ROWS_SQL = """
SELECT q.id, q.user_id, u.username::text AS username, q.asked_at, q.question,
       q.dept_ids, q.model,
       q.expanded, q.answer_md, q.citations, q.curated_answer_id, q.latency_ms, q.error,
       mine.rating AS my_rating,
       fb.latest_rating,
       COALESCE(fb.rating_count, 0) AS rating_count,
       (cur.id IS NOT NULL) AS has_curated,
       COUNT(*) OVER () AS total_count
FROM query_log q
JOIN users u ON u.id = q.user_id
LEFT JOIN answer_feedback mine ON mine.query_id = q.id AND mine.user_id = $2
LEFT JOIN LATERAL (
    SELECT COUNT(*)::int AS rating_count,
           (array_agg(af.rating ORDER BY af.created_at DESC, af.id DESC))[1]
               AS latest_rating
    FROM answer_feedback af
    WHERE af.query_id = q.id
) fb ON true
LEFT JOIN LATERAL (
    SELECT ca.id
    FROM curated_answers ca
    WHERE ca.origin_query_id = q.id AND ca.is_active
    ORDER BY ca.id
    LIMIT 1
) cur ON true
WHERE q.dept_ids && $1::int[]
"""


def _to_out(row: asyncpg.Record) -> schemas.QueryLogOut:
    data: dict[str, Any] = dict(row)
    data.pop("total_count", None)
    return schemas.QueryLogOut(**data)


async def _authorize(
    user: security.CurrentUser, query_id: int, chunk_id: int | None = None
) -> asyncpg.Record:
    """Return the query row the caller is allowed to rate, or raise 400/403."""
    scope = await security.dept_scope(user)
    if chunk_id is None:
        row = await db.fetchrow(_ANSWER_GUARD_SQL, query_id, scope)
    else:
        row = await db.fetchrow(
            _CHUNK_GUARD_SQL, query_id, scope, [{"chunk_id": chunk_id}]
        )
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Query is outside this user's departments",
        )
    if not user.is_editor and row["user_id"] != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Viewers may rate only their own queries",
        )
    if chunk_id is not None and not row["cited"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Chunk is not one of this query's citations",
        )
    return row


@router.post("/feedback/answer", response_model=AnswerFeedbackAck)
async def rate_answer(
    payload: schemas.AnswerFeedbackRequest,
    user: security.CurrentUserDep,
) -> AnswerFeedbackAck:
    await _authorize(user, payload.query_id)
    comment = (payload.comment or "").strip() or None
    await db.execute(
        _UPSERT_ANSWER_SQL, payload.query_id, user.id, payload.rating, comment
    )
    return AnswerFeedbackAck(query_id=payload.query_id, rating=payload.rating)


@router.post("/feedback/chunk", response_model=ChunkFeedbackAck)
async def rate_chunk(
    payload: schemas.ChunkFeedbackRequest,
    user: security.CurrentUserDep,
) -> ChunkFeedbackAck:
    await _authorize(user, payload.query_id, payload.chunk_id)
    try:
        await db.execute(
            _UPSERT_CHUNK_SQL,
            payload.query_id,
            payload.chunk_id,
            user.id,
            payload.verdict,
        )
    except asyncpg.ForeignKeyViolationError as exc:
        # The document was reindexed or deleted after the answer was produced, so the
        # cited chunk id no longer exists.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Chunk no longer exists; the document has been reindexed",
        ) from exc
    return ChunkFeedbackAck(
        query_id=payload.query_id, chunk_id=payload.chunk_id, verdict=payload.verdict
    )


async def _query_page(
    user: security.CurrentUser,
    *,
    dept_id: int | None,
    date_from: dt.date | None,
    date_to: dt.date | None,
    user_id: int | None,
    rating: RatingFilter,
    curated: CuratedFilter | None,
    q: str | None,
    page: int,
    page_size: int,
    needs_review: bool,
) -> schemas.QueryLogPage:
    scope = await security.resolve_requested_depts(
        user, [dept_id] if dept_id is not None else None
    )
    args: list[Any] = [scope, user.id]
    where: list[str] = []

    def param(value: Any) -> str:
        args.append(value)
        return f"${len(args)}"

    if date_from is not None:
        where.append(f"q.asked_at >= {param(date_from)}::date")
    if date_to is not None:
        where.append(f"q.asked_at < ({param(date_to)}::date + 1)")
    if user_id is not None:
        where.append(f"q.user_id = {param(user_id)}")
    if q:
        where.append(f"q.question ILIKE '%' || {param(q)} || '%'")
    if needs_review:
        where.append("fb.latest_rating IN ('wrong', 'partial')")
        where.append("cur.id IS NULL")
    else:
        if rating == "unrated":
            where.append("fb.latest_rating IS NULL")
        elif rating in _RATING_BY_FILTER:
            where.append(f"fb.latest_rating = {param(_RATING_BY_FILTER[rating])}")
        if curated == "yes":
            where.append("cur.id IS NOT NULL")
        elif curated == "no":
            where.append("cur.id IS NULL")

    order = "ASC" if needs_review else "DESC"
    sql = _ROWS_SQL
    if where:
        sql += "  AND " + "\n  AND ".join(where) + "\n"
    sql += (
        f"ORDER BY q.asked_at {order}, q.id {order}\n"
        f"LIMIT {param(page_size)} OFFSET {param((page - 1) * page_size)}"
    )

    rows = await db.fetch(sql, *args)
    total = int(rows[0]["total_count"]) if rows else 0
    return schemas.QueryLogPage(
        items=[_to_out(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/queries", response_model=schemas.QueryLogPage)
async def list_queries(
    user: security.EditorDep,
    dept_id: int | None = None,
    date_from: dt.date | None = Query(default=None, alias="from"),
    date_to: dt.date | None = Query(default=None, alias="to"),
    user_id: int | None = None,
    rating: RatingFilter = "any",
    curated: CuratedFilter | None = None,
    q: str | None = Query(default=None, max_length=200),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
) -> schemas.QueryLogPage:
    """Paged history of asked questions, newest first, restricted to the caller's depts."""
    return await _query_page(
        user,
        dept_id=dept_id,
        date_from=date_from,
        date_to=date_to,
        user_id=user_id,
        rating=rating,
        curated=curated,
        q=q,
        page=page,
        page_size=page_size,
        needs_review=False,
    )


@router.get("/feedback/queue", response_model=schemas.QueryLogPage)
async def review_queue(
    user: security.EditorDep,
    dept_id: int | None = None,
    date_from: dt.date | None = Query(default=None, alias="from"),
    date_to: dt.date | None = Query(default=None, alias="to"),
    user_id: int | None = None,
    q: str | None = Query(default=None, max_length=200),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
) -> schemas.QueryLogPage:
    """Answers rated wrong or partial that nobody has curated yet, oldest first."""
    return await _query_page(
        user,
        dept_id=dept_id,
        date_from=date_from,
        date_to=date_to,
        user_id=user_id,
        rating="any",
        curated=None,
        q=q,
        page=page,
        page_size=page_size,
        needs_review=True,
    )
