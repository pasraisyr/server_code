"""XLSX bulk import of PTPTN question-and-answer workbooks into ``curated_answers``.

Three invariants make this module non-obvious:

1. **Everything expensive happens before the transaction.** Header resolution, per-row
   validation, department and source-document lookups and *all* question embeddings
   (batches of 32) run first, so the write transaction holds no network waits and a
   row-level problem is reported without ever reaching SQL. Consequence: row errors never
   roll anything back, while a header failure or a database error aborts the whole import
   — exactly the contract the UI's result table is built on.
2. **Dedupe is ordered and transaction-local.** Exact ``question_norm`` match inside the
   same department wins; otherwise the nearest active question by cosine wins when it
   reaches ``NEAR_DUPLICATE_COSINE``; otherwise the row is inserted. Because every
   statement runs on the one transaction's connection, rows inserted earlier in the same
   file are visible to later rows, so a workbook that repeats a question updates itself
   instead of tripping the ``(dept_id, question_norm)`` unique index.
3. **The near-duplicate probe must be exact.** It orders by the *computed* cosine
   (descending) rather than by the ``<=>`` operator, which keeps the planner off the HNSW
   index: an approximate scan combined with the ``dept_id``/``is_active`` filter could miss
   the true nearest row and silently insert a duplicate. Curated sets are small, so the
   sequential scan is the cheaper correctness guarantee.
"""

from __future__ import annotations

import datetime as dt
import io
import re
from dataclasses import dataclass, field
from typing import Any, Final

import asyncpg
from fastapi import HTTPException, status
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException

from .. import db, schemas
from ..config import settings
from ..security import CurrentUser, dept_scope
from ..text import normalize_question
from . import embeddings

# Bilingual header vocabulary. Matching is case-insensitive, whitespace-trimmed, and
# internal whitespace is folded to ``_`` so "dokumen sumber" resolves like the template's
# "dokumen_sumber". Unknown columns are ignored.
HEADER_ALIASES: Final[dict[str, tuple[str, ...]]] = {
    "question": ("question", "soalan"),
    "answer": ("answer", "jawapan"),
    "dept_code": ("dept_code", "jabatan"),
    "source_documents": ("source_documents", "dokumen_sumber"),
    "ref": ("ref", "rujukan"),
}

REQUIRED_FIELDS: Final[tuple[str, ...]] = ("question", "answer")

#: Plan Step 9.3: whole-file embeddings are computed in batches of this size.
EMBED_BATCH_SIZE: Final[int] = 32

#: Plan Step 9.3: cosine at or above this against an existing active question in the same
#: department updates that row instead of inserting a new one.
NEAR_DUPLICATE_COSINE: Final[float] = 0.97

TEMPLATE_HEADERS: Final[tuple[str, ...]] = (
    "soalan",
    "jawapan",
    "jabatan",
    "dokumen_sumber",
    "rujukan",
)

_TEMPLATE_WIDTHS: Final[tuple[int, ...]] = (62, 88, 12, 34, 34)

_TEMPLATE_EXAMPLE: Final[tuple[str, ...]] = (
    "Apakah syarat kelayakan untuk memohon pinjaman pendidikan PTPTN?",
    (
        "Pemohon mestilah warganegara Malaysia, berumur tidak melebihi 45 tahun pada "
        "tarikh permohonan, telah menerima tawaran kemasukan ke Institusi Pendidikan "
        "Tinggi yang diiktiraf oleh PTPTN, dan mempunyai akaun SSPN yang aktif atas nama "
        "sendiri. Permohonan hendaklah dibuat dalam tempoh permohonan yang dibuka bagi "
        "sesi kemasukan berkenaan."
    ),
    "UMUM",
    "Syarat-Kelayakan-Pinjaman-PTPTN.pdf, 12",
    "Garis Panduan Pinjaman Pendidikan PTPTN 2024, Seksyen 3.1",
)

_SOURCE_SPLIT_RE = re.compile(r"[,;\n]+")
_WS_RE = re.compile(r"\s+")

_INSERT_SQL = """
INSERT INTO curated_answers
    (question, answer_md, dept_id, source_document_ids, source, ext_ref,
     in_eval, created_by, embedding)
VALUES ($1, $2, $3, $4::bigint[], 'import', $5, $6, $7, ($8::text)::vector)
RETURNING id
"""

