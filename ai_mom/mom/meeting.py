"""Meeting metadata. Supplied by the user or Teams/Graph, never by the LLM, so
attendee names and dates in the minutes cannot be hallucinated."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any


@dataclass
class Meeting:
    title: str
    date: str = ""
    time: str = ""
    place: str = "Microsoft Teams"
    number: str = ""  # e.g. "Bil. 3/2026"
    chair: str = ""
    secretary: str = ""
    present: list[str] = field(default_factory=list)
    guests: list[str] = field(default_factory=list)
    absent: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Meeting":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


def read_lines(path: str | Path | None) -> list[str]:
    """One entry per line; blank lines and '#' comments ignored."""
    if not path:
        return []
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return [ln.strip() for ln in lines if ln.strip() and not ln.lstrip().startswith("#")]
