"""Speech-to-text with Mesolitica's Malaysian Whisper."""

from __future__ import annotations

import logging
import re
import time
from typing import Any

import numpy as np

from . import config
from .transcript import Segment

log = logging.getLogger(__name__)

# What Whisper writes over silence and music: subtitle credits it saw in
# training. Exact matches only — these phrases can appear in real speech.
_SILENCE_PHRASES = {
    "terima kasih kerana menonton",
    "terima kasih kerana menonton.",
    "sila langgan",
    "thank you for watching",
    "thank you for watching.",
    "thanks for watching!",
}
# The same 1-6 words five or more times in a row: a decoding loop, not speech.
_LOOP = re.compile(r"(\b(?:\S+\s+){0,5}\S+\b)(?:[\s,.]+\1){4,}", re.IGNORECASE)


def clean(text: str) -> str:
    text = text.strip()
    if text.lower() in _SILENCE_PHRASES:
        return ""
    if _LOOP.search(text):
        log.info("discarding degenerate transcript: %r", text[:80])
        return ""
    return text


class Transcriber:
    def __init__(self, model: str = config.ASR_MODEL, device: str = config.ASR_DEVICE):
        import torch
        from transformers import pipeline

        dtype = torch.bfloat16 if device.startswith("cuda") else torch.float32
        t0 = time.time()
        self._pipe = pipeline(
            "automatic-speech-recognition", model=model, dtype=dtype, device=device
        )
        self._generate: dict[str, Any] = {"language": config.ASR_LANGUAGE, "task": "transcribe"}
        log.info("loaded %s on %s in %.1fs", model, device, time.time() - t0)

    def transcribe_spans(
        self, audio: np.ndarray, spans: list[tuple[float, float, str]]
    ) -> list[Segment]:
        """One short-form pass per diarized turn (each <= 30 s), batched.

        Turns are cut where pyannote heard speech, so silence never reaches
        Whisper — which is where most of its hallucinations come from.
        """
        sr = config.SAMPLE_RATE
        clips = [{"raw": audio[int(s * sr):int(e * sr)], "sampling_rate": sr} for s, e, _ in spans]
        outs = self._pipe(clips, batch_size=config.ASR_BATCH_SIZE, generate_kwargs=self._generate)
        segments = []
        for (start, end, speaker), out in zip(spans, outs):
            text = clean(out["text"])
            if text:
                segments.append(Segment(start, end, text, speaker))
        return segments

    def transcribe_long(self, audio: np.ndarray) -> list[Segment]:
        """Fallback when diarization is unavailable: chunked long-form decoding,
        no speaker labels."""
        out = self._pipe(
            {"raw": audio, "sampling_rate": config.SAMPLE_RATE},
            chunk_length_s=30,
            batch_size=config.ASR_BATCH_SIZE,
            return_timestamps=True,
            generate_kwargs=self._generate,
        )
        duration = len(audio) / config.SAMPLE_RATE
        segments = []
        for chunk in out.get("chunks", []):
            start, end = chunk["timestamp"]
            text = clean(chunk["text"])
            if text:
                # The final chunk's end is None when audio stops mid-word.
                segments.append(Segment(float(start or 0.0), float(end or duration), text))
        return segments

    def close(self) -> None:
        import torch

        del self._pipe
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
