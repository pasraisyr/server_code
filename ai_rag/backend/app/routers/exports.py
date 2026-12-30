"""Answer export endpoint.

The export is re-rendered from the *stored* ``query_log.answer_md`` and
``query_log.citations``, never from a fresh retrieval, so a downloaded file always matches
what was recorded and audited for that query id.

Access is decided inside the SQL statement: a non-admin sees a row only if it is their own
query *and* its departments still intersect their scope. Both misses collapse into the
same 404 — a 403 would confirm that someone else's query id exists.

Rendering is CPU-bound (reportlab/python-pptx build whole files in memory), so it runs in
the threadpool instead of blocking the event loop.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Path, Query, status
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from .. import db
from ..schemas import ExportFormat
from ..security import CurrentUserDep, dept_scope
from ..services import exporters

router = APIRouter(prefix="/exports", tags=["exports"])

_QUERY_SQL = """
SELECT q.id,
       q.asked_at,
       q.question,
       q.model,
       q.answer_md,
       q.citations,
       q.curated_answer_id,
       u.username::text AS username,
       u.full_name
  FROM query_log q
  JOIN users u ON u.id = q.user_id
 WHERE q.id = $1
   AND ($2::boolean OR (q.user_id = $3 AND q.dept_ids && $4::int[]))
"""

_CURATED_SQL = """
SELECT c.id,
       c.question,
       c.answer_md,
       c.updated_at,
       d.code AS dept_code,
       COALESCE(NULLIF(u.full_name, ''), u.username::text) AS curated_by
  FROM curated_answers c
  JOIN departments d ON d.id = c.dept_id
  LEFT JOIN users u ON u.id = c.created_by
 WHERE c.id = $1
   AND c.dept_id = ANY($2::int[])
"""


@router.get("/{query_id}", response_class=StreamingResponse)
async def export_answer(
    user: CurrentUserDep,
    query_id: Annotated[int, Path(ge=1)],
    fmt: Annotated[ExportFormat, Query(alias="format")] = "pdf",
    include_sources: Annotated[bool, Query()] = True,
) -> StreamingResponse:
    """Download a past answer as pdf/docx/xlsx/pptx/txt/md."""
    scope = await dept_scope(user)
    row = await db.fetchrow(_QUERY_SQL, query_id, user.is_admin, user.id, scope)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Query not found"
        )

    answer_md = (row["answer_md"] or "").strip()
    if not answer_md:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This query has no stored answer to export",
        )

    stored = row["citations"]
    citations: list[dict[str, Any]] = (
        [c for c in stored if isinstance(c, dict)] if isinstance(stored, list) else []
    )

    verified: list[dict[str, Any]] = []
    if row["curated_answer_id"] is not None:
        curated = await db.fetchrow(_CURATED_SQL, row["curated_answer_id"], scope)
        if curated is not None:
            verified.append(
                {
                    "id": curated["id"],
                    "question": curated["question"],
                    "answer_md": curated["answer_md"],
                    "curated_by": curated["curated_by"],
                    "updated_at": curated["updated_at"],
                    "dept_code": curated["dept_code"],
                }
            )

    meta: dict[str, Any] = {
        "query_id": row["id"],
        "asked_at": row["asked_at"],
        "username": row["full_name"] or row["username"],
        "model": row["model"],
        "verified": verified,
    }

    payload = await run_in_threadpool(
        exporters.render,
        fmt,
        question=row["question"],
        answer_md=answer_md,
        citations=citations,
        include_sources=include_sources,
        meta=meta,
    )

    filename = f"jawapan-{query_id}.{fmt}"
    return StreamingResponse(
        iter((payload,)),
        media_type=exporters.MEDIA_TYPES[fmt],
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(len(payload)),
            "Cache-Control": "no-store",
        },
    )
