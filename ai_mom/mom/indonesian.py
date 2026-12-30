"""Flag Indonesian-only vocabulary in generated BM text.

The list is deliberately words that are wrong in Malaysian formal writing, not
merely rarer. A few (rapat, pemerintah, tanggal) are also valid Malay with a
different meaning, so a hit is a prompt to regenerate or review, never an
automatic substitution.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Indonesian → Malaysian (DBP) form.
WORDS: dict[str, str] = {
    "bisa": "boleh",
    "kantor": "pejabat",
    "rapat": "mesyuarat (jika bermaksud 'meeting')",
    "pemerintah": "kerajaan (jika bermaksud 'government')",
    "kebijakan": "dasar",
    "usulan": "cadangan",
    "gratis": "percuma",
    "uang": "wang",
    "jadwal": "jadual",
    "tanggal": "tarikh",
    "berhasil": "berjaya",
    "manajemen": "pengurusan",
    "manajer": "pengurus",
    "direktur": "pengarah",
    "karyawan": "kakitangan",
    "perusahaan": "syarikat",
    "pengajuan": "permohonan",
    "persyaratan": "syarat",
    "dukungan": "sokongan",
    "mendukung": "menyokong",
    "kendala": "kekangan",
    "pelatihan": "latihan",
    "dosen": "pensyarah",
    "telepon": "telefon",
    "surel": "e-mel",
    "pembaruan": "kemas kini",
    "silakan": "sila",
    "kemarin": "semalam",
    "besok": "esok",
    "mobil": "kereta",
    "rumah sakit": "hospital",
    "bapak": "Encik / Tuan",
    "nggak": "tidak",
    "enggak": "tidak",
    "banget": "sangat",
    "senin": "Isnin",
    "kamis": "Khamis",
    "jumat": "Jumaat",
    "maret": "Mac",
    "juni": "Jun",
    "juli": "Julai",
    "agustus": "Ogos",
    "desember": "Disember",
}

# Indonesian -itas ↔ Malaysian -iti: kualitas/kualiti, aktivitas/aktiviti, ...
_ITAS = re.compile(r"\b([a-z]{3,})itas\b", re.IGNORECASE)
_WORDS = re.compile(
    r"\b(" + "|".join(re.escape(w).replace(r"\ ", r"\s+") for w in sorted(WORDS, key=len, reverse=True)) + r")\b",
    re.IGNORECASE,
)


@dataclass
class Hit:
    word: str
    suggestion: str
    count: int


def find(text: str) -> list[Hit]:
    counts: dict[str, int] = {}
    suggestions: dict[str, str] = {}
    for m in _WORDS.finditer(text):
        key = re.sub(r"\s+", " ", m.group(1).lower())
        counts[key] = counts.get(key, 0) + 1
        suggestions[key] = WORDS[key]
    for m in _ITAS.finditer(text):
        key = m.group(0).lower()
        counts[key] = counts.get(key, 0) + 1
        suggestions[key] = m.group(1).lower() + "iti"
    return [Hit(w, suggestions[w], c) for w, c in sorted(counts.items())]


def correction_note(hits: list[Hit]) -> str:
    pairs = "; ".join(f"{h.word} → {h.suggestion}" for h in hits)
    return (
        "Jawapan anda mengandungi perkataan Bahasa Indonesia. Tulis semula keseluruhan "
        "minit dalam format JSON yang sama, dalam Bahasa Melayu Malaysia baku (DBP). "
        f"Gantikan: {pairs}. Jangan ubah fakta, nama, angka atau tarikh."
    )