# An imported row only overwrites the sources/reference it actually carries: a workbook
# without a ``dokumen_sumber`` column must not wipe curation done in the UI. The matched
# row keeps its stored ``question``, ``embedding`` and ``source`` — the embedding must stay
# the vector of the question that is actually stored, and a hand-curated row stays
# ``manual`` even when a workbook refreshes its answer.
_UPDATE_SQL = """
UPDATE curated_answers
   SET answer_md  = $2,
       source_document_ids = CASE
           WHEN cardinality($3::bigint[]) > 0 THEN $3::bigint[]
           ELSE source_document_ids END,
       ext_ref    = COALESCE($4, ext_ref),
       in_eval    = $5,
       updated_at = now()
 WHERE id = $1
RETURNING id
"""

_EXACT_MATCH_SQL = """
SELECT id
  FROM curated_answers
 WHERE dept_id = $1
   AND is_active
   AND question_norm = lower(btrim(regexp_replace($2, '\\s+', ' ', 'g')))
 LIMIT 1
"""

# ORDER BY on the computed column (not on ``embedding <=> $2``) forces an exact scan; see
# invariant 3 in the module docstring.
_NEAREST_SQL = """
SELECT id, cosine
  FROM (
        SELECT id, 1 - (embedding <=> ($2::text)::vector) AS cosine
          FROM curated_answers
         WHERE dept_id = $1
           AND is_active
       ) candidates
 ORDER BY cosine DESC
 LIMIT 1
"""


@dataclass(slots=True)
class _ParsedRow:
    """One non-blank spreadsheet row after cell extraction (1-based ``number``)."""

    number: int
    question: str
    answer: str
    dept_code: str
    sources_raw: str
    ext_ref: str


@dataclass(slots=True)
class _Candidate:
    """A row that passed validation and is queued for the dedupe/write pass."""

    number: int
    question: str
    answer: str
    dept_id: int
    source_document_ids: list[int]
    ext_ref: str | None
    warnings: list[str] = field(default_factory=list)
    embedding: list[float] = field(default_factory=list)


# ------------------------------------------------------------------------------ parsing


def _fold_header(value: object) -> str:
    if value is None:
        return ""
    return _WS_RE.sub("_", str(value).strip().lower())


def _cell_text(value: object) -> str:
    """Cell to trimmed text, keeping internal newlines (answers are markdown)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat()
    return str(value).replace("\r\n", "\n").replace("\r", "\n").strip()


def _bad_request(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


def _load_sheet(data: bytes, sheet: str | None) -> Any:
    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except (InvalidFileException, KeyError, OSError, ValueError) as exc:
        raise _bad_request(f"File is not a readable .xlsx workbook: {exc}") from exc
    if sheet:
        wanted = sheet.strip()
        for worksheet in workbook.worksheets:
            if worksheet.title.strip().lower() == wanted.lower():
                return worksheet
        names = ", ".join(ws.title for ws in workbook.worksheets)
        raise _bad_request(f"Sheet '{sheet}' not found. Sheets in this workbook: {names}")
    if not workbook.worksheets:
        raise _bad_request("Workbook contains no sheets")
    return workbook.worksheets[0]


def _resolve_columns(header: tuple[Any, ...]) -> dict[str, int]:
    """Map field name to column index, or raise 400 naming the headers that were found."""
    folded = [_fold_header(cell) for cell in header]
    columns: dict[str, int] = {}
    for name, aliases in HEADER_ALIASES.items():
        for index, value in enumerate(folded):
            if value in aliases and name not in columns:
                columns[name] = index
    missing = [name for name in REQUIRED_FIELDS if name not in columns]
    if missing:
        found = [str(cell).strip() for cell in header if cell is not None and str(cell).strip()]
        found_text = ", ".join(found) if found else "(none)"
        expected = " or ".join(
            "/".join(HEADER_ALIASES[name]) for name in missing
        )
        raise _bad_request(
            f"Workbook is missing the required header(s) {expected}. "
            f"Headers found in row 1: {found_text}"
        )
    return columns


def _parsed_rows(worksheet: Any) -> tuple[list[_ParsedRow], int]:
    """Return the non-blank data rows plus the number of blank rows skipped silently.

    Trailing blank rows (openpyxl happily reports formatted-but-empty rows) are not
    counted; only blank rows sitting between real data are.
    """
    iterator = worksheet.iter_rows(values_only=True)
    try:
        header = next(iterator)
    except StopIteration as exc:
        raise _bad_request("Workbook is empty") from exc
    if header is None:
        raise _bad_request("Workbook is empty")
    columns = _resolve_columns(tuple(header))

    def cell(row: tuple[Any, ...], name: str) -> str:
        index = columns.get(name)
        if index is None or index >= len(row):
            return ""
        return _cell_text(row[index])

    rows: list[_ParsedRow] = []
    pending_blanks = 0
    blanks_between = 0
    for offset, raw in enumerate(iterator, start=2):
        values = tuple(raw or ())
        if not any(_cell_text(v) for v in values):
            pending_blanks += 1
            continue
        blanks_between += pending_blanks
        pending_blanks = 0
        rows.append(
            _ParsedRow(
                number=offset,
                question=normalize_question(cell(values, "question")),
                answer=cell(values, "answer"),
                dept_code=cell(values, "dept_code"),
                sources_raw=cell(values, "source_documents"),
                ext_ref=cell(values, "ref"),
            )
        )
    return rows, blanks_between


# --------------------------------------------------------------------------- resolution


async def _department_map() -> dict[str, int]:
    records = await db.fetch("SELECT id, code FROM departments WHERE is_active")
    return {str(r["code"]).strip().upper(): int(r["id"]) for r in records}


def _as_document_id(token: str) -> int | None:
    """A source reference is an id only if it is a plain integer that fits in ``bigint``."""
    if not token.isdigit() or len(token.lstrip("0")) > 18:
        return None
    return int(token)


async def _resolve_documents(
    tokens: set[str], dept_ids: list[int]
) -> tuple[dict[int, int], dict[str, int]]:
    """Resolve document references to ids, restricted to the caller's departments."""
    if not tokens:
        return {}, {}
    parsed = {t: _as_document_id(t) for t in tokens}
    numeric = sorted({v for v in parsed.values() if v is not None})
    names = sorted(t for t, v in parsed.items() if v is None)
    records = await db.fetch(
        """
        SELECT id, original_filename
          FROM documents
         WHERE dept_id = ANY($1::int[])
           AND deleted_at IS NULL
           AND (id = ANY($2::bigint[]) OR original_filename = ANY($3::text[]))
        """,
        dept_ids,
        numeric,
        names,
    )
    by_id = {int(r["id"]): int(r["id"]) for r in records}
    by_name = {str(r["original_filename"]): int(r["id"]) for r in records}
    return by_id, by_name


