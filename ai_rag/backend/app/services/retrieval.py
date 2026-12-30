"""Hybrid retrieval: dense vectors and bilingual full text fused with RRF.

Three non-obvious invariants live in this module.

1. **The department filter is repeated inside every branch.** Factoring it into a shared
   CTE looks tidier but a CTE referenced twice is materialized by Postgres, which throws
   away the ORDER BY/LIMIT that lets the HNSW index answer the vector branch as an index
   scan. Repetition here is a performance requirement, not duplication.

2. **``SET LOCAL hnsw.ef_search`` must run on the same connection inside the same
   transaction as the query.** ``SET LOCAL`` takes no bind parameters, so the value is
   interpolated — it comes from configuration and is coerced to ``int``, never from user
   input. Both the chunk query and the curated query run inside that one transaction, so a
   retrieval costs one connection acquisition and two round trips.

3. **Only the original question is embedded.** Qwen3-Embedding is cross-lingual, so a
   Malay question already retrieves English passages; averaging the vectors of two
   translations blurs the query point and measurably costs recall. Translations are used
   for the lexical channel only.

A ``None`` tsquery (stopword-only input) selects a genuinely different, simpler statement
rather than a query with a bogus tsquery bound: ``@@`` against an empty tsquery would still
be planned and executed for nothing.

Vectors are bound as ``($n::text)::vector``, not ``$n::vector``. With the shorter form
Postgres resolves the parameter's own type to ``vector``, and asyncpg has no codec for an
extension type, so the statement fails at prepare time with "no encoder for OID". The inner
cast pins the parameter to ``text`` and the outer cast goes through pgvector's input
function, which keeps ``db.vector_literal`` as the single place vectors are serialized.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

import asyncpg

from .. import db, schemas, text
from ..config import settings
from . import embeddings, expansion

log = logging.getLogger("rag.retrieval")

# ---------------------------------------------------------------------------- statements

# Parameters: $1 query vector, $2 tsquery, $3 dept ids, $4 candidates, $5 w_vec, $6 w_fts,
# $7 rrf_k, $8 w_feedback, $9 top_k.
CHUNK_HYBRID_SQL = """
WITH vec AS (
  SELECT c.id, ROW_NUMBER() OVER (ORDER BY c.embedding <=> ($1::text)::vector) AS rnk
  FROM chunks c JOIN documents d ON d.id = c.document_id
  WHERE d.status='ready' AND d.deleted_at IS NULL AND c.dept_id = ANY($3::int[])
  ORDER BY c.embedding <=> ($1::text)::vector
  LIMIT $4),
fts AS (
  SELECT c.id, ROW_NUMBER() OVER (ORDER BY ts_rank_cd(c.tsv, $2::tsquery) DESC) AS rnk
  FROM chunks c JOIN documents d ON d.id = c.document_id
  WHERE d.status='ready' AND d.deleted_at IS NULL AND c.dept_id = ANY($3::int[])
    AND c.tsv @@ $2::tsquery
  ORDER BY ts_rank_cd(c.tsv, $2::tsquery) DESC
  LIMIT $4),
fused AS (
  SELECT COALESCE(v.id, f.id) AS chunk_id, v.rnk AS vec_rank, f.rnk AS fts_rank,
         $5::float / ($7::float + COALESCE(v.rnk, 1000000)) +
         $6::float / ($7::float + COALESCE(f.rnk, 1000000)) AS base
  FROM vec v FULL OUTER JOIN fts f ON f.id = v.id)
SELECT c.id AS chunk_id, c.document_id, c.text, c.heading_path, c.page_no,
       d.title, d.dept_id, dp.code AS dept_code, d.original_filename, d.upload_datetime,
       d.origin, d.source_url,
       fu.vec_rank, fu.fts_rank,
       fu.base * (1 + $8::float *
           tanh((COALESCE(s.pos_votes,0) - COALESCE(s.neg_votes,0)) / 3.0)) AS score
FROM fused fu
JOIN chunks c    ON c.id = fu.chunk_id
JOIN documents d ON d.id = c.document_id
JOIN departments dp ON dp.id = d.dept_id
LEFT JOIN chunk_stats s ON s.chunk_id = c.id
ORDER BY score DESC
LIMIT $9;
"""

# Vector-only variant used when the question carries no indexable lexemes.
# Parameters: $1 query vector, $2 dept ids, $3 candidates, $4 w_vec, $5 rrf_k,
# $6 w_feedback, $7 top_k.
CHUNK_VECTOR_SQL = """
WITH vec AS (
  SELECT c.id, ROW_NUMBER() OVER (ORDER BY c.embedding <=> ($1::text)::vector) AS rnk
  FROM chunks c JOIN documents d ON d.id = c.document_id
  WHERE d.status='ready' AND d.deleted_at IS NULL AND c.dept_id = ANY($2::int[])
  ORDER BY c.embedding <=> ($1::text)::vector
  LIMIT $3),
