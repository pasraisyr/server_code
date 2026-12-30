"""A4 PDF writer (reportlab platypus).

Text handed to reportlab goes through reportlab's mini-HTML parser, so every string must
be escaped before emphasis tags are added — that is what ``_markup`` exists for. Citation
numbers are printed literally (``[3]``) rather than via an auto-numbered list, so the
Sources section always agrees with the ``[n]`` markers inside the answer body.
"""

from __future__ import annotations

import io
from collections.abc import Mapping, Sequence
from typing import Any

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    HRFlowable,
    KeepTogether,
    ListFlowable,
    ListItem as RLListItem,
    Paragraph as RLParagraph,
    Preformatted,
    SimpleDocTemplate,
    Spacer,
    Table as RLTable,
    TableStyle,
)
from reportlab.platypus.flowables import Flowable

from .blocks import (
    ANSWER_LABEL,
    Block,
    BulletList,
    Code,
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
    CURATED_BY_LABEL,
    citation_views,
    meta_summary,
    truncate,
    verified_views,
)

_PAGE_WIDTH, _PAGE_HEIGHT = A4
_MARGIN = 18 * mm
_CONTENT_WIDTH = _PAGE_WIDTH - 2 * _MARGIN
# WinAnsiEncoding glyphs only: anything outside it draws as a black box in Helvetica.
_BULLETS = ("\u2022", "\u2013", "\u00b7")
_MONO = "Courier"


def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    body = ParagraphStyle(
        "RagBody",
        parent=base["BodyText"],
        fontName="Helvetica",
        fontSize=10,
        leading=14,
        spaceBefore=0,
        spaceAfter=6,
        alignment=TA_LEFT,
    )
    return {
        "title": ParagraphStyle(
            "RagTitle", parent=body, fontName="Helvetica-Bold", fontSize=15, leading=19,
            spaceAfter=4,
        ),
        "label": ParagraphStyle(
            "RagLabel", parent=body, fontName="Helvetica-Bold", fontSize=8, leading=11,
            textColor=colors.HexColor("#6b6b6b"), spaceAfter=2,
        ),
        "meta": ParagraphStyle(
            "RagMeta", parent=body, fontSize=8, leading=11,
            textColor=colors.HexColor("#6b6b6b"), spaceAfter=2,
        ),
        "body": body,
        "h1": ParagraphStyle(
            "RagH1", parent=body, fontName="Helvetica-Bold", fontSize=14, leading=18,
            spaceBefore=10, spaceAfter=5,
        ),
        "h2": ParagraphStyle(
            "RagH2", parent=body, fontName="Helvetica-Bold", fontSize=12, leading=16,
            spaceBefore=9, spaceAfter=4,
        ),
        "h3": ParagraphStyle(
            "RagH3", parent=body, fontName="Helvetica-Bold", fontSize=11, leading=14,
            spaceBefore=8, spaceAfter=3,
        ),
        "h4": ParagraphStyle(
            "RagH4", parent=body, fontName="Helvetica-BoldOblique", fontSize=10,
            leading=13, spaceBefore=7, spaceAfter=3,
        ),
        "code": ParagraphStyle(
            "RagCode", parent=body, fontName=_MONO, fontSize=8.5, leading=11,
            leftIndent=6, backColor=colors.HexColor("#f4f4f4"), borderPadding=4,
            spaceBefore=4, spaceAfter=6,
        ),
        "cell": ParagraphStyle(
            "RagCell", parent=body, fontSize=8.5, leading=11, spaceAfter=0,
        ),
        "cellhead": ParagraphStyle(
            "RagCellHead", parent=body, fontName="Helvetica-Bold", fontSize=8.5,
            leading=11, spaceAfter=0,
        ),
        "source": ParagraphStyle(
            "RagSource", parent=body, fontSize=9, leading=12, spaceAfter=1,
        ),
        "snippet": ParagraphStyle(
            "RagSnippet", parent=body, fontSize=8, leading=11, leftIndent=10,
            textColor=colors.HexColor("#4a4a4a"), spaceAfter=6,
        ),
    }


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _markup(spans: Sequence[Span]) -> str:
    """Escaped reportlab mini-HTML for a span run."""
    out: list[str] = []
    for span in spans:
        text = _escape(span.text).replace("\n", "<br/>")
        if span.code:
            text = f'<font face="{_MONO}">{text}</font>'
        if span.italic:
            text = f"<i>{text}</i>"
        if span.bold:
            text = f"<b>{text}</b>"
        out.append(text)
    return "".join(out) or "&nbsp;"


def _heading_style(level: int, st: Mapping[str, ParagraphStyle]) -> ParagraphStyle:
    return st[{1: "h1", 2: "h2", 3: "h3"}.get(level, "h4")]


def _list_flowables(
    items: Sequence[ListItem], ordered: bool, st: Mapping[str, ParagraphStyle]
) -> list[Flowable]:
    """One ListFlowable per run of items sharing an indent level.

    Numbering continues across nested interruptions via ``start``, so an ordered list
    broken by a sub-list does not restart at 1.
    """
    out: list[Flowable] = []
    counters: dict[int, int] = {}
    index = 0
    while index < len(items):
        level = items[index].level
        run: list[ListItem] = []
        while index < len(items) and items[index].level == level:
            run.append(items[index])
            index += 1
        entries = [
            RLListItem(RLParagraph(_markup(item.spans), st["body"])) for item in run
        ]
        start: int | str
        if ordered:
            start = counters.get(level, 0) + 1
            counters[level] = counters.get(level, 0) + len(run)
            for deeper in [lvl for lvl in counters if lvl > level]:
                counters[deeper] = 0
        else:
            start = _BULLETS[min(level, len(_BULLETS) - 1)]
        out.append(
            ListFlowable(
                entries,
                bulletType="1" if ordered else "bullet",
                bulletFormat="%s." if ordered else None,
                start=start,
                leftIndent=12 + 14 * level,
                bulletFontName="Helvetica",
                bulletFontSize=9,
                spaceBefore=2,
                spaceAfter=4,
            )
        )
    return out


