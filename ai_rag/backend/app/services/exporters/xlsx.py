"""XLSX writer (openpyxl).

Sheet ``Answer`` is one row per block: column A names the block type, column B holds its
text. Table blocks are the single exception — their cells fan out across B, C, D… so a
markdown table stays a table in the spreadsheet instead of collapsing into one string.
Sheet ``Sources`` is one row per citation and is not created at all when sources are off.
"""

from __future__ import annotations

import io
from collections.abc import Mapping, Sequence
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from .blocks import (
    Block,
    BulletList,
    Code,
    CURATED_BY_LABEL,
    DEPARTMENT_LABEL,
    DOCUMENT_LABEL,
    Heading,
    MATCHED_LABEL,
    OrderedList,
    PAGE_LABEL,
    Paragraph,
    QUESTION_LABEL,
    SCORE_LABEL,
    SECTION_LABEL,
    SNIPPET_LABEL,
    Table,
    VERIFIED_HEADING,
    citation_views,
    meta_pairs,
    plain_text,
    verified_views,
)

_HEADER_FILL = PatternFill("solid", fgColor="FFECECEC")
_HEADER_FONT = Font(bold=True)
_MONO_FONT = Font(name="Consolas", size=9)
_WRAP = Alignment(wrap_text=True, vertical="top")
_TOP = Alignment(vertical="top", wrap_text=False)


def _emit(ws: Worksheet, kind: str, values: Sequence[str], *, mono: bool = False) -> None:
    row = ws.max_row + 1
    ws.cell(row=row, column=1, value=kind).alignment = _TOP
    for offset, value in enumerate(values):
        cell = ws.cell(row=row, column=2 + offset, value=value)
        cell.alignment = _WRAP
        if mono:
            cell.font = _MONO_FONT


def _emit_blocks(ws: Worksheet, blocks: Sequence[Block]) -> None:
    for block in blocks:
        if isinstance(block, Heading):
            _emit(ws, f"heading{max(1, min(6, block.level))}", [block.text])
        elif isinstance(block, Paragraph):
            _emit(ws, "paragraph", [plain_text(block.spans)])
        elif isinstance(block, (BulletList, OrderedList)):
            kind = "number" if isinstance(block, OrderedList) else "bullet"
            for item in block.items:
                _emit(ws, kind, ["    " * item.level + plain_text(item.spans)])
        elif isinstance(block, Code):
            _emit(ws, "code", [block.text], mono=True)
        elif isinstance(block, Table):
            if block.header and any(cell for cell in block.header):
                _emit(ws, "table-header", block.header)
            for row in block.rows:
                _emit(ws, "table-row", row)


def _verified_trail(curated_by: str, department: str, updated_at: str) -> str:
    return " · ".join(
        part
        for part in (
            f"{CURATED_BY_LABEL}: {curated_by}" if curated_by else "",
            department,
            updated_at,
        )
        if part
    )


def _build_answer_sheet(
    ws: Worksheet,
    question: str,
    blocks: Sequence[Block],
    meta: Mapping[str, Any],
) -> None:
    ws.append(["Jenis / Type", "Teks / Text"])
    for cell in ws[1]:
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
    ws.freeze_panes = "A2"
    ws.column_dimensions["A"].width = 20
    ws.column_dimensions["B"].width = 110
    for column in range(3, 11):
        ws.column_dimensions[get_column_letter(column)].width = 28

    _emit(ws, QUESTION_LABEL, [question or "-"])
    for label, value in meta_pairs(meta):
        _emit(ws, label, [value])

    for view in verified_views(meta):
        _emit(ws, VERIFIED_HEADING, [view.question or ""])
        _emit_blocks(ws, view.blocks)
        trail = _verified_trail(view.curated_by, view.department, view.updated_at)
        if trail:
            _emit(ws, "verified-meta", [trail])

    if blocks:
        _emit_blocks(ws, blocks)
    else:
        _emit(ws, "paragraph", ["-"])


def _build_sources_sheet(ws: Worksheet, citations: Sequence[Mapping[str, Any]]) -> None:
    headers = [
        "n",
        DOCUMENT_LABEL,
        DEPARTMENT_LABEL,
        PAGE_LABEL,
        SECTION_LABEL,
        SNIPPET_LABEL,
        MATCHED_LABEL,
        SCORE_LABEL,
    ]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = _WRAP
    ws.freeze_panes = "A2"
    for index, width in enumerate((6, 40, 14, 8, 34, 90, 14, 10), start=1):
        ws.column_dimensions[get_column_letter(index)].width = width

    for view in citation_views(citations):
        ws.append(
            [
                view.n,
                view.title or view.filename,
                view.department,
                int(view.page) if view.page.isdigit() else view.page,
                view.heading,
                view.snippet,
                view.matched_by,
                float(view.score) if view.score else None,
            ]
        )
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
        for cell in row:
            cell.alignment = _WRAP
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(1, ws.max_row)}"


def render(
    *,
    question: str,
    blocks: Sequence[Block],
    citations: Sequence[Mapping[str, Any]],
    include_sources: bool,
    meta: Mapping[str, Any],
) -> bytes:
    wb = Workbook()
    answer = wb.active
    answer.title = "Answer"
    _build_answer_sheet(answer, question, blocks, meta)
    if include_sources:
        _build_sources_sheet(wb.create_sheet("Sources"), citations)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


__all__ = ["render"]
