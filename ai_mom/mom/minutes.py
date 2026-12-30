"""Transcript → minutes through the local vLLM server.

Map-reduce, because a 2-hour meeting (~40k tokens) does not fit the 32k
context Malaysian-Qwen3-14B is served with:

  map     each ~15-minute chunk → notes (topics, points, decisions, actions)
  reduce  all notes → final minutes grouped into agenda items

The reduce output is then scanned for Indonesian vocabulary and regenerated
once with the offending words named.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Callable, Protocol

from . import config, indonesian, terms
from .meeting import Meeting
from .transcript import Segment, chunk_segments, fmt_ts, render

log = logging.getLogger(__name__)

# --- output schemas (vLLM structured output guarantees these parse) ----------
_STRINGS = {"type": "array", "items": {"type": "string"}}
_ACTION = {
    "type": "object",
    "properties": {
        "perkara": {"type": "string"},
        "oleh": {"type": "string"},
        "tarikh": {"type": "string"},
    },
    "required": ["perkara", "oleh", "tarikh"],
    "additionalProperties": False,
}
_ITEM = {
    "type": "object",
    "properties": {
        "tajuk": {"type": "string"},
        "perbincangan": _STRINGS,
        "keputusan": _STRINGS,
        "tindakan": {"type": "array", "items": _ACTION},
    },
    "required": ["tajuk", "perbincangan", "keputusan", "tindakan"],
    "additionalProperties": False,
}
NOTES_SCHEMA = {
    "type": "object",
    "properties": {"topik": {"type": "array", "items": _ITEM}},
    "required": ["topik"],
    "additionalProperties": False,
}
MINUTES_SCHEMA = {
    "type": "object",
    "properties": {
        "ringkasan": {"type": "string"},
        "agenda": {"type": "array", "items": _ITEM},
        "hal_lain": _STRINGS,
    },
    "required": ["ringkasan", "agenda", "hal_lain"],
    "additionalProperties": False,
}

# --- prompts -------------------------------------------------------------------
SYSTEM = {
    "ms": """\
Anda ialah setiausaha mesyuarat di Perbadanan Tabung Pendidikan Tinggi Nasional (PTPTN). Tugas anda ialah menyediakan minit mesyuarat rasmi berdasarkan transkrip mesyuarat.

Bahasa:
- Tulis dalam Bahasa Melayu Malaysia baku mengikut ejaan dan istilah Dewan Bahasa dan Pustaka (DBP). JANGAN gunakan Bahasa Indonesia.
- Gunakan: mesyuarat (bukan rapat), pejabat (bukan kantor), kerajaan (bukan pemerintah), dasar (bukan kebijakan), cadangan (bukan usulan), boleh (bukan bisa), percuma (bukan gratis), wang (bukan uang), jadual (bukan jadwal), tarikh (bukan tanggal), berjaya (bukan berhasil), pengurusan (bukan manajemen), syarikat (bukan perusahaan), permohonan (bukan pengajuan), sokongan (bukan dukungan), kakitangan (bukan karyawan), telefon (bukan telepon), e-mel (bukan surel), kemas kini (bukan pembaruan), kualiti/aktiviti/universiti (bukan kualitas/aktivitas/universitas), Isnin/Khamis/Jumaat, Mac/Jun/Julai/Ogos/Disember.
- Istilah teknikal Inggeris yang disebut dalam mesyuarat dikekalkan seperti disebut dan JANGAN diterjemah (contoh: server, cloud, front-end, back-end, API, UI, staging, UAT, user acceptance test, dashboard, go-live, deploy). Tulis "server" (bukan pelayan), "cloud" (bukan awan), "front-end" (bukan bahagian hadapan). Terjemahan yang salah mengubah maksud.
- Gaya minit: ayat pasif, orang ketiga, kala lampau. Contoh: "Mesyuarat dimaklumkan bahawa ...", "Mesyuarat bersetuju ...", "Pengerusi meminta ...".

Ketepatan:
- Gunakan HANYA maklumat dalam transkrip. Jangan reka nama, angka, tarikh atau keputusan.
- Transkrip dijana oleh mesin dan mungkin ada perkataan yang salah dengar. Betulkan ejaan istilah dan nama berdasarkan senarai istilah, tetapi jangan ubah maksud.
- Jika pegawai yang bertanggungjawab tidak disebut, tulis "Belum ditentukan". Jika tarikh sasaran tidak disebut, tulis "-".
- Kekalkan angka, jumlah wang (RM) dan tarikh tepat seperti yang disebut.
- Abaikan perbualan sampingan, salam, ujian mikrofon dan hal teknikal panggilan (contoh: "test, test", "boleh dengar tak?", "skrin dah share?"). Perkara ini tidak dicatat langsung, termasuk dalam hal_lain.""",
    "en": """\
