"""Language heuristics and tsquery construction for the lexical half of hybrid search.

Two Postgres text-search configurations are indexed on every chunk (``english`` and the
vendored ``malay``), so the query side must OR the two parsings together — plus a
``simple`` parsing that keeps unstemmable tokens such as scheme names and acronyms.
"""

from __future__ import annotations

import re

from . import db

# High-frequency Malay function words. Used only as a cheap language hint; retrieval never
# depends on the outcome because the dense channel is cross-lingual.
MALAY_MARKERS = frozenset(
    """
    yang dan di ke dari untuk dengan pada dalam ini itu adalah ialah akan tidak bukan atau
    juga oleh kerana serta boleh dapat telah sudah masih hanya saja lagi bagi kepada
    daripada iaitu bagaimana apakah siapa bila mengapa berapa saya anda kami kita mereka
    permohonan pinjaman pembiayaan pendidikan bayaran balik pelajar perlu wajib
    """.split()
)

ENGLISH_MARKERS = frozenset(
    """
    the a an and or of to for with in on at is are was were be been how what who when why
    which do does did can should must my your our their loan repayment education student
    """.split()
)

_WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)


def tokenize(text: str) -> list[str]:
    return [m.group(0).lower() for m in _WORD_RE.finditer(text)]


def detect_language(text: str) -> str:
    """Return ``"ms"`` or ``"en"``. Ties resolve to ``"ms"`` (the primary user language)."""
    tokens = tokenize(text)
    if not tokens:
        return "ms"
    ms = sum(1 for t in tokens if t in MALAY_MARKERS)
    en = sum(1 for t in tokens if t in ENGLISH_MARKERS)
    return "en" if en > ms else "ms"


def normalize_question(question: str) -> str:
    return re.sub(r"\s+", " ", question).strip()


def snippet(text: str, limit: int = 320) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


_TSQUERY_SQL = """
SELECT NULLIF(
  btrim((
    websearch_to_tsquery('english', $1) ||
    websearch_to_tsquery('malay',   $2) ||
    websearch_to_tsquery('simple',  $3)
  )::text), '')
"""


async def build_tsquery(q_raw: str, q_en: str | None = None, q_ms: str | None = None) -> str | None:
    """Build the OR-ed tsquery text, or ``None`` when the input is stopword-only.

    Returning the tsquery as text (rather than a Python-side construction) keeps parsing,
    stemming and stopword removal in Postgres, exactly as the index sees them. A ``None``
    result tells the caller to run vector-only retrieval.
    """
    q_raw = normalize_question(q_raw)
    if not q_raw:
        return None
    return await db.fetchval(_TSQUERY_SQL, q_en or q_raw, q_ms or q_raw, q_raw)