def _table_flowable(block: Table, st: Mapping[str, ParagraphStyle]) -> Flowable:
    rows: list[list[Flowable]] = []
    has_header = bool(block.header) and any(cell for cell in block.header)
    if has_header:
        rows.append(
            [RLParagraph(_escape(cell) or "&nbsp;", st["cellhead"]) for cell in block.header]
        )
    for row in block.rows:
        rows.append([RLParagraph(_escape(cell) or "&nbsp;", st["cell"]) for cell in row])
    if not rows:
        return Spacer(1, 0)
    columns = max(len(r) for r in rows)
    for row in rows:
        while len(row) < columns:
            row.append(RLParagraph("&nbsp;", st["cell"]))
    width = _CONTENT_WIDTH / columns
    table = RLTable(
        rows, colWidths=[width] * columns, repeatRows=1 if has_header else 0, hAlign="LEFT"
    )
    style = [
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#9a9a9a")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    if has_header:
        style.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#ececec")))
    table.setStyle(TableStyle(style))
    return table


def _block_flowables(
    blocks: Sequence[Block], st: Mapping[str, ParagraphStyle]
) -> list[Flowable]:
    out: list[Flowable] = []
    for block in blocks:
        if isinstance(block, Heading):
            out.append(RLParagraph(_escape(block.text), _heading_style(block.level, st)))
        elif isinstance(block, Paragraph):
            out.append(RLParagraph(_markup(block.spans), st["body"]))
        elif isinstance(block, BulletList):
            out.extend(_list_flowables(block.items, False, st))
        elif isinstance(block, OrderedList):
            out.extend(_list_flowables(block.items, True, st))
        elif isinstance(block, Code):
            out.append(Preformatted(block.text or " ", st["code"]))
        elif isinstance(block, Table):
            out.append(_table_flowable(block, st))
            out.append(Spacer(1, 6))
    return out


def render(
    *,
    question: str,
    blocks: Sequence[Block],
    citations: Sequence[Mapping[str, Any]],
    include_sources: bool,
    meta: Mapping[str, Any],
) -> bytes:
    st = _styles()
    summary = meta_summary(meta)
    header_note = truncate(question, 110)
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=_MARGIN,
        rightMargin=_MARGIN,
        topMargin=_MARGIN,
        bottomMargin=_MARGIN,
        title=truncate(question, 120) or "PTPTN",
        author=str(meta.get("username") or "PTPTN"),
        subject=QUESTION_LABEL,
    )

    story: list[Flowable] = [
        RLParagraph(QUESTION_LABEL, st["label"]),
        RLParagraph(_escape(question or "-"), st["title"]),
    ]
    if summary:
        story.append(RLParagraph(_escape(summary), st["meta"]))
    story.append(Spacer(1, 4))
    story.append(HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#bbbbbb")))
    story.append(Spacer(1, 8))

    for view in verified_views(meta):
        head: list[Flowable] = [RLParagraph(VERIFIED_HEADING, st["label"])]
        if view.question:
            head.append(RLParagraph(f"<b>{_escape(view.question)}</b>", st["source"]))
        story.append(KeepTogether(head))
        story.extend(_block_flowables(view.blocks, st))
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
            story.append(RLParagraph(_escape(trail), st["meta"]))
        story.append(Spacer(1, 8))

    story.append(RLParagraph(ANSWER_LABEL, st["label"]))
    body = _block_flowables(blocks, st)
    story.extend(body or [RLParagraph("-", st["body"])])

    if include_sources:
        story.append(Spacer(1, 10))
        story.append(
            HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#bbbbbb"))
        )
        story.append(RLParagraph(_escape(SOURCES_HEADING), st["h2"]))
        views = citation_views(citations)
        if not views:
            story.append(RLParagraph(_escape(NO_SOURCES_TEXT), st["body"]))
        for view in views:
            entry: list[Flowable] = [
                RLParagraph(f"<b>[{view.n}]</b> {_escape(view.label)}", st["source"])
            ]
            detail = " · ".join(
                part
                for part in (view.filename, view.source_url, view.matched_by, view.score)
                if part
            )
            if detail:
                entry.append(RLParagraph(_escape(detail), st["meta"]))
            if view.snippet:
                entry.append(
                    RLParagraph(_escape(truncate(view.snippet, 400)), st["snippet"])
                )
            story.append(KeepTogether(entry))

    def _decorate(canvas: Any, _doc: Any) -> None:
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#7a7a7a"))
        if header_note:
            canvas.drawString(_MARGIN, _PAGE_HEIGHT - _MARGIN + 6, header_note)
        if summary:
            canvas.drawRightString(
                _PAGE_WIDTH - _MARGIN, _MARGIN - 10, truncate(summary, 120)
            )
        canvas.drawString(_MARGIN, _MARGIN - 10, f"{canvas.getPageNumber()}")
        canvas.restoreState()

    doc.build(story, onFirstPage=_decorate, onLaterPages=_decorate)
    return buffer.getvalue()


__all__ = ["render"]
