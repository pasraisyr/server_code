"""PPTX writer (python-pptx).

The deck is sectioned on H1/H2 headings; anything before the first heading lands in an
overview section. PowerPoint placeholders do not auto-shrink under python-pptx (no
rendering engine runs), so bullets are hard-capped at six per slide with explicit font
sizes and overflow continues on a ``(samb. / cont.)`` slide instead of spilling off the
canvas. Sources keep each citation and its snippet on the same slide.
"""

from __future__ import annotations

import io
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pptx import Presentation
from pptx.util import Inches, Pt

from .blocks import (
    Block,
    BulletList,
    Code,
    CONTINUED_SUFFIX,
    CURATED_BY_LABEL,
    Heading,
    NO_SOURCES_TEXT,
    OrderedList,
    Paragraph,
    SOURCES_HEADING,
    Table,
    VERIFIED_HEADING,
    citation_views,
    meta_summary,
    plain_text,
    truncate,
    verified_views,
)

_MAX_BULLETS = 6
_MAX_LEVEL = 4
_OVERVIEW_TITLE = "Ringkasan / Overview"
_CONTINUED = CONTINUED_SUFFIX
_MONO = "Consolas"


@dataclass(slots=True)
class _Bullet:
    text: str
    level: int = 0
    bold: bool = False
    mono: bool = False


@dataclass(slots=True)
class _Section:
    title: str
    bullets: list[_Bullet] = field(default_factory=list)


def _sections(blocks: Sequence[Block]) -> list[_Section]:
    sections: list[_Section] = []
    current = _Section(_OVERVIEW_TITLE)

    def flush() -> None:
        if current.bullets:
            sections.append(current)

    for block in blocks:
        if isinstance(block, Heading) and block.level <= 2:
            flush()
            current = _Section(block.text or _OVERVIEW_TITLE)
            continue
        if isinstance(block, Heading):
            current.bullets.append(_Bullet(block.text, level=0, bold=True))
        elif isinstance(block, Paragraph):
            text = truncate(plain_text(block.spans), 220)
            if text:
                current.bullets.append(_Bullet(text))
        elif isinstance(block, (BulletList, OrderedList)):
            ordered = isinstance(block, OrderedList)
            counters: dict[int, int] = {}
            for item in block.items:
                text = truncate(plain_text(item.spans), 200)
                if not text:
                    continue
                level = min(item.level, _MAX_LEVEL)
                if ordered:
                    counters[level] = counters.get(level, 0) + 1
                    text = f"{counters[level]}. {text}"
                current.bullets.append(_Bullet(text, level=level))
        elif isinstance(block, Code):
            for line in (block.text or "").splitlines():
                if line.strip():
                    current.bullets.append(
                        _Bullet(truncate(line, 120), level=1, mono=True)
                    )
        elif isinstance(block, Table):
            if block.header and any(cell for cell in block.header):
                current.bullets.append(
                    _Bullet(truncate(" | ".join(block.header), 200), bold=True)
                )
            for row in block.rows:
                current.bullets.append(_Bullet(truncate(" | ".join(row), 200), level=1))

    flush()
    return sections


def _chunk(bullets: Sequence[_Bullet], limit: int) -> list[list[_Bullet]]:
    return [list(bullets[i : i + limit]) for i in range(0, len(bullets), limit)] or [[]]


def _chunk_groups(groups: Sequence[Sequence[_Bullet]], limit: int) -> list[list[_Bullet]]:
    pages: list[list[_Bullet]] = []
    page: list[_Bullet] = []
    for group in groups:
        block = list(group)
        if page and len(page) + len(block) > limit:
            pages.append(page)
            page = []
        page.extend(block)
    if page:
        pages.append(page)
    return pages or [[]]


def _add_bullet_slide(prs: Presentation, title: str, bullets: Sequence[_Bullet]) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = truncate(title, 120)
    for paragraph in slide.shapes.title.text_frame.paragraphs:
        for run in paragraph.runs:
            run.font.size = Pt(28)
    frame = slide.placeholders[1].text_frame
    frame.word_wrap = True
    frame.clear()
    if not bullets:
        frame.paragraphs[0].text = "-"
        return
    for index, bullet in enumerate(bullets):
        para = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        para.level = min(bullet.level, _MAX_LEVEL)
        run = para.add_run()
        run.text = bullet.text
        run.font.bold = bullet.bold
        run.font.size = Pt(16 if bullet.level == 0 else 13)
        if bullet.mono:
            run.font.name = _MONO


def _paginate(prs: Presentation, title: str, pages: Sequence[Sequence[_Bullet]]) -> None:
    for index, page in enumerate(pages):
        heading = title if index == 0 else f"{title} ({_CONTINUED})"
        _add_bullet_slide(prs, heading, page)


def render(
    *,
    question: str,
    blocks: Sequence[Block],
    citations: Sequence[Mapping[str, Any]],
    include_sources: bool,
    meta: Mapping[str, Any],
) -> bytes:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)

    title_slide = prs.slides.add_slide(prs.slide_layouts[0])
    title_slide.shapes.title.text = truncate(question or "-", 220)
    for paragraph in title_slide.shapes.title.text_frame.paragraphs:
        for run in paragraph.runs:
            run.font.size = Pt(30)
    if len(title_slide.placeholders) > 1:
        subtitle = title_slide.placeholders[1].text_frame
        subtitle.word_wrap = True
        subtitle.text = meta_summary(meta) or ""
        for paragraph in subtitle.paragraphs:
            for run in paragraph.runs:
                run.font.size = Pt(14)

    for view in verified_views(meta):
        bullets: list[_Bullet] = []
        if view.question:
            bullets.append(_Bullet(truncate(view.question, 200), bold=True))
        for section in _sections(view.blocks):
            bullets.extend(section.bullets)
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
            bullets.append(_Bullet(trail, level=1))
        _paginate(prs, VERIFIED_HEADING, _chunk(bullets, _MAX_BULLETS))

    for section in _sections(blocks):
        _paginate(prs, section.title, _chunk(section.bullets, _MAX_BULLETS))

    if include_sources:
        groups: list[list[_Bullet]] = []
        for view in citation_views(citations):
            group = [_Bullet(f"[{view.n}] {truncate(view.label, 160)}")]
            if view.snippet:
                group.append(_Bullet(truncate(view.snippet, 200), level=1))
            groups.append(group)
        if not groups:
            groups = [[_Bullet(NO_SOURCES_TEXT)]]
        _paginate(prs, SOURCES_HEADING, _chunk_groups(groups, _MAX_BULLETS))

    buffer = io.BytesIO()
    prs.save(buffer)
    return buffer.getvalue()


__all__ = ["render"]
