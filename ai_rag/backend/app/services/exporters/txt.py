"""Plain-text and markdown writers.

``render_md`` ships the stored markdown verbatim — that is the whole point of the ``md``
export, so nothing is reformatted — wrapped in a small header and, optionally, a markdown
Sources list. ``render_txt`` flattens the parsed blocks instead: headings underlined,
bullets as ``- ``, ordered items renumbered per level, code indented four spaces, tables
as tab-separated rows.
"""

from __future__ import annotations

import textwrap
from collections.abc import Mapping, Sequence
from typing import Any

from .blocks import (
    ANSWER_LABEL,
    Block,
    BulletList,
    Code,
    CURATED_BY_LABEL,
    Heading,
    NO_SOURCES_TEXT,
    OrderedList,
    Paragraph,
    QUESTION_LABEL,
    SOURCES_HEADING,
    Table,
    VERIFIED_HEADING,
    citation_views,
    meta_pairs,
    plain_text,
    truncate,
    verified_views,
)

_WIDTH = 96
_UNDERLINE = {1: "=", 2: "-"}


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


def _wrap(text: str, indent: str = "", first: str | None = None) -> list[str]:
    text = " ".join(text.split())
    if not text:
        return [""]
    return textwrap.wrap(
        text,
        width=_WIDTH,
        initial_indent=first if first is not None else indent,
        subsequent_indent=indent,
        break_long_words=False,
        break_on_hyphens=False,
    ) or [""]


def _flatten(blocks: Sequence[Block]) -> list[str]:
    lines: list[str] = []
    for block in blocks:
        if isinstance(block, Heading):
            text = block.text or "-"
            lines.append(text)
            lines.append(_UNDERLINE.get(block.level, "~") * max(3, len(text)))
            lines.append("")
        elif isinstance(block, Paragraph):
            lines.extend(_wrap(plain_text(block.spans)))
            lines.append("")
        elif isinstance(block, (BulletList, OrderedList)):
            ordered = isinstance(block, OrderedList)
            counters: dict[int, int] = {}
            for item in block.items:
                indent = "  " * item.level
                if ordered:
                    counters[item.level] = counters.get(item.level, 0) + 1
                    for deeper in [lvl for lvl in counters if lvl > item.level]:
                        counters[deeper] = 0
                    marker = f"{counters[item.level]}. "
                else:
                    marker = "- "
                lines.extend(
                    _wrap(
                        plain_text(item.spans),
                        indent=indent + " " * len(marker),
                        first=indent + marker,
                    )
                )
            lines.append("")
        elif isinstance(block, Code):
            for line in (block.text or "").splitlines() or [""]:
                lines.append("    " + line)
            lines.append("")
        elif isinstance(block, Table):
            if block.header and any(cell for cell in block.header):
                lines.append("\t".join(block.header))
            for row in block.rows:
                lines.append("\t".join(row))
            lines.append("")
    while lines and not lines[-1]:
        lines.pop()
    return lines


def _header_lines(question: str, meta: Mapping[str, Any]) -> list[str]:
    lines = [f"{QUESTION_LABEL}: {' '.join((question or '-').split())}"]
    for label, value in meta_pairs(meta):
        lines.append(f"{label}: {value}")
    lines.append("=" * _WIDTH)
    lines.append("")
    return lines


def _sources_lines(citations: Sequence[Mapping[str, Any]]) -> list[str]:
    lines = ["", SOURCES_HEADING, "-" * len(SOURCES_HEADING)]
    views = citation_views(citations)
    if not views:
        lines.append(NO_SOURCES_TEXT)
        return lines
    for view in views:
        lines.extend(_wrap(view.label, indent="    ", first=f"[{view.n}] "))
        detail = " · ".join(
            part for part in (view.filename, view.source_url, view.matched_by, view.score) if part
        )
        if detail:
            lines.extend(_wrap(detail, indent="    "))
        if view.snippet:
            lines.extend(_wrap(truncate(view.snippet, 400), indent="    "))
        lines.append("")
    while lines and not lines[-1]:
        lines.pop()
    return lines


def render_txt(
    *,
    question: str,
    blocks: Sequence[Block],
    citations: Sequence[Mapping[str, Any]],
    include_sources: bool,
    meta: Mapping[str, Any],
) -> bytes:
    lines = _header_lines(question, meta)

    for view in verified_views(meta):
        lines.append(VERIFIED_HEADING)
        lines.append("-" * len(VERIFIED_HEADING))
        if view.question:
            lines.extend(_wrap(view.question))
            lines.append("")
        lines.extend(_flatten(view.blocks))
        trail = _verified_trail(view.curated_by, view.department, view.updated_at)
        if trail:
            lines.append("")
            lines.extend(_wrap(trail))
        lines.append("")

    lines.append(ANSWER_LABEL)
    lines.append("-" * len(ANSWER_LABEL))
    lines.extend(_flatten(blocks) or ["-"])

    if include_sources:
        lines.extend(_sources_lines(citations))

    return ("\n".join(lines).rstrip() + "\n").encode("utf-8")


def render_md(
    *,
    question: str,
    answer_md: str,
    citations: Sequence[Mapping[str, Any]],
    include_sources: bool,
    meta: Mapping[str, Any],
) -> bytes:
    parts: list[str] = [f"# {' '.join((question or '-').split())}", ""]
    pairs = meta_pairs(meta)
    if pairs:
        parts.append("*" + " · ".join(f"{label}: {value}" for label, value in pairs) + "*")
        parts.append("")

    for view in verified_views(meta):
        parts.append(f"## {VERIFIED_HEADING}")
        parts.append("")
        if view.question:
            parts.append(f"**{' '.join(view.question.split())}**")
            parts.append("")
        if view.answer_md.strip():
            parts.append(view.answer_md.strip())
            parts.append("")
        trail = _verified_trail(view.curated_by, view.department, view.updated_at)
        if trail:
            parts.append(f"*{trail}*")
            parts.append("")

    parts.append(f"## {ANSWER_LABEL}")
    parts.append("")
    parts.append((answer_md or "-").strip())
    parts.append("")

    if include_sources:
        parts.append(f"## {SOURCES_HEADING}")
        parts.append("")
        views = citation_views(citations)
        if not views:
            parts.append(NO_SOURCES_TEXT)
        for view in views:
            label = view.label
            if view.source_url:
                label = f"[{label}]({view.source_url})"
            parts.append(f"{view.n}. **[{view.n}]** {label}")
            detail = " · ".join(
                part for part in (view.filename, view.matched_by, view.score) if part
            )
            if detail:
                parts.append(f"   *{detail}*")
            if view.snippet:
                parts.append(f"   > {truncate(view.snippet, 400)}")
        parts.append("")

    return ("\n".join(parts).rstrip() + "\n").encode("utf-8")


__all__ = ["render_md", "render_txt"]
