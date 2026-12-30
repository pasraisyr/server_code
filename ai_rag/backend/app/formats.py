"""Accepted upload formats.

Kept in its own light module so the API process can validate uploads without importing
``services/ingest.py``, which pulls Docling and torch (~1 GB RSS) into memory.

Derived from Docling's ``FormatToExtensions``: ``.txt`` is accepted and handled as
``InputFormat.MD`` (there is no ``InputFormat.TXT``); ``.log``, ``.rtf``, arbitrary
``.json`` and the OpenDocument family are deliberately **not** accepted.
"""

from __future__ import annotations

from pathlib import Path

ACCEPTED_EXTENSIONS: frozenset[str] = frozenset(
    {
        # PDF
        "pdf",
        # Word
        "docx", "dotx", "docm", "dotm", "doc", "dot",
        # PowerPoint
        "pptx", "potx", "ppsx", "pptm", "potm", "ppsm", "ppt", "pot", "pps",
        # Excel
        "xlsx", "xlsm", "xls", "xlt",
        # Text-ish
        "md", "txt", "text", "csv", "html", "htm", "xhtml",
        "adoc", "asciidoc", "asc", "epub", "eml", "msg", "vtt",
        # Images (OCR)
        "jpg", "jpeg", "png", "tif", "tiff", "bmp", "webp",
    }
)

MIME_BY_EXTENSION: dict[str, str] = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "doc": "application/msword",
    "dot": "application/msword",
    "dotx": "application/vnd.openxmlformats-officedocument.wordprocessingml.template",
    "docm": "application/vnd.ms-word.document.macroEnabled.12",
    "dotm": "application/vnd.ms-word.template.macroEnabled.12",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "ppt": "application/vnd.ms-powerpoint",
    "pot": "application/vnd.ms-powerpoint",
    "pps": "application/vnd.ms-powerpoint",
    "potx": "application/vnd.openxmlformats-officedocument.presentationml.template",
    "ppsx": "application/vnd.openxmlformats-officedocument.presentationml.slideshow",
    "pptm": "application/vnd.ms-powerpoint.presentation.macroEnabled.12",
    "potm": "application/vnd.ms-powerpoint.template.macroEnabled.12",
    "ppsm": "application/vnd.ms-powerpoint.slideshow.macroEnabled.12",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "xlsm": "application/vnd.ms-excel.sheet.macroEnabled.12",
    "xls": "application/vnd.ms-excel",
    "xlt": "application/vnd.ms-excel",
    "md": "text/markdown",
    "txt": "text/plain",
    "text": "text/plain",
    "csv": "text/csv",
    "html": "text/html",
    "htm": "text/html",
    "xhtml": "application/xhtml+xml",
    "adoc": "text/asciidoc",
    "asciidoc": "text/asciidoc",
    "asc": "text/asciidoc",
    "epub": "application/epub+zip",
    "eml": "message/rfc822",
    "msg": "application/vnd.ms-outlook",
    "vtt": "text/vtt",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "tif": "image/tiff",
    "tiff": "image/tiff",
    "bmp": "image/bmp",
    "webp": "image/webp",
}

# Content types a web-source crawl may ingest as a binary document (``follow_documents``).
WEB_DOCUMENT_CONTENT_TYPES: dict[str, str] = {
    "application/pdf": "pdf",
    "application/msword": "doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.ms-excel": "xls",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "application/vnd.ms-powerpoint": "ppt",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
}


def extension_of(filename: str) -> str:
    return Path(filename).suffix.lower().lstrip(".")


def is_accepted(filename: str) -> bool:
    return extension_of(filename) in ACCEPTED_EXTENSIONS


def mime_for(filename: str, fallback: str = "application/octet-stream") -> str:
    return MIME_BY_EXTENSION.get(extension_of(filename), fallback)


def accepted_list() -> str:
    """Human-readable list used in the 415 rejection message."""
    return ", ".join(sorted(ACCEPTED_EXTENSIONS))
