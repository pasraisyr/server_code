"""Web source registry — editors register URLs, the worker crawls them.

Two invariants live here:

* Every statement is scoped with ``dept_id = ANY($n::int[])`` against the caller's
  resolved departments, so a source belonging to another department is a plain 404 and
  never leaks through a filter applied in Python.
* ``scraper.validate_url_async`` is the SSRF gate. It runs on create and on every update
  that touches the URL, because this host also serves llama-server on ``127.0.0.1:8080``
  and open-webui on ``:8081``; without the gate an editor could aim the fetcher at them.
  The worker validates again before each fetch (redirects and crawled links included).

``services.scraper`` is imported lazily inside :func:`_validated_url`: the API process has
no reason to pull the crawling and extraction stack (httpx, trafilatura, BeautifulSoup)
into its startup path just to validate a URL.
"""

from __future__ import annotations

import re
from typing import Any

import asyncpg
from anyio import to_thread
from fastapi import APIRouter, HTTPException, Query, Response, status

from .. import db, schemas, storage
from ..security import EditorDep, require_dept_write, resolve_requested_depts

router = APIRouter(prefix="/web-sources", tags=["web-sources"])

_SOURCE_COLUMNS = """
    s.id, s.url, s.title, s.description, s.dept_id, s.mode, s.menu_label, s.seed_urls,
    s.max_depth, s.max_pages,
    s.include_patterns, s.exclude_patterns, s.follow_documents, s.schedule, s.is_enabled,
    s.created_by, s.created_at, s.updated_at, s.last_run_at, s.next_run_at,
    s.last_status, s.last_error,
    d.code AS dept_code,
    u.full_name AS created_by_name,
    (SELECT count(*) FROM documents doc
      WHERE doc.web_source_id = s.id AND doc.deleted_at IS NULL) AS document_count
"""

_SOURCE_FROM = """
FROM web_sources s
JOIN departments d ON d.id = s.dept_id
JOIN users u ON u.id = s.created_by
"""

_RUN_COLUMNS = """
    r.id, r.web_source_id, r.started_at, r.finished_at, r.status,
    r.pages_fetched, r.pages_changed, r.pages_failed,
    r.documents_created, r.documents_updated, r.documents_deleted, r.error
"""

# ``next_run_at`` is recomputed from the *previous* run so a reschedule does not silently
# postpone a source that has never run: those fire immediately, exactly like a fresh one.
_NEXT_RUN_SQL: dict[str, str] = {
    "manual": "'infinity'::timestamptz",
    "daily": "coalesce(s.last_run_at + interval '1 day', now())",
    "weekly": "coalesce(s.last_run_at + interval '7 days', now())",
}


# --------------------------------------------------------------------------- validation


async def _validated_url(url: str) -> str:
    """Return the normalized URL or raise 400 with the validator's own message."""
    from ..services import scraper

    try:
        return await scraper.validate_url_async(url.strip())
    except scraper.UrlValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc


def _check_patterns(patterns: list[str] | None, field: str) -> list[str] | None:
    """Compile every regex up front — an invalid one must fail the request, not the crawl."""
    if patterns is None:
        return None
    cleaned: list[str] = []
    for pattern in patterns:
        stripped = pattern.strip()
        if not stripped:
            continue
        try:
            re.compile(stripped)
        except re.error as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid regex in {field}: {stripped!r} ({exc})",
            ) from exc
        cleaned.append(stripped)
    return cleaned


def _check_menu_label(mode: str | None, label: str | None) -> str | None:
    """A menu crawl without a label degrades to a one-page crawl that reports success.

    That is the worst kind of failure — nothing errors, the run is green, and the
    knowledge base is quietly missing 21 of 22 product pages. Reject it at the API
    boundary; the DB has the same CHECK as a backstop.
    """
    cleaned = (label or "").strip() or None
    if mode == "menu" and not cleaned:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A menu label is required when mode is 'menu' (e.g. 'Produk Kami').",
        )
    return cleaned


async def _validated_seeds(urls: list[str] | None) -> list[str]:
    """Run every extra seed through the same SSRF gate as the primary URL."""
    if not urls:
        return []
    out: list[str] = []
    for raw in urls:
        stripped = raw.strip()
        if not stripped:
            continue
        validated = await _validated_url(stripped)
        if validated not in out:
            out.append(validated)
    return out


# ------------------------------------------------------------------------------ helpers


