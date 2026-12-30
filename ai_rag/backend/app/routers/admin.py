"""User administration and the review dashboard counters.

Two things are worth knowing before editing this module.

* **The last administrator is protected.** Deactivating or demoting an admin is refused
  with 409 when no other *active* admin would remain. The check and the write share one
  transaction and the row is taken ``FOR UPDATE``, so two concurrent demotions cannot both
  observe a surviving peer and lock everybody out of the system.
* **Statistics are department-scoped in SQL.** Every aggregate carries the same
  ``$1::bool OR <dept column> = ANY($2::int[])`` predicate: the boolean is the caller's
  admin flag (admin statistics cover the whole installation, including retired
  departments), the array is ``security.dept_scope``. An editor therefore sees counters for
  their own departments only, and no aggregate is ever trimmed in Python.

``ratings_by_day`` keys on the day the *question* was asked, not the day it was rated, so a
day's buckets add up to that day's query count and ``unrated`` is meaningful.
"""

from __future__ import annotations

from typing import Any

import asyncpg
from anyio import to_thread
from fastapi import APIRouter, HTTPException, status

from .. import db, schemas, security, text
from .auth import user_out, user_query

router = APIRouter(prefix="/admin", tags=["admin"])


# ----------------------------------------------------------------------------------- users


@router.get("/users", response_model=list[schemas.UserOut])
async def list_users(user: security.AdminDep) -> list[schemas.UserOut]:
    rows = await db.fetch(user_query())
    return [user_out(r) for r in rows]


async def _replace_memberships(
    conn: asyncpg.Connection, user_id: int, dept_ids: list[int]
) -> None:
    """Set the membership set to exactly ``dept_ids`` inside the caller's transaction."""
    await conn.execute("DELETE FROM user_departments WHERE user_id = $1", user_id)
    if dept_ids:
        await conn.execute(
            """
            INSERT INTO user_departments (user_id, dept_id)
            SELECT $1, d.id FROM departments d WHERE d.id = ANY($2::int[])
            """,
            user_id,
            sorted(set(dept_ids)),
        )


@router.post("/users", response_model=schemas.UserOut, status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: schemas.UserCreate, user: security.AdminDep
) -> schemas.UserOut:
    username = payload.username.strip()
    if not username:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Username cannot be blank"
        )
    known = await db.fetchval(
        "SELECT count(*)::int FROM departments WHERE id = ANY($1::int[])",
        sorted(set(payload.dept_ids)),
    )
    if known != len(set(payload.dept_ids)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown department id"
        )
    password_hash = await to_thread.run_sync(security.hash_password, payload.password)
    try:
        async with db.transaction() as conn:
            new_id = await conn.fetchval(
                """
                INSERT INTO users (username, full_name, email, password_hash, role)
                VALUES (($1::text)::citext, $2, ($3::text)::citext, $4, $5)
                RETURNING id
                """,
                username,
                payload.full_name.strip(),
                (payload.email or "").strip() or None,
                password_hash,
                payload.role,
            )
            await _replace_memberships(conn, new_id, payload.dept_ids)
    except asyncpg.UniqueViolationError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Username {username!r} is already taken",
        ) from exc
    row = await db.fetchrow(user_query("u.id = $1"), new_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User disappeared after creation"
        )
    return user_out(row)