fused AS (
  SELECT v.id AS chunk_id, v.rnk AS vec_rank, NULL::bigint AS fts_rank,
         $4::float / ($5::float + v.rnk) AS base
  FROM vec v)
SELECT c.id AS chunk_id, c.document_id, c.text, c.heading_path, c.page_no,
       d.title, d.dept_id, dp.code AS dept_code, d.original_filename, d.upload_datetime,
       d.origin, d.source_url,
       fu.vec_rank, fu.fts_rank,
       fu.base * (1 + $6::float *
           tanh((COALESCE(s.pos_votes,0) - COALESCE(s.neg_votes,0)) / 3.0)) AS score
FROM fused fu
JOIN chunks c    ON c.id = fu.chunk_id
JOIN documents d ON d.id = c.document_id
JOIN departments dp ON dp.id = d.dept_id
LEFT JOIN chunk_stats s ON s.chunk_id = c.id
ORDER BY score DESC
LIMIT $7;
"""

# Step 9.4: the same fusion restricted to curated answers.
# Parameters: $1 query vector, $2 tsquery, $3 dept ids, $4 candidates, $5 w_vec, $6 w_fts,
# $7 rrf_k, $8 normalized question, $9 limit.
CURATED_HYBRID_SQL = """
WITH vec AS (
  SELECT ca.id, ROW_NUMBER() OVER (ORDER BY ca.embedding <=> ($1::text)::vector) AS rnk
  FROM curated_answers ca
  WHERE ca.is_active AND ca.dept_id = ANY($3::int[])
  ORDER BY ca.embedding <=> ($1::text)::vector
  LIMIT $4),
fts AS (
  SELECT ca.id, ROW_NUMBER() OVER (ORDER BY ts_rank_cd(ca.tsv, $2::tsquery) DESC) AS rnk
  FROM curated_answers ca
  WHERE ca.is_active AND ca.dept_id = ANY($3::int[])
    AND ca.tsv @@ $2::tsquery
  ORDER BY ts_rank_cd(ca.tsv, $2::tsquery) DESC
  LIMIT $4),
fused AS (
  SELECT COALESCE(v.id, f.id) AS curated_id,
         $5::float / ($7::float + COALESCE(v.rnk, 1000000)) +
         $6::float / ($7::float + COALESCE(f.rnk, 1000000)) AS score
  FROM vec v FULL OUTER JOIN fts f ON f.id = v.id)
SELECT ca.id, ca.question, ca.answer_md, ca.dept_id, dp.code AS dept_code,
       1 - (ca.embedding <=> ($1::text)::vector) AS cosine,
       fu.score, ca.source, u.full_name AS curated_by, ca.updated_at,
       (ca.question_norm = $8::text) AS exact_match
FROM fused fu
JOIN curated_answers ca ON ca.id = fu.curated_id
JOIN departments dp ON dp.id = ca.dept_id
LEFT JOIN users u ON u.id = ca.created_by
ORDER BY exact_match DESC, fu.score DESC
LIMIT $9;
"""

# Parameters: $1 query vector, $2 dept ids, $3 candidates, $4 w_vec, $5 rrf_k,
# $6 normalized question, $7 limit.
CURATED_VECTOR_SQL = """
WITH vec AS (
  SELECT ca.id, ROW_NUMBER() OVER (ORDER BY ca.embedding <=> ($1::text)::vector) AS rnk
  FROM curated_answers ca
  WHERE ca.is_active AND ca.dept_id = ANY($2::int[])
  ORDER BY ca.embedding <=> ($1::text)::vector
  LIMIT $3),
fused AS (
  SELECT v.id AS curated_id, $4::float / ($5::float + v.rnk) AS score
  FROM vec v)
SELECT ca.id, ca.question, ca.answer_md, ca.dept_id, dp.code AS dept_code,
       1 - (ca.embedding <=> ($1::text)::vector) AS cosine,
       fu.score, ca.source, u.full_name AS curated_by, ca.updated_at,
       (ca.question_norm = $6::text) AS exact_match
