"""Document conversion, chunking and embedding — the only module that imports Docling.

Docling pulls torch and easyocr (~1 GB RSS), so nothing in the API process may import
this module: uploads are validated against ``app/formats.py`` instead. Here the heavy
imports run at module import time on purpose, because the importer is the dedicated
``rag-worker`` process and paying the cost once at startup beats paying it on the first
upload. The module itself stays importable without a database — the pool is only touched
inside ``ingest()``.

Concurrency is deliberately one conversion at a time: Docling's ``StandardPdfPipeline``
mutates a per-instance ``_page_sizes_by_no`` dict during ``_build_document`` and serializes
all PDF access behind a process-global ``pypdfium2_lock``, so parallel ``convert()`` calls
on one converter are a data race with no throughput benefit. The blocking work is pushed
to a worker thread so the event loop can still service signals, never to gain parallelism.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

from ..config import settings

# Must precede the transformers import: HF_HOME is read at import time.
os.environ.setdefault("HF_HOME", settings.hf_home)

from docling.chunking import HybridChunker  # noqa: E402
from docling.datamodel.accelerator_options import (  # noqa: E402
    AcceleratorDevice,
    AcceleratorOptions,
)
from docling.datamodel.base_models import ConversionStatus, InputFormat  # noqa: E402
from docling.datamodel.document import ConversionResult  # noqa: E402
from docling.datamodel.pipeline_options import (  # noqa: E402
    EasyOcrOptions,
    PdfPipelineOptions,
    TableFormerMode,
    TableStructureOptions,
)
from docling.document_converter import DocumentConverter, PdfFormatOption  # noqa: E402
from docling_core.transforms.chunker.tokenizer.huggingface import (  # noqa: E402
    HuggingFaceTokenizer,
)
from transformers import AutoTokenizer  # noqa: E402

from .. import db  # noqa: E402
from . import embeddings  # noqa: E402

log = logging.getLogger("rag.ingest")

ALLOWED_FORMATS: list[InputFormat] = [
    InputFormat.PDF,
    InputFormat.DOCX,
    InputFormat.DOC,
    InputFormat.PPTX,
    InputFormat.PPT,
    InputFormat.XLSX,
    InputFormat.XLS,
    InputFormat.MD,
    InputFormat.CSV,
    InputFormat.HTML,
    InputFormat.ASCIIDOC,
    InputFormat.IMAGE,
    InputFormat.EPUB,
    InputFormat.EMAIL,
    InputFormat.VTT,
]

_OK_STATUSES = (ConversionStatus.SUCCESS, ConversionStatus.PARTIAL_SUCCESS)

_INSERT_CHUNK_SQL = """
INSERT INTO chunks (document_id, dept_id, ord, text, heading_path, page_no, token_count, embedding)
VALUES ($1, $2, $3, $4, $5, $6, $7, ($8::text)::vector)
"""


@dataclass(slots=True)
class ChunkRow:
    ord: int
    text: str
    heading_path: str | None
    page_no: int | None
    token_count: int


async def mark_failed(document_id: int, message: str) -> None:
    """Flag a document as unusable. ``chunk_count`` is left alone: a failed re-ingest
    keeps the previously indexed chunks searchable until the editor retries."""
    await db.execute(
        """
        UPDATE documents
           SET status = 'failed', error_message = $2, updated_at = now()
         WHERE id = $1
        """,
        document_id,
        message[:2000],
    )


class Ingestor:
    """Owns the Docling converter and chunker; both are built exactly once."""

    def __init__(self) -> None:
        pipeline_options = PdfPipelineOptions(
            do_ocr=True,
            # Explicit: the default OcrAutoOptions probes for engines and, with the
            # packages this project installs, would land on RapidOCR with a Chinese
            # recognizer.
            ocr_options=EasyOcrOptions(lang=["en", "ms"]),
            do_table_structure=True,
            table_structure_options=TableStructureOptions(mode=TableFormerMode.ACCURATE),
            document_timeout=settings.docling_timeout_s,
            accelerator_options=AcceleratorOptions(
                device=AcceleratorDevice.CPU,
                num_threads=settings.docling_threads,
            ),
            artifacts_path=settings.docling_artifacts_path,
        )
        self.converter = DocumentConverter(
            allowed_formats=ALLOWED_FORMATS,
            format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options)},
        )
        # Load the layout/table/OCR models now instead of on the first upload.
        self.converter.initialize_pipeline(InputFormat.PDF)

        self.tokenizer = HuggingFaceTokenizer(
            tokenizer=AutoTokenizer.from_pretrained(settings.embed_model_path),
            # REQUIRED: Qwen3-Embedding ships no sentence_bert_config.json, so Docling's
            # auto-derivation of the window raises RuntimeError.
            max_tokens=settings.chunk_max_tokens,
        )
        self.chunker = HybridChunker(tokenizer=self.tokenizer, merge_peers=True)
        log.info(
            "ingestor ready (formats=%d, max_tokens=%d, artifacts=%s)",
            len(ALLOWED_FORMATS),
            settings.chunk_max_tokens,
            settings.docling_artifacts_path,
        )

    # ------------------------------------------------------------------ blocking helpers

    def _convert(self, path: Path) -> ConversionResult:
        # raises_on_error=False plus an explicit status branch is required: the default
        # raises ConversionError, which would kill the worker loop.
        return self.converter.convert(path, raises_on_error=False)

    def _chunk(self, result: ConversionResult) -> list[ChunkRow]:
        rows: list[ChunkRow] = []
        for chunk in self.chunker.chunk(dl_doc=result.document):
            text = self.chunker.contextualize(chunk=chunk)
            if not text or not text.strip():
                continue
            meta = chunk.meta
            headings = [h for h in (getattr(meta, "headings", None) or []) if h]
            pages = {
                int(prov.page_no)
                for item in (getattr(meta, "doc_items", None) or ())
                # prov is empty for non-paginated formats (MD, HTML, CSV, TXT).
                for prov in (getattr(item, "prov", None) or ())
                if getattr(prov, "page_no", None)
            }
            rows.append(
                ChunkRow(
                    ord=len(rows),
                    text=text,
                    heading_path=" > ".join(headings) or None,
                    page_no=min(pages, default=None),
                    token_count=self.tokenizer.count_tokens(text),
                )
            )
        return rows

    # ------------------------------------------------------------------ pipeline

    async def ingest(self, doc: Mapping[str, Any]) -> None:
        """Run the full pipeline for one claimed ``documents`` row and update it.

        Terminal states are written here, so the caller only has to handle unexpected
        exceptions. The source file is never deleted, even on failure, so an editor can
        retry after fixing the cause.
        """
        document_id = int(doc["id"])
        dept_id = int(doc["dept_id"])
        path = Path(str(doc["filepath"]))
        started = time.monotonic()

        if not path.is_file():
            await mark_failed(document_id, f"File is missing on disk: {path}")
            log.error("document %s: file missing (%s)", document_id, path)
            return

        result = await asyncio.to_thread(self._convert, path)

        if result.has_timeout_errors():
            await mark_failed(
                document_id,
                f"Conversion timed out after {settings.docling_timeout_s:.0f}s; "
                "the file was kept so it can be retried.",
            )
            log.warning("document %s: conversion timed out", document_id)
            return

        if result.status not in _OK_STATUSES:
            detail = "; ".join(_error_texts(result)) or f"conversion status {result.status.value}"
            await mark_failed(document_id, detail[:2000])
            log.warning("document %s: conversion failed: %s", document_id, detail[:500])
            return

        rows = await asyncio.to_thread(self._chunk, result)
        if not rows:
            await mark_failed(document_id, "No extractable text")
            log.warning("document %s: no extractable text", document_id)
            return

        vectors = await _embed_rows(rows)
        if len(vectors) != len(rows):
            await mark_failed(
                document_id,
                f"Embedding count mismatch: {len(vectors)} vectors for {len(rows)} chunks",
            )
            log.error("document %s: embedding count mismatch", document_id)
            return

        page_count = int(getattr(result.input, "page_count", 0) or 0) or None
        records = [
            (
                document_id,
                dept_id,
                row.ord,
                row.text,
                row.heading_path,
                row.page_no,
                row.token_count,
                db.vector_literal(vector),
            )
            for row, vector in zip(rows, vectors)
        ]

        async with db.transaction() as conn:
            await conn.execute("DELETE FROM chunks WHERE document_id = $1", document_id)
            await conn.executemany(_INSERT_CHUNK_SQL, records)
            await conn.execute(
                """
                UPDATE documents
                   SET status = 'ready', error_message = NULL, chunk_count = $2,
                       page_count = $3, ingested_at = now(), updated_at = now()
                 WHERE id = $1
                """,
                document_id,
                len(rows),
                page_count,
            )

        log.info(
            "document %s ready: %d chunks, %s pages, %.1fs (%s)",
            document_id,
            len(rows),
            page_count if page_count is not None else "?",
            time.monotonic() - started,
            result.status.value,
        )


def _error_texts(result: ConversionResult) -> Iterator[str]:
    for error in result.errors:
        message = getattr(error, "error_message", None)
        yield str(message) if message else str(error)


async def _embed_rows(rows: Sequence[ChunkRow]) -> list[list[float]]:
    """Embed chunk text with ``kind='document'`` in batches of ``EMBED_BATCH_SIZE``."""
    size = max(1, settings.embed_batch_size)
    vectors: list[list[float]] = []
    for start in range(0, len(rows), size):
        batch = [row.text for row in rows[start : start + size]]
        vectors.extend(await embeddings.embed_documents(batch))
    return vectors