def _to_out(
    row: asyncpg.Record, last_run: schemas.WebSourceRunOut | None = None
) -> schemas.WebSourceOut:
    data: dict[str, Any] = dict(row)
    data["include_patterns"] = list(data.get("include_patterns") or [])
    data["seed_urls"] = list(data.get("seed_urls") or [])
    data["exclude_patterns"] = list(data.get("exclude_patterns") or [])
    data["document_count"] = int(data.get("document_count") or 0)
    return schemas.WebSourceOut(**data, last_run=last_run)


def _to_run_out(row: asyncpg.Record) -> schemas.WebSourceRunOut:
    return schemas.WebSourceRunOut(**dict(row))


async def _latest_runs(source_ids: list[int]) -> dict[int, schemas.WebSourceRunOut]:
    if not source_ids:
        return {}
    rows = await db.fetch(
        f"""
        SELECT DISTINCT ON (r.web_source_id) {_RUN_COLUMNS}
        FROM web_source_runs r
        WHERE r.web_source_id = ANY($1::bigint[])
        ORDER BY r.web_source_id, r.started_at DESC, r.id DESC
        """,
        source_ids,
    )
    return {int(r["web_source_id"]): _to_run_out(r) for r in rows}


async def _load_source(
    source_id: int, dept_ids: list[int], *, conn: asyncpg.Connection | None = None
) -> asyncpg.Record:
    sql = f"""
        SELECT {_SOURCE_COLUMNS}
        {_SOURCE_FROM}
        WHERE s.id = $1 AND s.dept_id = ANY($2::int[])
    """
    if conn is not None:
        row = await conn.fetchrow(sql, source_id, dept_ids)
    else:
        row = await db.fetchrow(sql, source_id, dept_ids)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Web source not found"
        )
    return row


async def _source_out(source_id: int, dept_ids: list[int]) -> schemas.WebSourceOut:
    row = await _load_source(source_id, dept_ids)
    runs = await _latest_runs([source_id])
    return _to_out(row, runs.get(source_id))


def _duplicate_url() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="This URL is already registered for that department",
    )


# ---------------------------------------------------------------------------- endpoints


@router.get("", response_model=list[schemas.WebSourceOut])
async def list_web_sources(
    user: EditorDep,
    dept_id: int | None = Query(default=None),
    is_enabled: bool | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
) -> list[schemas.WebSourceOut]:
    dept_ids = await resolve_requested_depts(user, [dept_id] if dept_id else None)
    args: list[Any] = [dept_ids]
    where = ["s.dept_id = ANY($1::int[])"]
    if is_enabled is not None:
        args.append(is_enabled)
        where.append(f"s.is_enabled = ${len(args)}")
    if q:
        args.append(f"%{q.strip()}%")
        where.append(f"(s.title ILIKE ${len(args)} OR s.url ILIKE ${len(args)})")
    rows = await db.fetch(
        f"""
        SELECT {_SOURCE_COLUMNS}
        {_SOURCE_FROM}
        WHERE {" AND ".join(where)}
        ORDER BY s.title ASC, s.id ASC
        """,
        *args,
    )
    runs = await _latest_runs([int(r["id"]) for r in rows])
    return [_to_out(r, runs.get(int(r["id"]))) for r in rows]


@router.post("/preview", response_model=schemas.WebSourcePreview)
async def preview_web_source(
    payload: schemas.WebSourcePreviewRequest, user: EditorDep
) -> schemas.WebSourcePreview:
    """Dry-run a source's discovery and extraction without writing anything.

    This exists because the two things that go wrong with a crawl are invisible until
    after it has run: the seed set can silently collapse to one page (a menu label that
    no longer matches), and extraction can silently return navigation furniture instead
    of content. Both used to surface only as a green run row over an empty knowledge
    base. The preview resolves the real seed set and extracts one real page, so an
    editor sees the URL list and a content sample before committing.

    Nothing is persisted: no documents, no run rows, no source row.
    """
    from ..services import scraper

    url = await _validated_url(payload.url)
    # Use the *cleaned* values, exactly as create_web_source does. Discarding them here
    # would make the preview resolve a different seed set than the crawl it predicts —
    # a pattern typed as " /en/" is stripped when saved but not when previewed.
    include = _check_patterns(payload.include_patterns, "include_patterns") or []
    exclude = _check_patterns(payload.exclude_patterns, "exclude_patterns") or []
    menu_label = _check_menu_label(payload.mode, payload.menu_label)
    seeds = await _validated_seeds(payload.seed_urls)
    source = {
        "id": 0,
        "url": url,
        "mode": payload.mode,
        "menu_label": menu_label,
        "seed_urls": seeds,
        "max_depth": payload.max_depth,
        "max_pages": payload.max_pages,
        "include_patterns": include,
        "exclude_patterns": exclude,
    }
    try:
        return await scraper.preview_source(source, sample_limit=payload.sample_limit)
    except scraper.ScrapeError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
        ) from exc


