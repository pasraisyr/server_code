-- 006_web_sources.sql
--
-- Registered web sources and their crawl history.
--
-- A web source is only a fetch instruction: the pages it produces are inserted
-- into documents with origin='web', so they go through the same chunking,
-- embedding, hybrid search, department scoping, citation and deletion code as an
-- uploaded file. That is why the crawl columns live here and not on documents.
--
-- Ordering: documents.web_source_id is declared in 003 as a plain bigint,
-- because web_sources does not exist at that point. The foreign key is added at
-- the bottom of this file, guarded on pg_constraint so the file stays
-- re-runnable (ALTER TABLE ADD CONSTRAINT has no IF NOT EXISTS form).
--
-- UNIQUE (dept_id, url) rather than UNIQUE (url): two departments may legitimately
-- track the same public page, and each gets its own department-scoped documents.

CREATE TABLE IF NOT EXISTS web_sources (
  id bigserial PRIMARY KEY,
  url text NOT NULL,
  title text NOT NULL,
  description text,
  dept_id int NOT NULL REFERENCES departments(id),
  mode text NOT NULL DEFAULT 'page' CHECK (mode IN ('page','site')),
  max_depth int NOT NULL DEFAULT 2  CHECK (max_depth BETWEEN 0 AND 5),
  max_pages int NOT NULL DEFAULT 50 CHECK (max_pages BETWEEN 1 AND 500),
  include_patterns text[] NOT NULL DEFAULT '{}',   -- regexes; empty = allow all under the seed path
  exclude_patterns text[] NOT NULL DEFAULT '{}',
  follow_documents boolean NOT NULL DEFAULT true,  -- also ingest linked pdf/docx/xlsx/pptx
  schedule text NOT NULL DEFAULT 'weekly' CHECK (schedule IN ('manual','daily','weekly')),
  is_enabled boolean NOT NULL DEFAULT true,
  created_by bigint NOT NULL REFERENCES users(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  last_run_at timestamptz, next_run_at timestamptz NOT NULL DEFAULT now(),
  last_status text, last_error text,
  UNIQUE (dept_id, url));

CREATE TABLE IF NOT EXISTS web_source_runs (
  id bigserial PRIMARY KEY,
  web_source_id bigint NOT NULL REFERENCES web_sources(id) ON DELETE CASCADE,
  started_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz,
  status text NOT NULL DEFAULT 'running'
         CHECK (status IN ('running','success','partial','failed')),
  pages_fetched int NOT NULL DEFAULT 0, pages_changed int NOT NULL DEFAULT 0,
  pages_failed  int NOT NULL DEFAULT 0, documents_created int NOT NULL DEFAULT 0,
  documents_updated int NOT NULL DEFAULT 0, documents_deleted int NOT NULL DEFAULT 0,
  error text);

CREATE INDEX IF NOT EXISTS web_source_runs_src_idx ON web_source_runs (web_source_id, started_at DESC);

-- ON DELETE SET NULL, not CASCADE: deleting a source must not silently destroy
-- the documents it produced. The API decides that, via purge_documents, using
-- the same soft-delete path as a manual document delete.
DO $web_source_fk$
BEGIN
    IF NOT EXISTS (SELECT 1
                     FROM pg_constraint
                    WHERE conname = 'documents_web_source_fk'
                      AND conrelid = 'documents'::regclass) THEN
        ALTER TABLE documents
            ADD CONSTRAINT documents_web_source_fk
            FOREIGN KEY (web_source_id) REFERENCES web_sources(id) ON DELETE SET NULL;
    END IF;
END
$web_source_fk$;