def _split_sources(raw: str) -> list[str]:
    return [token.strip() for token in _SOURCE_SPLIT_RE.split(raw) if token.strip()]


async def _embed_questions(questions: list[str]) -> list[list[float]]:
    vectors: list[list[float]] = []
    for start in range(0, len(questions), EMBED_BATCH_SIZE):
        batch = questions[start : start + EMBED_BATCH_SIZE]
        vectors.extend(await embeddings.embed_queries(batch))
    if len(vectors) != len(questions):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=(
                f"Embedding service returned {len(vectors)} vectors for "
                f"{len(questions)} questions"
            ),
        )
    for vector in vectors:
        if len(vector) != settings.embed_dim:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=(
                    f"Embedding service returned {len(vector)} dimensions, "
                    f"expected {settings.embed_dim}"
                ),
            )
    return vectors


# ------------------------------------------------------------------------------- import


async def import_workbook(
    data: bytes,
    *,
    user: CurrentUser,
    dept_id: int | None,
    sheet: str | None,
    in_eval: bool,
) -> schemas.ImportReport:
    """Parse, validate, embed and upsert a Q&A workbook. See the module docstring."""
    allowed = await dept_scope(user)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This user has no department and cannot import curated answers",
        )
    if dept_id is not None and dept_id not in allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Department is outside this user's scope",
        )

    worksheet = _load_sheet(data, sheet)
    rows, blank_rows = _parsed_rows(worksheet)

    departments = await _department_map()
    allowed_set = set(allowed)

    results: dict[int, schemas.ImportRowResult] = {}
    candidates: list[_Candidate] = []
    source_tokens: set[str] = set()
    for row in rows:
        source_tokens.update(_split_sources(row.sources_raw))

    documents_by_id, documents_by_name = await _resolve_documents(source_tokens, allowed)

    for row in rows:
        if not row.question or not row.answer:
            missing = "question" if not row.question else "answer"
            results[row.number] = schemas.ImportRowResult(
                row=row.number,
                status="error",
                message=f"Empty {missing} — row not imported",
            )
            continue

        row_dept: int | None
        if row.dept_code:
            row_dept = departments.get(row.dept_code.strip().upper())
            if row_dept is None:
                results[row.number] = schemas.ImportRowResult(
                    row=row.number,
                    status="error",
                    message=f"Unknown department code '{row.dept_code}'",
                )
                continue
            if row_dept not in allowed_set:
                results[row.number] = schemas.ImportRowResult(
                    row=row.number,
                    status="error",
                    message=(
                        f"Department '{row.dept_code}' is outside this user's scope"
                    ),
                )
                continue
        else:
            row_dept = dept_id
            if row_dept is None:
                results[row.number] = schemas.ImportRowResult(
                    row=row.number,
                    status="error",
                    message=(
                        "No department: add a 'jabatan' column or select a department "
                        "for the whole file"
                    ),
                )
                continue

        resolved: list[int] = []
        unresolved: list[str] = []
        for token in _split_sources(row.sources_raw):
            as_id = _as_document_id(token)
            found = (
                documents_by_id.get(as_id)
                if as_id is not None
                else documents_by_name.get(token)
            )
            if found is None:
                unresolved.append(token)
            elif found not in resolved:
                resolved.append(found)
        warnings = (
            [f"Ignored unknown source document(s): {', '.join(unresolved)}"]
            if unresolved
            else []
        )

        candidates.append(
            _Candidate(
                number=row.number,
                question=row.question,
                answer=row.answer,
                dept_id=row_dept,
                source_document_ids=resolved,
                ext_ref=row.ext_ref or None,
                warnings=warnings,
            )
        )

    if candidates:
        vectors = await _embed_questions([c.question for c in candidates])
        for candidate, vector in zip(candidates, vectors, strict=True):
            candidate.embedding = vector

    created = updated = 0
    if candidates:
        try:
            async with db.transaction() as conn:
                for candidate in candidates:
                    literal = db.vector_literal(candidate.embedding)
                    existing = await conn.fetchval(
                        _EXACT_MATCH_SQL, candidate.dept_id, candidate.question
                    )
                    matched_by = "exact question match"
                    if existing is None:
                        nearest = await conn.fetchrow(
                            _NEAREST_SQL, candidate.dept_id, literal
                        )
                        if nearest is not None and float(nearest["cosine"]) >= (
                            NEAR_DUPLICATE_COSINE
                        ):
                            existing = int(nearest["id"])
                            matched_by = (
                                f"near-duplicate question "
                                f"(cosine {float(nearest['cosine']):.3f})"
                            )
                    if existing is None:
                        curated_id = await conn.fetchval(
                            _INSERT_SQL,
                            candidate.question,
                            candidate.answer,
                            candidate.dept_id,
                            candidate.source_document_ids,
                            candidate.ext_ref,
                            in_eval,
                            user.id,
                            literal,
                        )
                        created += 1
                        message = "; ".join(candidate.warnings) or None
                        results[candidate.number] = schemas.ImportRowResult(
                            row=candidate.number,
                            status="created",
                            message=message,
                            curated_id=int(curated_id),
                        )
                    else:
                        curated_id = await conn.fetchval(
                            _UPDATE_SQL,
                            existing,
                            candidate.answer,
                            candidate.source_document_ids,
                            candidate.ext_ref,
                            in_eval,
                        )
                        updated += 1
                        parts = [f"Updated existing answer ({matched_by})"]
                        parts.extend(candidate.warnings)
                        results[candidate.number] = schemas.ImportRowResult(
                            row=candidate.number,
                            status="updated",
                            message="; ".join(parts),
                            curated_id=int(curated_id),
                        )
        except asyncpg.PostgresError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Import aborted by a database error: {exc}",
            ) from exc

    ordered = [results[number] for number in sorted(results)]
    return schemas.ImportReport(
        created=created,
        updated=updated,
        skipped=blank_rows,
        errors=sum(1 for r in ordered if r.status == "error"),
        rows=ordered,
    )


# ----------------------------------------------------------------------------- template


def build_template_workbook() -> bytes:
    """Return the import template: the exact header row plus one filled Malay example."""
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "soalan_jawapan"

    header_font = Font(bold=True)
    header_fill = PatternFill("solid", fgColor="E8EEF7")
    worksheet.append(list(TEMPLATE_HEADERS))
    for index in range(1, len(TEMPLATE_HEADERS) + 1):
        cell = worksheet.cell(row=1, column=index)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="left", vertical="center")
        worksheet.column_dimensions[get_column_letter(index)].width = _TEMPLATE_WIDTHS[
            index - 1
        ]

    worksheet.append(list(_TEMPLATE_EXAMPLE))
    for index in range(1, len(_TEMPLATE_EXAMPLE) + 1):
        worksheet.cell(row=2, column=index).alignment = Alignment(
            wrap_text=True, vertical="top"
        )
    worksheet.row_dimensions[2].height = 90
    worksheet.freeze_panes = "A2"

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