@router.post("", response_model=schemas.WebSourceOut, status_code=status.HTTP_201_CREATED)
async def create_web_source(
    payload: schemas.WebSourceCreate, user: EditorDep
) -> schemas.WebSourceOut:
    url = await _validated_url(payload.url)
    await require_dept_write(user, payload.dept_id)
    include = _check_patterns(payload.include_patterns, "include_patterns") or []
    exclude = _check_patterns(payload.exclude_patterns, "exclude_patterns") or []
    menu_label = _check_menu_label(payload.mode, payload.menu_label)
    seeds = await _validated_seeds(payload.seed_urls)
    try:
        source_id = await db.fetchval(
            """
            INSERT INTO web_sources
                (url, title, description, dept_id, mode, menu_label, seed_urls,
                 max_depth, max_pages,
                 include_patterns, exclude_patterns, follow_documents, schedule,
                 created_by, next_run_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7::text[], $8, $9, $10::text[], $11::text[],
                    $12, $13, $14, now())
            RETURNING id
            """,
            url,
            payload.title.strip(),
            payload.description,
            payload.dept_id,
            payload.mode,
            menu_label,
            seeds,
            payload.max_depth,
            payload.max_pages,
            include,
            exclude,
            payload.follow_documents,
            payload.schedule,
            user.id,
        )
    except asyncpg.UniqueViolationError as exc:
        raise _duplicate_url() from exc
    return await _source_out(int(source_id), [payload.dept_id])


@router.patch("/{source_id}", response_model=schemas.WebSourceOut)
async def update_web_source(
    source_id: int, payload: schemas.WebSourceUpdate, user: EditorDep
) -> schemas.WebSourceOut:
    dept_ids = await resolve_requested_depts(user, None)
    current = await _load_source(source_id, dept_ids)
    await require_dept_write(user, int(current["dept_id"]))

    fields = payload.model_dump(exclude_unset=True)
    sets: list[str] = []
    args: list[Any] = []

    def add(column: str, value: Any, cast: str = "") -> None:
        args.append(value)
        sets.append(f"{column} = ${len(args)}{cast}")

    if "url" in fields and fields["url"] is not None:
        new_url = await _validated_url(fields["url"])
        if new_url != current["url"]:
            add("url", new_url)
    if "dept_id" in fields and fields["dept_id"] is not None:
        new_dept = int(fields["dept_id"])
        if new_dept != int(current["dept_id"]):
            await require_dept_write(user, new_dept)
            add("dept_id", new_dept)
    if "title" in fields and fields["title"] is not None:
        add("title", fields["title"].strip())
    if "description" in fields:
        add("description", fields["description"])
    for column in ("mode", "max_depth", "max_pages", "follow_documents", "is_enabled"):
        if column in fields and fields[column] is not None:
            add(column, fields[column])
    # A PATCH may change the mode, the label, or neither, so both are validated against
    # the values the row will actually hold once the update lands. Switching an existing
    # menu source to mode='menu' without resending its label must not be rejected —
    # the stored label is still perfectly good.
    effective_mode = fields.get("mode") or current["mode"]
    effective_label = (
        fields["menu_label"] if "menu_label" in fields else current["menu_label"]
    )
    _check_menu_label(effective_mode, effective_label)
    if "menu_label" in fields:
        add("menu_label", _check_menu_label(effective_mode, fields["menu_label"]))
    if "seed_urls" in fields and fields["seed_urls"] is not None:
        add("seed_urls", await _validated_seeds(fields["seed_urls"]), "::text[]")
    for column in ("include_patterns", "exclude_patterns"):
        if column in fields and fields[column] is not None:
            add(column, _check_patterns(fields[column], column), "::text[]")
    if "schedule" in fields and fields["schedule"] is not None:
        schedule = fields["schedule"]
        add("schedule", schedule)
        if schedule != current["schedule"]:
            sets.append(f"next_run_at = {_NEXT_RUN_SQL[schedule]}")

    if not sets:
        runs = await _latest_runs([source_id])
        return _to_out(current, runs.get(source_id))

    sets.append("updated_at = now()")
    args.append(source_id)
    id_param = len(args)
    args.append(dept_ids)
    try:
        updated = await db.fetchval(
            f"""
            UPDATE web_sources s
            SET {", ".join(sets)}
            WHERE s.id = ${id_param} AND s.dept_id = ANY(${len(args)}::int[])
            RETURNING s.id
            """,
            *args,
        )
    except asyncpg.UniqueViolationError as exc:
        raise _duplicate_url() from exc
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Web source not found"
        )
    return await _source_out(source_id, dept_ids)


