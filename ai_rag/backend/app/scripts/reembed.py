"""Re-embed the corpus after an embedding-model or dimension change.

pgvector cannot cast a ``vector(1024)`` value into a ``vector(768)`` column, so a dimension
change is not an ordinary migration: the vectors have to disappear before the column type
can move. ``chunks`` rows are pure derived data (they are regenerated from the stored source
files by the worker), so they are deleted and every live document is requeued as
``pending``. ``curated_answers`` rows are *not* derived — their questions are the knowledge —
so their embeddings are nulled out, the column is retyped, and the questions are re-embedded
in place through the same ``kind="query"`` path the curation API uses.

Both HNSW indexes are dropped before the type change and recreated afterwards with the
definitions from migration 003/004; an index over a column whose typmod changed underneath
it would be silently wrong.

Usage (from ``/opt/rag/backend``)::

    EMBED_PROVIDER=mesolitica EMBED_DIM=768 python -m app.scripts.reembed --confirm
    python -m app.scripts.reembed --curated-only --confirm
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
from typing import Any

import asyncpg

from .. import db
from ..config import settings
from ..services import embeddings

# HNSW supports at most 2000 dimensions for vector_cosine_ops; refuse anything we could not
# then index, instead of failing halfway through the DDL block.
MAX_DIM = 2000

_CHUNKS_HNSW = (
    "CREATE INDEX chunks_hnsw ON chunks USING hnsw (embedding vector_cosine_ops) "
    "WITH (m = 16, ef_construction = 64)"
)
_CURATED_HNSW = "CREATE INDEX curated_hnsw ON curated_answers USING hnsw (embedding vector_cosine_ops)"

_COLUMN_TYPE_SQL = """
SELECT format_type(a.atttypid, a.atttypmod)
FROM pg_attribute a
JOIN pg_class c ON c.oid = a.attrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relname = $1
  AND a.attname = 'embedding'
  AND a.attnum > 0
  AND NOT a.attisdropped
  AND n.nspname = current_schema()
