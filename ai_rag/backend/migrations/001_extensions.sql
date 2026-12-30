-- 001_extensions.sql
--
-- Extensions required by the knowledge base. Applied first because every later
-- migration depends on a type or operator class introduced here:
--   vector     -- chunks.embedding / curated_answers.embedding + the HNSW opclass
--   pg_trgm    -- fuzzy title/question lookups in the library and curation UIs
--   unaccent   -- accent-insensitive comparison of Malay/English terms
--   citext     -- users.username / users.email are case-insensitive by type,
--                 so no application code has to remember to lower() them
--   btree_gin  -- lets a GIN index combine tsvector with a scalar dept_id key
--
-- All five ship with PostgreSQL 16 (vector from postgresql-16-pgvector).
-- CREATE EXTENSION IF NOT EXISTS keeps the file re-runnable.

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS unaccent;
CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS btree_gin;
