"""Web app settings, all overridable by environment variable."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Uploads, transcripts, minutes and the SQLite database. Outside the repo so a
# redeploy (rsync --delete) never touches meeting data.
DATA_DIR = Path(os.getenv("MOM_DATA", "/AI-DATA/mom/data"))
DB_PATH = DATA_DIR / "mom.db"
MEETINGS_DIR = DATA_DIR / "meetings"
# Editable from the admin page, so it lives with the data; seeded from the
# repo copy on first start.
GLOSSARY_PATH = Path(os.getenv("MOM_GLOSSARY", str(DATA_DIR / "glossary.txt")))
GLOSSARY_SEED = ROOT / "configs" / "glossary.txt"

# A 2-hour Teams MP4 recording is ~0.5–1.5 GB.
MAX_UPLOAD_MB = int(os.getenv("MOM_MAX_UPLOAD_MB", "3072"))
SESSION_HOURS = int(os.getenv("MOM_SESSION_HOURS", "12"))
# 1 once the app is reached only through nginx TLS; 0 for an SSH tunnel test.
COOKIE_SECURE = os.getenv("MOM_COOKIE_SECURE", "0") == "1"
LOGO_PATH = ROOT / "server" / "static" / "logo-ptptn.png"
WORKER_POLL_SECONDS = float(os.getenv("MOM_WORKER_POLL", "3"))
# Teams import (server/teams.py). Recordings older than the look-back are
# never imported, so adding an organiser does not pull a year of meetings.
GRAPH_POLL_MINUTES = float(os.getenv("MOM_GRAPH_POLL_MINUTES", "5"))
GRAPH_LOOKBACK_DAYS = int(os.getenv("MOM_GRAPH_LOOKBACK_DAYS", "7"))


def secret_key() -> str:
    """Session signing key, generated once and kept with the data."""
    path = DATA_DIR / "session.key"
    if not path.exists():
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_urlsafe(48))
    return path.read_text().strip()
