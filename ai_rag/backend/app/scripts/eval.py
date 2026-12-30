"""Retrieval and answer-quality harness — the only evidence that a tuning change helped.

Two things make this measurement trustworthy and both are easy to get wrong:

1. It runs the *production* retrieval path (``services.retrieval.retrieve``), so the query
   instruction prefix, the RRF weights and the feedback multiplier are exactly the ones the
   API uses. ``QUERY_PREFIX`` is imported and printed rather than re-typed — a prefix that
   drifts from the indexing side silently destroys Qwen3 recall.
2. Curated answers are the golden answers for the ``db`` question source, so they are
   **not** pinned into the generation context here. Feeding a curated answer to the model
   and then scoring the model against that same text would report a similarity near 1.0 and
   measure nothing.

Metrics, over the pairs that declare expected documents: ``recall@k`` is the mean fraction
of a pair's expected documents found among the first ``k`` distinct retrieved documents, and
``MRR`` the mean reciprocal rank of the first expected document. Over the pairs that declare
a golden answer: the share whose generated answer reaches cosine >= 0.75 against it.

Usage (from ``/opt/rag/backend``)::

    python -m app.scripts.eval --top-k 10
    python -m app.scripts.eval --source yaml --no-answers
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import math
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from .. import db, security, text
from ..config import settings
from ..services import llm, retrieval
from ..services.embeddings import QUERY_PREFIX, aclose, embed_documents

SIMILARITY_PASS = 0.75

CSV_HEADER = (
    "timestamp",
    "git_commit",
    "embed_provider",
    "embed_model",
    "chunk_max_tokens",
    "w_vec",
    "w_fts",
    "rrf_k",
    "w_feedback",
    "questions",
    "recall_at_5",
    "recall_at_10",
    "mrr",
    "answer_similarity_pass_rate",
)

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = Path(__file__).resolve().parents[2]


@dataclass(slots=True)
class EvalPair:
    id: str
    question: str
    lang: str
    expected_document_ids: list[int]
    expected_answer: str | None
    source: str


@dataclass(slots=True)
class Outcome:
    pair: EvalPair
    chunks: list[Any] = field(default_factory=list)
    documents: list[int] = field(default_factory=list)
    first_rank: int | None = None
    recall_at_5: float | None = None
    recall_at_10: float | None = None
    similarity: float | None = None
    answer: str | None = None
    error: str | None = None

    @property
    def hit_at_5(self) -> bool:
        return self.first_rank is not None and self.first_rank <= 5


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.scripts.eval",
        description="Run the bilingual retrieval/answer eval and append one row to history.csv.",
    )
    parser.add_argument(
        "--source",
        choices=("db", "yaml", "both"),
        default="both",
        help="question sources: curated_answers with in_eval, the YAML set, or both (default)",
    )
    parser.add_argument(
        "--set",
        dest="question_set",
        default="eval/questions.yaml",
        help="path to the YAML question set (default: eval/questions.yaml)",
    )
    parser.add_argument("--top-k", type=int, default=10, help="chunks retrieved per question")
    parser.add_argument(
        "--no-answers",
        action="store_true",
        help="skip answer generation; report retrieval metrics only (fast)",
    )
    parser.add_argument(
        "--dept",
        action="append",
        default=[],
        metavar="CODE",
        help="restrict retrieval to these department codes; repeatable. Default: all active.",
    )
    parser.add_argument(
        "--out",
        default="eval/history.csv",
        help="history CSV to append one row to (default: eval/history.csv)",
    )
    return parser


# --------------------------------------------------------------------------- question sets


def resolve_set_path(raw: str) -> Path:
    """Accept a path relative to the CWD or to ``backend/`` (systemd runs from there)."""
    candidate = Path(raw).expanduser()
    if candidate.is_absolute() or candidate.is_file():
        return candidate
    fallback = BACKEND_ROOT / raw
    return fallback if fallback.is_file() else candidate


def load_yaml_pairs(path: Path) -> list[EvalPair]:
    if not path.is_file():
        raise SystemExit(f"question set not found: {path}")
    loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    if not isinstance(loaded, list):
        raise SystemExit(f"{path}: expected a YAML list of questions")

    pairs: list[EvalPair] = []
    for index, raw in enumerate(loaded, start=1):
        if not isinstance(raw, dict):
            raise SystemExit(f"{path}: entry {index} is not a mapping")
        question = text.normalize_question(str(raw.get("question") or ""))
        if not question:
            raise SystemExit(f"{path}: entry {index} has no question")
        qid = str(raw.get("id") or f"y{index:03d}")
        lang = str(raw.get("lang") or "").strip().lower()
        if lang not in ("ms", "en"):
            lang = text.detect_language(question)
        expected = raw.get("expected_document_ids") or []
        if not isinstance(expected, list):
            raise SystemExit(f"{path}: entry {qid} has a non-list expected_document_ids")
        pairs.append(
            EvalPair(
                id=qid,
                question=question,
                lang=lang,
                expected_document_ids=[int(d) for d in expected],
                expected_answer=str(raw.get("expected_answer") or "").strip() or None,
                source="yaml",
            )
        )
    return pairs


async def load_db_pairs(dept_ids: list[int]) -> list[EvalPair]:
    """Curated answers flagged ``in_eval``, scoped to the departments under evaluation."""
    rows = await db.fetch(
        """
        SELECT id, question, answer_md, source_document_ids
          FROM curated_answers
         WHERE in_eval
           AND is_active
           AND dept_id = ANY($1::int[])
         ORDER BY id
        """,
        dept_ids,
    )
    pairs: list[EvalPair] = []
    for row in rows:
        question = text.normalize_question(row["question"])
        if not question:
            continue
        pairs.append(
            EvalPair(
                id=f"db{int(row['id']):04d}",
                question=question,
                lang=text.detect_language(question),
                expected_document_ids=[int(d) for d in (row["source_document_ids"] or [])],
                expected_answer=(row["answer_md"] or "").strip() or None,
                source="db",
            )
        )
    return pairs


async def resolve_depts(codes: list[str]) -> list[int]:
    """Synthetic admin scope: the requested codes, or every active department."""
    wanted = [c.strip() for c in codes if c.strip()]
    if not wanted:
        dept_ids = await security.all_active_dept_ids()
        if not dept_ids:
            raise SystemExit("no active departments exist; nothing to evaluate")
        return dept_ids
    rows = await db.fetch(
        "SELECT id, code FROM departments WHERE is_active AND code = ANY($1::text[]) ORDER BY code",
        wanted,
    )
    found = {r["code"].casefold() for r in rows}
    missing = sorted({c for c in wanted if c.casefold() not in found})
    if missing:
        raise SystemExit(f"unknown or inactive department code(s): {', '.join(missing)}")
    return [r["id"] for r in rows]


# --------------------------------------------------------------------------- metrics


def distinct_documents(chunks: list[Any]) -> list[int]:
    """Retrieved document ids in rank order; the first chunk of a document sets its rank."""
    seen: set[int] = set()
    ordered: list[int] = []
    for chunk in chunks:
        doc_id = int(chunk.document_id)
        if doc_id not in seen:
            seen.add(doc_id)
            ordered.append(doc_id)
    return ordered


def score_documents(expected: list[int], retrieved: list[int]) -> tuple[int | None, float, float]:
    """Return ``(first_relevant_rank, recall@5, recall@10)`` for one pair."""
    wanted = set(expected)
    first_rank: int | None = None
    for position, doc_id in enumerate(retrieved, start=1):
        if doc_id in wanted:
            first_rank = position
            break
    recall5 = len(wanted & set(retrieved[:5])) / len(wanted)
    recall10 = len(wanted & set(retrieved[:10])) / len(wanted)
    return first_rank, recall5, recall10


def cosine(a: list[float], b: list[float]) -> float:
    if not a or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def git_commit() -> str:
    """Short commit of the running code.

    On the deployment host there is no ``.git`` (``deploy.sh`` excludes it), so fall back to
    the stamp that ``deploy.sh`` writes after each rsync. Without this every host-side eval
    row would read ``unknown`` and the history file could not attribute a metric change to
    a code change.
    """
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        commit = proc.stdout.strip()
        if proc.returncode == 0 and commit:
            return commit
    except (OSError, subprocess.SubprocessError):
        pass
    stamp = REPO_ROOT / ".git-commit"
    try:
        deployed = stamp.read_text(encoding="utf-8").strip()
    except OSError:
        return "unknown"
    return deployed.split()[0] if deployed else "unknown"


# --------------------------------------------------------------------------- run


async def run_retrieval(pairs: list[EvalPair], dept_ids: list[int], top_k: int) -> list[Outcome]:
    """Retrieve for every pair; a failing question is recorded, never fatal."""
    outcomes: list[Outcome] = []
    for index, pair in enumerate(pairs, start=1):
        outcome = Outcome(pair=pair)
        try:
            result = await retrieval.retrieve(pair.question, dept_ids, top_k=top_k)
        except Exception as exc:
            outcome.error = f"retrieval failed: {exc}"
            outcomes.append(outcome)
            print(f"[{index}/{len(pairs)}] {pair.id}: {outcome.error}", file=sys.stderr)
            continue
        outcome.chunks = list(result.chunks)
        outcome.documents = distinct_documents(outcome.chunks)
        if pair.expected_document_ids:
            first, recall5, recall10 = score_documents(
                pair.expected_document_ids, outcome.documents
            )
            outcome.first_rank = first
            outcome.recall_at_5 = recall5
            outcome.recall_at_10 = recall10
        outcomes.append(outcome)
        print(
            f"[{index}/{len(pairs)}] {pair.id} ({pair.lang}): "
            f"{len(outcome.chunks)} chunks, {len(outcome.documents)} documents",
            flush=True,
        )
    return outcomes


async def score_answers(outcomes: list[Outcome]) -> None:
    """Generate an answer from the retrieved chunks and cosine it against the golden answer.

    The curated list handed to ``build_messages`` is empty on purpose: for ``db`` questions
    the curated row *is* the golden answer, and pinning it would score the harness, not the
    retrieval pipeline.
    """
    scored: list[Outcome] = []
    for index, outcome in enumerate(outcomes, start=1):
        pair = outcome.pair
        if outcome.error or not pair.expected_answer:
            continue
        try:
            messages = llm.build_messages(pair.question, outcome.chunks, [])
            answer = await llm.complete(messages, temperature=0.0)
        except Exception as exc:
            outcome.error = f"generation failed: {exc}"
            print(f"[gen {index}] {pair.id}: {outcome.error}", file=sys.stderr)
            continue
        outcome.answer = answer.strip()
        scored.append(outcome)
        print(f"[gen {index}] {pair.id}: answered in {len(outcome.answer)} chars", flush=True)

    if not scored:
        return
    texts: list[str] = []
    for outcome in scored:
        texts.append(outcome.answer or "")
        texts.append(outcome.pair.expected_answer or "")
    vectors = await embed_documents(texts)
    for position, outcome in enumerate(scored):
        outcome.similarity = cosine(vectors[2 * position], vectors[2 * position + 1])


def print_table(outcomes: list[Outcome]) -> None:
    print()
    print(f"{'id':<12} {'lang':<5} {'rank':>5} {'hit@5':>6} {'sim':>7}  note")
    print("-" * 72)
    for outcome in outcomes:
        if outcome.error:
            rank = "err"
            hit = "err"
        elif not outcome.pair.expected_document_ids:
            rank = "n/a"
            hit = "n/a"
        else:
            rank = str(outcome.first_rank) if outcome.first_rank else "-"
            hit = "yes" if outcome.hit_at_5 else "no"
        sim = f"{outcome.similarity:.3f}" if outcome.similarity is not None else "-"
        print(
            f"{outcome.pair.id:<12} {outcome.pair.lang:<5} {rank:>5} {hit:>6} {sim:>7}  "
            f"{outcome.error or ''}".rstrip()
        )


def summarize(outcomes: list[Outcome]) -> dict[str, Any]:
    graded = [o for o in outcomes if o.pair.expected_document_ids and o.recall_at_5 is not None]
    answered = [o for o in outcomes if o.similarity is not None]

    def mean(values: list[float]) -> float:
        return sum(values) / len(values) if values else 0.0

    passes = sum(1 for o in answered if (o.similarity or 0.0) >= SIMILARITY_PASS)
    return {
        "questions": len(outcomes),
        "graded_retrieval": len(graded),
        "graded_answers": len(answered),
        "recall_at_5": mean([o.recall_at_5 or 0.0 for o in graded]),
        "recall_at_10": mean([o.recall_at_10 or 0.0 for o in graded]),
        "mrr": mean([1.0 / o.first_rank if o.first_rank else 0.0 for o in graded]),
        "pass_rate": (passes / len(answered)) if answered else 0.0,
        "errors": sum(1 for o in outcomes if o.error),
    }


def print_summary(summary: dict[str, Any], no_answers: bool) -> None:
    print()
    print("summary")
    print(f"  questions evaluated       : {summary['questions']}")
    print(f"  with expected documents   : {summary['graded_retrieval']}")
    if summary["graded_retrieval"]:
        print(f"  recall@5                  : {summary['recall_at_5']:.3f}")
        print(f"  recall@10                 : {summary['recall_at_10']:.3f}")
        print(f"  MRR                       : {summary['mrr']:.3f}")
    else:
        print("  recall / MRR              : not measured (no expected_document_ids declared)")
    if no_answers:
        print("  answer similarity         : skipped (--no-answers)")
    else:
        print(
            f"  answer pass rate (>={SIMILARITY_PASS:.2f}) : {summary['pass_rate']:.3f} "
            f"over {summary['graded_answers']} golden answers"
        )
    if summary["errors"]:
        print(f"  questions with errors     : {summary['errors']}")


def append_history(path: Path, summary: dict[str, Any]) -> None:
    """Append exactly one row; the header is written only when the file is new or empty."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = not path.exists() or path.stat().st_size == 0
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        if fresh:
            writer.writerow(CSV_HEADER)
        # An unmeasured metric is left blank rather than written as 0.0: a fresh corpus with
        # no expected_document_ids must not look like a total retrieval failure in history.
        graded_retrieval = bool(summary["graded_retrieval"])
        graded_answers = bool(summary["graded_answers"])
        writer.writerow(
            [
                datetime.now(UTC).isoformat(timespec="seconds"),
                git_commit(),
                settings.embed_provider,
                settings.embed_model,
                settings.chunk_max_tokens,
                f"{settings.w_vec:g}",
                f"{settings.w_fts:g}",
                settings.rrf_k,
                f"{settings.w_feedback:g}",
                summary["questions"],
                f"{summary['recall_at_5']:.4f}" if graded_retrieval else "",
                f"{summary['recall_at_10']:.4f}" if graded_retrieval else "",
                f"{summary['mrr']:.4f}" if graded_retrieval else "",
                f"{summary['pass_rate']:.4f}" if graded_answers else "",
            ]
        )
    print(f"\nappended one row to {path}")


