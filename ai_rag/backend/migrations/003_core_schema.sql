-- 003_core_schema.sql
--
-- Core schema: departments, users, documents, chunks.
--
-- Apply with:  psql -v ON_ERROR_STOP=1 -v dim="$EMBED_DIM" -f 003_core_schema.sql
-- ":dim" is the only psql variable used, and only where a pgvector column is
-- declared. It must match EMBED_DIM for the whole life of the deployment: the
-- vector typmod is fixed at DDL time, so changing the embedding model to one
-- with a different dimension means re-embedding, not editing this file.
--
-- Two design points that are easy to misread:
--
--  * chunks.dept_id duplicates documents.dept_id on purpose. Every retrieval
--    query filters "dept_id = ANY($n::int[])" on chunks alone, so department
--    scoping costs no join and cannot be forgotten in a WHERE clause; the
--    ingestion worker copies the parent's value and document moves rewrite it.
--
--  * chunks.tsv indexes the same text twice, through 'english' and through
--    'malay'. english stems English and mangles Malay; malay does the reverse.
--    OR-ing both vectors is what gives the lexical half of hybrid search recall
--    in either language. This is a STORED generated column, so the 'malay'
--    configuration from 002 must exist before this file runs.
--
-- The web columns on documents come from Step 10.2: a scraped page is an
-- ordinary document, which is what lets crawled content inherit chunking,
-- embedding, hybrid search, department scoping, citations and deletion with no
-- separate code path. The web_source_id foreign key is NOT declared here --
-- web_sources does not exist yet -- 006 adds it with ALTER TABLE.

CREATE TABLE IF NOT EXISTS departments (
  id        serial PRIMARY KEY,
  code      text UNIQUE NOT NULL,
  name      text NOT NULL,
  is_active boolean NOT NULL DEFAULT true);

CREATE TABLE IF NOT EXISTS users (
  id            bigserial PRIMARY KEY,
  username      citext UNIQUE NOT NULL,
  full_name     text NOT NULL,
  email         citext,
  password_hash text NOT NULL,
  role          text NOT NULL CHECK (role IN ('viewer','editor','admin')),
  is_active     boolean NOT NULL DEFAULT true,
  created_at    timestamptz NOT NULL DEFAULT now(),
  last_login_at timestamptz);

CREATE TABLE IF NOT EXISTS user_departments (
  user_id bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  dept_id int    NOT NULL REFERENCES departments(id) ON DELETE RESTRICT,
  PRIMARY KEY (user_id, dept_id));

CREATE TABLE IF NOT EXISTS documents (
  id                bigserial PRIMARY KEY,
  title             text NOT NULL,
  description       text,
  dept_id           int    NOT NULL REFERENCES departments(id),
  uploader_id       bigint NOT NULL REFERENCES users(id),
  upload_datetime   timestamptz NOT NULL DEFAULT now(),
  original_filename text NOT NULL,
  filepath          text NOT NULL,
  mime_type         text NOT NULL,
  size_bytes        bigint NOT NULL,
  sha256            char(64) NOT NULL,
  page_count        int,
  status            text NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending','processing','ready','failed','deleted')),
  error_message     text,
  chunk_count       int NOT NULL DEFAULT 0,
  ingested_at       timestamptz,
  updated_at        timestamptz NOT NULL DEFAULT now(),
  deleted_at        timestamptz,
  deleted_by        bigint REFERENCES users(id),
  -- Step 10.2: scraped pages are ordinary documents.
  origin            text NOT NULL DEFAULT 'upload' CHECK (origin IN ('upload','web')),
  source_url        text,
  web_source_id     bigint,
  http_etag         text,
  http_last_modified text,
  last_fetched_at   timestamptz);

-- Deduplication and re-crawl identity are scoped to live rows only, so a
-- soft-deleted document never blocks re-uploading or re-fetching the same file.
CREATE UNIQUE INDEX IF NOT EXISTS documents_sha256_live_uk
  ON documents (sha256) WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS documents_dept_status_idx
  ON documents (dept_id, status);
CREATE UNIQUE INDEX IF NOT EXISTS documents_source_url_live_uk
  ON documents (source_url) WHERE source_url IS NOT NULL AND deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS chunks (
  id           bigserial PRIMARY KEY,
  document_id  bigint NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  dept_id      int    NOT NULL,
  ord          int    NOT NULL,
  text         text   NOT NULL,
  heading_path text,
  page_no      int,
  token_count  int,
  embedding    vector(:dim) NOT NULL,
  tsv tsvector GENERATED ALWAYS AS (
        to_tsvector('english', coalesce(heading_path,'') || ' ' || text) ||
        to_tsvector('malay',   coalesce(heading_path,'') || ' ' || text)) STORED,
  UNIQUE (document_id, ord));

CREATE INDEX IF NOT EXISTS chunks_tsv_gin  ON chunks USING gin (tsv);
CREATE INDEX IF NOT EXISTS chunks_hnsw     ON chunks USING hnsw (embedding vector_cosine_ops)
                                             WITH (m = 16, ef_construction = 64);
CREATE INDEX IF NOT EXISTS chunks_dept_idx ON chunks (dept_id);