"""

_VECTOR_TYPE_RE = re.compile(r"^vector\((\d+)\)$")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.scripts.reembed",
        description=(
            "Drop chunk embeddings, retype the vector columns, rebuild the HNSW indexes, "
            "requeue every document and re-embed curated answers."
        ),
    )
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="actually perform the destructive steps (without it the plan is only printed)",
    )
    parser.add_argument(
        "--dim",
        type=int,
        default=None,
        help=f"target vector dimension (default: EMBED_DIM = {settings.embed_dim})",
    )
    parser.add_argument(
        "--provider",
        default=None,
        help=f"embedding provider to use (default: EMBED_PROVIDER = {settings.embed_provider})",
    )
    parser.add_argument(
        "--curated-only",
        action="store_true",
        help="re-embed curated answers only; documents and chunks are left untouched",
    )
    return parser


async def column_dim(conn: asyncpg.Connection, table: str) -> int | None:
    """Current declared dimension of ``<table>.embedding``, or ``None`` if unparsable."""
    declared = await conn.fetchval(_COLUMN_TYPE_SQL, table)
    if not declared:
        raise SystemExit(f"table {table!r} has no 'embedding' column in the current schema")
    m = _VECTOR_TYPE_RE.match(str(declared))
    return int(m.group(1)) if m else None


async def probe_provider(dim: int) -> None:
    """Fail fast unless the configured provider answers with vectors of exactly ``dim``."""
    provider = embeddings.get_provider()
    if provider.dim != dim:
        raise SystemExit(
            f"provider {settings.embed_provider!r} reports dim={provider.dim}, "
            f"but dim={dim} was requested"
        )
    vec = await embeddings.embed_query("ujian dimensi vektor / vector dimension probe")
    if len(vec) != dim:
        raise SystemExit(
            f"provider {settings.embed_provider!r} returned {len(vec)} dimensions, expected {dim}"
        )
    print(f"provider check ok: {settings.embed_provider} / {settings.embed_model} -> dim {dim}")


async def rebuild_documents(dim: int) -> None:
    """One transaction: drop indexes, empty chunks, retype, recreate indexes, requeue docs."""
    async with db.transaction() as conn:
        chunks_dim = await column_dim(conn, "chunks")
        curated_dim = await column_dim(conn, "curated_answers")

        await conn.execute("DROP INDEX IF EXISTS chunks_hnsw")
        await conn.execute("DROP INDEX IF EXISTS curated_hnsw")

        deleted = await conn.execute("DELETE FROM chunks")
        print(f"chunks deleted: {deleted.split()[-1]}")

        if chunks_dim != dim:
            await conn.execute(f"ALTER TABLE chunks ALTER COLUMN embedding TYPE vector({dim})")
            print(f"chunks.embedding retyped: vector({chunks_dim}) -> vector({dim})")

        if curated_dim != dim:
            await conn.execute("ALTER TABLE curated_answers ALTER COLUMN embedding DROP NOT NULL")
            await conn.execute("UPDATE curated_answers SET embedding = NULL")
            await conn.execute(
                f"ALTER TABLE curated_answers ALTER COLUMN embedding TYPE vector({dim})"
            )
            print(f"curated_answers.embedding retyped: vector({curated_dim}) -> vector({dim})")

        await conn.execute(_CHUNKS_HNSW)
        await conn.execute(_CURATED_HNSW)
        print("HNSW indexes rebuilt: chunks_hnsw, curated_hnsw")

        requeued = await conn.execute(
            """
            UPDATE documents
               SET status = 'pending',
                   chunk_count = 0,
                   error_message = NULL,
                   ingested_at = NULL,
                   updated_at = now()
             WHERE deleted_at IS NULL
               AND status <> 'deleted'
            """
        )
        print(f"documents requeued as pending: {requeued.split()[-1]}")


async def retype_curated_only(dim: int) -> None:
    """Retype just ``curated_answers.embedding`` (used by ``--curated-only``)."""
    async with db.transaction() as conn:
        curated_dim = await column_dim(conn, "curated_answers")
        if curated_dim == dim:
            return
        await conn.execute("DROP INDEX IF EXISTS curated_hnsw")
        await conn.execute("ALTER TABLE curated_answers ALTER COLUMN embedding DROP NOT NULL")
        await conn.execute("UPDATE curated_answers SET embedding = NULL")
        await conn.execute(f"ALTER TABLE curated_answers ALTER COLUMN embedding TYPE vector({dim})")
        await conn.execute(_CURATED_HNSW)
        print(f"curated_answers.embedding retyped: vector({curated_dim}) -> vector({dim})")


async def _embed_rows(rows: list[dict[str, Any]], label: str) -> int:
    """Embed and store the questions of ``rows`` in provider-sized batches."""
    batch_size = max(1, settings.embed_batch_size)
    done = 0
    for start in range(0, len(rows), batch_size):
        batch = rows[start : start + batch_size]
        vectors = await embeddings.embed_queries([r["question"] for r in batch])
        payload = [
            (int(r["id"]), db.vector_literal(vec)) for r, vec in zip(batch, vectors, strict=True)
        ]
        async with db.transaction() as conn:
            await conn.executemany(
                # asyncpg has no codec for the pgvector type: bind text, cast twice.
                "UPDATE curated_answers SET embedding = ($2::text)::vector WHERE id = $1",
                payload,
            )
        done += len(batch)
        print(f"  {label}: {done}/{len(rows)} re-embedded", flush=True)
    return done


async def reembed_curated() -> None:
    """Re-embed active curated answers, then any leftover rows so NOT NULL can return."""
    active = [
        dict(r)
        for r in await db.fetch(
            "SELECT id, question FROM curated_answers WHERE is_active ORDER BY id"
        )
    ]
    print(f"curated answers active: {len(active)}")
    if active:
        await _embed_rows(active, "active")

    leftover = [
        dict(r)
        for r in await db.fetch(
            "SELECT id, question FROM curated_answers WHERE embedding IS NULL ORDER BY id"
        )
    ]
    if leftover:
        print(f"inactive curated answers without an embedding: {len(leftover)}")
        await _embed_rows(leftover, "inactive")

    remaining = await db.fetchval("SELECT count(*) FROM curated_answers WHERE embedding IS NULL")
    if int(remaining or 0) == 0:
        await db.execute("ALTER TABLE curated_answers ALTER COLUMN embedding SET NOT NULL")
        print("curated_answers.embedding NOT NULL restored")
    else:
        print(
            f"warning: {remaining} curated rows still have a NULL embedding; "
            "the NOT NULL constraint was left off",
            file=sys.stderr,
        )


def print_plan(dim: int, curated_only: bool) -> None:
    print("re-embed plan")
    print(f"  provider        : {settings.embed_provider}")
    print(f"  model           : {settings.embed_model}")
    print(f"  base url        : {settings.embed_base_url}")
    print(f"  target dimension: {dim}")
    if curated_only:
        print("  1. verify the provider answers with vectors of the target dimension")
        print("  2. retype curated_answers.embedding if the dimension changed")
        print("  3. re-embed every active curated answer in place")
        print("  documents and chunks are NOT touched")
        return
    print("  1. verify the provider answers with vectors of the target dimension")
    print("  2. drop indexes chunks_hnsw and curated_hnsw")
    print("  3. DELETE every row from chunks (regenerated by the worker from the source files)")
    print("  4. retype chunks.embedding and curated_answers.embedding to the target dimension")
    print("  5. recreate both HNSW indexes")
    print("  6. set every live document back to status='pending' (the worker re-ingests them)")
    print("  7. re-embed every active curated answer in place")


async def run(args: argparse.Namespace) -> int:
    if args.provider:
        settings.embed_provider = args.provider
    dim = args.dim if args.dim is not None else settings.embed_dim
    if dim < 1 or dim > MAX_DIM:
        print(f"error: --dim must be between 1 and {MAX_DIM}", file=sys.stderr)
        return 2
    settings.embed_dim = dim

    print_plan(dim, args.curated_only)
    if not args.confirm:
        print("\nnothing was changed. Re-run with --confirm to proceed.", file=sys.stderr)
        return 1

    await db.create_pool()
    try:
        await probe_provider(dim)
        if args.curated_only:
            await retype_curated_only(dim)
        else:
            await rebuild_documents(dim)
        await reembed_curated()
    finally:
        await embeddings.aclose()
        await db.close_pool()

    if args.curated_only:
        print("done. Curated answers now use the new provider.")
    else:
        print(
            "done. Start/keep rag-worker running to re-ingest the requeued documents, "
            "then re-run `python -m app.scripts.eval` for the before/after row."
        )
    return 0


def main() -> None:
    args = build_parser().parse_args()
    raise SystemExit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
