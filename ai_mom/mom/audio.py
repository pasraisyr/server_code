"""Decode any Teams media (MP4, M4A, WAV, ...) to 16 kHz mono float32."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from . import config


def load_audio(path: str | Path, sample_rate: int = config.SAMPLE_RATE) -> np.ndarray:
    """PyAV, not system ffmpeg: the wheel bundles its own libav, and ptgpu2 has
    no ffmpeg binary. Resampling happens in the same pass, so a 2-hour MP4 never
    materialises as 48 kHz stereo in memory.
    """
    import av

    chunks: list[np.ndarray] = []
    with av.open(str(path)) as container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise ValueError(f"{path}: no audio stream")
        resampler = av.AudioResampler(format="flt", layout="mono", rate=sample_rate)
        for frame in container.decode(stream):
            for out in resampler.resample(frame):
                chunks.append(out.to_ndarray().reshape(-1))
        # Flush the resampler's tail, or the last few ms are silently lost.
        for out in resampler.resample(None):
            chunks.append(out.to_ndarray().reshape(-1))

    if not chunks:
        raise ValueError(f"{path}: audio stream is empty")
    return np.concatenate(chunks).astype(np.float32, copy=False)
