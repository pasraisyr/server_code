-- 004_feedback_schema.sql
--
-- Query log, feedback, learned chunk statistics, curated answers and the query
-- expansion cache.
--
-- Apply with:  psql -v ON_ERROR_STOP=1 -v dim="$EMBED_DIM" -f 004_feedback_schema.sql
--
-- The non-obvious part is chunk_stats. It is a cache of human judgement that
-- ranking reads on every search, and it is maintained entirely in the database
-- by the two triggers at the bottom of this file, from two different sources:
--
--   * chunk_feedback -- an explicit "this passage was (ir)relevant" verdict;
--   * answer_feedback -- a rating of a whole answer, which is credited to every
--     chunk that answer cited (correct -> positive, wrong -> negative,
--     partial -> nothing, because a partly right answer says nothing reliable
--     about any individual passage).
--
-- Every vote is weighted by the rater's role, CASE role WHEN 'viewer' THEN 1
-- ELSE 2 END, so a correction by an editor or admin moves ranking twice as fast
-- as an end-user vote.
--
-- The triggers RECOUNT from scratch rather than increment. That is deliberate:
-- an increment would drift on DELETE, on a verdict flipped from relevant to
-- irrelevant, and on a rating changed from correct to partial. A full recount of
-- one chunk touches a handful of rows, and it makes the cache a pure function of
-- the feedback tables -- so it can also be rebuilt for the whole corpus by
-- calling recompute_chunk_stats() over the chunk ids.

CREATE TABLE IF NOT EXISTS query_log (
  id         bigserial PRIMARY KEY,
  user_id    bigint NOT NULL REFERENCES users(id),
  asked_at   timestamptz NOT NULL DEFAULT now(),
  question   text NOT NULL,
  dept_ids   int[] NOT NULL,
  model      text NOT NULL,
  expanded   jsonb,                -- {"ms": "...", "en": "..."} or null
  answer_md  text,
  citations  jsonb,                -- [{"n":1,"chunk_id":..,"document_id":..,"title":..,"page_no":..}]
  retrieved  jsonb,                -- [{"chunk_id":..,"vec_rank":..,"fts_rank":..,"score":..}]
  curated_answer_id bigint,        -- set when a verified answer was served
  latency_ms int,
  error      text);

CREATE INDEX IF NOT EXISTS query_log_user_time_idx ON query_log (user_id, asked_at DESC);

CREATE TABLE IF NOT EXISTS answer_feedback (
  id         bigserial PRIMARY KEY,
  query_id   bigint NOT NULL REFERENCES query_log(id) ON DELETE CASCADE,
  user_id    bigint NOT NULL REFERENCES users(id),
  rating     text NOT NULL CHECK (rating IN ('correct','partial','wrong')),
  comment    text,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (query_id, user_id));

CREATE TABLE IF NOT EXISTS chunk_feedback (
  query_id   bigint NOT NULL REFERENCES query_log(id) ON DELETE CASCADE,
  chunk_id   bigint NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
  user_id    bigint NOT NULL REFERENCES users(id),
  verdict    text NOT NULL CHECK (verdict IN ('relevant','irrelevant')),
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (query_id, chunk_id, user_id));

CREATE TABLE IF NOT EXISTS chunk_stats (
  chunk_id   bigint PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE,
  pos_votes  int NOT NULL DEFAULT 0,
  neg_votes  int NOT NULL DEFAULT 0,
  updated_at timestamptz NOT NULL DEFAULT now());

CREATE TABLE IF NOT EXISTS curated_answers (
  id          bigserial PRIMARY KEY,
  question    text NOT NULL,
  answer_md   text NOT NULL,
  dept_id     int NOT NULL REFERENCES departments(id),
  source_document_ids bigint[] NOT NULL DEFAULT '{}',
  origin_query_id bigint REFERENCES query_log(id),
  source      text NOT NULL DEFAULT 'manual' CHECK (source IN ('manual','import')),
  ext_ref     text,
  in_eval     boolean NOT NULL DEFAULT true,
  created_by  bigint NOT NULL REFERENCES users(id),
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now(),
  is_active   boolean NOT NULL DEFAULT true,
  embedding   vector(:dim) NOT NULL,
  question_norm text GENERATED ALWAYS AS
        (lower(btrim(regexp_replace(question, '\s+', ' ', 'g')))) STORED,
  tsv tsvector GENERATED ALWAYS AS (
        to_tsvector('english', question || ' ' || answer_md) ||
        to_tsvector('malay',   question || ' ' || answer_md)) STORED);

CREATE INDEX IF NOT EXISTS curated_hnsw ON curated_answers USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS curated_tsv_gin ON curated_answers USING gin (tsv);
CREATE INDEX IF NOT EXISTS curated_dept_idx ON curated_answers (dept_id) WHERE is_active;
CREATE UNIQUE INDEX IF NOT EXISTS curated_question_dept_uk
  ON curated_answers (dept_id, question_norm) WHERE is_active;

CREATE TABLE IF NOT EXISTS query_expansion_cache (
  question_sha256 char(64) PRIMARY KEY,
  ms text NOT NULL, en text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now());


