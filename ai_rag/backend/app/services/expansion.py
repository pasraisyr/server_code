"""Bilingual query expansion.

The lexical half of hybrid search cannot cross languages: a Malay question produces Malay
lexemes, which never match an English chunk. One cheap non-streaming translation call fixes
that by giving ``build_tsquery`` a Malay *and* an English form of the question.

Everything here is best effort by design. A translation failure must never cost the user an
answer, because the dense channel is cross-lingual on its own and retrieval degrades only
slightly without expansion. Therefore every failure path — disabled feature, timeout, HTTP
error, unparseable reply, database hiccup — logs at warning level and returns ``None``; this
function never raises.

Results are cached by SHA-256 of the *normalized* question, so the same question asked with
different spacing or casing hits the same row and the second asker pays no latency.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging

from .. import db, text
from ..config import settings
from . import llm

log = logging.getLogger("rag.expansion")

EXPANSION_SYSTEM_PROMPT = (
    "Translate the user's question. Reply with JSON only: "
    '{"ms": "<question in Bahasa Melayu>", "en": "<question in English>"}. '
    "Keep proper nouns, numbers and acronyms unchanged."
)

_SELECT_SQL = "SELECT ms, en FROM query_expansion_cache WHERE question_sha256 = $1"
_INSERT_SQL = """
INSERT INTO query_expansion_cache (question_sha256, ms, en)
VALUES ($1, $2, $3)
ON CONFLICT (question_sha256) DO NOTHING
"""


def cache_key(question: str) -> str:
    """SHA-256 of the normalized question — the cache primary key."""
    return hashlib.sha256(text.normalize_question(question).lower().encode("utf-8")).hexdigest()


def _extract_json(reply: str) -> dict[str, str] | None:
    """Pull the first balanced ``{...}`` span out of a reply and validate both keys.

    Small instruct models wrap JSON in prose or a fenced block even when told not to, so
    the parser tolerates both instead of discarding an otherwise usable translation.
    """
    start = reply.find("{")
    if start < 0:
        return None
    depth = 0
    end = -1
    in_string = False
    escaped = False
    for i in range(start, len(reply)):
        ch = reply[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    if end < 0:
        return None
    try:
        payload = json.loads(reply[start:end])
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    ms = payload.get("ms")
    en = payload.get("en")
    if not isinstance(ms, str) or not isinstance(en, str):
        return None
    ms, en = ms.strip(), en.strip()
    if not ms or not en:
        return None
    return {"ms": ms, "en": en}


async def expand(question: str) -> dict[str, str] | None:
    """Return ``{"ms": ..., "en": ...}`` for a question, or ``None`` if unavailable."""
    if not settings.query_expansion:
        return None
    normalized = text.normalize_question(question)
    if not normalized:
        return None
    key = cache_key(normalized)

    try:
        row = await db.fetchrow(_SELECT_SQL, key)
    except Exception as exc:  # noqa: BLE001 - expansion is best effort
        log.warning("query expansion cache lookup failed: %s", exc)
        row = None
    if row is not None:
        return {"ms": row["ms"], "en": row["en"]}

    messages = [
        {"role": "system", "content": EXPANSION_SYSTEM_PROMPT},
        {"role": "user", "content": normalized},
    ]
    try:
        reply = await asyncio.wait_for(
            llm.complete(
                messages,
                temperature=0.0,
                max_tokens=settings.expansion_max_tokens,
                timeout=settings.expansion_timeout_s,
            ),
            timeout=settings.expansion_timeout_s + 1.0,
        )
    except TimeoutError:
        log.warning("query expansion timed out after %.1fs", settings.expansion_timeout_s)
        return None
    except Exception as exc:  # noqa: BLE001 - expansion is best effort
        log.warning("query expansion call failed: %s", exc)
        return None

    expanded = _extract_json(llm.strip_thinking(reply))
    if expanded is None:
        log.warning("query expansion reply was not usable JSON")
        return None

    try:
        await db.execute(_INSERT_SQL, key, expanded["ms"], expanded["en"])
    except Exception as exc:  # noqa: BLE001 - the translation is still usable
        log.warning("could not cache query expansion: %s", exc)
    return expanded
