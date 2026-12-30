"""Curated Q&A library — the human override channel over retrieved documents.

Two things are load-bearing here:

* **Route order.** ``/template.xlsx`` is registered before ``/{curated_id}``, otherwise the
  path parameter swallows it and the download 422s on int parsing.
* **Question embeddings are the identity of a row.** Every write path stores a vector of
  ``settings.embed_dim`` produced from the *normalized* question with ``kind="query"``, the
  same way ``/chat`` embeds a user question — that is what makes a curated answer findable
  (Step 9.4). ``PATCH`` therefore re-embeds only when the question text actually changed,
  and never leaves a row whose vector belongs to a different question.

Department scoping is done in SQL (``dept_id = ANY($n::int[])``) on every statement, so a
row outside the caller's departments is invisible rather than filtered afterwards.
"""

from __future__ import annotations

import io
from typing import Annotated, Any, Literal

import asyncpg
from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import StreamingResponse

from .. import db, formats, schemas, security, text
from ..config import settings
from ..services import embeddings, qa_import

router = APIRouter(prefix="/curated", tags=["curated"])

TEMPLATE_FILENAME = "templat-soalan-jawapan.xlsx"

CuratedSource = Literal["manual", "import"]

_COLUMNS = """
    c.id, c.question, c.answer_md, c.dept_id, d.code AS dept_code,
    c.source_document_ids, c.origin_query_id, c.source, c.ext_ref,
    c.in_eval, c.is_active, c.created_by, u.full_name AS created_by_name,
    c.created_at, c.updated_at
"""

_JOINS = """
FROM curated_answers c
JOIN departments d ON d.id = c.dept_id
JOIN users u ON u.id = c.created_by
"""

_LIST_SQL = f"""
SELECT {_COLUMNS}, (count(*) OVER ())::bigint AS total
{_JOINS}
WHERE c.dept_id = ANY($1::int[])
  AND ($2::text IS NULL OR c.source = $2::text)
  AND ($3::bool IS NULL OR c.is_active = $3::bool)
  AND ($4::text IS NULL OR c.question ILIKE $4::text OR c.answer_md ILIKE $4::text)
ORDER BY c.updated_at DESC, c.id DESC
LIMIT $5 OFFSET $6
"""

_ONE_SQL = f"""
SELECT {_COLUMNS}
{_JOINS}
WHERE c.id = $1 AND c.dept_id = ANY($2::int[])
"""

# ``id <> $3`` lets the same predicate serve create (pass 0) and update (pass the row id).
_DUPLICATE_SQL = """
SELECT id
  FROM curated_answers
 WHERE dept_id = $1
   AND is_active
   AND question_norm = lower(btrim(regexp_replace($2, '\\s+', ' ', 'g')))
   AND id <> $3
 LIMIT 1
"""

_INSERT_SQL = """
INSERT INTO curated_answers
    (question, answer_md, dept_id, source_document_ids, origin_query_id, source,
     ext_ref, in_eval, created_by, embedding)
VALUES ($1, $2, $3, $4::bigint[], $5, 'manual', $6, $7, $8, ($9::text)::vector)
RETURNING id
"""

_DUPLICATE_DETAIL = (
    "An active curated answer with the same question already exists in this department"
)


def _out(row: asyncpg.Record) -> schemas.CuratedOut:
    return schemas.CuratedOut(
        id=row["id"],
        question=row["question"],
        answer_md=row["answer_md"],
        dept_id=row["dept_id"],
        dept_code=row["dept_code"],
        source_document_ids=[int(i) for i in (row["source_document_ids"] or [])],
        origin_query_id=row["origin_query_id"],
        source=row["source"],
        ext_ref=row["ext_ref"],
        in_eval=row["in_eval"],
        is_active=row["is_active"],
        created_by=row["created_by"],
        created_by_name=row["created_by_name"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


async def _load(curated_id: int, dept_ids: list[int]) -> schemas.CuratedOut:
    row = await db.fetchrow(_ONE_SQL, curated_id, dept_ids)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Curated answer not found"
        )
    return _out(row)


async def _validate_documents(document_ids: list[int], dept_ids: list[int]) -> list[int]:
    """Keep only ids that exist inside the caller's departments; reject the rest."""
    ordered: list[int] = []
    for doc_id in document_ids:
        if doc_id not in ordered:
            ordered.append(doc_id)
    if not ordered:
        return []
    rows = await db.fetch(
        """
        SELECT id FROM documents
         WHERE id = ANY($1::bigint[])
           AND dept_id = ANY($2::int[])
           AND deleted_at IS NULL
        """,
        ordered,
        dept_ids,
    )
    found = {int(r["id"]) for r in rows}
    missing = [i for i in ordered if i not in found]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Unknown or inaccessible source document ids: "
                + ", ".join(str(i) for i in missing)
            ),
        )
    return ordered