@router.delete("/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_web_source(
    source_id: int,
    user: EditorDep,
    purge_documents: bool = Query(default=True),
) -> Response:
    dept_ids = await resolve_requested_depts(user, None)
    current = await _load_source(source_id, dept_ids)
    await require_dept_write(user, int(current["dept_id"]))

    trash: list[tuple[int, str]] = []
    async with db.transaction() as conn:
        if purge_documents:
            docs = await conn.fetch(
                """
                SELECT id, filepath FROM documents
                WHERE web_source_id = $1 AND dept_id = ANY($2::int[])
                  AND deleted_at IS NULL
                FOR UPDATE
                """,
                source_id,
                dept_ids,
            )
            doc_ids = [int(d["id"]) for d in docs]
            if doc_ids:
                await conn.execute(
                    "DELETE FROM chunks WHERE document_id = ANY($1::bigint[])", doc_ids
                )
                await conn.execute(
                    """
                    UPDATE documents
                    SET status = 'deleted', deleted_at = now(), deleted_by = $2,
                        chunk_count = 0, updated_at = now()
                    WHERE id = ANY($1::bigint[])
                    """,
                    doc_ids,
                    user.id,
                )
                trash = [(int(d["id"]), d["filepath"]) for d in docs if d["filepath"]]
        await conn.execute(
            "DELETE FROM web_sources WHERE id = $1 AND dept_id = ANY($2::int[])",
            source_id,
            dept_ids,
        )

    # Files move only after the transaction committed: a rollback must never lose them.
    for doc_id, filepath in trash:
        await to_thread.run_sync(storage.move_to_trash, filepath, doc_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{source_id}/run", response_model=schemas.WebSourceOut)
async def run_web_source_now(source_id: int, user: EditorDep) -> schemas.WebSourceOut:
    dept_ids = await resolve_requested_depts(user, None)
    current = await _load_source(source_id, dept_ids)
    await require_dept_write(user, int(current["dept_id"]))

    async with db.transaction() as conn:
        locked = await conn.fetchrow(
            """
            SELECT id, is_enabled FROM web_sources
            WHERE id = $1 AND dept_id = ANY($2::int[])
            FOR UPDATE
            """,
            source_id,
            dept_ids,
        )
        if locked is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Web source not found"
            )
        if not locked["is_enabled"]:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Web source is disabled; enable it before running",
            )
        running = await conn.fetchval(
            """
            SELECT 1 FROM web_source_runs
            WHERE web_source_id = $1 AND status = 'running'
            LIMIT 1
            """,
            source_id,
        )
        if running:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A run is already in progress for this web source",
            )
        await conn.execute(
            "UPDATE web_sources SET next_run_at = now(), updated_at = now() WHERE id = $1",
            source_id,
        )
    return await _source_out(source_id, dept_ids)


@router.get("/{source_id}/runs", response_model=list[schemas.WebSourceRunOut])
async def list_web_source_runs(
    source_id: int, user: EditorDep
) -> list[schemas.WebSourceRunOut]:
    dept_ids = await resolve_requested_depts(user, None)
    await _load_source(source_id, dept_ids)
    rows = await db.fetch(
        f"""
        SELECT {_RUN_COLUMNS}
        FROM web_source_runs r
        JOIN web_sources s ON s.id = r.web_source_id
        WHERE r.web_source_id = $1 AND s.dept_id = ANY($2::int[])
        ORDER BY r.started_at DESC, r.id DESC
        LIMIT 50
        """,
        source_id,
        dept_ids,
    )
    return [_to_run_out(r) for r in rows]
