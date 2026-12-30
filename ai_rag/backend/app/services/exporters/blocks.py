"""Markdown answer -> typed block list, parsed exactly once per export.

Every writer (pdf/docx/xlsx/pptx/txt) consumes the block list produced here and never
touches markdown again, so all six formats agree on structure by construction.

Two deliberate simplifications, documented because they are visible in output:

* Nested lists are *flattened* into their outermost list, each item carrying a ``level``.
  The marker style therefore follows the outer list (a numbered list nested inside a
  bulleted one renders as indented bullets). Writers indent by ``level``.
* Block quotes contribute their inner blocks directly; the quote marker is dropped.

``parse_blocks`` never raises: malformed or exotic markdown degrades to a single
paragraph carrying the raw text, because an export must always produce a file.

This module also owns the handful of labels and citation/meta view helpers shared by the
writers — it is the only module all of them already import, and duplicating bilingual
strings across five writers is how they drift apart.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from markdown_it import MarkdownIt
from markdown_it.token import Token

# ------------------------------------------------------------------------------- labels

QUESTION_LABEL = "Soalan / Question"
ANSWER_LABEL = "Jawapan / Answer"
SOURCES_HEADING = "Sumber / Sources"
VERIFIED_HEADING = "Jawapan Disahkan / Verified answer"
DATE_LABEL = "Tarikh / Date"
USER_LABEL = "Pengguna / User"
MODEL_LABEL = "Model"
REFERENCE_LABEL = "Rujukan / Reference"
DEPARTMENT_LABEL = "Jabatan / Department"
PAGE_LABEL = "Halaman / Page"
SECTION_LABEL = "Bahagian / Section"
SNIPPET_LABEL = "Petikan / Snippet"
MATCHED_LABEL = "Padanan / Matched by"
SCORE_LABEL = "Skor / Score"
DOCUMENT_LABEL = "Dokumen / Document"
CURATED_BY_LABEL = "Disahkan oleh / Verified by"
CONTINUED_SUFFIX = "samb. / cont."
NO_SOURCES_TEXT = "Tiada sumber direkodkan / No sources recorded."


# -------------------------------------------------------------------------- block model


@dataclass(slots=True)
class Span:
    """A run of inline text with its emphasis flags."""

    text: str
    bold: bool = False
    italic: bool = False
    code: bool = False


@dataclass(slots=True)
class Heading:
    level: int
    text: str


@dataclass(slots=True)
class Paragraph:
    spans: list[Span] = field(default_factory=list)


@dataclass(slots=True)
class ListItem:
    spans: list[Span] = field(default_factory=list)
    level: int = 0


@dataclass(slots=True)
class BulletList:
    items: list[ListItem] = field(default_factory=list)


@dataclass(slots=True)
class OrderedList:
    items: list[ListItem] = field(default_factory=list)


@dataclass(slots=True)
class Code:
    text: str
    lang: str | None = None


@dataclass(slots=True)
class Table:
    header: list[str] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)


Block = Heading | Paragraph | BulletList | OrderedList | Code | Table

_LIST_OPEN = ("bullet_list_open", "ordered_list_open")
_LIST_CLOSE = ("bullet_list_close", "ordered_list_close")

_parser = MarkdownIt("commonmark").enable("table")


# ------------------------------------------------------------------------------ parsing


def plain_text(spans: Iterable[Span]) -> str:
    """Flatten spans to bare text (no markers, no backticks)."""
    return "".join(s.text for s in spans)


def parse_blocks(md: str | None) -> list[Block]:
    """Parse an answer body into blocks. Never raises."""
    text = (md or "").strip()
    if not text:
        return []
    try:
        tokens = _parser.parse(text)
        blocks = _walk(tokens, 0, len(tokens))
    except Exception:  # noqa: BLE001 - an export must never fail on odd markdown
        return [Paragraph([Span(text)])]
    if not blocks:
        return [Paragraph([Span(text)])]
    return blocks


def _walk(tokens: list[Token], start: int, end: int) -> list[Block]:
    blocks: list[Block] = []
    i = start
    while i < end:
        tok = tokens[i]
        kind = tok.type

        if kind == "heading_open":
            level = _heading_level(tok.tag)
            spans, i = _inline_at(tokens, i + 1, end)
            blocks.append(Heading(level=level, text=plain_text(spans).strip()))
            i = _skip_close(tokens, i, end, "heading_close")
            continue

        if kind == "paragraph_open":
            spans, i = _inline_at(tokens, i + 1, end)
            if spans:
                blocks.append(Paragraph(spans))
            i = _skip_close(tokens, i, end, "paragraph_close")
            continue

        if kind in ("fence", "code_block"):
            blocks.append(
                Code(text=tok.content.rstrip("\n"), lang=(tok.info or "").strip() or None)
            )
            i += 1
            continue

        if kind in _LIST_OPEN:
            close = _matching(tokens, i, end, _LIST_OPEN, _LIST_CLOSE)
            items = _parse_list(tokens, i + 1, close, 0)
            if items:
                blocks.append(
                    OrderedList(items) if kind == "ordered_list_open" else BulletList(items)
                )
            i = close + 1
            continue

        if kind == "table_open":
            close = _matching(tokens, i, end, ("table_open",), ("table_close",))
            table = _parse_table(tokens, i + 1, close)
            if table.header or table.rows:
                blocks.append(table)
            i = close + 1
            continue

        if kind == "blockquote_open":
            close = _matching(tokens, i, end, ("blockquote_open",), ("blockquote_close",))
            blocks.extend(_walk(tokens, i + 1, close))
            i = close + 1
            continue

        if kind == "inline":
            spans = _inline_spans(tok)
            if spans:
                blocks.append(Paragraph(spans))
            i += 1
            continue

        i += 1

    return blocks


def _heading_level(tag: str) -> int:
    try:
        return max(1, min(6, int(tag[1:])))
    except ValueError:
        return 1


def _inline_at(tokens: list[Token], index: int, end: int) -> tuple[list[Span], int]:
    """Read the inline token at ``index`` (if any) and return its spans plus the cursor."""
    if index < end and tokens[index].type == "inline":
        return _inline_spans(tokens[index]), index + 1
    return [], index


def _skip_close(tokens: list[Token], index: int, end: int, closer: str) -> int:
    if index < end and tokens[index].type == closer:
        return index + 1
    return index


def _matching(
    tokens: list[Token],
    open_at: int,
    end: int,
    opens: Sequence[str],
    closes: Sequence[str],
) -> int:
    """Index of the token closing the construct opened at ``open_at`` (or ``end``)."""
    depth = 0
    i = open_at
    while i < end:
        kind = tokens[i].type
        if kind in opens:
            depth += 1
        elif kind in closes:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return end


def _parse_list(tokens: list[Token], start: int, end: int, level: int) -> list[ListItem]:
    items: list[ListItem] = []
    i = start
    while i < end:
        tok = tokens[i]
        if tok.type != "list_item_open":
            i += 1
            continue
        close = _matching(tokens, i, end, ("list_item_open",), ("list_item_close",))
        items.extend(_parse_list_item(tokens, i + 1, close, level))
        i = close + 1
    return items


def _parse_list_item(
    tokens: list[Token], start: int, end: int, level: int
) -> list[ListItem]:
    """One markdown list item -> its own ListItem plus any nested items below it."""
    spans: list[Span] = []
    tail: list[ListItem] = []
    i = start
    while i < end:
        tok = tokens[i]
        kind = tok.type

        if kind == "paragraph_open":
            piece, i = _inline_at(tokens, i + 1, end)
            _extend_spans(spans, piece)
            i = _skip_close(tokens, i, end, "paragraph_close")
            continue

        if kind == "heading_open":
            piece, i = _inline_at(tokens, i + 1, end)
            _extend_spans(spans, [Span(plain_text(piece).strip(), bold=True)])
            i = _skip_close(tokens, i, end, "heading_close")
            continue

        if kind == "inline":
            _extend_spans(spans, _inline_spans(tok))
            i += 1
            continue

        if kind in _LIST_OPEN:
            close = _matching(tokens, i, end, _LIST_OPEN, _LIST_CLOSE)
            tail.extend(_parse_list(tokens, i + 1, close, level + 1))
            i = close + 1
            continue

        if kind in ("fence", "code_block"):
            for line in tok.content.rstrip("\n").splitlines():
                tail.append(ListItem([Span(line, code=True)], level=level + 1))
            i += 1
            continue

        if kind == "table_open":
            close = _matching(tokens, i, end, ("table_open",), ("table_close",))
            table = _parse_table(tokens, i + 1, close)
            for row in [table.header, *table.rows]:
                if any(cell for cell in row):
                    tail.append(ListItem([Span(" | ".join(row))], level=level + 1))
            i = close + 1
            continue

        if kind == "blockquote_open":
            close = _matching(tokens, i, end, ("blockquote_open",), ("blockquote_close",))
            for block in _walk(tokens, i + 1, close):
                if isinstance(block, Paragraph):
                    _extend_spans(spans, block.spans)
            i = close + 1
            continue

        i += 1

    out: list[ListItem] = []
    if spans:
        out.append(ListItem(spans, level=level))
    elif tail:
        out.append(ListItem([Span("")], level=level))
    out.extend(tail)
    return out


def _extend_spans(target: list[Span], extra: Sequence[Span]) -> None:
    if not extra:
        return
    if target:
        target.append(Span(" "))
    for span in extra:
        _push(target, span.text, span.bold, span.italic, span.code)


def _parse_table(tokens: list[Token], start: int, end: int) -> Table:
    header: list[str] = []
    rows: list[list[str]] = []
    in_head = False
    row: list[str] = []
    i = start
    while i < end:
        kind = tokens[i].type
        if kind == "thead_open":
            in_head = True
        elif kind == "thead_close":
            in_head = False
        elif kind == "tr_open":
            row = []
        elif kind in ("th_open", "td_open"):
            spans, i = _inline_at(tokens, i + 1, end)
            row.append(plain_text(spans).strip())
            continue
        elif kind == "tr_close":
            if in_head and not header:
                header = row
            else:
                rows.append(row)
            row = []
        i += 1
    width = max([len(header), *(len(r) for r in rows)] or [0])
    if header:
        header = header + [""] * (width - len(header))
    rows = [r + [""] * (width - len(r)) for r in rows]
    return Table(header=header, rows=rows)


def _inline_spans(token: Token) -> list[Span]:
    spans: list[Span] = []
    _consume_inline(token.children or [], spans, bold=0, italic=0)
    while spans and not spans[-1].text.strip():
        spans.pop()
    while spans and not spans[0].text.strip():
        spans.pop(0)
    return spans


def _consume_inline(
    children: Sequence[Token], spans: list[Span], *, bold: int, italic: int
) -> None:
    link_stack: list[str] = []
    for child in children:
        kind = child.type
        if kind == "text":
            _push(spans, child.content, bold > 0, italic > 0, False)
        elif kind == "code_inline":
            _push(spans, child.content, bold > 0, italic > 0, True)
        elif kind in ("strong_open", "b_open"):
            bold += 1
        elif kind in ("strong_close", "b_close"):
            bold = max(0, bold - 1)
        elif kind in ("em_open", "i_open"):
            italic += 1
        elif kind in ("em_close", "i_close"):
            italic = max(0, italic - 1)
        elif kind == "softbreak":
            _push(spans, " ", bold > 0, italic > 0, False)
        elif kind == "hardbreak":
            _push(spans, "\n", bold > 0, italic > 0, False)
        elif kind == "link_open":
            link_stack.append(child.attrGet("href") or "")
        elif kind == "link_close":
            href = link_stack.pop() if link_stack else ""
            if href and href not in plain_text(spans):
                _push(spans, f" ({href})", False, italic > 0, False)
        elif kind == "image":
            alt = child.content or (child.attrGet("alt") or "")
            src = child.attrGet("src") or ""
            _push(spans, alt or src, bold > 0, True, False)
        elif kind in ("s_open", "s_close", "html_inline"):
            continue
        elif child.children:
            _consume_inline(child.children, spans, bold=bold, italic=italic)
        elif child.content:
            _push(spans, child.content, bold > 0, italic > 0, False)


def _push(spans: list[Span], text: str, bold: bool, italic: bool, code: bool) -> None:
    if not text:
        return
    if spans:
        last = spans[-1]
        if last.bold == bold and last.italic == italic and last.code == code:
            last.text += text
            return
    spans.append(Span(text, bold=bold, italic=italic, code=code))


# ------------------------------------------------------------------- citation/meta views


@dataclass(slots=True)
class CitationView:
    """Normalized, display-ready view of one stored citation dict."""

    n: int
    title: str
    department: str
    page: str
    heading: str
    snippet: str
    matched_by: str
    score: str
    source_url: str
    filename: str

    @property
    def label(self) -> str:
        parts = [self.title or DOCUMENT_LABEL]
        if self.department:
            parts.append(self.department)
        if self.page:
            parts.append(f"p.{self.page}")
        if self.heading:
            parts.append(self.heading)
        return " · ".join(parts)


@dataclass(slots=True)
class VerifiedView:
    """A curated answer that was served with this query, body already parsed."""

    question: str
    answer_md: str
    curated_by: str
    updated_at: str
    department: str
    blocks: list[Block] = field(default_factory=list)


def citation_views(citations: Sequence[Mapping[str, Any]] | None) -> list[CitationView]:
    items = [c for c in (citations or []) if isinstance(c, Mapping)]
    items.sort(key=lambda c: _as_int(c.get("n"), 0))
    out: list[CitationView] = []
    for position, c in enumerate(items, start=1):
        page = c.get("page_no")
        score = c.get("score")
        out.append(
            CitationView(
                n=_as_int(c.get("n"), position) or position,
                title=_as_str(c.get("title")) or _as_str(c.get("original_filename")),
                department=_as_str(c.get("dept_code")),
                page="" if page in (None, "") else str(_as_int(page, 0)),
                heading=_as_str(c.get("heading_path")),
                snippet=" ".join(_as_str(c.get("snippet")).split()),
                matched_by=_as_str(c.get("matched_by")),
                score="" if score is None else f"{_as_float(score):.4f}",
                source_url=_as_str(c.get("source_url")),
                filename=_as_str(c.get("original_filename")),
            )
        )
    return out


def verified_views(meta: Mapping[str, Any] | None) -> list[VerifiedView]:
    raw = (meta or {}).get("verified") or []
    out: list[VerifiedView] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        answer_md = _as_str(item.get("answer_md"))
        out.append(
            VerifiedView(
                question=_as_str(item.get("question")),
                answer_md=answer_md,
                curated_by=_as_str(item.get("curated_by")),
                updated_at=format_datetime(item.get("updated_at")),
                department=_as_str(item.get("dept_code")),
                blocks=parse_blocks(answer_md),
            )
        )
    return out


def meta_pairs(meta: Mapping[str, Any] | None) -> list[tuple[str, str]]:
    """Label/value pairs for the document header, skipping unknown values."""
    data = meta or {}
    pairs: list[tuple[str, str]] = []
    asked_at = format_datetime(data.get("asked_at"))
    if asked_at:
        pairs.append((DATE_LABEL, asked_at))
    username = _as_str(data.get("username"))
    if username:
        pairs.append((USER_LABEL, username))
    model = _as_str(data.get("model"))
    if model:
        pairs.append((MODEL_LABEL, model))
    query_id = data.get("query_id")
    if query_id is not None:
        pairs.append((REFERENCE_LABEL, f"#{query_id}"))
    return pairs


def meta_summary(meta: Mapping[str, Any] | None) -> str:
    return " · ".join(f"{label}: {value}" for label, value in meta_pairs(meta))


def format_datetime(value: Any) -> str:
    if isinstance(value, dt.datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    if isinstance(value, dt.date):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, str) and value:
        try:
            return dt.datetime.fromisoformat(value).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            return value
    return ""


def truncate(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "\u2026"


def _as_str(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def _as_float(value: Any) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