def print_header(dept_ids: list[int], pairs: list[EvalPair], source: str) -> None:
    print(f"departments  : {dept_ids}")
    print(f"questions    : {len(pairs)} (source: {source})")
    print(f"provider     : {settings.embed_provider} / {settings.embed_model} "
          f"dim={settings.embed_dim}")
    print(f"chat model   : {settings.chat_model}")
    print(
        f"weights      : w_vec={settings.w_vec} w_fts={settings.w_fts} "
        f"rrf_k={settings.rrf_k} w_feedback={settings.w_feedback} "
        f"chunk_max_tokens={settings.chunk_max_tokens}"
    )
    print(f"query prefix : {QUERY_PREFIX.splitlines()[0]} ...")


async def run(args: argparse.Namespace) -> int:
    if args.top_k < 1:
        print("error: --top-k must be at least 1", file=sys.stderr)
        return 2

    await db.create_pool()
    try:
        dept_ids = await resolve_depts(args.dept)
        pairs: list[EvalPair] = []
        if args.source in ("db", "both"):
            pairs.extend(await load_db_pairs(dept_ids))
        if args.source in ("yaml", "both"):
            pairs.extend(load_yaml_pairs(resolve_set_path(args.question_set)))
        if not pairs:
            print("error: no eval questions found for the selected sources", file=sys.stderr)
            return 1

        print_header(dept_ids, pairs, args.source)
        outcomes = await run_retrieval(pairs, dept_ids, args.top_k)
        if not args.no_answers:
            await score_answers(outcomes)

        print_table(outcomes)
        summary = summarize(outcomes)
        print_summary(summary, args.no_answers)
        append_history(Path(args.out).expanduser(), summary)
    finally:
        await aclose()
        await db.close_pool()
    return 0


def main() -> None:
    args = build_parser().parse_args()
    raise SystemExit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
