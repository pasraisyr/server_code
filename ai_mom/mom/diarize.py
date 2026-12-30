"""Who spoke when, with pyannote."""

from __future__ import annotations

import logging
import math
import time

import numpy as np

from . import config

log = logging.getLogger(__name__)


class DiarizationUnavailable(RuntimeError):
    pass


def diarize(
    audio: np.ndarray,
    num_speakers: int | None = None,
    min_speakers: int | None = None,
    max_speakers: int | None = None,
) -> list[tuple[float, float, str]]:
    """Return Whisper-sized spans (start, end, SPEAKER_xx)."""
    try:
        import torch
        from pyannote.audio import Pipeline
    except ImportError as exc:
        raise DiarizationUnavailable("pyannote.audio is not installed") from exc
    t0 = time.time()
    # The token is only needed to download the gated model; once it is in the
    # HF cache (HF_HUB_OFFLINE=1 on ptgpu2) none is required.
    token = config.HF_TOKEN or None
    try:
        try:
            pipe = Pipeline.from_pretrained(config.DIARIZE_MODEL, token=token)
        except TypeError:  # pyannote 3.x spelled it use_auth_token
            pipe = Pipeline.from_pretrained(config.DIARIZE_MODEL, use_auth_token=token)
    except Exception as exc:  # noqa: BLE001 — any load failure means "no diarization"
        raise DiarizationUnavailable(f"could not load {config.DIARIZE_MODEL}: {exc}") from exc
    if pipe is None:
        raise DiarizationUnavailable(
            f"could not load {config.DIARIZE_MODEL}: not in the HF cache and no HF_TOKEN "
            "with its conditions accepted"
        )
    pipe.to(torch.device(config.ASR_DEVICE))

    kwargs = {
        k: v
        for k, v in {
            "num_speakers": num_speakers,
            "min_speakers": min_speakers,
            "max_speakers": max_speakers,
        }.items()
        if v
    }
    # In-memory waveform: skips pyannote's own decoder, which would need ffmpeg.
    waveform = torch.from_numpy(audio)[None]
    out = pipe({"waveform": waveform, "sample_rate": config.SAMPLE_RATE}, **kwargs)
    # pyannote 4 wraps the annotation; 3.x returns it directly.
    annotation = getattr(out, "speaker_diarization", out)
    turns = [(t.start, t.end, label) for t, _, label in annotation.itertracks(yield_label=True)]

    del pipe
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    log.info("diarized %d turns, %d speakers in %.1fs",
             len(turns), len({t[2] for t in turns}), time.time() - t0)
    return spans_from_turns(turns)


def spans_from_turns(
    turns: list[tuple[float, float, str]],
    merge_gap: float = config.MERGE_GAP_SECONDS,
    max_len: float = config.MAX_SPAN_SECONDS,
    min_len: float = config.MIN_SPAN_SECONDS,
) -> list[tuple[float, float, str]]:
    """Merge same-speaker turns split by a breath, split anything longer than
    Whisper's 30 s window into equal pieces, and drop coughs and "hmm"s."""
    merged: list[tuple[float, float, str]] = []
    for start, end, speaker in sorted(turns):
        if merged:
            p_start, p_end, p_speaker = merged[-1]
            if p_speaker == speaker and start - p_end <= merge_gap and end - p_start <= max_len:
                merged[-1] = (p_start, max(end, p_end), speaker)
                continue
        merged.append((start, end, speaker))

    spans = []
    for start, end, speaker in merged:
        duration = end - start
        if duration < min_len:
            continue
        pieces = max(1, math.ceil(duration / max_len))
        step = duration / pieces
        spans.extend((start + i * step, start + (i + 1) * step, speaker) for i in range(pieces))
    return spans
