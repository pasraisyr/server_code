"""Web-source crawler: fetch pages, extract readable content, feed the document pipeline.

Three invariants drive the shape of this module.

1. **SSRF guard.** ``validate_url()`` is the only door to the network. It runs on create,
   on update (the router calls it) and again here on *every* URL immediately before it is
   fetched — the seed, every discovered link, every ``robots.txt`` and every redirect
   target. That last one is why redirects are followed by hand instead of with
   ``follow_redirects=True``: httpx would connect to the redirect target before we ever
   saw it, which is exactly the request an attacker wants (this box also runs llama-server
   on 127.0.0.1:8080 and open-webui on :8081).

2. **No Docling here.** Scraped pages become ordinary ``documents`` rows with
   ``status='pending'``; the worker's normal ingestion loop chunks and embeds them. This
   module is imported by the API process (for ``validate_url``), so ``trafilatura`` and
   ``bs4`` are imported lazily inside the crawl path and Docling is never imported at all.

3. **Department ownership.** ``documents.source_url`` is unique across the whole live
   table, but two departments may register the same URL. A crawl therefore only ever
   touches a document that belongs to its own source (or an unclaimed one in its own
   department); anything else is reported as a conflict instead of being silently moved
   into the crawling department.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
import time
import urllib.robotparser
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import SplitResult, parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import asyncpg
import httpx

from .. import formats, storage
from ..config import settings
from . import discovery, extract

log = logging.getLogger("rag.scraper")

_ALLOWED_SCHEMES = frozenset({"http", "https"})
_DEFAULT_PORTS = {"http": 80, "https": 443}
_REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})
_MAX_REDIRECTS = 5
_HTML_CONTENT_TYPES = frozenset({"text/html", "application/xhtml+xml"})
_MIN_EXTRACT_CHARS = 200
_CHARSET_RE = re.compile(r"charset=([A-Za-z0-9_.:+-]+)")


class UrlValidationError(ValueError):
    """Raised when a URL is malformed, non-http(s) or resolves somewhere internal."""


class ScrapeError(RuntimeError):
    """Raised for per-page fetch failures that must be counted, not fatal."""


# --------------------------------------------------------------------------- URL handling


def _rebuild_netloc(parts: SplitResult) -> str:
    host = (parts.hostname or "").lower()
    if ":" in host:  # IPv6 literal
        host = f"[{host}]"
    userinfo = ""
    if parts.username:
        userinfo = parts.username
        if parts.password:
            userinfo += f":{parts.password}"
        userinfo += "@"
    try:
        port = parts.port
    except ValueError as exc:
        raise UrlValidationError("URL has an invalid port") from exc
    suffix = ""
    if port is not None and port != _DEFAULT_PORTS.get(parts.scheme):
        suffix = f":{port}"
    return f"{userinfo}{host}{suffix}"


def normalize_url(url: str) -> str:
    """Drop the fragment and every ``utm_*`` parameter; lower-case the host.

    Purely syntactic: no DNS, no allow-list. :func:`validate_url` is the security check.
    """
    parts = urlsplit(url.strip())
    if parts.scheme.lower() not in _ALLOWED_SCHEMES:
        raise UrlValidationError("Only http and https URLs are allowed")
    if not parts.hostname:
        raise UrlValidationError("URL has no host")
    kept = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if not key.lower().startswith("utm_")
    ]
    return urlunsplit(
        (
            parts.scheme.lower(),
            _rebuild_netloc(parts),
            parts.path or "/",
            urlencode(kept, doseq=True),
            "",
        )
    )


def _is_internal(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def validate_url(url: str) -> str:
    """Return the normalized URL or raise :class:`UrlValidationError`.

    Blocking (``socket.getaddrinfo``). Use :func:`validate_url_async` on the event loop.
    """
    normalized = normalize_url(url)
    parts = urlsplit(normalized)
    host = (parts.hostname or "").lower()

    if settings.web_allow_private_hosts or host in settings.allowed_private_hosts:
        return normalized

    port = parts.port or _DEFAULT_PORTS.get(parts.scheme, 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UrlValidationError(f"URL host cannot be resolved: {host}") from exc
    addresses = {info[4][0] for info in infos}
    if not addresses:
        raise UrlValidationError(f"URL host cannot be resolved: {host}")
    for address in addresses:
        try:
            internal = _is_internal(address)
        except ValueError:  # getaddrinfo returned something unparseable: treat as unsafe
            internal = True
        if internal:
            raise UrlValidationError("URL resolves to a private or loopback address")
    return normalized


async def validate_url_async(url: str) -> str:
    """:func:`validate_url` off the event loop (DNS resolution blocks)."""
    return await asyncio.to_thread(validate_url, url)


# --------------------------------------------------------------------------- fetching


@dataclass(slots=True)
class _Fetched:
    url: str
    status: int
    body: bytes
    content_type: str
    raw_content_type: str
    etag: str | None
    last_modified: str | None


def _decode(body: bytes, raw_content_type: str) -> str:
    match = _CHARSET_RE.search(raw_content_type)
    encodings = [match.group(1)] if match else []
    encodings += ["utf-8", "cp1252"]
    for encoding in encodings:
        try:
            return body.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return body.decode("utf-8", errors="replace")


async def _fetch(
    client: httpx.AsyncClient,
    url: str,
    *,
    conditional: Mapping[str, str] | None = None,
) -> _Fetched:
    """GET *url*, following redirects manually so every hop is validated first."""
    current = url
    headers = dict(conditional or {})
    for _ in range(_MAX_REDIRECTS + 1):
        redirect_to: str | None = None
        async with client.stream("GET", current, headers=headers) as response:
            if response.status_code in _REDIRECT_CODES:
                redirect_to = response.headers.get("location")
                if not redirect_to:
                    raise ScrapeError(f"HTTP {response.status_code} without Location header")
            else:
                raw_content_type = response.headers.get("content-type", "")
                body = bytearray()
                if response.status_code < 400 and response.status_code != 304:
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > settings.web_max_bytes:
                            raise ScrapeError(
                                f"response exceeds WEB_MAX_BYTES ({settings.web_max_bytes})"
                            )
                return _Fetched(
                    url=current,
                    status=response.status_code,
                    body=bytes(body),
                    content_type=raw_content_type.split(";", 1)[0].strip().lower(),
                    raw_content_type=raw_content_type,
                    etag=response.headers.get("etag"),
                    last_modified=response.headers.get("last-modified"),
                )
        current = await validate_url_async(urljoin(current, redirect_to))
    raise ScrapeError(f"more than {_MAX_REDIRECTS} redirects")


class _HostThrottle:
    """One crawl-delay clock and one cached ``robots.txt`` per host."""

    def __init__(self, client: httpx.AsyncClient, user_agent: str) -> None:
        self._client = client
        self._user_agent = user_agent
        self._last: dict[str, float] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}

    async def wait(self, host: str, extra_delay: float = 0.0) -> None:
        delay = max(settings.web_crawl_delay_s, extra_delay)
        previous = self._last.get(host)
        if previous is not None:
            remaining = delay - (time.monotonic() - previous)
            if remaining > 0:
                await asyncio.sleep(remaining)
        self._last[host] = time.monotonic()

    async def _load_robots(self, url: str) -> urllib.robotparser.RobotFileParser | None:
        parts = urlsplit(url)
        robots_url = urlunsplit((parts.scheme, parts.netloc, "/robots.txt", "", ""))
        try:
            target = await validate_url_async(robots_url)
            fetched = await _fetch(self._client, target)
        except (httpx.HTTPError, ScrapeError, UrlValidationError) as exc:
            log.info("robots.txt unreachable for %s (%s); allowing all", parts.netloc, exc)
            return None
        if fetched.status >= 400:
            # 4xx/unreachable robots.txt means allow-all: the standard interpretation.
            return None
        parser = urllib.robotparser.RobotFileParser()
        parser.parse(_decode(fetched.body, fetched.raw_content_type).splitlines())
        return parser

    async def allowed(self, url: str) -> tuple[bool, float]:
        """``(may_fetch, crawl_delay)`` for *url*, honouring ``WEB_RESPECT_ROBOTS``."""
        if not settings.web_respect_robots:
            return True, 0.0
        host = urlsplit(url).netloc.lower()
        if host not in self._robots:
            self._robots[host] = await self._load_robots(url)
        parser = self._robots[host]
        if parser is None:
            return True, 0.0
        delay = parser.crawl_delay(self._user_agent)
        return bool(parser.can_fetch(self._user_agent, url)), float(delay or 0.0)


# --------------------------------------------------------------------------- extraction


def _normalize_links(raw_links: Sequence[str]) -> list[str]:
    """Normalise and de-duplicate discovered links, dropping any that cannot be parsed."""
    found: list[str] = []
    seen: set[str] = set()
    for raw in raw_links:
        try:
            candidate = normalize_url(raw)
        except UrlValidationError:
            continue
        if candidate not in seen:
            seen.add(candidate)
            found.append(candidate)
    return found


def _links(html: str, page_url: str) -> list[str]:
    """Normalised outbound links. Content extraction lives in ``services.extract``."""
    return _normalize_links(extract.extract_page(html, page_url).links)


# --------------------------------------------------------------------------- frontier


def _directory_prefix(url: str) -> str:
    path = urlsplit(url).path or "/"
    if path.endswith("/"):
        return path
    return path.rsplit("/", 1)[0] + "/"


def _compile(patterns: Sequence[str] | None) -> tuple[re.Pattern[str], ...]:
    compiled: list[re.Pattern[str]] = []
    for raw in patterns or ():
        if not raw:
            continue
        try:
            compiled.append(re.compile(raw))
        except re.error as exc:
            log.warning("ignoring invalid pattern %r: %s", raw, exc)
    return tuple(compiled)


@dataclass(slots=True)
class _Frontier:
    """Decides which discovered links may be queued. Every seed is always visited.

    Scoping is by a *set* of directory prefixes, one per seed, not a single one.
    A menu-scoped crawl has seeds spread across unrelated paths — PTPTN's "Produk
    Kami" spans ``/pinjaman-pendidikan/``, ``/simpan-sspn/``, ``/borang/`` and five
    others — and a single-prefix frontier can only express that as "the whole site",
    which exhausts ``max_pages`` on news and tender pages before reaching the products.
    """

    host: str
    prefixes: tuple[str, ...]
    follow_links: bool
    max_depth: int
    include: tuple[re.Pattern[str], ...]
    exclude: tuple[re.Pattern[str], ...]

    @classmethod
    def build(cls, seeds: Sequence[str], source: Mapping[str, Any]) -> "_Frontier":
        mode = str(source.get("mode") or "page")
        first = seeds[0] if seeds else ""
        return cls(
            host=(urlsplit(first).hostname or "").lower(),
            prefixes=cls._prefixes(seeds, mode),
            # 'page' visits only its seed; 'sitemap' and 'menu' visit exactly the
            # discovered set unless max_depth allows going deeper from each one.
            follow_links=mode in {"site", "menu", "sitemap"},
            max_depth=int(source.get("max_depth") or 0),
            include=_compile(source.get("include_patterns")),
            exclude=_compile(source.get("exclude_patterns")),
        )

    @staticmethod
    def _prefixes(seeds: Sequence[str], mode: str) -> tuple[str, ...]:
        # A sitemap crawl is already an explicit whole-site list; constraining it to
        # the seeds' own directories would reject the very URLs it discovered.
        if mode == "sitemap":
            return ("/",)
        found: list[str] = []
        for seed in seeds:
            prefix = _directory_prefix(seed)
            if prefix not in found:
                found.append(prefix)
        return tuple(found) or ("/",)

    def accepts(self, url: str, depth: int) -> bool:
        if not self.follow_links or depth > self.max_depth:
            return False
        parts = urlsplit(url)
        if parts.scheme not in _ALLOWED_SCHEMES:
            return False
        if (parts.hostname or "").lower() != self.host:
            return False
        path = parts.path or "/"
        if not any(path.startswith(prefix) for prefix in self.prefixes):
            return False
        if self.include and not any(pattern.search(url) for pattern in self.include):
            return False
        if any(pattern.search(url) for pattern in self.exclude):
            return False
        return True


# --------------------------------------------------------------------------- run state


@dataclass(slots=True)
class _Counters:
    pages_fetched: int = 0
    pages_changed: int = 0
    pages_failed: int = 0
    documents_created: int = 0
    documents_updated: int = 0
    documents_deleted: int = 0

    def status(self, *, fatal: bool) -> str:
        if fatal:
            return "failed"
        if self.pages_failed == 0:
            return "success"
        if self.pages_fetched > 0 or self.documents_deleted > 0:
            return "partial"
        return "failed"


_NEXT_RUN_SQL = {
    "daily": "now() + interval '1 day'",
    "weekly": "now() + interval '7 days'",
    "manual": "'infinity'::timestamptz",
}


# --------------------------------------------------------------------------- database


async def _existing_document(source_url: str) -> asyncpg.Record | None:
    from .. import db

    return await db.fetchrow(
        """
        SELECT id, filepath, sha256, http_etag, http_last_modified, dept_id, web_source_id
          FROM documents
         WHERE source_url = $1 AND deleted_at IS NULL
        """,
        source_url,
    )


def _is_ours(existing: asyncpg.Record, source: Mapping[str, Any]) -> bool:
    """A crawl may only touch its own documents, or unclaimed ones in its department."""
    web_source_id = existing["web_source_id"]
    if web_source_id is not None:
        return int(web_source_id) == int(source["id"])
    return int(existing["dept_id"]) == int(source["dept_id"])


async def _touch_fetched(document_id: int) -> None:
    from .. import db

    await db.execute("UPDATE documents SET last_fetched_at = now() WHERE id = $1", document_id)


async def _soft_delete(document: asyncpg.Record) -> None:
    from .. import db

    document_id = int(document["id"])
    async with db.transaction() as conn:
        await conn.execute("DELETE FROM chunks WHERE document_id = $1", document_id)
        await conn.execute(
            """
            UPDATE documents
               SET status = 'deleted', deleted_at = now(), chunk_count = 0,
                   error_message = NULL, updated_at = now()
             WHERE id = $1
            """,
            document_id,
        )
    _trash_files(document["filepath"], document_id)


def _trash_files(filepath: str | None, document_id: int) -> None:
    if not filepath:
        return
    path = Path(str(filepath))
    storage.move_to_trash(path, document_id)
    if path.suffix.lower() == ".md":
        # the raw .html audit copy travels with it
        storage.move_to_trash(storage.sibling_path(path, "html"), document_id)


async def _upsert_document(
    *,
    existing: asyncpg.Record | None,
    source: Mapping[str, Any],
    source_url: str,
    title: str,
    filepath: Path,
    original_filename: str,
    mime_type: str,
    size_bytes: int,
    sha256: str,
    etag: str | None,
    last_modified: str | None,
) -> str:
    """Insert or update the ``documents`` row; returns ``'created'`` or ``'updated'``."""
    from .. import db

    if existing is None:
        await db.execute(
            """
            INSERT INTO documents (title, description, dept_id, uploader_id, original_filename,
                                   filepath, mime_type, size_bytes, sha256, status, origin,
                                   source_url, web_source_id, http_etag, http_last_modified,
                                   last_fetched_at, updated_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 'pending', 'web',
                    $10, $11, $12, $13, now(), now())
            """,
            title,
            source.get("description"),
            int(source["dept_id"]),
            int(source["created_by"]),
            original_filename,
            str(filepath),
            mime_type,
            size_bytes,
            sha256,
            source_url,
            int(source["id"]),
            etag,
            last_modified,
        )
        return "created"

    document_id = int(existing["id"])
    await db.execute(
        """
        UPDATE documents
           SET title = $2, description = $3, dept_id = $4, uploader_id = $5,
               original_filename = $6, filepath = $7, mime_type = $8, size_bytes = $9,
               sha256 = $10, status = 'pending', error_message = NULL, origin = 'web',
               web_source_id = $11, http_etag = $12, http_last_modified = $13,
               last_fetched_at = now(), updated_at = now(), ingested_at = NULL
         WHERE id = $1
        """,
        document_id,
        title,
        source.get("description"),
        int(source["dept_id"]),
        int(source["created_by"]),
        original_filename,
        str(filepath),
        mime_type,
        size_bytes,
        sha256,
        int(source["id"]),
        etag,
        last_modified,
    )
    old = existing["filepath"]
    if old and str(old) != str(filepath):
        _trash_files(str(old), document_id)
    return "updated"


async def _flush_counters(run_id: int, counters: _Counters) -> None:
    from .. import db

    await db.execute(
        """
        UPDATE web_source_runs
           SET pages_fetched = $2, pages_changed = $3, pages_failed = $4,
               documents_created = $5, documents_updated = $6, documents_deleted = $7
         WHERE id = $1
        """,
        run_id,
        counters.pages_fetched,
        counters.pages_changed,
        counters.pages_failed,
        counters.documents_created,
        counters.documents_updated,
        counters.documents_deleted,
    )


async def _finish_run(
    run_id: int,
    source_id: int,
    schedule: str,
    counters: _Counters,
    error: str | None,
    *,
    fatal: bool | None = None,
) -> str:
    """Close out a run. *error* is also used for non-fatal notes (a truncated crawl,
    a menu that could not be resolved), so callers say explicitly whether it was fatal
    instead of letting a mere note flip the run to ``failed``."""
    from .. import db

    status = counters.status(fatal=error is not None if fatal is None else fatal)
    await _flush_counters(run_id, counters)
    await db.execute(
        "UPDATE web_source_runs SET finished_at = now(), status = $2, error = $3 WHERE id = $1",
        run_id,
        status,
        error,
    )
    next_run = _NEXT_RUN_SQL.get(schedule, _NEXT_RUN_SQL["weekly"])
    await db.execute(
        f"""
        UPDATE web_sources
           SET last_run_at = now(), last_status = $2, last_error = $3,
               next_run_at = {next_run}, updated_at = now()
         WHERE id = $1
        """,
        source_id,
        status,
        error,
    )
    return status


async def abandon_run(source: Mapping[str, Any], run_id: int, message: str) -> None:
    """Close a run the worker could not carry out. ``run_web_source`` funnels its own
    failures into the run row, so this is only a backstop for unexpected exceptions."""
    await _finish_run(
        run_id,
        int(source["id"]),
        str(source.get("schedule") or "weekly"),
        _Counters(),
        message[:2000],
    )


# --------------------------------------------------------------------------- crawl


async def _fetch_text(client: httpx.AsyncClient, url: str) -> str | None:
    """Fetch *url* as text through the SSRF guard. ``None`` when it is not retrievable."""
    try:
        target = await validate_url_async(url)
    except UrlValidationError:
        return None
    try:
        fetched = await _fetch(client, target)
    except (ScrapeError, httpx.HTTPError, UrlValidationError) as exc:
        # UrlValidationError belongs here too: _fetch re-validates every redirect hop,
        # so a seed that 302s to a private address raises it from inside the fetch. It
        # is a ValueError, not a ScrapeError, and letting it escape turns a recoverable
        # discovery miss into a fatal run (worker) or an HTTP 500 (preview endpoint).
        log.info("discovery fetch failed for %s: %s", target, exc)
        return None
    if fetched.status >= 400 or not fetched.body:
        return None
    return _decode(fetched.body, fetched.raw_content_type)


async def resolve_seeds(
    client: httpx.AsyncClient,
    throttle: "_HostThrottle",
    source: Mapping[str, Any],
    seed: str,
) -> tuple[list[str], str | None]:
    """Expand a source into the list of URLs its crawl should start from.

    Returns ``(seeds, note)``; *note* is a human-readable remark stored on the run when
    discovery was partial, so a menu label that stops matching after a site redesign
    surfaces in the UI instead of silently degrading to a one-page crawl.

    ``page``/``site``
        The seed itself, plus any explicit ``seed_urls``.
    ``menu``
        Fetch the seed, find the navigation item named by ``menu_label`` and take every
        destination beneath it. This is the only way to express PTPTN's "Produk Kami",
        whose own anchor is ``href="#"``.
    ``sitemap``
        Walk ``robots.txt``'s ``Sitemap:`` directives and the usual conventional paths.
    """
    mode = str(source.get("mode") or "page")
    include = _compile(source.get("include_patterns"))
    exclude = _compile(source.get("exclude_patterns"))
    note: str | None = None

    seeds: list[str] = [seed]
    for extra in source.get("seed_urls") or ():
        try:
            resolved = await validate_url_async(str(extra))
        except UrlValidationError as exc:
            log.info("web source %s: extra seed %r rejected: %s", source["id"], extra, exc)
            continue
        if resolved not in seeds:
            seeds.append(resolved)

    discovered: list[str] = []
    if mode == "menu":
        label = str(source.get("menu_label") or "").strip()
        if not label:
            note = "menu mode needs a menu label; crawling the seed page only"
        else:
            await throttle.wait(urlsplit(seed).netloc.lower(), 0.0)
            html = await _fetch_text(client, seed)
            if not html:
                note = f"could not fetch {seed} to read its menu"
            else:
                item = discovery.find_menu(html, seed, label)
                if item is None:
                    available = ", ".join(
                        i.label for i in discovery.parse_menu(html, seed)[:12]
                    )
                    note = f"menu {label!r} not found on {seed} (menus present: {available})"
                else:
                    discovered = discovery.menu_urls(item)
                    log.info(
                        "web source %s: menu %r resolved to %d URL(s)",
                        source["id"],
                        item.label,
                        len(discovered),
                    )
    elif mode == "sitemap":
        robots = await _fetch_text(
            client, urljoin(seed, "/robots.txt")
        )
        discovered = await discovery.collect_sitemap_urls(
            lambda url: _fetch_text(client, url), seed, robots
        )
        if not discovered:
            note = "no sitemap found; crawling the seed page only"
        else:
            log.info(
                "web source %s: sitemap yielded %d URL(s)", source["id"], len(discovered)
            )

    # Discovered URLs are queued directly, bypassing _Frontier.accepts() — which is the
    # only place the same-host rule lives. A navigation menu or sitemap that links to a
    # third-party site would otherwise have the crawler fetch and store arbitrary public
    # pages under this source; validate_url only blocks private and loopback targets.
    host = (urlsplit(seed).hostname or "").lower()
    on_host = [u for u in discovered if (urlsplit(u).hostname or "").lower() == host]
    if len(on_host) != len(discovered):
        log.info(
            "web source %s: dropped %d off-host URL(s) from discovery",
            source["id"],
            len(discovered) - len(on_host),
        )
    discovered = on_host
    kept = discovery.filter_urls(discovered, include=include, exclude=exclude)
    if discovered and not kept:
        note = (
            f"discovery found {len(discovered)} URL(s) but the include/exclude "
            "patterns rejected all of them"
        )
    for url in kept:
        try:
            resolved = await validate_url_async(url)
        except UrlValidationError:
            continue
        if resolved not in seeds:
            seeds.append(resolved)

    # In menu mode the seed page only *carries* the navigation — it is not part of the
    # menu's content. Crawling PTPTN's home page alongside "Produk Kami" would file a
    # marketing splash ("Peluang Kejayaan Anda") next to the product pages and spend a
    # page of the budget doing it. Drop it, unless discovery failed and it is all we
    # have, or the menu itself links back to it.
    if mode == "menu" and kept and seed not in kept:
        seeds = [url for url in seeds if url != seed]

    return seeds, note


async def preview_source(source: Mapping[str, Any], *, sample_limit: int = 3) -> Any:
    """Resolve seeds and extract a few pages, writing nothing. Used by the preview API.

    Returns a ``schemas.WebSourcePreview``. Imported lazily so this module stays free of
    the schema layer for the worker's sake.
    """
    from .. import schemas

    seed = await validate_url_async(str(source["url"]))
    max_pages = max(1, int(source.get("max_pages") or 1))
    samples: list[schemas.WebSourceSample] = []
    menus: list[str] = []

    async with httpx.AsyncClient(
        follow_redirects=False,
        timeout=settings.web_timeout_s,
        headers={"User-Agent": settings.web_user_agent},
    ) as client:
        throttle = _HostThrottle(client, settings.web_user_agent)
        seeds, note = await resolve_seeds(client, throttle, source, seed)

        # When a menu label misses, the editor needs to know what labels *do* exist —
        # otherwise correcting the setting is guesswork.
        if str(source.get("mode") or "") == "menu":
            html = await _fetch_text(client, seed)
            if html:
                menus = [item.label for item in discovery.parse_menu(html, seed)]

        for url in seeds[:sample_limit]:
            allowed, robot_delay = await throttle.allowed(url)
            if not allowed:
                samples.append(
                    schemas.WebSourceSample(url=url, ok=False, error="robots.txt disallows this URL")
                )
                continue
            await throttle.wait(urlsplit(url).netloc.lower(), robot_delay)
            try:
                fetched = await _fetch(client, url)
            except (ScrapeError, httpx.HTTPError, UrlValidationError) as exc:
                samples.append(schemas.WebSourceSample(url=url, ok=False, error=str(exc)))
                continue
            if fetched.status >= 400:
                samples.append(
                    schemas.WebSourceSample(
                        url=url, ok=False, status=fetched.status, error=f"HTTP {fetched.status}"
                    )
                )
                continue
            if fetched.content_type not in _HTML_CONTENT_TYPES and not _looks_like_html(fetched.body):
                samples.append(
                    schemas.WebSourceSample(
                        url=url,
                        ok=True,
                        status=fetched.status,
                        title=_fallback_name(url, "bin"),
                        strategy="binary",
                        chars=len(fetched.body),
                        excerpt=f"Non-HTML document ({fetched.content_type or 'unknown type'}).",
                    )
                )
                continue
            page = extract.extract_page(
                _decode(fetched.body, fetched.raw_content_type),
                fetched.url,
                fallback_title=_fallback_name(url, "md"),
            )
            samples.append(
                schemas.WebSourceSample(
                    url=url,
                    ok=True,
                    status=fetched.status,
                    title=page.title,
                    strategy=page.strategy,
                    chars=page.chars,
                    qa_pairs=len(page.qa_pairs),
                    tables=page.tables,
                    linked_documents=len(page.documents),
                    excerpt=page.markdown[:1500],
                )
            )

    return schemas.WebSourcePreview(
        seed_count=len(seeds),
        seeds=seeds[:200],
        truncated=len(seeds) > max_pages,
        note=note,
        samples=samples,
        menus_found=menus,
    )


async def run_web_source(source: Mapping[str, Any], run_id: int) -> None:
    """Crawl one web source and leave changed pages as ``pending`` documents.

    Never raises: every failure lands in the run row so the UI can show it.
    """
    counters = _Counters()
    fatal: str | None = None
    notes: list[str] = []
    schedule = str(source.get("schedule") or "weekly")
    source_id = int(source["id"])
    max_pages = max(1, int(source.get("max_pages") or 1))

    try:
        seed = await validate_url_async(str(source["url"]))
    except UrlValidationError as exc:
        counters.pages_failed += 1
        await _finish_run(run_id, source_id, schedule, counters, f"seed URL rejected: {exc}")
        log.warning("web source %s: seed rejected: %s", source_id, exc)
        return

    follow_documents = bool(source.get("follow_documents", True))
    queue: deque[tuple[str, int]] = deque()
    seen: set[str] = set()
    visited = 0

    try:
        async with httpx.AsyncClient(
            # Redirects are validated hop by hop in _fetch; see the module docstring.
            follow_redirects=False,
            timeout=settings.web_timeout_s,
            headers={"User-Agent": settings.web_user_agent},
        ) as client:
            throttle = _HostThrottle(client, settings.web_user_agent)

            # Resolve the seed set before crawling: a 'menu' or 'sitemap' source names
            # a collection of pages, not one page. Discovery failures are recorded on
            # the run and the crawl falls back to the seed alone rather than aborting.
            seeds, discovery_note = await resolve_seeds(client, throttle, source, seed)
            if discovery_note:
                notes.append(discovery_note)
            frontier = _Frontier.build(seeds, source)
            for entry in seeds:
                if entry not in seen:
                    seen.add(entry)
                    queue.append((entry, 0))

            while queue and visited < max_pages:
                url, depth = queue.popleft()
                try:
                    target = await validate_url_async(url)
                except UrlValidationError as exc:
                    log.info("web source %s: skipping %s (%s)", source_id, url, exc)
                    continue

                allowed, robot_delay = await throttle.allowed(target)
                if not allowed:
                    log.info("web source %s: robots.txt disallows %s", source_id, target)
                    continue

                visited += 1
                await throttle.wait(urlsplit(target).netloc.lower(), robot_delay)
                try:
                    discovered = await _crawl_one(
                        client=client,
                        source=source,
                        url=target,
                        counters=counters,
                        follow_documents=follow_documents,
                    )
                except (ScrapeError, httpx.HTTPError, UrlValidationError) as exc:
                    counters.pages_failed += 1
                    discovered = []
                    log.warning("web source %s: %s failed: %s", source_id, target, exc)
                except (asyncpg.PostgresError, OSError) as exc:
                    counters.pages_failed += 1
                    discovered = []
                    log.warning("web source %s: %s not stored: %s", source_id, target, exc)
                await _flush_counters(run_id, counters)

                for link in discovered:
                    if link in seen or not frontier.accepts(link, depth + 1):
                        continue
                    seen.add(link)
                    queue.append((link, depth + 1))
    except Exception as exc:  # noqa: BLE001 - the run row is the only error channel
        fatal = f"{type(exc).__name__}: {exc}"
        log.exception("web source %s crawl aborted", source_id)

    if visited >= max_pages and queue:
        # Never let a truncated crawl look complete: the run row is the only place the
        # UI can learn that pages were left unvisited.
        notes.append(f"page limit {max_pages} reached, {len(queue)} URL(s) not visited")
    message = fatal or ("; ".join(notes) if notes else None)
    status = await _finish_run(run_id, source_id, schedule, counters, message, fatal=bool(fatal))
    log.info(
        "web source %s run %s %s: fetched=%d changed=%d failed=%d created=%d updated=%d deleted=%d",
        source_id,
        run_id,
        status,
        counters.pages_fetched,
        counters.pages_changed,
        counters.pages_failed,
        counters.documents_created,
        counters.documents_updated,
        counters.documents_deleted,
    )


async def _crawl_one(
    *,
    client: httpx.AsyncClient,
    source: Mapping[str, Any],
    url: str,
    counters: _Counters,
    follow_documents: bool,
) -> list[str]:
    """Fetch and store one URL. Returns the links found on it (empty for non-HTML)."""
    existing = await _existing_document(url)
    if existing is not None and not _is_ours(existing, source):
        counters.pages_failed += 1
        log.warning(
            "web source %s: %s already belongs to document %s (web_source_id=%s); skipping",
            source["id"],
            url,
            existing["id"],
            existing["web_source_id"],
        )
        return []

    conditional: dict[str, str] = {}
    if existing is not None:
        if existing["http_etag"]:
            conditional["If-None-Match"] = str(existing["http_etag"])
        if existing["http_last_modified"]:
            conditional["If-Modified-Since"] = str(existing["http_last_modified"])

    fetched = await _fetch(client, url, conditional=conditional)

    if fetched.status == 304:
        counters.pages_fetched += 1
        if existing is None:
            return []
        await _touch_fetched(int(existing["id"]))
        return _cached_links(existing, url)

    if fetched.status in (404, 410):
        if existing is not None:
            await _soft_delete(existing)
            counters.documents_deleted += 1
            log.info("web source %s: %s is gone, document soft-deleted", source["id"], url)
        else:
            counters.pages_failed += 1
        return []

    if fetched.status >= 400:
        counters.pages_failed += 1
        log.info("web source %s: %s returned HTTP %s", source["id"], url, fetched.status)
        return []

    counters.pages_fetched += 1
    digest = storage.sha256_bytes(fetched.body)
    content_type = fetched.content_type
    unchanged = existing is not None and str(existing["sha256"]) == digest

    if content_type in _HTML_CONTENT_TYPES or (not content_type and _looks_like_html(fetched.body)):
        html = _decode(fetched.body, fetched.raw_content_type)
        # One parse serves both purposes: link discovery and content extraction.
        page = extract.extract_page(html, fetched.url, fallback_title=_fallback_name(url, "md"))
        links = _normalize_links(page.links)
        if unchanged:
            await _touch_fetched(int(existing["id"]))  # type: ignore[index]
            return links
        await _store_html_page(
            source=source,
            url=url,
            page=page,
            html=html,
            raw=fetched.body,
            digest=digest,
            fetched=fetched,
            existing=existing,
            counters=counters,
        )
        return links

    extension = formats.WEB_DOCUMENT_CONTENT_TYPES.get(content_type)
    if extension is None:
        log.info("web source %s: skipping %s (content type %r)", source["id"], url, content_type)
        return []
    if not follow_documents:
        log.info("web source %s: follow_documents is off, skipping %s", source["id"], url)
        return []
    if unchanged:
        await _touch_fetched(int(existing["id"]))  # type: ignore[index]
        return []
    await _store_binary_document(
        source=source,
        url=url,
        extension=extension,
        raw=fetched.body,
        digest=digest,
        fetched=fetched,
        existing=existing,
        counters=counters,
    )
    return []


def _looks_like_html(body: bytes) -> bool:
    head = body[:512].lstrip().lower()
    return head.startswith(b"<!doctype html") or head.startswith(b"<html")


def _cached_links(existing: asyncpg.Record, url: str) -> list[str]:
    """Links from the stored raw ``.html`` audit copy, so a 304 seed still crawls its site."""
    filepath = existing["filepath"]
    if not filepath:
        return []
    path = Path(str(filepath))
    raw = path if path.suffix.lower() == ".html" else storage.sibling_path(path, "html")
    try:
        html = raw.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return _links(html, url)


def _fallback_name(url: str, extension: str) -> str:
    parts = urlsplit(url)
    base = Path(parts.path or "").name
    cleaned = storage.safe_filename(base or (parts.hostname or "page"), default="page")
    stem = Path(cleaned).stem or "page"
    return f"{stem}.{extension.lstrip('.')}"


async def _store_html_page(
    *,
    source: Mapping[str, Any],
    url: str,
    page: extract.Extracted,
    html: str,
    raw: bytes,
    digest: str,
    fetched: _Fetched,
    existing: asyncpg.Record | None,
    counters: _Counters,
) -> None:
    markdown = page.markdown
    if markdown:
        # A provenance header so the first chunk carries the page's identity: a
        # citation for an FAQ answer is useless without the page it came from.
        markdown = extract.front_matter(page, url=url) + markdown

    md_path, _stem = storage.new_web_paths("md")
    html_path = storage.sibling_path(md_path, "html")
    html_path.write_bytes(raw)  # audit trail, and the link source for future 304s
    if markdown:
        md_path.write_text(markdown, encoding="utf-8")

    if len(markdown.strip()) >= _MIN_EXTRACT_CHARS:
        ingest_path, mime, extension = md_path, "text/markdown", "md"
    else:
        # Boilerplate stripping found nothing usable: hand the raw page to Docling's HTML
        # backend instead of ingesting a near-empty markdown file.
        log.info("web source %s: thin extraction on %s, ingesting raw HTML", source["id"], url)
        ingest_path, mime, extension = html_path, "text/html", "html"

    filename = _fallback_name(url, extension)
    log.info(
        "web source %s: %s extracted via %s (%d chars, %d Q&A, %d tables)",
        source["id"],
        url,
        page.strategy,
        page.chars,
        len(page.qa_pairs),
        page.tables,
    )
    action = await _upsert_document(
        existing=existing,
        source=source,
        source_url=url,
        title=page.title or filename,
        filepath=ingest_path,
        original_filename=filename,
        mime_type=mime,
        size_bytes=ingest_path.stat().st_size,
        sha256=digest,
        etag=fetched.etag,
        last_modified=fetched.last_modified,
    )
    _count_change(counters, action)


async def _store_binary_document(
    *,
    source: Mapping[str, Any],
    url: str,
    extension: str,
    raw: bytes,
    digest: str,
    fetched: _Fetched,
    existing: asyncpg.Record | None,
    counters: _Counters,
) -> None:
    path, _stem = storage.new_web_paths(extension)
    path.write_bytes(raw)
    filename = _fallback_name(url, extension)
    action = await _upsert_document(
        existing=existing,
        source=source,
        source_url=url,
        title=filename,
        filepath=path,
        original_filename=filename,
        mime_type=formats.mime_for(filename, fetched.content_type or "application/octet-stream"),
        size_bytes=len(raw),
        sha256=digest,
        etag=fetched.etag,
        last_modified=fetched.last_modified,
    )
    _count_change(counters, action)


def _count_change(counters: _Counters, action: str) -> None:
    counters.pages_changed += 1
    if action == "created":
        counters.documents_created += 1
    else:
        counters.documents_updated += 1
