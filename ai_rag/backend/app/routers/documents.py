"""Document library: listing, upload, metadata, replacement, reindex, delete, download.

Three rules shape every handler below.

* **The department boundary is a SQL predicate.** Every statement carries
  ``d.dept_id = ANY($n::int[])`` with the list returned by ``security.dept_scope`` /
  ``security.resolve_requested_depts``. Nothing is filtered after the fetch, so a bug can
  only ever return *less* than the caller is allowed to see.
* **Existence is not leaked.** A document outside the caller's departments is a 404, never
  a 403; only the *write* permission on a department the caller can already see yields 403.
* **Files are never destroyed.** Replacement and deletion move the old file into
  ``storage/.trash/`` (audit requirement). The single exception is a rejected upload: a
  partial body that busted ``MAX_UPLOAD_MB``, or a byte-identical duplicate, was never a
  document and is unlinked.

Uploads are streamed in 1 MiB blocks with the SHA-256 computed on the way past, so a
200 MB PDF never exists twice in memory. Disk writes go to a worker thread to keep the
event loop free while a large upload lands.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from collections.abc import Sequence
from typing import Annotated, Any, Literal

import asyncpg
from anyio import to_thread
from fastapi import APIRouter, File, Form, HTTPException, Query, Response, UploadFile, status
from fastapi.responses import FileResponse

from .. import db, formats, schemas, security, storage
from ..config import settings

router = APIRouter(prefix="/documents", tags=["documents"])

BLOCK_SIZE = 1024 * 1024

_DOC_COLUMNS = """
    d.id, d.title, d.description, d.dept_id, dep.code AS dept_code,
    d.uploader_id, u.full_name AS uploader_name, d.upload_datetime,
    d.original_filename, d.filepath, d.mime_type, d.size_bytes, d.sha256,
    d.page_count, d.status, d.error_message, d.chunk_count, d.ingested_at,
    d.updated_at, d.origin, d.source_url, d.web_source_id, d.last_fetched_at
