"""Transcript segments: storage, rendering for the LLM, and chunking."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass
class Segment:
    start: float
    end: float
    text: str
    speaker: str = ""


def fmt_ts(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def label_speakers(segments: list[Segment]) -> list[Segment]:
    """SPEAKER_00/SPEAKER_03/... → Penutur 1/2/... in order of first speech, so
    labels read naturally in the minutes and in the UI's rename dialog."""
    names: dict[str, str] = {}
    out = []
    for seg in segments:
        if seg.speaker and seg.speaker not in names:
            names[seg.speaker] = f"Penutur {len(names) + 1}"
        out.append(Segment(seg.start, seg.end, seg.text, names.get(seg.speaker, "")))
    return out


def merge_consecutive(
    segments: list[Segment], max_gap: float = 2.0, max_chars: int = 1500
) -> list[Segment]:
    """Join back-to-back segments from the same speaker. Diarization splits
    a monologue at every pause; one line per utterance saves prompt tokens and
    reads like a transcript instead of a log. Unlabelled segments (no
    diarization) are never merged: with no speaker to anchor a line, the
    per-segment timestamps are the only structure left."""
    out: list[Segment] = []
    for seg in segments:
        prev = out[-1] if out else None
        if (
            prev
            and seg.speaker
            and prev.speaker == seg.speaker
            and seg.start - prev.end <= max_gap
            and len(prev.text) + len(seg.text) < max_chars
        ):
            out[-1] = Segment(prev.start, seg.end, f"{prev.text} {seg.text}", prev.speaker)
        else:
            out.append(Segment(seg.start, seg.end, seg.text, seg.speaker))
    return out


def render(segments: list[Segment], names: dict[str, str] | None = None) -> str:
    names = names or {}
    lines = []
    for seg in merge_consecutive(segments):
        who = names.get(seg.speaker, seg.speaker)
        prefix = f"[{fmt_ts(seg.start)}] " + (f"{who}: " if who else "")
        lines.append(prefix + seg.text)
    return "\n".join(lines)


def chunk_segments(
    segments: list[Segment], minutes: float, max_chars: int
) -> list[list[Segment]]:
    """Cut on segment boundaries every `minutes` of meeting time, or earlier
    when the text alone would overflow the LLM's context."""
    chunks: list[list[Segment]] = []
    cur: list[Segment] = []
    cur_start = 0.0
    cur_chars = 0
    for seg in segments:
        if cur and (seg.start - cur_start >= minutes * 60 or cur_chars + len(seg.text) > max_chars):
            chunks.append(cur)
            cur = []
        if not cur:
            cur_start = seg.start
            cur_chars = 0
        cur.append(seg)
        cur_chars += len(seg.text) + 1
    if cur:
        chunks.append(cur)
    return chunks


def save(segments: list[Segment], path: str | Path, **meta: Any) -> None:
    data = {**meta, "segments": [asdict(s) for s in segments]}
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def load(path: str | Path) -> list[Segment]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [Segment(**s) for s in data["segments"]]