FROM fused fu
JOIN curated_answers ca ON ca.id = fu.curated_id
JOIN departments dp ON dp.id = ca.dept_id
LEFT JOIN users u ON u.id = ca.created_by
ORDER BY exact_match DESC, fu.score DESC
LIMIT $7;
"""


# ---------------------------------------------------------------------------- data model


@dataclass(slots=True)
class RetrievedChunk:
    chunk_id: int
    document_id: int
    text: str
    heading_path: str | None
    page_no: int | None
    title: str
    dept_id: int
    dept_code: str | None
    original_filename: str | None
    origin: str
    source_url: str | None
    upload_datetime: datetime | None
    vec_rank: int | None
    fts_rank: int | None
    score: float

    @property
    def matched_by(self) -> str:
        if self.vec_rank is not None and self.fts_rank is not None:
            return "both"
        if self.fts_rank is not None:
            return "keyword"
        return "vector"


@dataclass(slots=True)
class CuratedMatch:
    id: int
    question: str
    answer_md: str
    dept_id: int
    dept_code: str | None
    cosine: float
    score: float
    source: str
    curated_by: str | None
    updated_at: datetime | None


@dataclass(slots=True)
class RetrievalResult:
    query: str
    expanded: dict[str, str] | None
    query_vector: list[float]
    chunks: list[RetrievedChunk]
    curated: list[CuratedMatch]
    tsquery: str | None


# ------------------------------------------------------------------------------- mapping


def _chunk_from_row(row: asyncpg.Record) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=int(row["chunk_id"]),
        document_id=int(row["document_id"]),
        text=row["text"],
        heading_path=row["heading_path"],
        page_no=row["page_no"],
        title=row["title"],
        dept_id=int(row["dept_id"]),
        dept_code=row["dept_code"],
        original_filename=row["original_filename"],
        origin=row["origin"] or "upload",
        source_url=row["source_url"],
        upload_datetime=row["upload_datetime"],
        vec_rank=int(row["vec_rank"]) if row["vec_rank"] is not None else None,
        fts_rank=int(row["fts_rank"]) if row["fts_rank"] is not None else None,
        score=float(row["score"]),
    )


def _curated_from_row(row: asyncpg.Record) -> CuratedMatch:
    return CuratedMatch(
        id=int(row["id"]),
        question=row["question"],
        answer_md=row["answer_md"],
        dept_id=int(row["dept_id"]),
        dept_code=row["dept_code"],
        cosine=float(row["cosine"]),
        score=float(row["score"]),
        source=row["source"],
        curated_by=row["curated_by"],
        updated_at=row["updated_at"],
    )


def to_citations(chunks: Sequence[RetrievedChunk]) -> list[schemas.Citation]:
    """Numbered citation payload; ``n`` is 1-based and matches the prompt's source marker."""
    return [
        schemas.Citation(
            n=i + 1,
            chunk_id=c.chunk_id,
            document_id=c.document_id,
            title=c.title,
            original_filename=c.original_filename,
            dept_id=c.dept_id,
            dept_code=c.dept_code,
            page_no=c.page_no,
            heading_path=c.heading_path,
            snippet=text.snippet(c.text, 320),
            score=c.score,
            vec_rank=c.vec_rank,
            fts_rank=c.fts_rank,
            matched_by=c.matched_by,  # type: ignore[arg-type]
            origin="web" if c.origin == "web" else "upload",
            source_url=c.source_url,
        )
        for i, c in enumerate(chunks)
    ]


def to_curated_hits(matches: Sequence[CuratedMatch]) -> list[schemas.CuratedHit]:
    return [
        schemas.CuratedHit(
            id=m.id,
            question=m.question,
            answer_md=m.answer_md,
            dept_id=m.dept_id,
            dept_code=m.dept_code,
            cosine=m.cosine,
            score=m.score,
            source="import" if m.source == "import" else "manual",
            curated_by=m.curated_by,
            updated_at=m.updated_at,
        )
        for m in matches
    ]


# ----------------------------------------------------------------------------- retrieval


async def _set_ef_search(conn: asyncpg.Connection) -> None:
    """Widen the HNSW search list for this transaction only.

    ``SET LOCAL`` rejects bind parameters, so the value is interpolated after an ``int``
    coercion; it originates in configuration and can never carry user input.
    """
    ef = int(settings.hnsw_ef_search)
    await conn.execute(f"SET LOCAL hnsw.ef_search = {ef}")


async def _fetch_chunks(
    conn: asyncpg.Connection,
    vector_literal: str,
    tsquery: str | None,
    dept_ids: list[int],
    candidates: int,
    limit: int,
) -> list[RetrievedChunk]:
    if tsquery:
        rows = await conn.fetch(
            CHUNK_HYBRID_SQL,
            vector_literal,
            tsquery,
            dept_ids,
            candidates,
            settings.w_vec,
            settings.w_fts,
            float(settings.rrf_k),
            settings.w_feedback,
            limit,
        )
    else:
        rows = await conn.fetch(
            CHUNK_VECTOR_SQL,
            vector_literal,
            dept_ids,
            candidates,
            settings.w_vec,
            float(settings.rrf_k),
            settings.w_feedback,
            limit,
        )
    return [_chunk_from_row(row) for row in rows]


