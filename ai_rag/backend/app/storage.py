"""Filesystem layout for uploaded and scraped files.

```
STORAGE_ROOT/<yyyy>/<mm>/<uuid4><ext>        uploads
STORAGE_ROOT/web/<yyyy>/<mm>/<uuid4>.md      extracted page content (ingested)
STORAGE_ROOT/web/<yyyy>/<mm>/<uuid4>.html    raw page (audit trail)
STORAGE_ROOT/.trash/<doc_id>-<filename>      replaced or deleted files (never unlinked)
```
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
import shutil
import uuid
from pathlib import Path

from .config import settings

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def storage_root() -> Path:
    root = settings.storage_root
    root.mkdir(parents=True, exist_ok=True)
    return root


def safe_filename(name: str, default: str = "file") -> str:
    cleaned = _SAFE.sub("_", Path(name).name).strip("_")
    return cleaned[:180] or default


def new_upload_path(original_filename: str) -> Path:
    """Allocate ``STORAGE_ROOT/<yyyy>/<mm>/<uuid4><ext>`` and create its parent."""
    now = dt.datetime.now()
    ext = Path(original_filename).suffix.lower()
    directory = storage_root() / f"{now:%Y}" / f"{now:%m}"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / f"{uuid.uuid4().hex}{ext}"


def new_web_paths(extension: str = "md") -> tuple[Path, str]:
    """Return ``(path, stem)`` under ``STORAGE_ROOT/web/<yyyy>/<mm>/``."""
    now = dt.datetime.now()
    directory = storage_root() / "web" / f"{now:%Y}" / f"{now:%m}"
    directory.mkdir(parents=True, exist_ok=True)
    stem = uuid.uuid4().hex
    return directory / f"{stem}.{extension.lstrip('.')}", stem


def sibling_path(path: Path, extension: str) -> Path:
    return path.with_suffix("." + extension.lstrip("."))


def trash_dir() -> Path:
    directory = storage_root() / ".trash"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def move_to_trash(path: Path | str, document_id: int) -> Path | None:
    """Move a file into ``.trash`` instead of unlinking it (audit requirement)."""
    src = Path(path)
    if not src.exists():
        return None
    target = trash_dir() / f"{document_id}-{safe_filename(src.name)}"
    if target.exists():
        target = trash_dir() / f"{document_id}-{uuid.uuid4().hex[:8]}-{safe_filename(src.name)}"
    shutil.move(str(src), str(target))
    return target


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path | str, chunk: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while block := fh.read(chunk):
            digest.update(block)
    return digest.hexdigest()