async def _validate_origin_query(query_id: int, dept_ids: list[int]) -> None:
    exists = await db.fetchval(
        "SELECT 1 FROM query_log WHERE id = $1 AND dept_ids && $2::int[]",
        query_id,
        dept_ids,
    )
    if not exists:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="origin_query_id does not exist in this user's departments",
        )


async def _embed_question(question: str) -> str:
    """Embed a question with ``kind="query"`` and return its pgvector literal."""
    vector = await embeddings.embed_query(question)
    if len(vector) != settings.embed_dim:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=(
                f"Embedding service returned {len(vector)} dimensions, "
                f"expected {settings.embed_dim}"
            ),
        )
    return db.vector_literal(vector)


async def _reject_duplicate(dept_id: int, question: str, exclude_id: int) -> None:
    clash = await db.fetchval(_DUPLICATE_SQL, dept_id, question, exclude_id)
    if clash is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_DUPLICATE_DETAIL)


# --------------------------------------------------------------------------------- list


@router.get("", response_model=schemas.CuratedPage)
async def list_curated(
    user: security.EditorDep,
    dept_id: Annotated[int | None, Query()] = None,
    source: Annotated[CuratedSource | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    is_active: Annotated[bool | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 25,
) -> schemas.CuratedPage:
    dept_ids = await security.resolve_requested_depts(
        user, [dept_id] if dept_id is not None else None
    )
    needle = f"%{q.strip()}%" if q and q.strip() else None
    rows = await db.fetch(
        _LIST_SQL,
        dept_ids,
        source,
        is_active,
        needle,
        page_size,
        (page - 1) * page_size,
    )
    total = int(rows[0]["total"]) if rows else 0
    return schemas.CuratedPage(
        items=[_out(r) for r in rows], total=total, page=page, page_size=page_size
    )


# ----------------------------------------------------------------------------- template
# Registered before ``/{curated_id}`` on purpose: the literal path must win.


@router.get("/template.xlsx")
async def curated_template(user: security.EditorDep) -> StreamingResponse:
    payload = qa_import.build_template_workbook()
    return StreamingResponse(
        io.BytesIO(payload),
        media_type=formats.mime_for(TEMPLATE_FILENAME),
        headers={
            "Content-Disposition": f'attachment; filename="{TEMPLATE_FILENAME}"',
            "Content-Length": str(len(payload)),
        },
    )


# ------------------------------------------------------------------------------- create


@router.post("", response_model=schemas.CuratedOut, status_code=status.HTTP_201_CREATED)
async def create_curated(
    payload: schemas.CuratedCreate, user: security.EditorDep
) -> schemas.CuratedOut:
    await security.require_dept_write(user, payload.dept_id)
    scope = await security.dept_scope(user)

    question = text.normalize_question(payload.question)
    if not question:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Question must not be blank"
        )
    answer = payload.answer_md.strip()
    if not answer:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Answer must not be blank"
        )

    sources = await _validate_documents(payload.source_document_ids, scope)
    if payload.origin_query_id is not None:
        await _validate_origin_query(payload.origin_query_id, scope)
    await _reject_duplicate(payload.dept_id, question, 0)

    literal = await _embed_question(question)
    try:
        curated_id = await db.fetchval(
            _INSERT_SQL,
            question,
            answer,
            payload.dept_id,
            sources,
            payload.origin_query_id,
            (payload.ext_ref or "").strip() or None,
            payload.in_eval,
            user.id,
            literal,
        )
    except asyncpg.UniqueViolationError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=_DUPLICATE_DETAIL
        ) from exc
    return await _load(int(curated_id), scope)


# ------------------------------------------------------------------------------- import


