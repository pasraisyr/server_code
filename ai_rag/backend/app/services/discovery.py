"""Seed discovery: turn "the Produk Kami menu" into a concrete list of URLs to crawl.

The problem this solves
-----------------------
``_Frontier`` scopes a crawl to one directory prefix derived from the seed URL. That
model cannot express the thing users actually ask for. On www.ptptn.gov.my the
"PRODUK KAMI" menu is a pure dropdown — its own anchor is ``href="#"``, so there is no
page to seed from — and its 22 leaf pages are spread across eight unrelated prefixes::

    /pinjaman-pendidikan/        /bayaran-balik/           /mywaqafptptn/
    /wang-pendahuluan-pinjaman-wpp/  /saluran-bayaran-balik/   /soalan-lazim/
    /kalkulator-pinjaman/        /e-perkhidmatan-bayaran-balik/
    /e-perkhidmatan-pinjaman/    /simpan-sspn/...          /program-mencari-pekerjaan/
    /borang/

Seeding at ``/`` with ``mode='site'`` is the only way to reach them today, and that
crawls the entire portal — news, tenders, careers — exhausting ``max_pages`` long
before it reaches the product pages. So the crawl must start from a *set* of seeds.

Two discovery strategies produce that set:

``menu``
    Parse the site navigation, find the top-level item whose label matches, and walk
    its submenu — including the ``href="#"`` group headers, whose children are the
    real pages. This is what "scrape the Produk Kami menu" means literally.
``sitemap``
    Follow ``robots.txt``'s ``Sitemap:`` directive (or ``/sitemap_index.xml``),
    expanding nested sitemap indexes. PTPTN runs Yoast, which publishes one.

Both return plain URL lists; the caller validates every one through
``scraper.validate_url`` before fetching, exactly as it does for a seed.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree

log = logging.getLogger("rag.discovery")

_MAX_SITEMAP_DOCS = 25
_MAX_SITEMAP_URLS = 5000
# Menus repeat: Elementor renders desktop, tablet and mobile copies of the same nav.
# Scanning them all and de-duplicating is cheaper than guessing which one is canonical.
_NAV_SELECTORS = (
    "nav", ".elementor-nav-menu", ".menu", "[role=navigation]", "ul.sub-menu",
)


@dataclass(slots=True)
class MenuItem:
    """One resolved navigation entry."""

    label: str
    url: str | None
    depth: int
    children: list["MenuItem"] = field(default_factory=list)

    def walk(self) -> Iterable["MenuItem"]:
        yield self
        for child in self.children:
            yield from child.walk()


def _norm_label(text: str) -> str:
    """Case- and punctuation-insensitive label key. Menus are shouty and inconsistent."""
    return re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()


def _text(node: Any) -> str:
    return re.sub(r"\s+", " ", node.get_text(" ")).replace("​", "").strip()


def _is_placeholder(href: str | None) -> bool:
    """``href="#"`` marks a dropdown group header — a label, not a destination."""
    if not isinstance(href, str):
        return True
    stripped = href.strip()
    return not stripped or stripped == "#" or stripped.lower().startswith("javascript:")


def parse_menu(html: str, base_url: str) -> list[MenuItem]:
    """Every top-level navigation item on the page, with its submenu tree."""
    from bs4 import BeautifulSoup

    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception:  # noqa: BLE001 - lxml is optional
        soup = BeautifulSoup(html, "html.parser")

    roots: dict[str, MenuItem] = {}
    for selector in _NAV_SELECTORS:
        try:
            containers = soup.select(selector)
        except Exception:  # noqa: BLE001
            continue
        for container in containers:
            for li in container.find_all("li", recursive=True):
                # Only top-level items: an li nested in another li is a child, and is
                # picked up by _children() below.
                if li.find_parent("li") is not None:
                    continue
                item = _item(li, base_url, depth=0)
                if item is None:
                    continue
                key = _norm_label(item.label)
                existing = roots.get(key)
                # Keep the copy with the richest submenu — the mobile nav is often
                # rendered collapsed and empty.
                if existing is None or _count(item) > _count(existing):
                    roots[key] = item
    return list(roots.values())


def _count(item: MenuItem) -> int:
    return sum(1 for _ in item.walk())


def _item(li: Any, base_url: str, depth: int) -> MenuItem | None:
    anchor = li.find("a", recursive=True)
    if anchor is None:
        return None
    # An anchor belonging to a nested li is that child's, not this item's.
    if anchor.find_parent("li") is not li:
        return None
    label = _text(anchor)
    if not label:
        return None
    href = anchor.get("href")
    url = None if _is_placeholder(href) else urljoin(base_url, str(href).strip())
    return MenuItem(label=label, url=url, depth=depth, children=_children(li, base_url, depth + 1))


def _children(li: Any, base_url: str, depth: int) -> list[MenuItem]:
    if depth > 6:
        return []
    out: list[MenuItem] = []
    for sub in li.find_all("ul", recursive=False):
        for child_li in sub.find_all("li", recursive=False):
            child = _item(child_li, base_url, depth)
            if child is not None:
                out.append(child)
    return out


def find_menu(html: str, base_url: str, label: str) -> MenuItem | None:
    """The navigation item whose label matches *label*, matched loosely.

    Exact normalised match wins; otherwise the shortest label containing the query,
    so "produk" finds "PRODUK KAMI" and not "PRODUK KAMI DAN PERKHIDMATAN LAIN".
    """
    wanted = _norm_label(label)
    if not wanted:
        return None
    items = parse_menu(html, base_url)
    for item in items:
        if _norm_label(item.label) == wanted:
            return item
    partial = [i for i in items if wanted in _norm_label(i.label)]
    if partial:
        return min(partial, key=lambda i: len(i.label))
    # Fall back to searching submenus: the label may name a group, not a top-level tab.
    nested = [n for i in items for n in i.walk() if _norm_label(n.label) == wanted]
    if nested:
        return max(nested, key=_count)
    return None


def menu_urls(item: MenuItem) -> list[str]:
    """Every real destination under *item*, in menu order, de-duplicated.

    Fragments are stripped: ``/borang/#borang-pinjaman`` and ``/borang/#borang-simpanan``
    are two menu entries pointing at one page, and crawling it twice would create a
    duplicate-URL conflict against ``documents.source_url``.
    """
    out: list[str] = []
    seen: set[str] = set()
    for node in item.walk():
        if not node.url:
            continue
        clean = node.url.split("#", 1)[0]
        if clean and clean not in seen:
            seen.add(clean)
            out.append(clean)
    return out


# ------------------------------------------------------------------------- sitemaps


def sitemap_candidates(seed: str, robots_txt: str | None) -> list[str]:
    """Sitemap URLs to try: those declared in robots.txt first, then the conventions."""
    out: list[str] = []
    seen: set[str] = set()

    def add(url: str) -> None:
        if url and url not in seen:
            seen.add(url)
            out.append(url)

    for line in (robots_txt or "").splitlines():
        if line.lower().startswith("sitemap:"):
            add(line.split(":", 1)[1].strip())
    parts = urlsplit(seed)
    root = f"{parts.scheme}://{parts.netloc}"
    for path in ("/sitemap_index.xml", "/sitemap.xml", "/wp-sitemap.xml"):
        add(root + path)
    return out


# Yoast lists every uploaded image in the page sitemap. PTPTN's has 662 entries of
# which a large share are .jpeg/.png attachments — fetching them only to reject the
# content type would burn the crawl's page budget.
_MEDIA_RE = re.compile(
    r"\.(jpe?g|png|gif|webp|svg|ico|bmp|tiff?|mp4|webm|mp3|wav|avi|mov|zip|rar|css|js)(\?|$)",
    re.I,
)


def _is_media(url: str) -> bool:
    return bool(_MEDIA_RE.search(urlsplit(url).path))


def parse_sitemap(xml: str) -> tuple[list[str], list[str]]:
    """``(page_urls, nested_sitemap_urls)`` from one sitemap document.

    Falls back to a regex when the XML is malformed, which is common for sitemaps
    served with a stylesheet or a stray BOM.
    """
    pages: list[str] = []
    nested: list[str] = []
    try:
        root = ElementTree.fromstring(xml.strip())
    except ElementTree.ParseError:
        found = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml, re.I)
        is_index = "<sitemapindex" in xml[:2000].lower()
        return ([], found) if is_index else (found, [])
    tag = root.tag.rsplit("}", 1)[-1].lower()
    target = nested if tag == "sitemapindex" else pages
    # Only <loc> directly inside <url>/<sitemap>. Yoast nests an image sitemap extension
    # whose <image:loc> also ends in "loc" once the namespace is stripped, so a plain
    # name match harvests tracking pixels and CDN assets as if they were pages — and an
    # extensionless one slips past the media filter and eats the crawl's page budget.
    for parent in root:
        parent_name = parent.tag.rsplit("}", 1)[-1].lower()
        if parent_name not in {"url", "sitemap"}:
            continue
        for child in parent:
            if child.tag.rsplit("}", 1)[-1].lower() == "loc" and child.text:
                target.append(child.text.strip())
                break
    return pages, nested


async def collect_sitemap_urls(
    fetch_text: Any,
    seed: str,
    robots_txt: str | None,
    *,
    limit: int = _MAX_SITEMAP_URLS,
) -> list[str]:
    """Walk the sitemap graph from *seed*, returning page URLs.

    *fetch_text* is an ``async (url) -> str | None`` supplied by the caller, so this
    module never touches the network directly and every fetch stays behind the
    crawler's SSRF validation and host throttle.
    """
    queue = list(sitemap_candidates(seed, robots_txt))
    seen_docs: set[str] = set()
    pages: list[str] = []
    seen_pages: set[str] = set()
    while queue and len(seen_docs) < _MAX_SITEMAP_DOCS and len(pages) < limit:
        url = queue.pop(0)
        if url in seen_docs:
            continue
        seen_docs.add(url)
        try:
            xml = await fetch_text(url)
        except Exception as exc:  # noqa: BLE001 - a missing sitemap is not an error
            log.info("discovery: sitemap %s unavailable: %s", url, exc)
            continue
        if not xml:
            continue
        found, nested = parse_sitemap(xml)
        for page in found:
            clean = page.split("#", 1)[0]
            if clean and clean not in seen_pages and not _is_media(clean):
                seen_pages.add(clean)
                pages.append(clean)
                if len(pages) >= limit:
                    break
        queue.extend(n for n in nested if n not in seen_docs)
    return pages


def filter_urls(
    urls: Sequence[str],
    *,
    include: Sequence[re.Pattern[str]] = (),
    exclude: Sequence[re.Pattern[str]] = (),
) -> list[str]:
    """Apply the source's include/exclude regexes to a discovered URL list."""
    out: list[str] = []
    for url in urls:
        if include and not any(p.search(url) for p in include):
            continue
        if any(p.search(url) for p in exclude):
            continue
        out.append(url)
    return out
