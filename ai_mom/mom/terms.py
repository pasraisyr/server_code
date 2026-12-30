"""Flag English technical terms that the minutes translated into Malay.

PTPTN staff say "server", "cloud", "front-end" in English, and the minutes
should keep them: "pelayan" or "perkhidmatan awan" reads oddly and can change
the meaning. A term is flagged only when the transcript has the English word
and the minutes have the translation, so legitimate Malay (a meeting that
really discussed "awan") is left alone.
"""

from __future__ import annotations

import re

from .indonesian import Hit

# English term (as spoken) → Malay renderings the LLM tends to produce.
TERMS: dict[str, list[str]] = {
    "server": ["pelayan"],
    "cloud": ["awan", "pengkomputeran awan"],
    "front-end": ["bahagian hadapan", "hujung hadapan", "antara muka hadapan"],
    "back-end": ["bahagian belakang", "hujung belakang"],
    "firewall": ["tembok api", "dinding api"],
    "deploy": ["menggunakan pakai", "mengerahkan"],
    "dashboard": ["papan pemuka"],
}

# Spoken variants that count as the English term being used.
_SPOKEN = {
    "front-end": r"front[\s-]?end",
    "back-end": r"back[\s-]?end",
    "deploy": r"deploy(?:ment|ed)?",
}


def _pattern(words: list[str]) -> re.Pattern[str]:
    return re.compile(r"\b(" + "|".join(w.replace(" ", r"\s+") for w in words) + r")\b", re.IGNORECASE)


_EN = {t: _pattern([_SPOKEN.get(t, re.escape(t))]) for t in TERMS}
_MS = {t: _pattern([re.escape(w) for w in ms]) for t, ms in TERMS.items()}


def find(transcript_text: str, minutes_text: str) -> list[Hit]:
    hits = []
    for term in TERMS:
        if not _EN[term].search(transcript_text):
            continue
        found = [re.sub(r"\s+", " ", m.group(1).lower()) for m in _MS[term].finditer(minutes_text)]
        for word in sorted(set(found)):
            hits.append(Hit(word, term, found.count(word)))
    return hits


def correction_note(hits: list[Hit]) -> str:
    pairs = "; ".join(f"{h.word} → {h.suggestion}" for h in hits)
    return (
        "Jawapan anda menterjemah istilah teknikal Inggeris yang disebut dalam mesyuarat. "
        "Kekalkan istilah itu dalam bahasa Inggeris seperti yang disebut. "
        f"Gantikan: {pairs}."
    )
