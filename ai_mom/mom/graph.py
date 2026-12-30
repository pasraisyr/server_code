"""Microsoft Graph: Teams meeting recordings, attendance and transcripts.

App-only (client credentials) access with the Entra app "PTPTN-AI-Devp".
Needs the Application permissions OnlineMeetings.Read.All,
OnlineMeetingRecording.Read.All, OnlineMeetingTranscript.Read.All,
OnlineMeetingArtifact.Read.All, User.Read.All, plus a Teams application
access policy granted to each organiser (docs/04-m365-setup.md). Without the
policy, listing recordings works but every per-meeting call returns 403.
"""

from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

import httpx

log = logging.getLogger(__name__)

GRAPH = "https://graph.microsoft.com/v1.0"
# login.microsoftonline.com resolves to many addresses and the PTPTN firewall
# drops a few of them: fail a connect fast and try again rather than hang.
_TIMEOUT = httpx.Timeout(120, connect=10)
_RETRIES = 5


class GraphError(RuntimeError):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(f"Graph {status} {code}: {message}")
        self.status = status


@dataclass
class Recording:
    id: str
    meeting_id: str
    start: datetime
    end: datetime | None
    content_url: str


@dataclass
class Cue:
    start: float
    end: float
    speaker: str
    text: str


def parse_time(value: str | None) -> datetime | None:
    """Graph timestamps carry 7 fractional digits ("…39.8970492Z"); Python
    takes at most 6."""
    if not value:
        return None
    value = re.sub(r"(\.\d{6})\d+", r"\1", value.replace("Z", "+00:00"))
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class GraphClient:
    def __init__(self, tenant: str, client_id: str, secret: str):
        self._tenant, self._client_id, self._secret = tenant, client_id, secret
        self._token = ""
        self._expires = 0.0
        transport = httpx.HTTPTransport(retries=_RETRIES)
        self._http = httpx.Client(timeout=_TIMEOUT, transport=transport, follow_redirects=True)

    @classmethod
    def from_env(cls) -> "GraphClient":
        missing = [k for k in ("GRAPH_TENANT_ID", "GRAPH_CLIENT_ID", "GRAPH_CLIENT_SECRET") if not os.getenv(k)]
        if missing:
            raise RuntimeError(f"missing {', '.join(missing)} (see ~/.config/mom/graph.env)")
        return cls(os.environ["GRAPH_TENANT_ID"], os.environ["GRAPH_CLIENT_ID"], os.environ["GRAPH_CLIENT_SECRET"])

    def close(self) -> None:
        self._http.close()

    # --- plumbing ---------------------------------------------------------------
    def _auth(self) -> dict[str, str]:
        if time.time() > self._expires - 300:
            r = self._http.post(
                f"https://login.microsoftonline.com/{self._tenant}/oauth2/v2.0/token",
                data={"grant_type": "client_credentials", "client_id": self._client_id,
                      "client_secret": self._secret, "scope": "https://graph.microsoft.com/.default"},
            )
            body = r.json()
            if r.status_code != 200:
                raise GraphError(r.status_code, body.get("error", ""), body.get("error_description", "")[:300])
            self._token = body["access_token"]
            self._expires = time.time() + float(body.get("expires_in", 3600))
        return {"Authorization": f"Bearer {self._token}"}

    @staticmethod
    def _check(r: httpx.Response) -> None:
        if r.status_code < 400:
            return
        try:
            err = r.json().get("error", {})
        except ValueError:
            err = {}
        raise GraphError(r.status_code, err.get("code", ""), (err.get("message") or r.text)[:300])

    def get(self, path: str, **params: Any) -> dict[str, Any]:
        r = self._http.get(GRAPH + path, params=params or None, headers=self._auth())
        self._check(r)
        return r.json()

    def pages(self, path: str, **params: Any) -> Iterator[dict[str, Any]]:
        url: str | None = GRAPH + path
        while url:
            r = self._http.get(url, params=params or None, headers=self._auth())
            self._check(r)
            body = r.json()
            yield from body.get("value", [])
            url, params = body.get("@odata.nextLink"), {}

    # --- Teams ------------------------------------------------------------------
    def user(self, upn: str) -> dict[str, Any]:
        return self.get(f"/users/{upn}", **{"$select": "id,displayName,userPrincipalName"})

    def recordings(self, user_id: str, since: datetime) -> list[Recording]:
        """All recordings of meetings this user organised, started after since."""
        start = since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        path = (f"/users/{user_id}/onlineMeetings/getAllRecordings"
                f"(meetingOrganizerUserId='{user_id}',startDateTime={start})")
        out = []
        for r in self.pages(path):
            out.append(Recording(r["id"], r["meetingId"], parse_time(r["createdDateTime"]),
                                 parse_time(r.get("endDateTime")), r.get("recordingContentUrl") or ""))
        return sorted(out, key=lambda r: r.start)

    def meeting(self, user_id: str, meeting_id: str) -> dict[str, Any]:
        return self.get(f"/users/{user_id}/onlineMeetings/{meeting_id}")

    def attendees(self, user_id: str, meeting_id: str) -> list[str]:
        """Display names of everyone who joined, in order of first join, from
        the latest attendance report. Empty when Teams made no report."""
        base = f"/users/{user_id}/onlineMeetings/{meeting_id}/attendanceReports"
        reports = sorted(self.pages(base), key=lambda r: r.get("meetingStartDateTime") or "")
        if not reports:
            return []
        records = list(self.pages(f"{base}/{reports[-1]['id']}/attendanceRecords"))

        def first_join(rec: dict[str, Any]) -> str:
            joins = [i.get("joinDateTime") or "" for i in rec.get("attendanceIntervals", [])]
            return min(joins, default="")

        names = []
        for rec in sorted(records, key=first_join):
            name = (rec.get("identity") or {}).get("displayName") or ""
            if name and name not in names:
                names.append(name)
        return names

    def transcript_vtt(self, user_id: str, meeting_id: str, near: datetime) -> tuple[str, datetime | None]:
        """Teams' own transcript (WebVTT with speaker names) of the transcript
        session closest to a recording's start, and when it started; ("", None)
        when transcription was off. Used only to put real names on our
        diarized speakers."""
        items = list(self.pages(f"/users/{user_id}/onlineMeetings/{meeting_id}/transcripts"))
        if not items:
            return "", None
        best = min(items, key=lambda t: abs((parse_time(t["createdDateTime"]) - near).total_seconds()))
        r = self._http.get(f"{GRAPH}/users/{user_id}/onlineMeetings/{meeting_id}/transcripts/{best['id']}/content",
                           params={"$format": "text/vtt"}, headers=self._auth())
        self._check(r)
        return r.text, parse_time(best["createdDateTime"])

    def download(self, user_id: str, rec: Recording, dest: Path, max_bytes: int) -> int:
        """Stream a recording to dest via a .part file; returns its size."""
        url = f"{GRAPH}/users/{user_id}/onlineMeetings/{rec.meeting_id}/recordings/{rec.id}/content"
        part = dest.with_name(dest.name + ".part")
        size = 0
        try:
            with self._http.stream("GET", url, headers=self._auth()) as r:
                if r.status_code >= 400:
                    r.read()
                    self._check(r)
                with part.open("wb") as f:
                    for chunk in r.iter_bytes(1 << 20):
                        size += len(chunk)
                        if size > max_bytes:
                            raise RuntimeError(f"recording larger than {max_bytes >> 20} MB")
                        f.write(chunk)
            if size == 0:
                raise RuntimeError("recording is empty")
            part.replace(dest)
        finally:
            part.unlink(missing_ok=True)
        return size


