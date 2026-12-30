"""The two pipeline steps, shared by the CLI and the web worker.

  transcribe()     media → speaker-labelled segments
  write_minutes()  segments + meeting details → minutes record (the JSON that
                   export_docx renders)

`progress` callbacks receive a short Malay status line for the UI.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Callable

from . import config, transcript
from .meeting import Meeting
from .transcript import Segment

log = logging.getLogger("mom")

Progress = Callable[[str], None]


def _noop(_: str) -> None:
    pass


def transcribe(
    media: str | Path,
    *,
    diarize: bool = True,
    num_speakers: int | None = None,
    min_speakers: int | None = None,
    max_speakers: int | None = None,
    progress: Progress = _noop,
) -> tuple[list[Segment], dict[str, Any]]:
    """Return (segments, meta). meta is saved alongside the transcript."""
    from .asr import Transcriber
    from .audio import load_audio
    from .diarize import DiarizationUnavailable
    from .diarize import diarize as run_diarize

    t0 = time.time()
    progress("Menyahkod audio")
    audio = load_audio(media)
    duration = len(audio) / config.SAMPLE_RATE
    log.info("decoded %s: %.1f min", media, duration / 60)

    # Diarize before loading Whisper: both fit, but pyannote frees its memory
    # when done, so the two never peak together on the shared card.
    spans = None
    if diarize:
        progress("Mengenal pasti penutur")
        try:
            spans = run_diarize(audio, num_speakers, min_speakers, max_speakers)
        except DiarizationUnavailable as exc:
            log.warning("diarization skipped (%s); transcript will have no speakers", exc)

    progress("Transkripsi ucapan")
    asr = Transcriber()
    try:
        segments = asr.transcribe_spans(audio, spans) if spans else asr.transcribe_long(audio)
    finally:
        asr.close()
    segments = transcript.label_speakers(segments)

    elapsed = time.time() - t0
    log.info("transcribed %d segments in %.1fs (%.1fx real time)",
             len(segments), elapsed, duration / max(elapsed, 1e-6))
    meta = {"source": str(media), "duration": duration, "asr_model": config.ASR_MODEL,
            "diarized": bool(spans)}
    return segments, meta


def write_minutes(
    segments: list[Segment],
    meeting: Meeting,
    *,
    lang: str = "ms",
    agenda: list[str] | None = None,
    speaker_names: dict[str, str] | None = None,
    glossary: list[str] | None = None,
    client: Any = None,
    progress: Progress = _noop,
) -> dict[str, Any]:
    from . import minutes

    client = client or minutes.LLMClient()
    t0 = time.time()
    result = minutes.generate(
        segments,
        meeting,
        client,
        lang=lang,
        agenda=agenda,
        glossary=minutes.load_glossary() if glossary is None else glossary,
        examples=minutes.load_examples(),
        speaker_names=speaker_names,
        progress=progress,
    )
    return {
        "meeting": meeting.to_dict(),
        "lang": lang,
        "elapsed_seconds": round(time.time() - t0, 1),
        **result,
    }
