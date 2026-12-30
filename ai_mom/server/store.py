"""Per-meeting files under MEETINGS_DIR/<id>/, and the meeting-info record.

    media.<ext>       the uploaded recording
    transcript.json   mom.transcript format (segments + meta)
    minutes.json      mom.pipeline.write_minutes record
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

from mom.meeting import Meeting

from . import settings

INFO_DEFAULTS: dict[str, Any] = {
    **Meeting(title="").to_dict(),
    "agenda": [],
    "lang": "ms",
    "diarize": True,
    "num_speakers": None,
    "speaker_names": {},
}


def clean_info(data: dict[str, Any]) -> dict[str, Any]:
    """Meeting info from a form or the API, coerced to the stored shape."""
    out = dict(INFO_DEFAULTS)
    for key, default in INFO_DEFAULTS.items():
        if key not in data:
            continue
        value = data[key]
        if isinstance(default, list):
            items = value.splitlines() if isinstance(value, str) else value
            out[key] = [str(v).strip() for v in items or [] if str(v).strip()]
        elif isinstance(default, bool):
            out[key] = bool(value)
        elif key == "num_speakers":
            out[key] = int(value) if str(value or "").strip().isdigit() and int(value) > 0 else None
        elif key == "speaker_names":
            out[key] = {str(k): str(v).strip() for k, v in (value or {}).items() if str(v).strip()}
        elif key == "lang":
            out[key] = value if value in ("ms", "en") else "ms"
        else:
            out[key] = str(value or "").strip()
    return out


def meeting_of(info: dict[str, Any]) -> Meeting:
    return Meeting.from_dict(info)


def folder(meeting_id: int) -> Path:
    return settings.MEETINGS_DIR / str(int(meeting_id))


def transcript_path(meeting_id: int) -> Path:
    return folder(meeting_id) / "transcript.json"


def minutes_path(meeting_id: int) -> Path:
    return folder(meeting_id) / "minutes.json"


def read_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: dict[str, Any]) -> None:
    """Atomic: the API never serves a half-written file while the worker saves."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def remove(meeting_id: int) -> None:
    shutil.rmtree(folder(meeting_id), ignore_errors=True)
