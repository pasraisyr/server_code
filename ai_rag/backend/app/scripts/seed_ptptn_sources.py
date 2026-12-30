"""Register the www.ptptn.gov.my product pages as web sources.

The portal's "Produk Kami" menu is the canonical public description of every PTPTN
product — education loans, WPP, repayment channels, the SSPN savings range and the
FAQ — so it is the first thing the knowledge base should hold. Registering it by hand
means picking 22 URLs out of a dropdown and keeping them in sync when marketing moves
a page; ``mode='menu'`` does it in one row that re-resolves on every crawl.

The command is idempotent: ``web_sources`` is unique on ``(dept_id, url)``, so a rerun
updates the existing row's crawl settings instead of failing. It only registers the
sources — the worker picks them up on its normal schedule, or pass ``--run-now`` to
queue a run immediately.

Usage (from ``/opt/rag/backend``)::

    python -m app.scripts.seed_ptptn_sources --dept UMUM --created-by admin
    python -m app.scripts.seed_ptptn_sources --dept UMUM --created-by admin --dry-run
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from typing import Any

from .. import db

# One row, not one per page. /soalan-lazim/ is deliberately NOT registered separately:
# it already sits inside the Produk Kami menu, and documents.source_url is unique across
# the whole live table, so a second source pointing at it would make every crawl report
# a conflict for a page it had itself just stored.
#
# max_depth is 0 deliberately. The menu already names every page worth having; letting
# the crawler follow links from each one pulls in news posts and campaign microsites
# that dilute retrieval. Raise it only if a product page grows sub-pages the menu omits.
SOURCES: tuple[dict[str, Any], ...] = (
    {
        "url": "https://www.ptptn.gov.my/",
        "title": "PTPTN — Produk Kami",
        "description": (
            "Semua halaman produk di bawah menu Produk Kami: pinjaman pendidikan, WPP, "
            "bayaran balik, Simpan SSPN, myWaqafPTPTN dan soalan lazim."
        ),
        "mode": "menu",
        "menu_label": "Produk Kami",
        "max_depth": 0,
        "max_pages": 120,
        "include_patterns": [],
        # Language variants duplicate every page; the knowledge base is Malay-first and
        # a duplicate English copy competes with the Malay one for the same query.
        "exclude_patterns": [r"/en/", r"/\?lang=", r"/feed/?$", r"\.(jpe?g|png|gif|webp)$"],
        "follow_documents": True,
        "schedule": "weekly",
    },
)

_UPSERT = """
INSERT INTO web_sources
    (url, title, description, dept_id, mode, menu_label, seed_urls, max_depth, max_pages,
     include_patterns, exclude_patterns, follow_documents, schedule, created_by, next_run_at)
VALUES ($1, $2, $3, $4, $5, $6, '{}'::text[], $7, $8, $9::text[], $10::text[], $11, $12, $13, now())
ON CONFLICT (dept_id, url) DO UPDATE SET
    title            = EXCLUDED.title,
    description      = EXCLUDED.description,
    mode             = EXCLUDED.mode,
    menu_label       = EXCLUDED.menu_label,
    max_depth        = EXCLUDED.max_depth,
    max_pages        = EXCLUDED.max_pages,
    include_patterns = EXCLUDED.include_patterns,
    exclude_patterns = EXCLUDED.exclude_patterns,
    follow_documents = EXCLUDED.follow_documents,
    schedule         = EXCLUDED.schedule,
    is_enabled       = true,
    updated_at       = now()
RETURNING id, (xmax::text::bigint = 0) AS inserted
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.scripts.seed_ptptn_sources",
        description="Register the PTPTN portal product pages as crawlable web sources.",
    )
    parser.add_argument("--dept", default="UMUM", help="Department code to own the sources.")
    parser.add_argument(
        "--created-by", default="admin", help="Username recorded as the source owner."
    )
    parser.add_argument(
        "--run-now",
        action="store_true",
        help="Queue a crawl immediately instead of waiting for the schedule.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Resolve the menu and print the URLs that would be crawled; write nothing.",
    )
    return parser


async def _dry_run() -> int:
    """Resolve each source's seeds live, so an operator can eyeball the list first."""
    from ..services import scraper

    for spec in SOURCES:
        source = {"id": 0, **spec}
        try:
            preview = await scraper.preview_source(source, sample_limit=0)
        except Exception as exc:  # noqa: BLE001 - a dry run must report, not crash
            print(f"{spec['title']}: could not resolve ({type(exc).__name__}: {exc})")
            continue
        print(f"\n{spec['title']} — {preview.seed_count} URL(s)")
        if preview.note:
            print(f"  note: {preview.note}")
        for url in preview.seeds:
            print(f"  {url}")
    return 0


async def _seed(dept_code: str, username: str, run_now: bool) -> int:
    dept_id = await db.fetchval("SELECT id FROM departments WHERE code = $1", dept_code)
    if dept_id is None:
        print(f"No department with code {dept_code!r}.", file=sys.stderr)
        return 2
    user_id = await db.fetchval(
        "SELECT id FROM users WHERE username = ($1::text)::citext", username
    )
    if user_id is None:
        print(f"No user named {username!r}.", file=sys.stderr)
        return 2

    for spec in SOURCES:
        row = await db.fetchrow(
            _UPSERT,
            spec["url"],
            spec["title"],
            spec["description"],
            int(dept_id),
            spec["mode"],
            spec["menu_label"],
            spec["max_depth"],
            spec["max_pages"],
            spec["include_patterns"],
            spec["exclude_patterns"],
            spec["follow_documents"],
            spec["schedule"],
            int(user_id),
        )
        action = "created" if row["inserted"] else "updated"
        print(f"{action}: [{row['id']}] {spec['title']} ({spec['mode']})")
        if run_now:
            await db.execute(
                "UPDATE web_sources SET next_run_at = now() WHERE id = $1", int(row["id"])
            )
    if run_now:
        print("Queued for the next worker tick.")
    return 0


async def main_async(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    # A dry run only talks to the portal, so it stays usable from a laptop that has no
    # route to the database — which is exactly where you want to check a menu label.
    if args.dry_run:
        return await _dry_run()
    await db.create_pool()
    try:
        return await _seed(args.dept, args.created_by, args.run_now)
    finally:
        await db.close_pool()


def main(argv: list[str] | None = None) -> int:
    return asyncio.run(main_async(argv))


if __name__ == "__main__":
    raise SystemExit(main())
