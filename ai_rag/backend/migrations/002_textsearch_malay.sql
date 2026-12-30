-- 002_textsearch_malay.sql
--
-- Creates the "malay" text search configuration. Two invariants make this file
-- more defensive than a plain CREATE:
--
--  1. The configuration MUST end up existing and MUST be named exactly "malay",
--     because chunks.tsv and curated_answers.tsv (003/004) are STORED generated
--     columns that call to_tsvector('malay', ...). A missing or later-renamed
--     configuration makes those tables uncreatable, and a configuration that
--     throws on first use would make every chunk INSERT fail.
--  2. The ispell dictionary depends on three files that PostgreSQL only looks
--     for in <sharedir>/tsearch_data (ms_my.affix, ms_my.dict, malay.stop,
--     installed by deploy/install.sh). If they are absent, unreadable, or the
--     affix file uses a directive this server rejects, CREATE TEXT SEARCH
--     DICTIONARY raises -- and the whole schema would be unbuildable.
--
-- So the ispell attempt runs inside a PL/pgSQL sub-block with an exception
-- handler, followed by a smoke test of the acceptance query from the design
-- document. Any failure rolls the sub-block back and falls through to a
-- stopword-only "simple" dictionary under the same configuration name. Lexical
-- recall for Malay degrades to exact-word matching in that branch (the dense
-- half of hybrid search still works), which is why the branch taken is
-- announced with RAISE NOTICE and belongs in docs/operations.md.
--
-- Re-runnable: the whole body is skipped when "malay" already exists.

DO $malay$
DECLARE
    sample_text CONSTANT text :=
        'pembiayaan pendidikan yang ditawarkan kepada pelajar';
    lexemes text[];
    failure text;
BEGIN
    IF EXISTS (SELECT 1 FROM pg_ts_config WHERE cfgname = 'malay') THEN
        RAISE NOTICE '002_textsearch_malay: configuration "malay" already exists, nothing to do';
        RETURN;
    END IF;

    BEGIN
        -- Branch A: real Malay stemming via the vendored hunspell pair.
        DROP TEXT SEARCH DICTIONARY IF EXISTS malay_ispell;

        CREATE TEXT SEARCH DICTIONARY malay_ispell (
            TEMPLATE = ispell, DictFile = ms_my, AffFile = ms_my, StopWords = malay);

        CREATE TEXT SEARCH CONFIGURATION malay (COPY = simple);

        ALTER TEXT SEARCH CONFIGURATION malay
            ALTER MAPPING FOR asciiword, word, hword, hword_part, asciihword, hword_asciipart
            WITH malay_ispell, simple;

        -- Acceptance query: the dictionary must load, drop Malay stopwords, and
        -- actually stem. "pembiayaan" is not a dictionary headword, so it can
        -- only survive as a lexeme when affix analysis failed and the trailing
        -- "simple" dictionary passed the raw token through.
        lexemes := tsvector_to_array(to_tsvector('malay', sample_text));

        IF coalesce(cardinality(lexemes), 0) = 0 THEN
            RAISE EXCEPTION 'malay ispell produced no lexemes for the acceptance query';
        ELSIF 'yang' = ANY (lexemes) OR 'kepada' = ANY (lexemes) THEN
            RAISE EXCEPTION 'malay stopword list not applied (got %)', lexemes;
        ELSIF 'pembiayaan' = ANY (lexemes) OR 'ditawarkan' = ANY (lexemes) THEN
            RAISE EXCEPTION 'malay ispell returned unstemmed tokens (got %)', lexemes;
        END IF;

        RAISE NOTICE '002_textsearch_malay: ispell branch -- dictionary malay_ispell active, acceptance lexemes %', lexemes;
        RETURN;
    EXCEPTION WHEN others THEN
        -- Everything above, including the configuration, is rolled back here.
        failure := SQLERRM;
    END;

    -- Branch B (pre-decided fallback): stopword-only exact matching. Same
    -- configuration name, so no other SQL and no application code changes.
    RAISE NOTICE '002_textsearch_malay: ispell branch unavailable (%) -- falling back to the simple-template dictionary', failure;

    DROP TEXT SEARCH DICTIONARY IF EXISTS malay_simple;

    CREATE TEXT SEARCH DICTIONARY malay_simple (
        TEMPLATE = pg_catalog.simple, StopWords = malay);

    CREATE TEXT SEARCH CONFIGURATION malay (COPY = simple);

    ALTER TEXT SEARCH CONFIGURATION malay
        ALTER MAPPING FOR asciiword, word, hword, hword_part, asciihword, hword_asciipart
        WITH malay_simple;

    RAISE NOTICE '002_textsearch_malay: simple branch -- dictionary malay_simple active, acceptance lexemes %',
        tsvector_to_array(to_tsvector('malay', sample_text));
END
$malay$;