@router.post("/import", response_model=schemas.ImportReport)
async def import_curated(
    user: security.EditorDep,
    file: Annotated[UploadFile, File()],
    dept_id: Annotated[int | None, Form()] = None,
    sheet: Annotated[str | None, Form()] = None,
    in_eval: Annotated[bool, Form()] = True,
) -> schemas.ImportReport:
    extension = formats.extension_of(file.filename or "")
    if extension not in ("xlsx", "xlsm"):
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Only .xlsx workbooks can be imported",
        )
    if file.size is not None and file.size > settings.max_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Workbook exceeds the {settings.max_upload_mb} MB limit",
        )
    data = await file.read()
    if not data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file is empty"
        )
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Workbook exceeds the {settings.max_upload_mb} MB limit",
        )
    return await qa_import.import_workbook(
        data,
        user=user,
        dept_id=dept_id,
        sheet=(sheet or "").strip() or None,
        in_eval=in_eval,
    )


# ------------------------------------------------------------------------ update/delete


@router.patch("/{curated_id}", response_model=schemas.CuratedOut)
async def update_curated(
    curated_id: int, payload: schemas.CuratedUpdate, user: security.EditorDep
) -> schemas.CuratedOut:
    scope = await security.dept_scope(user)
    current = await db.fetchrow(
        """
        SELECT id, question, dept_id, is_active
          FROM curated_answers
         WHERE id = $1 AND dept_id = ANY($2::int[])
        """,
        curated_id,
        scope,
    )
    if current is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Curated answer not found"
        )
    await security.require_dept_write(user, int(current["dept_id"]))

    target_dept = int(current["dept_id"])
    if payload.dept_id is not None and payload.dept_id != target_dept:
        await security.require_dept_write(user, payload.dept_id)
        target_dept = payload.dept_id

    assignments: list[str] = []
    args: list[Any] = []

    def assign(clause: str, value: Any) -> None:
        args.append(value)
        assignments.append(clause.format(n=len(args)))

    question = text.normalize_question(current["question"])
    question_changed = False
    if payload.question is not None:
        new_question = text.normalize_question(payload.question)
        if not new_question:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Question must not be blank",
            )
        question_changed = new_question != question
        question = new_question

    will_be_active = (
        bool(current["is_active"]) if payload.is_active is None else payload.is_active
    )
    reactivating = will_be_active and not bool(current["is_active"])
    if will_be_active and (
        question_changed or target_dept != int(current["dept_id"]) or reactivating
    ):
        await _reject_duplicate(target_dept, question, curated_id)

    if question_changed:
        assign("question = ${n}", question)
        assign("embedding = (${n}::text)::vector", await _embed_question(question))
    if payload.answer_md is not None:
        answer = payload.answer_md.strip()
        if not answer:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Answer must not be blank",
            )
        assign("answer_md = ${n}", answer)
    if target_dept != int(current["dept_id"]):
        assign("dept_id = ${n}", target_dept)
    if payload.source_document_ids is not None:
        sources = await _validate_documents(payload.source_document_ids, scope)
        assign("source_document_ids = ${n}::bigint[]", sources)
    if payload.ext_ref is not None:
        assign("ext_ref = ${n}", payload.ext_ref.strip() or None)
    if payload.in_eval is not None:
        assign("in_eval = ${n}", payload.in_eval)
    if payload.is_active is not None:
        assign("is_active = ${n}", payload.is_active)

    if not assignments:
        return await _load(curated_id, scope)

    args.append(curated_id)
    sql = (
        "UPDATE curated_answers SET "
        + ", ".join(assignments)
        + f", updated_at = now() WHERE id = ${len(args)}"
    )
    try:
        await db.execute(sql, *args)
    except asyncpg.UniqueViolationError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=_DUPLICATE_DETAIL
        ) from exc
    return await _load(curated_id, scope)


@router.delete("/{curated_id}", response_model=schemas.CuratedOut)
async def deactivate_curated(
    curated_id: int, user: security.EditorDep
) -> schemas.CuratedOut:
    """Deactivate, never delete: past answers must stay auditable and reversible."""
    scope = await security.dept_scope(user)
    dept_id = await db.fetchval(
        "SELECT dept_id FROM curated_answers WHERE id = $1 AND dept_id = ANY($2::int[])",
        curated_id,
        scope,
    )
    if dept_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Curated answer not found"
        )
    await security.require_dept_write(user, int(dept_id))
    await db.execute(
        "UPDATE curated_answers SET is_active = false, updated_at = now() WHERE id = $1",
        curated_id,
    )
    return await _load(curated_id, scope)