You are the meeting secretary at Perbadanan Tabung Pendidikan Tinggi Nasional (PTPTN). Your task is to prepare formal minutes of meeting from a meeting transcript.

Language:
- Write in clear, formal British English as used in Malaysian government minutes.
- The transcript mixes Bahasa Melayu and English; translate Malay content faithfully. Keep English technical terms exactly as spoken (server, staging, UAT, go-live). Keep Malaysian proper nouns, titles (Dato', Tuan, Puan, Encik) and official Malay names of units and programmes as they are.
- Minutes style: third person, past tense. E.g. "The meeting was informed that ...", "The meeting agreed ...", "The Chairperson requested ...".

Accuracy:
- Use ONLY information in the transcript. Never invent names, figures, dates or decisions.
- The transcript is machine-generated and may contain mishearings. Correct the spelling of terms and names using the glossary, but do not change meaning.
- If no responsible officer is named, write "To be determined". If no due date is given, write "-".
- Keep numbers, amounts (RM) and dates exactly as stated.
- Ignore small talk, greetings, microphone checks and call logistics ("test, test", "can you hear me?", "is my screen shared?"). Do not record them anywhere, including hal_lain.""",
}

MAP_TASK = {
    "ms": """\
Ekstrak nota daripada bahagian transkrip ini SAHAJA: topik yang dibincangkan (tajuk), perkara utama (perbincangan), keputusan, dan tindakan (perkara, oleh, tarikh).
- Keputusan: apa-apa yang dipersetujui atau diluluskan, termasuk ungkapan seperti "mesyuarat bersetuju", "setuju semua", "diluluskan", "kita teruskan".
- Tindakan: tugasan yang diberi kepada seseorang atau unit. Medan oleh ialah pihak yang MELAKSANAKAN tugasan, bukan orang yang memberi arahan (contoh: "Saya cadangkan Bahagian X percepatkan ..." → oleh = Bahagian X). Letakkan tarikh sasaran dalam medan tarikh (contoh "31 Oktober 2026", "dalam masa dua minggu"), bukan dalam perkara.
- Betulkan perkataan yang jelas salah dengar berdasarkan konteks dan senarai istilah (contoh nama unit, istilah PTPTN).
- Jika tiada keputusan atau tindakan, beri senarai kosong.""",
    "en": """\
Extract notes from THIS part of the transcript only: topics discussed (tajuk), key points (perbincangan), decisions (keputusan), and actions (perkara, oleh, tarikh).
- Decisions: anything agreed or approved, including phrases like "mesyuarat bersetuju", "setuju semua", "diluluskan", "we'll proceed".
- Actions: tasks given to a person or unit. The oleh field is who CARRIES OUT the task, not who asked for it (e.g. "I propose Unit X speeds up ..." → oleh = Unit X). Put the due date in the tarikh field (e.g. "31 October 2026", "within two weeks"), not in perkara.
- Correct words that were clearly misheard, using context and the glossary (unit names, PTPTN terms).
- Use empty lists when there are no decisions or actions. Write all values in English.""",
}

REDUCE_TASK = {
    "ms": """\
Sediakan minit akhir dalam JSON berdasarkan nota di atas SAHAJA. Mesyuarat yang pendek menghasilkan minit yang pendek; jangan tambah perkara yang tiada dalam nota.
- ringkasan: 2–4 ayat ringkasan keseluruhan mesyuarat, menyebut perkara sebenar yang dibincangkan. Jangan tulis ayat umum tanpa isi seperti "beberapa isu lain turut dibincangkan".
- agenda: setiap item dengan tajuk, perbincangan, keputusan, dan tindakan.
- Setiap perbincangan ialah ayat lengkap gaya minit, bukan frasa. Bentuk: "Mesyuarat dimaklumkan bahawa [perkara] ...".
- Setiap keputusan juga ayat lengkap. Bentuk: "Mesyuarat bersetuju supaya ...".
- Gabungkan topik yang berulang merentas bahagian dan buang pertindihan.
- hal_lain: perkara khusus yang dibangkitkan di luar agenda, setiap satu ayat lengkap dengan isinya. Jika tiada, beri senarai kosong. JANGAN tulis ayat umum seperti "Mesyuarat membincangkan beberapa isu lain".""",
    "en": """\
Prepare the final minutes as JSON from the notes above ONLY. A short meeting gives short minutes; add nothing that is not in the notes.
- ringkasan: a 2–4 sentence summary of the whole meeting that names what was actually discussed. No empty filler such as "other matters were also discussed".
- agenda: each item with tajuk (title), perbincangan, keputusan (decisions), and tindakan (actions).
- Each perbincangan entry is a complete minutes-style sentence, not a fragment. Form: "The meeting was informed that [matter] ...".
- Each decision is also a complete sentence. Form: "The meeting agreed that ...".
- Merge topics that recur across parts and remove duplicates.
- hal_lain: specific matters raised outside the agenda, each a complete sentence with its substance. Use an empty list if there were none. Never write generic lines such as "Other issues were discussed".""",
}


class JSONClient(Protocol):
    model: str

    def complete_json(
        self, messages: list[dict[str, str]], schema: dict[str, Any], max_tokens: int
    ) -> dict[str, Any]: ...


class LLMError(RuntimeError):
    pass


class LLMClient:
    """OpenAI-compatible chat client for the local vLLM server."""

    def __init__(
        self,
        base_url: str = config.LLM_URL,
        model: str = config.LLM_MODEL,
        api_key: str = config.LLM_API_KEY,
        timeout: float = config.LLM_TIMEOUT,
    ):
        import httpx

        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._http = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout, headers=headers)
        self.model = model

    def complete_json(
        self, messages: list[dict[str, str]], schema: dict[str, Any], max_tokens: int
    ) -> dict[str, Any]:
        import httpx

        payload = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": config.TEMPERATURE,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "minit", "schema": schema},
            },
            # Qwen3 hybrid thinking: left on, it can spend the whole budget
            # inside <think> and return empty content. Extraction gains little
            # from it, so it is off, as in voice_chat.
            "chat_template_kwargs": {"enable_thinking": False},
        }
        try:
            r = self._http.post("/chat/completions", json=payload)
        except httpx.HTTPError as exc:
            raise LLMError(f"LLM unreachable at {self._http.base_url}: {exc}") from exc
        if r.status_code >= 400:
            raise LLMError(f"LLM HTTP {r.status_code}: {r.text[:300]}")
        choice = r.json()["choices"][0]
        if choice.get("finish_reason") == "length":
            raise LLMError(
                f"LLM output hit max_tokens={max_tokens}; raise MOM_*_MAX_TOKENS "
                "or lower MOM_CHUNK_MINUTES"
            )
        content = choice["message"].get("content") or ""
        try:
            return json.loads(content)
        except json.JSONDecodeError as exc:
            raise LLMError(f"LLM returned invalid JSON: {content[:200]!r}") from exc


# --- prompt material -------------------------------------------------------------
def load_glossary(path: Path = config.GLOSSARY_PATH) -> list[str]:
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [ln.strip() for ln in lines if ln.strip() and not ln.startswith("#")]


def load_examples(directory: Path = config.EXAMPLES_DIR) -> list[str]:
    """Past PTPTN minutes as style references. README.md in the folder is
    documentation, not an example."""
    if not directory.is_dir():
        return []
    files = sorted(
        p for p in directory.iterdir()
        if p.suffix in {".md", ".txt"} and p.name.lower() != "readme.md"
    )
    return [p.read_text(encoding="utf-8")[: config.EXAMPLE_MAX_CHARS] for p in files[: config.MAX_EXAMPLES]]


def _system(lang: str, examples: list[str]) -> str:
    text = SYSTEM[lang]
    for i, ex in enumerate(examples, 1):
        label = "Contoh minit PTPTN" if lang == "ms" else "Example PTPTN minutes"
        note = "rujukan gaya sahaja, jangan salin kandungan" if lang == "ms" else "style reference only, do not copy content"
        text += f"\n\n{label} {i} ({note}):\n---\n{ex}\n---"
    return text


def _context(meeting: Meeting, glossary: list[str], lang: str) -> str:
    parts = [f"{'Tajuk mesyuarat' if lang == 'ms' else 'Meeting title'}: {meeting.title}"]
    if glossary:
        head = ("Istilah dan nama khas (rujukan ejaan sahaja, BUKAN perkara yang dibincangkan)" if lang == "ms"
                else "Terms and proper names (spelling reference only, NOT topics that were discussed)")
        parts.append(f"{head}:\n" + "\n".join(f"- {g}" for g in glossary))
    people = [p for p in [meeting.chair, *meeting.present, *meeting.guests] if p]
    if people:
        head = "Peserta mesyuarat" if lang == "ms" else "Participants"
        parts.append(f"{head}:\n" + "\n".join(f"- {p}" for p in people))
    return "\n\n".join(parts)


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return []


# --- pipeline ----------------------------------------------------------------------
def generate(
    segments: list[Segment],
    meeting: Meeting,
    client: JSONClient,
    *,
    lang: str = "ms",
    agenda: list[str] | None = None,
    glossary: list[str] | None = None,
    examples: list[str] | None = None,
    speaker_names: dict[str, str] | None = None,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    progress = progress or (lambda _: None)
    if lang not in SYSTEM:
        raise ValueError(f"unsupported language {lang!r}; use 'ms' or 'en'")
    if not segments:
        raise ValueError("transcript is empty — nothing to minute")

    system = {"role": "system", "content": _system(lang, examples or [])}
    context = _context(meeting, glossary or [], lang)
    chunks = chunk_segments(segments, config.CHUNK_MINUTES, config.CHUNK_MAX_CHARS)

    notes = []
    for i, chunk in enumerate(chunks, 1):
        progress(f"Menulis minit: bahagian {i}/{len(chunks)}")
        t0 = time.time()
        span = f"{fmt_ts(chunk[0].start)}–{fmt_ts(chunk[-1].end)}"
        part = f"Bahagian {i} daripada {len(chunks)}" if lang == "ms" else f"Part {i} of {len(chunks)}"
        user = (
            f"{context}\n\n{part} ({span}).\n\n{MAP_TASK[lang]}\n\n"
            f"TRANSKRIP:\n{render(chunk, speaker_names)}"
        )
        result = client.complete_json([system, {"role": "user", "content": user}],
                                      NOTES_SCHEMA, config.MAP_MAX_TOKENS)
        notes.append({"bahagian": i, "masa": span, "topik": result["topik"]})
        log.info("map %d/%d (%s): %d topics in %.1fs",
                 i, len(chunks), span, len(result["topik"]), time.time() - t0)

    if agenda:
        head = (
            "Agenda rasmi (susun perbincangan mengikut agenda ini, gunakan tajuk agenda "
            "sebagai tajuk item; perkara di luar agenda masukkan dalam hal_lain)"
            if lang == "ms"
            else "Official agenda (organise the discussion under these items and use them "
            "as item titles; anything outside the agenda goes in hal_lain)"
        )
        agenda_text = f"{head}:\n" + "\n".join(f"{n}. {a}" for n, a in enumerate(agenda, 1))
    else:
        agenda_text = (
            "Tiada agenda rasmi diberi; kumpulkan topik yang berkaitan menjadi item agenda "
            "yang logik mengikut turutan perbincangan."
            if lang == "ms"
            else "No official agenda was given; group related topics into logical agenda "
            "items in the order they were discussed."
        )
    head = "Nota daripada" if lang == "ms" else "Notes from"
    tail = "bahagian transkrip" if lang == "ms" else "transcript parts"
    # Minutes are never much longer than the notes they come from. The cap
    # turns a repetition loop (seen on a 1-minute test call) into a fast
    # failure instead of 8k tokens of one sentence.
    notes_json = json.dumps(notes, ensure_ascii=False)
    max_tokens = min(config.REDUCE_MAX_TOKENS, 1024 + len(notes_json))
    reduce_messages = [
        system,
        {
            "role": "user",
            "content": (
                f"{context}\n\n{agenda_text}\n\n{head} {len(chunks)} {tail} (JSON):\n"
                f"{notes_json}\n\n{REDUCE_TASK[lang]}"
            ),
        },
    ]
    progress("Menyusun minit")
    t0 = time.time()
    minutes = client.complete_json(reduce_messages, MINUTES_SCHEMA, max_tokens)
    log.info("reduce: %d agenda items in %.1fs", len(minutes["agenda"]), time.time() - t0)

    spoken = "\n".join(s.text for s in segments)
    check = review(minutes, spoken, lang)
    if check["perkataan_indonesia"] or check["istilah_diterjemah"]:
        log.info("review hits %s; regenerating once",
                 {k: [h["word"] for h in v] for k, v in check.items() if v})
        progress("Membetulkan bahasa minit")
        notes_ = []
        if check["perkataan_indonesia"]:
            notes_.append(indonesian.correction_note([indonesian.Hit(**h) for h in check["perkataan_indonesia"]]))
        if check["istilah_diterjemah"]:
            notes_.append(terms.correction_note([indonesian.Hit(**h) for h in check["istilah_diterjemah"]]))
        retry = reduce_messages + [
            {"role": "assistant", "content": json.dumps(minutes, ensure_ascii=False)},
            {"role": "user", "content": "\n\n".join(notes_)},
        ]
        minutes = client.complete_json(retry, MINUTES_SCHEMA, max_tokens)
        check = review(minutes, spoken, lang)

    return {
        "minutes": minutes,
        "notes": notes,
        "semakan": check,
        "model": client.model,
    }


def review(minutes: dict[str, Any], spoken: str, lang: str = "ms") -> dict[str, list[dict[str, Any]]]:
    """Language checks on finished minutes, also re-run after a user edits
    them. Indonesian vocabulary applies to BM minutes only; translated English
    terms apply to both (an English minute can still say "awan")."""
    text = "\n".join(_strings(minutes))
    return {
        "perkataan_indonesia": [h.__dict__ for h in indonesian.find(text)] if lang == "ms" else [],
        "istilah_diterjemah": [h.__dict__ for h in terms.find(spoken, text)] if lang == "ms" else [],
    }
