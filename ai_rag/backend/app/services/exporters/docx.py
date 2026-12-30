"""DOCX writer (python-docx).

Only styles guaranteed by python-docx's default template are used, and each one is probed
through ``_style`` before use: a template without ``List Bullet 3`` must degrade to a
manual indent rather than raise ``KeyError`` in the middle of an export.
"""

from __future__ import annotations

import io
from collections.abc import Mapping, Sequence
from typing import Any

from docx import Document
from docx.document import Document as DocxDocument
from docx.shared import Cm, Pt, RGBColor
from docx.text.paragraph import Paragraph as DocxParagraph

from .blocks import (
    ANSWER_LABEL,
    Block,
    BulletList,
    Code,
    CURATED_BY_LABEL,
    Heading,
    ListItem,
    NO_SOURCES_TEXT,
    OrderedList,
    Paragraph,
    QUESTION_LABEL,
    SOURCES_HEADING,
    Span,
    Table,
    VERIFIED_HEADING,
    citation_views,
    meta_summary,
    truncate,
    verified_views,
)

_MONO = "Consolas"
_GREY = RGBColor(0x6B, 0x6B, 0x6B)
_DARK_GREY = RGBColor(0x4A, 0x4A, 0x4A)


def _style(doc: DocxDocument, name: str) -> str | None:
    try:
        if name in doc.styles:
            return name
    except (KeyError, ValueError):
        return None
    return None


def _meta_paragraph(doc: DocxDocument, text: str, *, size: float = 8.0) -> DocxParagraph:
    para = doc.add_paragraph()
    run = para.add_run(text)
    run.font.size = Pt(size)
    run.font.color.rgb = _GREY
    return para


def _write_spans(para: DocxParagraph, spans: Sequence[Span]) -> None:
    for span in spans:
        lines = span.text.split("\n")
        for index, line in enumerate(lines):
            if index:
                para.add_run().add_break()
            if not line:
                continue
            run = para.add_run(line)
            run.bold = span.bold
            run.italic = span.italic
            if span.code:
                run.font.name = _MONO
                run.font.size = Pt(9)


def _list_style(doc: DocxDocument, ordered: bool, level: int) -> tuple[str | None, int]:
    """Style name for a list item plus the indent level it does not already cover."""
    base = "List Number" if ordered else "List Bullet"
    if level <= 0:
        return _style(doc, base), 0
    name = _style(doc, f"{base} {min(level, 4) + 1}")
    if name:
        return name, 0
    return _style(doc, base), level


def _write_blocks(doc: DocxDocument, blocks: Sequence[Block]) -> None:
    for block in blocks:
        if isinstance(block, Heading):
            doc.add_heading(block.text, level=max(1, min(3, block.level)))
        elif isinstance(block, Paragraph):
            _write_spans(doc.add_paragraph(), block.spans)
        elif isinstance(block, (BulletList, OrderedList)):
            ordered = isinstance(block, OrderedList)
            for item in block.items:
                _write_list_item(doc, item, ordered)
        elif isinstance(block, Code):
            _write_code(doc, block)
        elif isinstance(block, Table):
            _write_table(doc, block)


def _write_list_item(doc: DocxDocument, item: ListItem, ordered: bool) -> None:
    name, extra = _list_style(doc, ordered, item.level)
    para = doc.add_paragraph(style=name) if name else doc.add_paragraph()
    if extra or not name:
        para.paragraph_format.left_indent = Cm(0.6 * (item.level + 1))
    if not name:
        marker = "1. " if ordered else "\u2022 "
        para.add_run(marker)
    _write_spans(para, item.spans)


def _write_code(doc: DocxDocument, block: Code) -> None:
    para = doc.add_paragraph()
    para.paragraph_format.left_indent = Cm(0.5)
    lines = (block.text or "").split("\n")
    for index, line in enumerate(lines):
        if index:
            para.add_run().add_break()
        run = para.add_run(line)
        run.font.name = _MONO
        run.font.size = Pt(9)


def _write_table(doc: DocxDocument, block: Table) -> None:
    has_header = bool(block.header) and any(cell for cell in block.header)
    rows = ([block.header] if has_header else []) + list(block.rows)
    if not rows:
        return
    columns = max(len(r) for r in rows)
    table = doc.add_table(rows=len(rows), cols=columns)
    grid = _style(doc, "Table Grid")
    if grid:
        table.style = grid
    for r, row in enumerate(rows):
        for c in range(columns):
            cell = table.cell(r, c)
            text = row[c] if c < len(row) else ""
            para = cell.paragraphs[0]
            run = para.add_run(text)
            run.font.size = Pt(9)
            if has_header and r == 0:
                run.bold = True
    doc.add_paragraph()


def render(
    *,
    question: str,
    blocks: Sequence[Block],
    citations: Sequence[Mapping[str, Any]],
    include_sources: bool,
    meta: Mapping[str, Any],
) -> bytes:
    doc = Document()
    for section in doc.sections:
        section.left_margin = Cm(2.0)
        section.right_margin = Cm(2.0)
        section.top_margin = Cm(1.8)
        section.bottom_margin = Cm(1.8)

    _meta_paragraph(doc, QUESTION_LABEL)
    title_style = _style(doc, "Title")
    title = doc.add_paragraph(style=title_style) if title_style else doc.add_paragraph()
    title_run = title.add_run(question or "-")
    if not title_style:
        title_run.bold = True
        title_run.font.size = Pt(16)
    summary = meta_summary(meta)
    if summary:
        _meta_paragraph(doc, summary)

    for view in verified_views(meta):
        doc.add_heading(VERIFIED_HEADING, level=2)
        if view.question:
            para = doc.add_paragraph()
            run = para.add_run(view.question)
            run.bold = True
        _write_blocks(doc, view.blocks)
        trail = " · ".join(
            part
            for part in (
                f"{CURATED_BY_LABEL}: {view.curated_by}" if view.curated_by else "",
                view.department,
                view.updated_at,
            )
            if part
        )
        if trail:
            _meta_paragraph(doc, trail)

    doc.add_heading(ANSWER_LABEL, level=1)
    if blocks:
        _write_blocks(doc, blocks)
    else:
        doc.add_paragraph("-")

    if include_sources:
        doc.add_heading(SOURCES_HEADING, level=1)
        views = citation_views(citations)
        if not views:
            doc.add_paragraph(NO_SOURCES_TEXT)
        for view in views:
            para = doc.add_paragraph()
            marker = para.add_run(f"[{view.n}] ")
            marker.bold = True
            para.add_run(view.label)
            detail = " · ".join(
                part
                for part in (view.filename, view.source_url, view.matched_by, view.score)
                if part
            )
            if detail:
                _meta_paragraph(doc, detail)
            if view.snippet:
                snippet = doc.add_paragraph()
                snippet.paragraph_format.left_indent = Cm(0.6)
                run = snippet.add_run(truncate(view.snippet, 400))
                run.font.size = Pt(8.5)
                run.font.color.rgb = _DARK_GREY

    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


__all__ = ["render"]
