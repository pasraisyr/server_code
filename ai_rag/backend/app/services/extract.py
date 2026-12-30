"""Structure-aware HTML → Markdown extraction for crawled pages.

Why this module exists
----------------------
``trafilatura`` alone loses most of what a PTPTN product page is actually *about*.
Measured against www.ptptn.gov.my on 2026-08-26:

===========================================  =========  ==============  ======
page                                          visible    trafilatura     kept
===========================================  =========  ==============  ======
/simpan-sspn/                                  4 340 ch          664 ch    15 %
/wang-pendahuluan-pinjaman-wpp/                8 497 ch        4 120 ch    48 %
/pinjaman-pendidikan/                         21 986 ch       15 854 ch    72 %
===========================================  =========  ==============  ======

Two failure modes explain the gap, and both are fatal for retrieval:

1. **Collapsed widgets lose their labels.** The site's FAQ ("Soalan Lazim") is an
   Elementor toggle: the *question* lives in ``.elementor-toggle-title`` and the
   *answer* in the sibling ``.elementor-tab-content``. Boilerplate removal treats the
   title row as navigation furniture and drops it, so the answer survives as an
   orphan paragraph. "Boleh tetapi pelajar perlu sertakan dokumen sokongan lain" is
   unretrievable when the question it answers is gone. ``/wang-pendahuluan-pinjaman-wpp/``
   has 13 such pairs; every question was being discarded.

2. **Tab panels read as navigation.** Elementor tabs/nested-accordions put each panel
   in a hidden div. Whole product sections vanish, which is the bulk of the 85 % loss
   on ``/simpan-sspn/``.

So: expand the disclosure widgets into flat ``### question`` + answer Markdown
*before* the generic extractor runs, hand trafilatura the rewritten tree, and keep
whichever of the two results carries more text. The FAQ block is appended either way,
because that is the part the generic path is structurally unable to keep.

The extractor is deliberately dependency-light (``bs4`` only, plus ``trafilatura``
for the generic path) and never raises: a bad page degrades to the old behaviour.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Iterable
from urllib.parse import urljoin, urlsplit

log = logging.getLogger("rag.extract")

# Containers that are chrome on every WordPress/Elementor page. Removed wholesale
# before any text is read, so they cannot pollute either extraction path.
_CHROME_SELECTORS = (
    "script", "style", "noscript", "template", "svg", "form", "iframe",
    "header", "footer", "nav", "aside",
    "[role=navigation]", "[role=banner]", "[role=contentinfo]", "[role=search]",
    ".elementor-nav-menu", ".elementor-menu-toggle", ".elementor-search-form",
    ".menu-item", ".breadcrumb", ".breadcrumbs", ".woocommerce-breadcrumb",
    ".skip-link", ".screen-reader-text", ".sr-only",
    ".cookie", ".cookie-notice", ".cookie-consent", "#cookie-law-info-bar",
    ".social-share", ".sharedaddy", ".addtoany_share_save_container",
    ".site-header", ".site-footer", ".widget_nav_menu", ".sub-menu",
    ".elementor-location-header", ".elementor-location-footer",
    ".back-to-top", ".scroll-to-top", ".goog-te-banner-frame",
    # TablePress emits a "#tablepress-N from cache" debug line into the markup.
    ".tablepress-table-description", ".dt-buttons", ".dataTables_info",
)

# Plugin debris that survives node removal because it is bare text, not an element.
_NOISE_LINES = re.compile(
    r"^\s*(#tablepress-\d+ from cache|Loading\.\.\.|Please wait\.\.\."
    r"|LinkedIn Pixel|Facebook Pixel|Google Tag Manager"
    r"|Skip to content|Muat Turun Sekarang|Dapatkan Info Terkini)\s*$",
    re.I | re.M,
)

# Disclosure widgets: (title selector, content selector or None to use the sibling).
# Ordered most-specific first; a node consumed by an earlier rule is not reused.
_DISCLOSURE_RULES = (
    # Elementor classic toggle / accordion — the PTPTN "Soalan Lazim" widget.
    (".elementor-toggle-item", ".elementor-toggle-title", ".elementor-tab-content"),
    # Elementor nested accordion (v3.15+).
    (".e-n-accordion-item", ".e-n-accordion-item-title", ".e-n-accordion-item-content"),
    # Essential Addons accordion/tabs, used on a few PTPTN product pages.
    (".eael-accordion-list", ".eael-accordion-header", ".eael-accordion-content"),
    # Bootstrap-style accordions.
    (".accordion-item", ".accordion-header", ".accordion-body"),
    # Native HTML disclosure.
    ("details", "summary", None),
)

# Elementor tab widgets: titles carry a data-tab index matched to a content pane.
_TAB_WIDGETS = (
    (".elementor-tabs", ".elementor-tab-title", ".elementor-tab-content", "data-tab"),
    (".eael-advance-tabs", ".eael-tab-nav-item", ".eael-tab-content-item", None),
    (".e-n-tabs", ".e-n-tab-title", ".e-n-tabs-content > *", None),
)

_BLOCK_TAGS = frozenset(
    {"p", "div", "section", "article", "li", "tr", "br", "h1", "h2", "h3", "h4", "h5", "h6"}
)
_WS_RE = re.compile(r"[ \t ​]+")
_BLANKS_RE = re.compile(r"\n{3,}")
# A leading "12." on an FAQ title is Elementor numbering, not part of the question,
# but it is worth keeping — it is how staff refer to the item in the source page.
_MIN_ANSWER_CHARS = 15
# The "| --- | --- |" separator row uniquely marks one rendered Markdown table.
_TABLE_SEP_RE = re.compile(r"^\|(?:\s*---\s*\|)+\s*$", re.M)


@dataclass(slots=True)
class QaPair:
    """One expanded disclosure widget: the label and the panel it reveals."""

    question: str
    answer: str
    section: str | None = None

    def as_markdown(self) -> str:
        return f"### {self.question}\n\n{self.answer}"


@dataclass(slots=True)
class Extracted:
    """Result of :func:`extract_page`."""

    markdown: str
    title: str | None = None
    description: str | None = None
    language: str | None = None
    qa_pairs: list[QaPair] = field(default_factory=list)
    tables: int = 0
    links: list[str] = field(default_factory=list)
    documents: list[str] = field(default_factory=list)
    strategy: str = "none"
    coverage: float = 0.0

    @property
    def chars(self) -> int:
        return len(self.markdown.strip())


# --------------------------------------------------------------------------- helpers


def _clean(text: str) -> str:
    return _WS_RE.sub(" ", text.replace("​", "")).strip()


def _tidy(markdown: str) -> str:
    markdown = _NOISE_LINES.sub("", markdown)
    lines = [line.rstrip() for line in markdown.replace("\r\n", "\n").split("\n")]
    out: list[str] = []
    for line in lines:
        # Collapse the runs of empty list items Elementor leaves behind.
        if line.strip() in {"-", "*", "|", "||"}:
            continue
        out.append(line)
    return _BLANKS_RE.sub("\n\n", "\n".join(out)).strip()


def _soup(html: str) -> Any:
    from bs4 import BeautifulSoup

    try:
        return BeautifulSoup(html, "lxml")
    except Exception:  # noqa: BLE001 - lxml is optional; html.parser always exists
        return BeautifulSoup(html, "html.parser")


def _drop_chrome(soup: Any) -> None:
    for selector in _CHROME_SELECTORS:
        try:
            for node in soup.select(selector):
                node.decompose()
        except Exception:  # noqa: BLE001 - a bad selector must not kill the crawl
            continue


def _visible_text(soup: Any) -> str:
    return _clean(soup.get_text(" "))


def _nearest_heading(node: Any) -> str | None:
    """The closest preceding h1-h4, used to label which section an FAQ belongs to."""
    current = node
    for _ in range(6):
        if current is None:
            return None
        for sibling in current.find_previous_siblings():
            name = getattr(sibling, "name", None)
            if name in {"h1", "h2", "h3", "h4"}:
                text = _clean(sibling.get_text(" "))
                if text:
                    return text[:200]
            heading = sibling.find(["h1", "h2", "h3", "h4"]) if hasattr(sibling, "find") else None
            if heading is not None:
                text = _clean(heading.get_text(" "))
                if text:
                    return text[:200]
        current = current.parent
    return None


# ------------------------------------------------------------------- block rendering


def _render_table(table: Any) -> str:
    """A Markdown table. Chunkers keep rows together, so fee/rate tables stay readable."""
    rows: list[list[str]] = []
    for tr in table.find_all("tr"):
        cells = [_clean(td.get_text(" ")) for td in tr.find_all(["th", "td"])]
        if any(cells):
            rows.append(cells)
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    rows = [row + [""] * (width - len(row)) for row in rows]
    header, body = rows[0], rows[1:]
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join(["---"] * width) + " |"]
    lines += ["| " + " | ".join(row) + " |" for row in body]
    return "\n".join(lines)


def _render(node: Any, base_url: str) -> str:
    """Flatten *node* to Markdown, preserving headings, lists, tables and link targets."""
    from bs4 import NavigableString, Tag

    parts: list[str] = []

    def emit(text: str) -> None:
        """Append inline text, keeping the space between adjacent inline elements.

        Elementor wraps individual words in ``<span>``s, so a naive concatenation
        produces "PengeluaransimpananSimpanSSPN" — one unsearchable token where the
        page shows four words.
        """
        if parts and parts[-1] and parts[-1][-1].isalnum() and text[:1].isalnum():
            parts.append(" ")
        parts.append(text)

    def walk(el: Any) -> None:
        if isinstance(el, NavigableString):
            text = _clean(str(el))
            if text:
                emit(text)
            return
        if not isinstance(el, Tag):
            return
        name = el.name
        if name in {"script", "style", "noscript"}:
            return
        if name == "table":
            rendered = _render_table(el)
            if rendered:
                parts.append("\n\n" + rendered + "\n\n")
            return
        if name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            text = _clean(el.get_text(" "))
            if text:
                level = min(int(name[1]) + 2, 6)
                parts.append(f"\n\n{'#' * level} {text}\n\n")
            return
        if name == "li":
            text = _clean(el.get_text(" "))
            if text:
                parts.append(f"\n- {text}")
            return
        if name == "a":
            text = _clean(el.get_text(" "))
            href = el.get("href")
            if text and isinstance(href, str) and href.strip() and not href.startswith("#"):
                target = urljoin(base_url, href.strip())
                # Inline the target so a citation keeps the download/apply link.
                emit(f"[{text}]({target})")
            elif text:
                emit(text)
            return
        if name == "br":
            parts.append("\n")
            return
        for child in el.children:
            walk(child)
        if name in _BLOCK_TAGS:
            parts.append("\n")

    walk(node)
    return _tidy("".join(parts))


# --------------------------------------------------------------- disclosure widgets


def _replace_with_qa(node: Any, question: str, answer: str) -> None:
    """Rewrite *node* in place as a heading plus its body.

    Injecting ``"\\n\\n### q\\n\\na\\n\\n"`` as a bare string does not survive: ``_render``
    runs every text node through ``_clean``, whose ``strip()`` eats the deliberate
    leading and trailing newlines. The heading then arrives glued to whatever preceded
    it — ``"...sebelum akordion.\\n### Apakah kadar"`` — which is not a heading at all to
    a Markdown chunker, and heading separation is the entire point of the expansion.

    Emitting real ``h1``/``p`` tags instead lets ``_render``'s own block handling insert
    the separators, so the result is correct regardless of what sits next to it.
    (``_render`` maps ``h1`` to ``###``, matching :meth:`QaPair.as_markdown`.)
    """
    from bs4 import BeautifulSoup

    factory = BeautifulSoup("", "html.parser")
    node.clear()
    heading = factory.new_tag("h1")
    heading.string = question
    node.append(heading)
    body = factory.new_tag("p")
    body.string = answer
    node.append(body)


def _expand_disclosures(soup: Any, base_url: str) -> list[QaPair]:
    """Pull every accordion/toggle into flat question+answer pairs, in page order.

    Each consumed widget is replaced in the tree by its flattened Markdown, so the
    generic extractor that runs afterwards sees the content as ordinary prose instead
    of as a collapsed navigation control.
    """
    pairs: list[QaPair] = []
    for item_sel, title_sel, content_sel in _DISCLOSURE_RULES:
        try:
            items = soup.select(item_sel)
        except Exception:  # noqa: BLE001
            continue
        for item in items:
            if item.find_parent(attrs={"data-rag-consumed": "1"}) is not None:
                continue
            title_node = item.select_one(title_sel) if title_sel else None
            if title_node is None:
                continue
            question = _clean(title_node.get_text(" "))
            if not question:
                continue
            if content_sel:
                content_nodes = [node for node in (item.select_one(content_sel),) if node]
            else:
                # <details> has no wrapper around its body: everything after <summary>
                # is the answer. Taking only the first sibling and then clearing the
                # element would silently destroy every later paragraph and table.
                content_nodes = list(title_node.find_next_siblings())
            if not content_nodes:
                continue
            answer = _tidy("\n\n".join(_render(node, base_url) for node in content_nodes))
            if len(answer) < _MIN_ANSWER_CHARS:
                continue
            pairs.append(QaPair(question=question[:500], answer=answer, section=_nearest_heading(item)))
            item["data-rag-consumed"] = "1"
            _replace_with_qa(item, question, answer)
    return pairs


def _expand_tabs(soup: Any, base_url: str) -> list[QaPair]:
    """Same treatment for tab widgets: every hidden pane becomes labelled prose."""
    pairs: list[QaPair] = []
    for widget_sel, title_sel, content_sel, index_attr in _TAB_WIDGETS:
        try:
            widgets = soup.select(widget_sel)
        except Exception:  # noqa: BLE001
            continue
        for widget in widgets:
            titles = [t for t in widget.select(title_sel) if t.find_parent(attrs={"data-rag-consumed": "1"}) is None]
            panes = [c for c in widget.select(content_sel) if c.find_parent(attrs={"data-rag-consumed": "1"}) is None]
            if not titles or not panes:
                continue
            by_index: dict[str, Any] = {}
            if index_attr:
                for pane in panes:
                    key = pane.get(index_attr)
                    if isinstance(key, str):
                        by_index[key] = pane
            section = _nearest_heading(widget)
            for position, title_node in enumerate(titles):
                label = _clean(title_node.get_text(" "))
                if not label:
                    continue
                pane = None
                if index_attr:
                    key = title_node.get(index_attr)
                    if isinstance(key, str):
                        pane = by_index.get(key)
                if pane is None and position < len(panes):
                    pane = panes[position]
                if pane is None:
                    continue
                answer = _render(pane, base_url)
                if len(answer) < _MIN_ANSWER_CHARS:
                    continue
                pairs.append(QaPair(question=label[:500], answer=answer, section=section))
                pane["data-rag-consumed"] = "1"
                _replace_with_qa(pane, label, answer)
    return pairs


def _dedupe(pairs: list[QaPair]) -> list[QaPair]:
    """Keep the first occurrence of each question, preferring the longest answer."""
    best: dict[str, QaPair] = {}
    order: list[str] = []
    for pair in pairs:
        key = re.sub(r"^\d+[.)]\s*", "", pair.question.casefold()).strip()
        current = best.get(key)
        if current is None:
            best[key] = pair
            order.append(key)
        elif len(pair.answer) > len(current.answer):
            best[key] = pair
    return [best[key] for key in order]


_MAIN_SELECTORS = (
    "main", "article", "[role=main]",
    ".elementor-location-single", ".elementor-location-archive",
    "#content", ".site-content", ".entry-content", "#primary",
)


def _main_container(body: Any) -> Any:
    """The candidate container holding the most text, not merely the first that matches.

    Elementor emits a ``<main>`` that wraps only part of the page — on
    ``/simpan-sspn/`` it holds 1 352 of the page's 1 819 content characters, so
    first-match-wins silently drops a quarter of the product copy. Picking by size
    also keeps the ``<body>`` fallback honest when no semantic container exists.
    """
    best, best_len = (body.body or body), 0
    if best is not None:
        best_len = len(_visible_text(best))
    for selector in _MAIN_SELECTORS:
        try:
            candidates = body.select(selector)
        except Exception:  # noqa: BLE001
            continue
        for node in candidates:
            size = len(_visible_text(node))
            # Prefer a tighter container only when it keeps nearly all the text:
            # that is the one that dropped the most chrome without losing content.
            if size >= best_len * 0.9 and size <= best_len:
                best, best_len = node, size
    return best


# --------------------------------------------------------------------------- metadata


def _meta(soup: Any, name: str, prop: bool = False) -> str | None:
    attr = "property" if prop else "name"
    node = soup.find("meta", attrs={attr: name})
    if node is None:
        return None
    content = node.get("content")
    if not isinstance(content, str):
        return None
    text = _clean(content)
    return text or None


# Site-wide title furniture. www.ptptn.gov.my has no <h1> at all — Elementor starts
# at h2 — and every og:title is prefixed "Portal Rasmi PTPTN - ", which would make
# every document in the knowledge base sort and read identically.
_TITLE_NOISE = (
    re.compile(r"^\s*portal\s+rasmi\s+ptptn\s*[-–|:]\s*", re.I),
    re.compile(r"\s*[|\-–]\s*ptptn.*$", re.I),
    re.compile(r"^\s*info\s+", re.I),
)


def _strip_title_noise(text: str) -> str:
    for pattern in _TITLE_NOISE:
        stripped = pattern.sub("", text).strip()
        if stripped:
            text = stripped
    return text


def _page_title(soup: Any, full: Any, fallback: str) -> str:
    """``h1`` → ``og:title`` → first ``h2`` → ``<title>``, each with site furniture removed.

    ``og:title`` outranks ``h2`` because this site has no ``h1`` and its first ``h2`` is
    often a widget label rather than the page name — on ``/mywaqafptptn/`` it is the
    donation counter's caption "JUMLAH SUMBANGAN", which would file the page in the
    knowledge base under a heading no one would ever search for.
    """
    h1 = soup.find("h1")
    if h1 is not None:
        text = _clean(h1.get_text(" "))
        if len(text) > 2:
            return text[:300]
    for candidate in (_meta(full, "og:title", prop=True), _meta(full, "twitter:title")):
        if candidate:
            cleaned = _strip_title_noise(candidate)
            if len(cleaned) > 2:
                return cleaned[:300]
    h2 = soup.find("h2")
    if h2 is not None:
        text = _clean(h2.get_text(" "))
        if len(text) > 2:
            return text[:300]
    if full.title and full.title.string:
        text = _clean(str(full.title.string))
        if text:
            return (_strip_title_noise(text) or text)[:300]
    return fallback[:300]


def _collect_links(full: Any, base_url: str) -> tuple[list[str], list[str]]:
    """(all links, linked binary documents). Fragments are dropped, order preserved."""
    links: list[str] = []
    documents: list[str] = []
    seen: set[str] = set()
    for anchor in full.find_all("a"):
        href = anchor.get("href")
        if not isinstance(href, str) or not href.strip():
            continue
        raw = href.strip()
        if raw.lower().startswith(("javascript:", "mailto:", "tel:", "data:", "#")):
            continue
        target = urljoin(base_url, raw)
        target = target.split("#", 1)[0]
        if not target or target in seen:
            continue
        seen.add(target)
        links.append(target)
        if re.search(r"\.(pdf|docx?|xlsx?|pptx?|csv)(\?|$)", urlsplit(target).path, re.I):
            documents.append(target)
    return links, documents


# ------------------------------------------------------------------------------ main


def extract_page(html: str, page_url: str, *, fallback_title: str = "") -> Extracted:
    """Extract readable Markdown from *html*, never raising.

    Runs two strategies and keeps the better one:

    ``structured``
        Chrome is stripped, disclosure and tab widgets are expanded into
        ``### label`` + body Markdown, and the remaining tree is flattened with
        tables and link targets preserved.
    ``trafilatura``
        The generic boilerplate remover, run on the *rewritten* tree so it also
        benefits from the widget expansion.

    Whichever yields more text wins, and any Q&A pairs are appended to the winner —
    they are precisely what the generic path cannot keep on its own.
    """
    try:
        full = _soup(html)
    except Exception as exc:  # noqa: BLE001 - malformed markup must not abort a crawl
        log.warning("extract: could not parse %s: %s", page_url, exc)
        return Extracted(markdown="", strategy="parse-failed")

    links, documents = _collect_links(full, page_url)
    description = _meta(full, "description") or _meta(full, "og:description", prop=True)
    html_tag = full.find("html")
    language = None
    if html_tag is not None and isinstance(html_tag.get("lang"), str):
        language = html_tag.get("lang")

    body = _soup(html)
    _drop_chrome(body)
    baseline = len(_visible_text(body))

    # Resolve the title BEFORE the widget expansion rewrites the tree. The expansion
    # injects an <h1> per question so _render emits a proper "### " block, and
    # _page_title would otherwise take the first FAQ question as the page's name —
    # filing /soalan-lazim/ under "MyDigital ID".
    title = _page_title(body, full, fallback_title)

    # Elementor renders tab titles twice — once for the desktop tab strip and once
    # for the mobile accordion — so the same Q&A arrives two or three times.
    qa_pairs = _dedupe(_expand_disclosures(body, page_url) + _expand_tabs(body, page_url))

    main = _main_container(body)
    structured = _render(main, page_url)

    generic = ""
    try:
        import trafilatura

        generic = (
            trafilatura.extract(
                str(body),
                output_format="markdown",
                include_tables=True,
                include_links=True,
                include_comments=False,
                favor_recall=True,
                url=page_url,
            )
            or ""
        )
    except Exception as exc:  # noqa: BLE001 - trafilatura raises assorted parser errors
        log.info("extract: trafilatura failed on %s: %s", page_url, exc)

    if len(structured) >= len(generic):
        markdown, strategy = structured, "structured"
    else:
        markdown, strategy = generic, "trafilatura"

    missing = [pair for pair in qa_pairs if pair.question not in markdown]
    if missing:
        markdown = _tidy(
            markdown + "\n\n## Soalan Lazim\n\n" + "\n\n".join(p.as_markdown() for p in missing)
        )

    markdown = _tidy(markdown)
    # Count tables in the *output*, not the DOM: a table inside an accordion has already
    # been consumed into its Q&A pair by then, so a DOM count reports zero.
    tables = len(_TABLE_SEP_RE.findall(markdown))
    return Extracted(
        markdown=markdown,
        title=title,
        description=description,
        language=language,
        qa_pairs=qa_pairs,
        tables=tables,
        links=links,
        documents=documents,
        strategy=strategy,
        coverage=(len(markdown) / baseline) if baseline else 0.0,
    )


def front_matter(extracted: Extracted, *, url: str, extra: Iterable[tuple[str, str]] = ()) -> str:
    """A short provenance header prepended to the stored Markdown.

    The chunker sees this as the document's opening text, so the page title and URL
    ride along with the first chunk and a citation can name the page it came from.
    """
    lines = [f"# {extracted.title or url}", "", f"Sumber: {url}"]
    if extracted.description:
        lines.append(f"Ringkasan: {extracted.description}")
    for key, value in extra:
        if value:
            lines.append(f"{key}: {value}")
    return "\n".join(lines) + "\n\n"