-- ---------------------------------------------------------------------------
-- chunk_stats maintenance
-- ---------------------------------------------------------------------------

-- Full recount of one chunk's vote totals from both feedback tables.
--
-- The early return matters: deleting a document cascades chunks -> chunk_feedback,
-- which fires the delete trigger below for chunks that no longer exist. Without
-- the guard the recount would try to insert a chunk_stats row for a vanished
-- chunk and break document deletion with a foreign key violation.
--
-- Citations are matched as text (elem->>'chunk_id' against the id rendered as
-- text) so a malformed or string-typed citation entry is simply not counted
-- instead of aborting the caller's transaction with a cast error.
CREATE OR REPLACE FUNCTION recompute_chunk_stats(p_chunk_id bigint)
RETURNS void
LANGUAGE plpgsql
AS $$
DECLARE
    v_pos integer;
    v_neg integer;
BEGIN
    IF p_chunk_id IS NULL THEN
        RETURN;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM chunks WHERE id = p_chunk_id) THEN
        RETURN;
    END IF;

    SELECT (coalesce(direct.pos, 0) + coalesce(answer.pos, 0))::int,
           (coalesce(direct.neg, 0) + coalesce(answer.neg, 0))::int
      INTO v_pos, v_neg
      FROM (SELECT sum(CASE WHEN cf.verdict = 'relevant'
                            THEN CASE u.role WHEN 'viewer' THEN 1 ELSE 2 END END) AS pos,
                   sum(CASE WHEN cf.verdict = 'irrelevant'
                            THEN CASE u.role WHEN 'viewer' THEN 1 ELSE 2 END END) AS neg
              FROM chunk_feedback cf
              JOIN users u ON u.id = cf.user_id
             WHERE cf.chunk_id = p_chunk_id) AS direct,
           (SELECT sum(CASE WHEN af.rating = 'correct'
                            THEN CASE u.role WHEN 'viewer' THEN 1 ELSE 2 END END) AS pos,
                   sum(CASE WHEN af.rating = 'wrong'
                            THEN CASE u.role WHEN 'viewer' THEN 1 ELSE 2 END END) AS neg
              FROM answer_feedback af
              JOIN users u ON u.id = af.user_id
              JOIN query_log ql ON ql.id = af.query_id
             WHERE af.rating IN ('correct','wrong')
               AND jsonb_typeof(ql.citations) = 'array'
               AND EXISTS (SELECT 1
                             FROM jsonb_array_elements(ql.citations) AS elem
                            WHERE elem ->> 'chunk_id' = p_chunk_id::text)) AS answer;

    INSERT INTO chunk_stats (chunk_id, pos_votes, neg_votes, updated_at)
    VALUES (p_chunk_id, v_pos, v_neg, now())
    ON CONFLICT (chunk_id) DO UPDATE
       SET pos_votes  = EXCLUDED.pos_votes,
           neg_votes  = EXCLUDED.neg_votes,
           updated_at = EXCLUDED.updated_at;
END
$$;

-- A per-passage verdict only ever affects its own chunk. UPDATE is handled as a
-- move: both the old and the new chunk are recounted.
CREATE OR REPLACE FUNCTION chunk_feedback_stats_trigger()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF TG_OP IN ('UPDATE','DELETE') THEN
        PERFORM recompute_chunk_stats(OLD.chunk_id);
    END IF;

    IF TG_OP = 'INSERT'
       OR (TG_OP = 'UPDATE' AND NEW.chunk_id IS DISTINCT FROM OLD.chunk_id) THEN
        PERFORM recompute_chunk_stats(NEW.chunk_id);
    END IF;

    RETURN NULL;
END
$$;

-- An answer rating is credited to every chunk the answer cited. The recount is
-- run for all cited chunks on every INSERT and UPDATE regardless of the rating,
-- because a rating changed to 'partial' must withdraw the vote it replaces.
CREATE OR REPLACE FUNCTION answer_feedback_stats_trigger()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    v_chunk_id bigint;
BEGIN
    FOR v_chunk_id IN
        SELECT DISTINCT (elem ->> 'chunk_id')::bigint
          FROM query_log ql,
               jsonb_array_elements(ql.citations) AS elem
         WHERE ql.id = NEW.query_id
           AND jsonb_typeof(ql.citations) = 'array'
           AND elem ->> 'chunk_id' ~ '^[0-9]+$'
    LOOP
        PERFORM recompute_chunk_stats(v_chunk_id);
    END LOOP;

    RETURN NULL;
END
$$;

DROP TRIGGER IF EXISTS chunk_feedback_stats_aiud ON chunk_feedback;
CREATE TRIGGER chunk_feedback_stats_aiud
    AFTER INSERT OR UPDATE OR DELETE ON chunk_feedback
    FOR EACH ROW EXECUTE FUNCTION chunk_feedback_stats_trigger();

DROP TRIGGER IF EXISTS answer_feedback_stats_aiu ON answer_feedback;
CREATE TRIGGER answer_feedback_stats_aiu
    AFTER INSERT OR UPDATE ON answer_feedback
    FOR EACH ROW EXECUTE FUNCTION answer_feedback_stats_trigger();