"""

_DOC_FROM = """
FROM documents d
JOIN departments dep ON dep.id = d.dept_id
JOIN users u ON u.id = d.uploader_id
"""

_DOC_NOT_FOUND = "Document not found"


class _UploadTooLarge(Exception):
    """Raised inside the streaming loop; translated to 413 by the handler."""


def _doc_out(row: asyncpg.Record) -> schemas.DocumentOut:
    return schemas.DocumentOut.model_validate(
        {key: value for key, value in row.items() if key != "total"}
    )


def _like(term: str) -> str:
    """Escape LIKE wildcards so a literal ``%`` in a filter stays literal."""
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


async def _load(
    doc_id: int, scope: list[int], *, include_deleted: bool = False
) -> asyncpg.Record:
    row = await db.fetchrow(
        f"""
        SELECT {_DOC_COLUMNS}
        {_DOC_FROM}
        WHERE d.id = $1
          AND d.dept_id = ANY($2::int[])
          AND (d.deleted_at IS NULL OR $3::bool)
        """,
        doc_id,
        scope,
        include_deleted,
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_DOC_NOT_FOUND)
    return row


async def _stream_to_disk(upload: UploadFile, dest: Path) -> tuple[str, int]:
    """Write the upload to ``dest`` in 1 MiB blocks; return ``(sha256, size_bytes)``."""
    digest = hashlib.sha256()
    size = 0
    limit = settings.max_upload_bytes
    with dest.open("wb") as fh:
        while True:
            block = await upload.read(BLOCK_SIZE)
            if not block:
                break
            size += len(block)
            if size > limit:
                raise _UploadTooLarge
            digest.update(block)
            await to_thread.run_sync(fh.write, block)
    return digest.hexdigest(), size


async def _receive_file(upload: UploadFile) -> tuple[Path, str, int, str, str]:
    """Validate and persist an incoming file.

    Returns ``(path, sha256, size_bytes, original_filename, mime_type)``. Any failure
    removes the partial file before raising: a rejected upload leaves nothing behind.
    """
    original = storage.safe_filename(upload.filename or "", default="")
    if not original:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file has no filename"
        )
    if not formats.is_accepted(original):
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=(
                f"Unsupported file type {formats.extension_of(original) or '(none)'!r}. "
                f"Accepted extensions: {formats.accepted_list()}"
            ),
        )
    path = storage.new_upload_path(original)
    try:
        sha256, size = await _stream_to_disk(upload, path)
    except _UploadTooLarge as exc:
        await to_thread.run_sync(path.unlink, True)
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File exceeds the {settings.max_upload_mb} MB upload limit",
        ) from exc
    except Exception:
        await to_thread.run_sync(path.unlink, True)
        raise
    if size == 0:
        await to_thread.run_sync(path.unlink, True)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file is empty"
        )
    mime = formats.mime_for(original, fallback=upload.content_type or "application/octet-stream")
    return path, sha256, size, original, mime


async def _live_sha_owner(
    sha256: str, exclude_id: int | None, dept_ids: Sequence[int] | None = None
) -> tuple[int, bool] | None:
    """Return ``(document_id, visible_to_caller)`` for the live document holding these bytes.

    The unique index on ``sha256`` is global, so a duplicate can live in a department the
    caller cannot see. The id is therefore only reported back when it is inside the
    caller's scope — the department boundary also covers "does this document exist".
    """
    row = await db.fetchrow(
        """
        SELECT id, dept_id = ANY($3::int[]) AS visible FROM documents
        WHERE sha256 = $1 AND deleted_at IS NULL AND ($2::bigint IS NULL OR id <> $2)
        LIMIT 1
        """,
        sha256,
        exclude_id,
        list(dept_ids or ()),
    )
    if row is None:
        return None
    return row["id"], bool(row["visible"])


async def _duplicate_conflict(
    sha256: str, path: Path, exclude_id: int | None = None, dept_ids: Sequence[int] | None = None
) -> HTTPException:
    """Retire the rejected copy and build the 409 naming the document that owns the bytes.

    The copy is unlinked rather than trashed: identical content is already on disk under
    the owning document, so there is nothing to preserve for the audit trail.
    """
    await to_thread.run_sync(path.unlink, True)
    owner = await _live_sha_owner(sha256, exclude_id, dept_ids)
    detail = "An identical file is already stored"
    if owner is not None and owner[1]:
        detail = f"{detail} as document {owner[0]}"
    else:
        detail = f"{detail} in another department"
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)


async def _reject_duplicate(
    sha256: str, path: Path, *, exclude_id: int | None = None, dept_ids: Sequence[int] | None = None
) -> None:
    if await _live_sha_owner(sha256, exclude_id, dept_ids) is not None:
        raise await _duplicate_conflict(sha256, path, exclude_id, dept_ids)


# ----------------------------------------------------------------------------------- read


@router.get("", response_model=schemas.DocumentPage)
async def list_documents(
    user: security.CurrentUserDep,
    dept_id: Annotated[list[int] | None, Query()] = None,
    status_filter: Annotated[schemas.DocStatus | None, Query(alias="status")] = None,
    q: Annotated[str | None, Query(max_length=256)] = None,
    web_source_id: Annotated[int | None, Query()] = None,
    origin: Annotated[Literal["upload", "web"] | None, Query()] = None,
    include_deleted: Annotated[bool, Query()] = False,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 25,
) -> schemas.DocumentPage:
    show_deleted = include_deleted or status_filter == "deleted"
    if show_deleted and not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an administrator may list deleted documents",
        )
    scope = await security.resolve_requested_depts(user, dept_id)

    params: list[Any] = [scope, show_deleted]
    where = ["d.dept_id = ANY($1::int[])", "(d.deleted_at IS NULL OR $2::bool)"]
    if status_filter is not None:
        params.append(status_filter)
        where.append(f"d.status = ${len(params)}")
    if q and q.strip():
        params.append(_like(q.strip()))
        where.append(
            f"(d.title ILIKE ${len(params)} ESCAPE '\\'"
            f" OR d.original_filename ILIKE ${len(params)} ESCAPE '\\')"
        )
    if web_source_id is not None:
        params.append(web_source_id)
        where.append(f"d.web_source_id = ${len(params)}")
    if origin is not None:
        params.append(origin)
        where.append(f"d.origin = ${len(params)}")

    params.append(page_size)
    limit_ph = len(params)
    params.append((page - 1) * page_size)
    offset_ph = len(params)

    rows = await db.fetch(
        f"""
        SELECT count(*) OVER () AS total, {_DOC_COLUMNS}
        {_DOC_FROM}
        WHERE {" AND ".join(where)}
        ORDER BY d.upload_datetime DESC, d.id DESC
        LIMIT ${limit_ph} OFFSET ${offset_ph}
        """,
        *params,
    )
    total = int(rows[0]["total"]) if rows else 0
    return schemas.DocumentPage(
        items=[_doc_out(r) for r in rows], total=total, page=page, page_size=page_size
    )


@router.get("/{doc_id}", response_model=schemas.DocumentOut)
async def get_document(doc_id: int, user: security.CurrentUserDep) -> schemas.DocumentOut:
    # An administrator may inspect a soft-deleted document (audit); everybody else gets a
    # 404 for it, exactly as if it had never existed.
    scope = await security.dept_scope(user)
    return _doc_out(await _load(doc_id, scope, include_deleted=user.is_admin))


@router.get("/{doc_id}/download")
async def download_document(doc_id: int, user: security.CurrentUserDep) -> FileResponse:
    scope = await security.dept_scope(user)
    row = await _load(doc_id, scope, include_deleted=user.is_admin)
    path = Path(row["filepath"])
    if not path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="The stored file is missing from disk",
        )
    return FileResponse(
        path, media_type=row["mime_type"], filename=row["original_filename"]
    )


# ---------------------------------------------------------------------------------- write


@router.post("", response_model=schemas.DocumentAccepted, status_code=status.HTTP_202_ACCEPTED)
async def upload_document(
    user: security.EditorDep,
    file: Annotated[UploadFile, File()],
    title: Annotated[str, Form(min_length=1, max_length=512)],
    dept_id: Annotated[int, Form()],
    description: Annotated[str | None, Form(max_length=4000)] = None,
) -> schemas.DocumentAccepted:
    await security.require_dept_write(user, dept_id)
    scope = await security.dept_scope(user)
    path, sha256, size, original, mime = await _receive_file(file)
    await _reject_duplicate(sha256, path, dept_ids=scope)
    try:
        row = await db.fetchrow(
            """
            INSERT INTO documents
              (title, description, dept_id, uploader_id, original_filename, filepath,
               mime_type, size_bytes, sha256, status, origin)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 'pending', 'upload')
            RETURNING id, status
            """,
            title.strip(),
            description.strip() or None if description is not None else None,
            dept_id,
            user.id,
            original,
            str(path),
            mime,
            size,
            sha256,
        )
    except asyncpg.UniqueViolationError as exc:
        raise await _duplicate_conflict(sha256, path, None, scope) from exc
    assert row is not None
    return schemas.DocumentAccepted(id=row["id"], status=row["status"])


@router.patch("/{doc_id}", response_model=schemas.DocumentOut)
async def update_document(
    doc_id: int, payload: schemas.DocumentUpdate, user: security.EditorDep
) -> schemas.DocumentOut:
    scope = await security.dept_scope(user)
    current = await _load(doc_id, scope)
    title = payload.title.strip() if payload.title is not None else None
    if title is not None and not title:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Title cannot be blank"
        )
    description = payload.description.strip() if payload.description is not None else None
    if title is None and payload.description is None and payload.dept_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="No fields to update"
        )
    await security.require_dept_write(user, current["dept_id"])
    new_dept = (
        payload.dept_id
        if payload.dept_id is not None and payload.dept_id != current["dept_id"]
        else None
    )
    if new_dept is not None:
        await security.require_dept_write(user, new_dept)

    async with db.transaction() as conn:
        updated = await conn.fetchval(
            """
            UPDATE documents SET
              title = COALESCE($2, title),
              description = CASE WHEN $3::bool THEN $4 ELSE description END,
              dept_id = COALESCE($5, dept_id),
              updated_at = now()
            WHERE id = $1 AND dept_id = ANY($6::int[]) AND deleted_at IS NULL
            RETURNING id
            """,
            doc_id,
            title,
            payload.description is not None,
            description,
            new_dept,
            scope,
        )
        if updated is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_DOC_NOT_FOUND)
        if new_dept is not None:
            # chunks.dept_id is denormalised for the retrieval filter and must move with
            # the document, inside this transaction.
            await conn.execute(
                "UPDATE chunks SET dept_id = $2 WHERE document_id = $1", doc_id, new_dept
            )
    return _doc_out(await _load(doc_id, scope))


@router.post(
    "/{doc_id}/file",
    response_model=schemas.DocumentAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
async def replace_document_file(
    doc_id: int,
    user: security.EditorDep,
    file: Annotated[UploadFile, File()],
) -> schemas.DocumentAccepted:
    scope = await security.dept_scope(user)
    current = await _load(doc_id, scope)
    await security.require_dept_write(user, current["dept_id"])
    path, sha256, size, original, mime = await _receive_file(file)
    await _reject_duplicate(sha256, path, exclude_id=doc_id, dept_ids=scope)

    try:
        async with db.transaction() as conn:
            updated = await conn.fetchrow(
                """
                UPDATE documents SET
                  original_filename = $2, filepath = $3, mime_type = $4, size_bytes = $5,
                  sha256 = $6, status = 'pending', error_message = NULL, chunk_count = 0,
                  page_count = NULL, ingested_at = NULL, updated_at = now()
                WHERE id = $1 AND dept_id = ANY($7::int[]) AND deleted_at IS NULL
                RETURNING id, status
                """,
                doc_id,
                original,
                str(path),
                mime,
                size,
                sha256,
                scope,
            )
            if updated is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_DOC_NOT_FOUND)
            await conn.execute("DELETE FROM chunks WHERE document_id = $1", doc_id)
    except asyncpg.UniqueViolationError as exc:
        raise await _duplicate_conflict(sha256, path, doc_id, scope) from exc
    except HTTPException:
        await to_thread.run_sync(path.unlink, True)
        raise

    # Only once the row points at the new file may the old one be retired.
    await to_thread.run_sync(storage.move_to_trash, current["filepath"], doc_id)
    return schemas.DocumentAccepted(id=updated["id"], status=updated["status"])


@router.post(
    "/{doc_id}/reindex",
    response_model=schemas.DocumentAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
async def reindex_document(doc_id: int, user: security.EditorDep) -> schemas.DocumentAccepted:
    scope = await security.dept_scope(user)
    current = await _load(doc_id, scope)
    await security.require_dept_write(user, current["dept_id"])
    async with db.transaction() as conn:
        row = await conn.fetchrow(
            """
            UPDATE documents SET
              status = 'pending', error_message = NULL, chunk_count = 0,
              ingested_at = NULL, updated_at = now()
            WHERE id = $1 AND dept_id = ANY($2::int[]) AND deleted_at IS NULL
            RETURNING id, status
            """,
            doc_id,
            scope,
        )
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_DOC_NOT_FOUND)
        await conn.execute("DELETE FROM chunks WHERE document_id = $1", doc_id)
    return schemas.DocumentAccepted(id=row["id"], status=row["status"])


@router.delete("/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(doc_id: int, user: security.EditorDep) -> Response:
    scope = await security.dept_scope(user)
    current = await _load(doc_id, scope)
    await security.require_dept_write(user, current["dept_id"])
    async with db.transaction() as conn:
        deleted = await conn.fetchval(
            """
            UPDATE documents SET
              status = 'deleted', deleted_at = now(), deleted_by = $2,
              chunk_count = 0, updated_at = now()
            WHERE id = $1 AND dept_id = ANY($3::int[]) AND deleted_at IS NULL
            RETURNING id
            """,
            doc_id,
            user.id,
            scope,
        )
        if deleted is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_DOC_NOT_FOUND)
        await conn.execute("DELETE FROM chunks WHERE document_id = $1", doc_id)
    await to_thread.run_sync(storage.move_to_trash, current["filepath"], doc_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
