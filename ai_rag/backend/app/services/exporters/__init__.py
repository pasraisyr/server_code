"""Answer exporters: one markdown parse, six real writers.

``render`` parses the stored answer markdown once (``blocks.parse_blocks``) and hands the
resulting block list to the requested writer, so pdf/docx/xlsx/pptx/txt all describe the
same structure and no format is a disguised fallback of another. The ``md`` writer is the
exception by design: it ships the stored markdown verbatim.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from . import docx as _docx
from . import pdf as _pdf
from . import pptx as _pptx
from . import txt as _txt
from . import xlsx as _xlsx
from .blocks import parse_blocks

MEDIA_TYPES: dict[str, str] = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "txt": "text/plain; charset=utf-8",
    "md": "text/markdown; charset=utf-8",
}

FORMATS: tuple[str, ...] = tuple(MEDIA_TYPES)


def render(
    fmt: str,
    *,
    question: str,
    answer_md: str,
    citations: list[dict[str, Any]] | Sequence[Mapping[str, Any]],
    include_sources: bool,
    meta: dict[str, Any] | Mapping[str, Any],
) -> bytes:
    """Render one stored answer into ``fmt``. Raises ``ValueError`` on unknown formats."""
    key = (fmt or "").strip().lower().lstrip(".")
    if key not in MEDIA_TYPES:
        raise ValueError(
            f"unsupported export format {fmt!r}; expected one of {', '.join(FORMATS)}"
        )

    if key == "md":
        return _txt.render_md(
            question=question,
            answer_md=answer_md,
            citations=citations,
            include_sources=include_sources,
            meta=meta,
        )

    blocks = parse_blocks(answer_md)
    common: dict[str, Any] = {
        "question": question,
        "blocks": blocks,
        "citations": citations,
        "include_sources": include_sources,
        "meta": meta,
    }
    if key == "txt":
        return _txt.render_txt(**common)
    if key == "pdf":
        return _pdf.render(**common)
    if key == "docx":
        return _docx.render(**common)
    if key == "xlsx":
        return _xlsx.render(**common)
    return _pptx.render(**common)


__all__ = ["FORMATS", "MEDIA_TYPES", "render"]