async def _fetch_curated(
    conn: asyncpg.Connection,
    vector_literal: str,
    tsquery: str | None,
    dept_ids: list[int],
    candidates: int,
    normalized: str,
    limit: int,
) -> list[CuratedMatch]:
    if tsquery:
        rows = await conn.fetch(
            CURATED_HYBRID_SQL,
            vector_literal,
            tsquery,
            dept_ids,
            candidates,
            settings.w_vec,
            settings.w_fts,
            float(settings.rrf_k),
            normalized,
            limit,
        )
    else:
        rows = await conn.fetch(
            CURATED_VECTOR_SQL,
            vector_literal,
            dept_ids,
            candidates,
            settings.w_vec,
            float(settings.rrf_k),
            normalized,
            limit,
        )
    return [_curated_from_row(row) for row in rows]


async def retrieve(
    question: str,
    dept_ids: list[int],
    *,
    top_k: int | None = None,
    expand_query: bool | None = None,
    candidates: int | None = None,
) -> RetrievalResult:
    """Run the full retrieval pipeline for one question inside one transaction.

    ``dept_ids`` is the caller's *resolved* department list; it is bound into every branch
    of every statement, so an empty list can only ever return nothing.
    """
    normalized = text.normalize_question(question)
    limit = top_k or settings.top_k
    depth = candidates or settings.retrieve_candidates
    if not normalized or not dept_ids:
        return RetrievalResult(
            query=normalized,
            expanded=None,
            query_vector=[],
            chunks=[],
            curated=[],
            tsquery=None,
        )

    expanded: dict[str, str] | None = None
    want_expansion = settings.query_expansion if expand_query is None else expand_query
    if want_expansion:
        expanded = await expansion.expand(normalized)

    tsquery = await text.build_tsquery(
        normalized,
        expanded.get("en") if expanded else None,
        expanded.get("ms") if expanded else None,
    )

    query_vector = await embeddings.embed_query(normalized)
    literal = db.vector_literal(query_vector)
    norm_key = normalized.lower()

    async with db.transaction() as conn:
        await _set_ef_search(conn)
        chunks = await _fetch_chunks(conn, literal, tsquery, dept_ids, depth, limit)
        curated = await _fetch_curated(
            conn, literal, tsquery, dept_ids, depth, norm_key, settings.curated_top_k
        )

    log.debug(
        "retrieved %d chunks and %d curated answers for %r (tsquery=%s)",
        len(chunks),
        len(curated),
        normalized[:80],
        "yes" if tsquery else "no",
    )
    return RetrievalResult(
        query=normalized,
        expanded=expanded,
        query_vector=query_vector,
        chunks=chunks,
        curated=curated,
        tsquery=tsquery,
    )


async def retrieve_curated(
    question: str,
    dept_ids: list[int],
    query_vector: list[float],
    tsquery: str | None,
    *,
    limit: int | None = None,
    conn: asyncpg.Connection | None = None,
) -> list[CuratedMatch]:
    """Curated-answer half of retrieval, usable on its own with a pre-computed vector.

    ``question`` is not re-embedded here: it only supplies the normalized form used as an
    exact-match tiebreak, so a curated question typed verbatim always surfaces first
    without perturbing the fused score. Pass ``conn`` to share a caller's transaction (and
    its ``hnsw.ef_search`` setting); otherwise a short transaction is opened.
    """
    normalized = text.normalize_question(question)
    if not dept_ids or not query_vector:
        return []
    literal = db.vector_literal(query_vector)
    depth = settings.retrieve_candidates
    want = limit or settings.curated_top_k
    if conn is not None:
        return await _fetch_curated(
            conn, literal, tsquery, dept_ids, depth, normalized.lower(), want
        )
    async with db.transaction() as own:
        await _set_ef_search(own)
        return await _fetch_curated(
            own, literal, tsquery, dept_ids, depth, normalized.lower(), want
        )


async def embed_curated_question(question: str) -> list[float]:
    """Embed a curated question the same way a user question is embedded.

    Curated answers are matched against user questions, so both sides must carry the query
    instruction prefix; embedding one side as a document would put them in different
    regions of the space and the 0.90 exact threshold would never be reached.
    """
    return await embeddings.embed_query(text.normalize_question(question))