# --- Teams transcript → speaker names ----------------------------------------------
_CUE_TIME = re.compile(r"(\d+):(\d\d):(\d\d)[.,](\d+)\s*-->\s*(\d+):(\d\d):(\d\d)[.,](\d+)")
_VOICE = re.compile(r"<v\s+([^>]+)>(.*?)(?:</v>|$)", re.DOTALL)


def parse_vtt(text: str) -> list[Cue]:
    cues = []
    for block in re.split(r"\n\s*\n", text.replace("\r", "")):
        m = _CUE_TIME.search(block)
        if not m:
            continue
        h1, m1, s1, f1, h2, m2, s2, f2 = m.groups()
        start = int(h1) * 3600 + int(m1) * 60 + int(s1) + float(f"0.{f1}")
        end = int(h2) * 3600 + int(m2) * 60 + int(s2) + float(f"0.{f2}")
        body = block[m.end():].strip()
        v = _VOICE.search(body)
        if v:
            cues.append(Cue(start, end, v.group(1).strip(), re.sub(r"<[^>]+>", "", v.group(2)).strip()))
    return cues


def speaker_names(segments: list[Any], cues: list[Cue], offset: float = 0.0,
                  min_share: float = 0.6) -> dict[str, str]:
    """Penutur N → Teams name by time overlap. offset is how many seconds the
    Teams transcript clock is ahead of the recording (transcription started
    earlier). A label is named only when one person covers min_share of its
    overlapped time and no other label already took that name, so three
    people sharing one laptop (one Teams identity) are left for the
    secretary to name."""
    overlap: dict[str, dict[str, float]] = {}
    for seg in segments:
        if not seg.speaker:
            continue
        for c in cues:
            o = min(seg.end, c.end - offset) - max(seg.start, c.start - offset)
            if o > 0:
                per = overlap.setdefault(seg.speaker, {})
                per[c.speaker] = per.get(c.speaker, 0.0) + o
    best = {}
    for label, per in overlap.items():
        name, t = max(per.items(), key=lambda kv: kv[1])
        if t / sum(per.values()) >= min_share:
            best[label] = (name, t)
    claims = [name for name, _ in best.values()]
    return {label: name for label, (name, _) in best.items() if claims.count(name) == 1}