@router.patch("/users/{user_id}", response_model=schemas.UserOut)
async def update_user(
    user_id: int, payload: schemas.UserUpdate, user: security.AdminDep
) -> schemas.UserOut:
    if payload.dept_ids is not None:
        known = await db.fetchval(
            "SELECT count(*)::int FROM departments WHERE id = ANY($1::int[])",
            sorted(set(payload.dept_ids)),
        )
        if known != len(set(payload.dept_ids)):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown department id"
            )
    password_hash = (
        await to_thread.run_sync(security.hash_password, payload.password)
        if payload.password is not None
        else None
    )
    try:
        async with db.transaction() as conn:
            current = await conn.fetchrow(
                "SELECT id, role, is_active FROM users WHERE id = $1 FOR UPDATE", user_id
            )
            if current is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
                )
            new_role = payload.role if payload.role is not None else current["role"]
            new_active = (
                payload.is_active if payload.is_active is not None else current["is_active"]
            )
            loses_admin = current["role"] == "admin" and current["is_active"] and (
                new_role != "admin" or not new_active
            )
            if loses_admin:
                peers = await conn.fetchval(
                    """
                    SELECT count(*)::int FROM users
                    WHERE role = 'admin' AND is_active AND id <> $1
                    """,
                    user_id,
                )
                if not peers:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=(
                            "This is the last active administrator; promote another "
                            "administrator first"
                        ),
                    )
            await conn.execute(
                """
                UPDATE users SET
                  full_name = COALESCE($2, full_name),
                  email = CASE WHEN $3::bool THEN ($4::text)::citext ELSE email END,
                  password_hash = COALESCE($5, password_hash),
                  role = $6,
                  is_active = $7
                WHERE id = $1
                """,
                user_id,
                payload.full_name.strip() if payload.full_name is not None else None,
                payload.email is not None,
                (payload.email or "").strip() or None,
                password_hash,
                new_role,
                new_active,
            )
            if payload.dept_ids is not None:
                await _replace_memberships(conn, user_id, payload.dept_ids)
    except asyncpg.UniqueViolationError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Duplicate user record"
        ) from exc
    row = await db.fetchrow(user_query("u.id = $1"), user_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return user_out(row)


# ----------------------------------------------------------------------------------- stats

_COUNTERS_SQL = """
SELECT
  (SELECT count(*)::int FROM documents d
    WHERE d.deleted_at IS NULL AND ($1::bool OR d.dept_id = ANY($2::int[])))
    AS documents_total,
  (SELECT count(*)::int FROM documents d
    WHERE d.deleted_at IS NULL AND d.status = 'ready'
      AND ($1::bool OR d.dept_id = ANY($2::int[])))
    AS documents_ready,
  (SELECT count(*)::int FROM documents d
    WHERE d.deleted_at IS NULL AND d.status = 'failed'
      AND ($1::bool OR d.dept_id = ANY($2::int[])))
    AS documents_failed,
  (SELECT count(*)::int FROM chunks c
     JOIN documents d ON d.id = c.document_id
    WHERE d.deleted_at IS NULL AND ($1::bool OR c.dept_id = ANY($2::int[])))
    AS chunks_total,
  (SELECT count(*)::int FROM curated_answers ca
    WHERE ca.is_active AND ($1::bool OR ca.dept_id = ANY($2::int[])))
    AS curated_total,
  (SELECT count(*)::int FROM query_log q
    WHERE ($1::bool OR q.dept_ids && $2::int[]))
    AS queries_total,
  (SELECT count(*)::int FROM query_log q
    WHERE ($1::bool OR q.dept_ids && $2::int[])
      AND NOT EXISTS (SELECT 1 FROM answer_feedback af WHERE af.query_id = q.id))
    AS unreviewed_queries
"""

_RATINGS_SQL = """
WITH days AS (
  SELECT generate_series(current_date - interval '29 days', current_date, interval '1 day')::date
         AS day
),
scoped AS (
  SELECT q.id, q.asked_at::date AS day
  FROM query_log q
  WHERE q.asked_at >= current_date - interval '29 days'
    AND ($1::bool OR q.dept_ids && $2::int[])
),
latest AS (
  SELECT s.id, s.day,
         (SELECT af.rating FROM answer_feedback af
           WHERE af.query_id = s.id
           ORDER BY af.created_at DESC, af.id DESC
           LIMIT 1) AS rating
  FROM scoped s
)
SELECT d.day,
       count(l.id) FILTER (WHERE l.rating = 'correct')::int AS correct,
       count(l.id) FILTER (WHERE l.rating = 'partial')::int AS partial,
       count(l.id) FILTER (WHERE l.rating = 'wrong')::int   AS wrong,
       count(l.id) FILTER (WHERE l.rating IS NULL)::int     AS unrated
FROM days d
LEFT JOIN latest l ON l.day = d.day
GROUP BY d.day
ORDER BY d.day
"""

_DOWNVOTED_SQL = """
SELECT c.id AS chunk_id, c.document_id, d.title, c.dept_id, c.page_no, c.heading_path,
       left(c.text, 1000) AS text, s.pos_votes, s.neg_votes
FROM chunk_stats s
JOIN chunks c    ON c.id = s.chunk_id
JOIN documents d ON d.id = c.document_id
WHERE s.neg_votes > 0
  AND d.deleted_at IS NULL
  AND ($1::bool OR c.dept_id = ANY($2::int[]))
ORDER BY (s.neg_votes - s.pos_votes) DESC, s.neg_votes DESC, c.id
LIMIT 10
"""

# ``citations`` is written by the chat endpoint and is always a JSON array, but a hand-fixed
# row must not be able to abort the whole dashboard, hence the jsonb_typeof guard.
_UNCITED_SQL = """
WITH cited AS (
  SELECT DISTINCT (c->>'document_id')::bigint AS document_id
  FROM query_log q
  CROSS JOIN LATERAL jsonb_array_elements(
    CASE WHEN jsonb_typeof(q.citations) = 'array' THEN q.citations ELSE '[]'::jsonb END
  ) AS c
  WHERE q.citations IS NOT NULL
)
SELECT d.id, d.title, d.dept_id, d.upload_datetime, d.chunk_count
FROM documents d
WHERE d.deleted_at IS NULL
  AND d.status = 'ready'
  AND ($1::bool OR d.dept_id = ANY($2::int[]))
  AND NOT EXISTS (SELECT 1 FROM cited x WHERE x.document_id = d.id)
ORDER BY d.upload_datetime DESC, d.id DESC
LIMIT 20
"""


@router.get("/stats", response_model=schemas.AdminStats)
async def admin_stats(user: security.EditorDep) -> schemas.AdminStats:
    scope: list[int] = await security.dept_scope(user)
    args: tuple[Any, ...] = (user.is_admin, scope)

    counters = await db.fetchrow(_COUNTERS_SQL, *args)
    if counters is None:  # a scalar subquery row always exists
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Statistics query returned no row",
        )
    rating_rows = await db.fetch(_RATINGS_SQL, *args)
    downvoted_rows = await db.fetch(_DOWNVOTED_SQL, *args)
    uncited_rows = await db.fetch(_UNCITED_SQL, *args)

    return schemas.AdminStats(
        documents_total=counters["documents_total"],
        documents_ready=counters["documents_ready"],
        documents_failed=counters["documents_failed"],
        chunks_total=counters["chunks_total"],
        curated_total=counters["curated_total"],
        queries_total=counters["queries_total"],
        unreviewed_queries=counters["unreviewed_queries"],
        ratings_by_day=[
            schemas.RatingDay(
                day=r["day"],
                correct=r["correct"],
                partial=r["partial"],
                wrong=r["wrong"],
                unrated=r["unrated"],
            )
            for r in rating_rows
        ],
        most_downvoted_chunks=[
            schemas.DownvotedChunk(
                chunk_id=r["chunk_id"],
                document_id=r["document_id"],
                title=r["title"],
                dept_id=r["dept_id"],
                page_no=r["page_no"],
                heading_path=r["heading_path"],
                snippet=text.snippet(r["text"]),
                pos_votes=r["pos_votes"],
                neg_votes=r["neg_votes"],
            )
            for r in downvoted_rows
        ],
        uncited_documents=[
            schemas.UncitedDocument(
                id=r["id"],
                title=r["title"],
                dept_id=r["dept_id"],
                upload_datetime=r["upload_datetime"],
                chunk_count=r["chunk_count"],
            )
            for r in uncited_rows
        ],
    )
