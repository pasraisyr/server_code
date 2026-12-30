-- 007_web_source_discovery.sql
--
-- Seed discovery for web sources: 'menu' and 'sitemap' crawl modes.
--
-- Why: modes 'page' and 'site' both derive their scope from a single seed URL, and
-- neither can express "the pages under the Produk Kami menu" on www.ptptn.gov.my.
-- That menu's own anchor is href="#" — there is no page to seed from — and its 22
-- leaf pages live under eight unrelated path prefixes (/pinjaman-pendidikan/,
-- /simpan-sspn/, /borang/, /bayaran-balik/, /mywaqafptptn/, ...). The only way to
-- reach them today is mode='site' seeded at /, which crawls the entire portal and
-- spends max_pages on news and tender pages before it gets to the products.
--
-- 'menu'    seed is the page carrying the navigation; menu_label names the item.
-- 'sitemap' seed's host is asked for robots.txt Sitemap: directives (PTPTN runs
--           Yoast and publishes /sitemap_index.xml).
-- seed_urls extra starting points for any mode, so a hand-picked set of pages can
--           be crawled as one source without inventing a menu for them.
--
-- The CHECK constraint is dropped and recreated rather than altered: Postgres has no
-- ALTER ... MODIFY CHECK, and the guard keeps the file re-runnable.

ALTER TABLE web_sources
    ADD COLUMN IF NOT EXISTS menu_label text,
    ADD COLUMN IF NOT EXISTS seed_urls  text[] NOT NULL DEFAULT '{}';

ALTER TABLE web_sources DROP CONSTRAINT IF EXISTS web_sources_mode_check;
ALTER TABLE web_sources
    ADD CONSTRAINT web_sources_mode_check
    CHECK (mode IN ('page', 'site', 'menu', 'sitemap'));

-- A menu crawl without a label silently degrades to a one-page crawl, which looks
-- like a success and is the hardest kind of failure to notice. Reject it at write time.
ALTER TABLE web_sources DROP CONSTRAINT IF EXISTS web_sources_menu_label_check;
ALTER TABLE web_sources
    ADD CONSTRAINT web_sources_menu_label_check
    CHECK (mode <> 'menu' OR (menu_label IS NOT NULL AND length(btrim(menu_label)) > 0));

-- A menu or sitemap source fans out to far more pages than a single-page one; the
-- old default of 50 truncates PTPTN's Produk Kami tree once linked forms and PDFs
-- are followed. Raise the ceiling, leaving the default alone for existing rows.
ALTER TABLE web_sources DROP CONSTRAINT IF EXISTS web_sources_max_pages_check;
ALTER TABLE web_sources
    ADD CONSTRAINT web_sources_max_pages_check
    CHECK (max_pages BETWEEN 1 AND 2000);

COMMENT ON COLUMN web_sources.menu_label IS
    'For mode=menu: the navigation item to expand, matched case- and punctuation-insensitively (e.g. "Produk Kami").';
COMMENT ON COLUMN web_sources.seed_urls IS
    'Extra crawl starting points, appended to the seed url for every mode.';
