# Architecture — PTPTN RAG Hybrid Knowledge Base

Written for the engineer who has to change this system months from now. Everything below
describes the code as deployed on `ainux:/opt/rag`, with the file that owns each behaviour
named next to it. Where a number appears, it was measured on that host, not estimated.

Host of record: `ainux`, Ubuntu 24.04, 32 cores, 123 GB RAM, PostgreSQL 16.15,
pgvector 0.6.0 (`postgresql-16-pgvector`), Node v22.23.2, application directory `/opt/rag`.

---

## 1. Component map

| Component | Unit | Bind | Entry point |
|---|---|---|---|
| API + Angular bundle | `rag-api.service` | `0.0.0.0:8088` | `/opt/rag/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8088 --workers 2 --proxy-headers` (`backend/app/main.py`) |
| Ingestion + crawl worker | `rag-worker.service` | — | `/opt/rag/.venv/bin/python -m app.worker` (`backend/app/worker.py`) |
| Embedding server | `rag-embed.service` | `127.0.0.1:8091` | `/opt/llama.cpp/llama-b10441/llama-server` with `Qwen3-Embedding-0.6B-Q8_0.gguf` |
| Chat router (shared, pre-existing) | not managed here | `127.0.0.1:8080` | models `hauhau-35b` (default), `hauhau-27b` |
| Database | `postgresql.service` | `127.0.0.1:5432` | database `rag`, role `rag` |

All three project units are `enabled` and `active`; after a full restart
`GET /api/health` returns `{"db":"ok","embed":"ok","llm":"ok"}` (`main.py:health`, which
probes `GET {EMBED_BASE_URL}/v1/models` and `GET {CHAT_BASE_URL}/v1/models`).

### One port for API and UI

`backend/app/main.py` registers every `/api/**` router first, then mounts a catch-all
`GET /{path:path}` that serves files out of `FRONTEND_DIST`
(`/opt/rag/frontend/dist/rag-web/browser`) and falls back to `index.html` so Angular's
client-side routes deep-link. Anything starting with `api/` that reached the catch-all is a
hard 404 — it can never be answered with the SPA shell. There is no nginx on the box.

### Process separation and why it matters

* `services/ingest.py` is the only module that imports Docling (and therefore torch and
  easyocr, roughly 1 GB RSS). The API process must never import it; upload validation goes
  through the deliberately light `app/formats.py` instead.
* `services/scraper.py` is imported by the API process, but only for `validate_url` and
  the `POST /api/web-sources/preview` dry run; `trafilatura` and `bs4` are imported lazily
  inside `services/extract.py` and `services/discovery.py`, and `routers/web_sources.py`
  imports the scraper module itself inside `_validated_url()` and the preview handler.
* Crawling is split three ways so each concern is testable on its own:
  `services/discovery.py` turns a source into a *seed set* (a navigation menu's
  destinations, or a sitemap's URLs) and touches no network directly — the caller injects
  the fetcher, so every request stays behind the SSRF guard and the host throttle;
  `services/extract.py` turns one page's HTML into Markdown; `services/scraper.py` owns the
  fetch loop, the frontier and the database writes.
* `services/extract.py` exists because generic boilerplate removal loses the site's FAQ
  entirely. PTPTN's "Soalan Lazim" is an Elementor toggle whose *question* sits in
  `.elementor-toggle-title` and whose *answer* sits in a sibling `.elementor-tab-content`;
  trafilatura reads the title row as navigation and drops it, leaving the answer as an
  orphan paragraph that no query can retrieve. The extractor expands every disclosure and
  tab widget into flat `### question` + answer Markdown *before* the generic extractor
  runs, then keeps whichever result carries more text. Measured over the 22 Produk Kami
  pages: 1.50x the characters and 851 recovered question/answer pairs.
* The crawl frontier scopes by a *set* of directory prefixes, one per resolved seed, not a
  single prefix. A menu-scoped crawl has seeds under unrelated paths, and a single-prefix
  frontier can only express that as "the whole site".
* The worker handles exactly one item at a time and always prefers a pending document over
  a due web source (`worker.py:_loop`), so a 500-page crawl can never starve an editor's
  upload. Docling's `StandardPdfPipeline` serialises PDF access behind a process-global
  lock and mutates per-instance page state during `_build_document`, so parallel
  `convert()` calls on one converter are a data race with no throughput gain; the blocking
  work is pushed to a worker thread only so the event loop can still service signals.

### Request path: `POST /api/chat`

```mermaid
flowchart TD
    A[Browser: ask.component.ts / chat.service.ts] -->|POST /api/chat + Bearer JWT| B[routers/chat.py]
    B --> C[security.current_user: JWT decode + DB re-read]
    C --> D[security.resolve_requested_depts: intersect requested with allowed]
    D --> E[retrieval.retrieve]
    E --> F[expansion.expand: cache hit, else one chat call]
    F --> G[text.build_tsquery: english OR malay OR simple]
    E --> H[embeddings.embed_query: Qwen3 prefix, rag-embed 8091]
    G --> I[db.transaction + SET LOCAL hnsw.ef_search]
    H --> I
    I --> J[CHUNK_HYBRID_SQL: vec CTE + fts CTE + RRF + feedback]
    I --> K[CURATED_HYBRID_SQL: same fusion over curated_answers]
    K --> L{best cosine >= CURATED_EXACT_THRESHOLD}
    L -->|yes| M[SSE event: verified]
    J --> N[SSE event: citations]
    M --> N
    N --> O[llm.build_messages: V-blocks pinned, low scorers dropped]
    O --> P[llm.stream_chat to chat router 8080]
    P --> Q[SSE event: token, repeated]
    Q --> R[INSERT INTO query_log: answer_md, citations, retrieved, curated_answer_id]
    R --> S[SSE event: done with query_id and latency_ms]
```

Framing is `event: <name>\ndata: <json>\n\n`; every payload goes through `json.dumps`, so
Markdown containing newlines cannot break out of its `data:` line. Three invariants in
`routers/chat.py` are load-bearing:

1. The `done` frame carries a **real** `query_log.id`, so the row is inserted before that
   frame is written.
2. A `query_log` row is written for *every* asked question, including one that failed
   mid-stream or whose browser hung up — otherwise the review history and the needs-review
   queue lose exactly the answers that need attention. Client disconnects are recorded with
   `error = "Client disconnected before the answer completed"` from a detached task
   (`_detach`), because `await` in a cancelled generator's cleanup cannot be relied on.
3. The upstream httpx stream is closed explicitly, also via a detached task.

`POST /api/search` (`routers/search.py`) runs the identical retrieval and deliberately
writes **no** `query_log` row: a retrieval probe is not a question somebody asked.

### Ingestion path

```mermaid
flowchart TD
    U[POST /api/documents: multipart file, title, dept_id] --> V[formats.is_accepted, else 415 with accepted list]
    V --> W[_stream_to_disk: 1 MiB blocks, sha256 on the way past]
    W --> X{live sha256 already stored}
    X -->|yes| Y[unlink the copy, 409 conflict]
    X -->|no| Z[INSERT documents status pending, origin upload]
    Z --> AA[202 Accepted with id and status]
    CR[scraper.run_web_source] -->|origin web, source_url| Z
    AA --> AB[worker claim: UPDATE ... FOR UPDATE SKIP LOCKED to processing]
    AB --> AC[Ingestor._convert: Docling convert, raises_on_error False]
    AC -->|timeout or bad status| AD[status failed with error_message]
    AC --> AE[HybridChunker.chunk + contextualize: headings, page_no, token_count]
    AE -->|no rows| AF[status failed: No extractable text]
    AE --> AG[embeddings.embed_documents kind document, EMBED_BATCH_SIZE batches]
    AG --> AH[one transaction: DELETE chunks, executemany INSERT chunks]
    AH --> AI[chunks.tsv generated STORED: english plus malay]
    AI --> AJ[UPDATE documents status ready, chunk_count, page_count, ingested_at]
```

Failure never destroys the source file, so an editor can fix the cause and retry
(`POST /api/documents/{id}/reindex`). `mark_failed` also leaves `chunk_count` alone, so a
failed *re*-ingest keeps the previously indexed chunks searchable. Rows stranded in
`processing` by a crash are reset to `pending` at worker startup
(`worker.py:_reset_stuck_rows`), together with `web_source_runs` left `running`.

---

## 2. Data model

Migrations are numbered files under `backend/migrations/`, applied in `LC_ALL=C sort`
order by `deploy/install.sh:step_migrations` and recorded one row per file in
`schema_migrations`. `EMBED_DIM` is passed as the psql variable `:dim` and is the *only*
variable any migration uses.

### `001_extensions.sql`

`vector`, `pg_trgm`, `unaccent`, `citext`, `btree_gin`. All are `CREATE EXTENSION IF NOT
EXISTS`, so the file is re-runnable — and it no-ops in practice, because `install.sh`
creates the five extensions through `sudo -u postgres psql -d rag` before migrations run.
`CREATE EXTENSION` is refused for a non-superuser database owner, and the `rag` role is not
a superuser.

### `002_textsearch_malay.sql`

Creates the text search configuration named exactly `malay`. The name is load-bearing:
`chunks.tsv` and `curated_answers.tsv` are `STORED` generated columns that call
`to_tsvector('malay', ...)`, so a missing or renamed configuration makes those tables
uncreatable and a configuration that throws on first use makes every chunk INSERT fail.

The file tries the ispell branch inside a PL/pgSQL sub-block with an exception handler,
runs an acceptance query (it must produce lexemes, drop Malay stopwords, and actually stem),
and falls through to a stopword-only `simple` dictionary under the same configuration name
if anything fails. **The ispell branch is the branch that is live on `ainux`.**

### `003_core_schema.sql`

| Table | Purpose | Non-obvious columns |
|---|---|---|
| `departments` | the access boundary | `code` unique; `is_active` (admins see inactive ones so they can be reactivated) |
| `users` | local accounts | `username`, `email` are `citext` — case-insensitivity is a property of the type, not of application code; `role` check-constrained to `viewer`/`editor`/`admin` |
| `user_departments` | membership | `dept_id` is `ON DELETE RESTRICT`: a department with members cannot vanish |
| `documents` | one row per uploaded file **or** scraped page | see below |
| `chunks` | retrieval unit | `dept_id` denormalised; `embedding vector(:dim)`; `tsv` generated |

`documents` columns worth knowing:

* `origin` — `'upload'` or `'web'`. A scraped page is an ordinary document; that is what
  lets crawled content inherit chunking, embedding, hybrid search, department scoping,
  citations and deletion with no second code path.
* `source_url` — the normalised URL of a crawled page, unique among live rows.
* `http_etag`, `http_last_modified` — replayed as `If-None-Match` / `If-Modified-Since` on
  the next crawl; a `304` costs one small round trip and no re-ingest.
* `web_source_id` — declared here as a **plain `bigint`**, because `web_sources` does not
  exist yet. See `006` below.
* `status` — `pending`/`processing`/`ready`/`failed`/`deleted`; `error_message` carries the
  triage text; `deleted_at`/`deleted_by` implement soft delete.

Partial unique indexes, and why they are partial:

```sql
documents_sha256_live_uk     ON documents (sha256)     WHERE deleted_at IS NULL
documents_source_url_live_uk ON documents (source_url) WHERE source_url IS NOT NULL AND deleted_at IS NULL
```

A soft-deleted document must never block re-uploading the same file or re-fetching the same
URL. Note the sha index is **global**, not per department — see §6.

`chunks.dept_id` duplicates `documents.dept_id` deliberately: every retrieval statement
filters `c.dept_id = ANY($n::int[])` on `chunks` alone, so department scoping costs no join
and cannot be forgotten in a `WHERE` clause. The worker copies the parent's value, and
`PATCH /api/documents/{id}` rewrites it inside the same transaction that moves the document.

`chunks.tsv` is the bilingual index:

```sql
tsv tsvector GENERATED ALWAYS AS (
      to_tsvector('english', coalesce(heading_path,'') || ' ' || text) ||
      to_tsvector('malay',   coalesce(heading_path,'') || ' ' || text)) STORED
```

Indexes: `chunks_tsv_gin` (GIN over `tsv`), `chunks_hnsw`
(`hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)`), `chunks_dept_idx`.

### `004_feedback_schema.sql`

| Table | Purpose |
|---|---|
| `query_log` | one row per asked question: `question`, `dept_ids int[]`, `model`, `expanded jsonb`, `answer_md`, `citations jsonb`, `retrieved jsonb`, `curated_answer_id`, `latency_ms`, `error` |
| `answer_feedback` | one rating per `(query_id, user_id)`: `correct` / `partial` / `wrong` + optional comment |
| `chunk_feedback` | one verdict per `(query_id, chunk_id, user_id)`: `relevant` / `irrelevant` |
| `chunk_stats` | cache of human judgement read by ranking on every search: `pos_votes`, `neg_votes` |
| `curated_answers` | verified answers, hand-written or imported |
| `query_expansion_cache` | `question_sha256` → `{ms, en}` |

`curated_answers` non-obvious columns:

* `question_norm` — `GENERATED ALWAYS AS (lower(btrim(regexp_replace(question, '\s+', ' ', 'g')))) STORED`.
  It backs the exact-match tiebreak in retrieval and the partial unique index
  `curated_question_dept_uk ON (dept_id, question_norm) WHERE is_active` — one active
  answer per question per department, while deactivated history stays intact.
* `source_document_ids bigint[]` — the documents an answer was built from. Without these
  the eval harness has nothing to measure recall against (see `docs/feedback-loop.md`).
* `in_eval` — include this pair in the eval question set.
* `embedding vector(:dim)` — the vector of the *question*, produced with `kind="query"`,
  exactly as `/api/chat` embeds a user question. Embedding one side as a document would put
  the two in different regions of the space and the 0.90 threshold would never be reached.
* `tsv` — the same dual `english` + `malay` generated column as `chunks`.

`chunk_stats` is maintained entirely in the database, by two triggers at the bottom of the
file, and never by application code:

* `chunk_feedback_stats_aiud` (AFTER INSERT/UPDATE/DELETE on `chunk_feedback`) recounts the
  chunk; an UPDATE that moves `chunk_id` recounts both the old and the new one.
* `answer_feedback_stats_aiu` (AFTER INSERT/UPDATE on `answer_feedback`) recounts every
  chunk the rated answer cited.

Both call `recompute_chunk_stats(chunk_id)`, which **recounts from scratch** rather than
incrementing. An increment would drift on DELETE, on a verdict flipped from relevant to
irrelevant, and on a rating changed from `correct` to `partial`. Full recount makes the
cache a pure function of the feedback tables, so it can be rebuilt for the whole corpus by
calling the function over every chunk id. Two guards matter: an early return when the chunk
no longer exists (deleting a document cascades `chunks → chunk_feedback` and would
otherwise break deletion with a foreign key violation), and citation matching done as text
(`elem->>'chunk_id' = p_chunk_id::text`) so a malformed citation entry is simply not
counted instead of aborting the caller's transaction.

Role weighting lives in the SQL: `CASE u.role WHEN 'viewer' THEN 1 ELSE 2 END`. An
`answer_feedback` rating of `correct` credits every cited chunk, `wrong` debits them, and
`partial` contributes nothing — a partly right answer says nothing reliable about any
individual passage.

### `005_seed.sql`

One department, `UMUM / Umum / General`. **No user is seeded**: the first admin is created
by `app.scripts.create_admin`, so the password is hashed by exactly the same passlib
context the login endpoint verifies against, and no default credential ever exists in a
file.

### `006_web_sources.sql`

`web_sources` (a fetch instruction: `url`, `mode` `page|site`, `max_depth 0..5`,
`max_pages 1..500`, `include_patterns`/`exclude_patterns text[]`, `follow_documents`,
`schedule manual|daily|weekly`, `is_enabled`, `next_run_at`, `last_status`, `last_error`,
`UNIQUE (dept_id, url)`) and `web_source_runs` (per-run counters and status
`running|success|partial|failed`).

`UNIQUE (dept_id, url)` rather than `UNIQUE (url)`: two departments may legitimately track
the same public page, and each gets its own department-scoped documents.

**Why the foreign key arrives by `ALTER TABLE`.** `documents.web_source_id` is declared in
`003` as a plain `bigint` because `web_sources` does not exist at that point, and a numbered
migration sequence must stay applicable in order on a fresh database. `006` therefore adds
the constraint at the bottom of the file, guarded on `pg_constraint` because
`ALTER TABLE ... ADD CONSTRAINT` has no `IF NOT EXISTS` form:

```sql
ALTER TABLE documents ADD CONSTRAINT documents_web_source_fk
  FOREIGN KEY (web_source_id) REFERENCES web_sources(id) ON DELETE SET NULL;
```

`ON DELETE SET NULL`, not `CASCADE`: deleting a source must not silently destroy the
documents it produced. The API decides that, through the `purge_documents` query parameter
on `DELETE /api/web-sources/{id}` (default `true`), using the same soft-delete path as a
manual document delete.

---

## 3. Hybrid search maths

All of it is in `backend/app/services/retrieval.py`. Four statements exist: hybrid and
vector-only, each for chunks and for curated answers.

### The two candidate CTEs

```sql
WITH vec AS (
  SELECT c.id, ROW_NUMBER() OVER (ORDER BY c.embedding <=> ($1::text)::vector) AS rnk
  FROM chunks c JOIN documents d ON d.id = c.document_id
  WHERE d.status='ready' AND d.deleted_at IS NULL AND c.dept_id = ANY($3::int[])
  ORDER BY c.embedding <=> ($1::text)::vector
  LIMIT $4),
fts AS (
  SELECT c.id, ROW_NUMBER() OVER (ORDER BY ts_rank_cd(c.tsv, $2::tsquery) DESC) AS rnk
  FROM chunks c JOIN documents d ON d.id = c.document_id
  WHERE d.status='ready' AND d.deleted_at IS NULL AND c.dept_id = ANY($3::int[])
    AND c.tsv @@ $2::tsquery
  ORDER BY ts_rank_cd(c.tsv, $2::tsquery) DESC
  LIMIT $4)
```

**The filters are repeated on purpose. Do not factor them into a shared CTE.** A CTE
referenced twice is materialised by PostgreSQL, and materialisation throws away the
`ORDER BY ... LIMIT` that lets the HNSW index answer the vector branch as an index scan.
The duplication is a performance requirement, not an oversight. `$4` is
`RETRIEVE_CANDIDATES` (50).

### Fusion

```sql
fused AS (
  SELECT COALESCE(v.id, f.id) AS chunk_id, v.rnk AS vec_rank, f.rnk AS fts_rank,
         $5::float / ($7::float + COALESCE(v.rnk, 1000000)) +
         $6::float / ($7::float + COALESCE(f.rnk, 1000000)) AS base
  FROM vec v FULL OUTER JOIN fts f ON f.id = v.id)
```

Reciprocal Rank Fusion with the configured weights:

$$\text{base} = \frac{W_{VEC}}{RRF_K + r_{vec}} + \frac{W_{FTS}}{RRF_K + r_{fts}}$$

Configured on `ainux`: `W_VEC=1.0`, `W_FTS=1.0`, `RRF_K=60`. A missing rank is substituted
with `1000000`, which contributes about $10^{-6}$ — present in the sum, negligible in the
ordering. `FULL OUTER JOIN` means a chunk found by only one channel still competes.
`vec_rank` and `fts_rank` survive into the response and become `Citation.matched_by`
(`both` / `keyword` / `vector`), which is what the Sources panel badges show.

### The bounded feedback factor

```sql
fu.base * (1 + $8::float * tanh((COALESCE(s.pos_votes,0) - COALESCE(s.neg_votes,0)) / 3.0))
```

With `W_FEEDBACK = 0.25` and net votes $n = pos - neg$:

| net votes | multiplier |
|---|---|
| 0 | 1.000 |
| ±1 | $1 \pm 0.0800$ |
| ±3 | $1 \pm 0.1904$ (**±19%**) |
| ±10 | $1 \pm 0.2496$ |

`tanh` is what makes this safe: the factor is bounded by $1 \pm W_{FEEDBACK}$ no matter how
many votes accumulate, saturating near ±25%. Feedback can therefore reorder near-ties and
nothing else — it cannot promote an irrelevant passage over a well-matched one, and a
brigade of downvotes cannot remove a document from the index. `LEFT JOIN chunk_stats` means
an unrated chunk multiplies by exactly 1.

### `SET LOCAL hnsw.ef_search`

```python
ef = int(settings.hnsw_ef_search)
await conn.execute(f"SET LOCAL hnsw.ef_search = {ef}")
```

`SET LOCAL` rejects bind parameters, so the value is interpolated after an `int` coercion;
it comes from configuration (`HNSW_EF_SEARCH=100`) and can never carry user input. It must
run **on the same connection inside the same transaction** as the query, which is why
`retrieve()` opens one `db.transaction()` and runs both the chunk query and the curated
query inside it: one connection acquisition, two round trips.

### The vector-only fallback

`text.build_tsquery` returns `None` when the input carries no indexable lexemes (a
stopword-only question, or punctuation). `_fetch_chunks` then selects `CHUNK_VECTOR_SQL`
instead of binding a bogus tsquery: `@@` against an empty tsquery would still be planned and
executed for nothing. The vector-only statement keeps the same feedback factor and reports
`fts_rank = NULL` for every row, so `matched_by` reads `vector`. `retrieve()` also
short-circuits to an empty result when the normalised question is empty **or** `dept_ids` is
empty — an empty department list can only ever return nothing.

### Vector binding

Every vector is bound as `($n::text)::vector`, never `$n::vector`. With the short form
PostgreSQL resolves the parameter's own type to `vector`, asyncpg has no codec for an
extension type, and the statement fails at prepare time with **`no encoder for OID`**. The
inner cast pins the parameter to `text`; the outer cast goes through pgvector's input
function. `db.vector_literal()` (`%.7g` per component) is the single place vectors are
serialised. The same rule applies to `citext`: usernames and e-mails are bound as
`($n::text)::citext`, otherwise PostgreSQL resolves `citext = text` case-sensitively.

---

## 4. Bilingual handling

### Dual indexing

`english` stems English and mangles Malay; the vendored `malay` configuration does the
reverse. `chunks.tsv` concatenates both `tsvector`s, so a chunk is reachable from either
language's lexemes. `curated_answers.tsv` does the same over `question || ' ' || answer_md`.

Measured on `ainux` (the ispell branch, not the fallback):

```
to_tsvector('malay','pembiayaan pendidikan yang ditawarkan kepada pelajar')
  -> 'biaya':1 'didik':2 'lajar':6 'pelajar':6 'tawar':4
```

Stemmed, and `yang` / `kepada` dropped by `malay.stop`.

The dictionary is the vendored SyafiqHadzir/Hunspell-MS pair (GPL-3.0, 30856 entries),
documented in `backend/tsearch/NOTICE`. **Read that file before touching the dictionary.**
Its central landmine: PostgreSQL parses a word's affix flag set *lazily*, on the first
lookup of that word, so a malformed entry does not fail at
`CREATE TEXT SEARCH DICTIONARY`. Upstream line 491 `a/l` — a one-character flag set under
`FLAG long`, where every flag is exactly two characters — raised
`ConfigFileError: invalid affix flag "l" with "long" flag value` only when the first
**English** document was indexed, because that is when the standalone token `a` was first
looked up. The entry is repaired to `a`, and `deploy/install.sh` now probes the entire ASCII
alphabet plus bilingual text right after migrations so this whole class of failure is caught
at install time instead of surfacing as "documents stuck in `failed`" weeks later.

### Query side: OR-ing three parsings

`backend/app/text.py`:

```sql
SELECT NULLIF(btrim((
  websearch_to_tsquery('english', $1) ||
  websearch_to_tsquery('malay',   $2) ||
  websearch_to_tsquery('simple',  $3))::text), '')
```

`$1` is the English form (expansion `en`, else the raw question), `$2` the Malay form
(expansion `ms`, else the raw question), `$3` always the raw question. The `simple` branch
is not redundant: it keeps tokens neither stemmer recognises — scheme names, acronyms, file
references — as literal lexemes, which is exactly what makes a verbatim keyword query
produce an FTS hit. The tsquery is built **in PostgreSQL and returned as text**, so parsing,
stemming and stopword removal are precisely what the index saw at write time. `NULLIF(...)`
on an empty result is the signal for the vector-only path.

`text.detect_language()` and the `MALAY_MARKERS` / `ENGLISH_MARKERS` sets exist only as a
cheap hint for the eval harness's `lang` column. Retrieval never depends on the outcome.

### Dense side: only the original question is embedded

Qwen3-Embedding is cross-lingual — a Malay question already retrieves English passages
(verified: a Malay question retrieves the English document at rank 1 with
`matched_by: both`). Averaging the vectors of two translations blurs the query point and
measurably costs recall. Translations are used for the lexical channel *only*.

### The Qwen3 query/document asymmetry

`backend/app/services/embeddings.py` defines the prefix once, and it must stay
byte-identical everywhere (ingestion, retrieval, eval, re-embed):

```python
QUERY_PREFIX = (
    "Instruct: Given a web search query, retrieve relevant passages that answer the query\n"
    "Query:"
)
```

Queries get the prefix. Documents get **nothing**. Prefixing both sides, or neither,
collapses the reference cosine into the 0.1–0.3 range and hybrid search silently degrades to
keyword-only quality. Measured on this host: cosine **0.7663** between the prefixed query
`"What is the capital of China?"` and the unprefixed document
`"The capital of China is Beijing."` (published reference 0.7646).

Second invariant: `--pooling last` reads the hidden state of the final token, so a missing
`<|endoftext|>` changes the vector materially. Whether the server appends it is a
deploy-time probe recorded in `EMBED_APPEND_EOS`; the client honours the flag and never
guesses. On `ainux`:

```
curl -s 127.0.0.1:8091/tokenize -d '{"content":"test","add_special":true,"with_pieces":true}'
  -> pieces ["test", "<|endoftext|>"]
```

The server already appends EOS, so `EMBED_APPEND_EOS=false` is correct here. Re-run the
probe after any llama.cpp or GGUF upgrade.

Third invariant: a wrong dimension must fail loudly. `EMBED_DIM` is checked on every
response, because a truncated or padded vector of the *right* length would silently corrupt
the index.

Vectors arrive L2-normalised (`--embd-normalize 2`) and are passed through untouched:
renormalising is a no-op at best and, with `%.7g` rendering, a source of avoidable drift.

### Expansion, and the reasoning-model trap

`services/expansion.py` makes one cheap non-streaming chat call asking for
`{"ms": "...", "en": "..."}`, tolerates prose or fences around the JSON
(`_extract_json` scans for the first balanced `{...}` span), and caches the result in
`query_expansion_cache` keyed by SHA-256 of the **normalised, lowercased** question — so the
same question asked with different spacing or casing hits the same row and the second asker
pays no latency. Every failure path (disabled, timeout, HTTP error, unusable JSON, database
hiccup) logs a warning and returns `None`; this function never raises, because the dense
channel is cross-lingual on its own.

Both models behind the shared router are **reasoning models**: they emit a thinking block
into `reasoning_content`. Left alone, expansion returned `finish_reason: length` with an
**empty** `content`, so expansion silently degraded on every question. Three changes fixed
it, and all three matter:

1. `CHAT_REASONING_EFFORT` (default `none`) is sent as llama.cpp's `reasoning_effort` field
   by `llm._payload()`; an empty string omits the field entirely.
2. `llm.complete()` falls back to `reasoning_content` when `content` is empty — the answer,
   if there is one, is at the tail of the thinking block.
3. `EXPANSION_MAX_TOKENS=256` bounds the call.

Set `CHAT_REASONING_EFFORT=low|medium|high` to re-enable thinking. `llm.strip_thinking()`
additionally drops a leading `<think>…</think>` block whichever way the server framed it.

---

## 5. Curated ("verified") answers

Retrieval (`CURATED_HYBRID_SQL` / `CURATED_VECTOR_SQL`) is the same RRF fusion restricted to
`curated_answers` where `is_active AND dept_id = ANY($3::int[])`, plus two extras: the true
cosine `1 - (ca.embedding <=> ($1::text)::vector)` is returned alongside the fused score,
and ordering is `ORDER BY exact_match DESC, fu.score DESC` where
`exact_match = (ca.question_norm = $8::text)`. A curated question typed verbatim therefore
always surfaces first without perturbing the fused score. The feedback factor is **not**
applied to curated answers — they are already human judgement.

Two thresholds, both read in `routers/chat.py`:

| Setting | Default | Effect |
|---|---|---|
| `CURATED_EXACT_THRESHOLD` | `0.90` | the single best match by cosine is served to the user as an SSE `verified` event and recorded in `query_log.curated_answer_id` |
| `CURATED_CONTEXT_THRESHOLD` | `0.75` | every match at or above this (up to `CURATED_TOP_K`, default 3) is pinned into the prompt as a `[V1..V3]` source |

The pinning contract is in `llm.build_messages` and `llm.SYSTEM_PROMPT`:

```
[V1] Jawapan disahkan / Verified answer — <question>
<answer_md>
```

and the system prompt tells the model: *"Sources marked `[V]` are answers verified by a
PTPTN editor — prefer them over document extracts when they conflict."* Under context
pressure, document extracts are dropped first, lowest fused score first; verified answers
are dropped only when more than one is pinned and the budget is still exceeded; a single
pinned answer longer than the whole budget is truncated rather than letting the server
reject the request. Source numbers are the position in `chunks` *as received*, so they stay
aligned with the `citations` event even when a source is dropped from the prompt.

The context budget itself is a character heuristic — `CHARS_PER_TOKEN = 3.6` — not a real
tokenizer. Loading a tokenizer into the API process would cost hundreds of megabytes of RSS
per uvicorn worker to decide how many sources to drop; 3.6 is deliberately conservative for
mixed Malay/English text, so the estimate overshoots and the server-side context window is
never the thing that fails.

The UI renders the `verified` event as `app-verified-card` above the streamed answer
(`frontend/src/app/features/ask/verified-card.component.ts`), and `GET /api/exports/{id}`
re-attaches the same verified answer to the exported file from `query_log.curated_answer_id`.

Write paths: `POST /api/curated`, `PATCH /api/curated/{id}` (re-embeds **only** when the
question text actually changed, so no row ever carries the vector of a different question),
`DELETE /api/curated/{id}` which **deactivates rather than deletes** — past answers must
stay auditable and reversible. `GET /api/curated/template.xlsx` is registered *before*
`/{curated_id}` on purpose; otherwise the path parameter swallows it and the download 422s
on int parsing.

---

## 6. Security model

### JWT claims versus the database

`security.create_access_token` puts `sub`, `role`, `depts`, `iat`, `exp` in an HS256 token
with a `JWT_TTL_HOURS` (12 h) lifetime. **The claims are not trusted for authorisation.**
`security.current_user` decodes the token only to learn `sub`, then calls `load_user()`,
which re-reads role, `is_active` and the department list from `users` +
`user_departments` on **every request**. Consequences worth knowing: a demotion, a
department removal or a deactivation takes effect on the next request without waiting for
token expiry, and it costs one indexed query per request. `role` and `depts` in the token
are informational only.

Passwords are Argon2id via passlib (`memory_cost=65536`, `time_cost=3`, `parallelism=4`,
~100 ms of CPU), hashed and verified on a worker thread so the event loop is never stalled.
A failed login returns the same 401 detail whether the username exists or not, and an
unknown username still pays for one verification against a throw-away hash, so response
time does not disclose account existence either.

### The department boundary is a SQL predicate

`dept_scope(user)` returns every active department for an admin and `user.dept_ids`
otherwise. `resolve_requested_depts(user, requested)` intersects a client-supplied filter
with that scope and raises **403** when the intersection is empty. The resulting list is
bound into the statement:

* documents: `d.dept_id = ANY($n::int[])` on every read and every write
* chunks / retrieval: `c.dept_id = ANY($n::int[])` in each candidate CTE
* curated answers: `ca.dept_id = ANY($n::int[])`
* query log, feedback, exports: `q.dept_ids && $n::int[]` (array overlap)
* web sources: `s.dept_id = ANY($n::int[])`

Nothing is filtered after the fetch, so a bug can only ever return *less* than the caller is
allowed to see. **Existence is not leaked**: a document outside the caller's departments is
a 404, never a 403. A 403 is reserved for a write the caller is not allowed to make on a
department it can already see, and for a rating on a query outside its departments.

### Editor versus admin write scope

`require_role("editor")` / `require_role("admin")` gate the endpoints;
`require_dept_write(user, dept_id)` then checks the specific department. Editors may write
only inside their own departments; admins anywhere active. Concretely:

| Capability | viewer | editor | admin |
|---|---|---|---|
| ask, search, download, rate **own** queries | yes | yes | yes |
| rate any query in scope | no | yes | yes |
| upload / patch / replace / reindex / delete documents | no | own depts | any active |
| web sources, curated answers, Q&A import, review history + queue | no | own depts | any active |
| users, departments, list soft-deleted documents | no | no | yes |

Moving a document between departments requires write permission on **both** the source and
the target. The last active administrator is protected: demoting or deactivating them is
refused with 409, and the check plus the write share one transaction with the row taken
`FOR UPDATE`, so two concurrent demotions cannot both observe a surviving peer.

### SSRF guard

`services/scraper.validate_url()` is the only door to the network:

1. scheme must be `http` or `https`, host must be present (`normalize_url`, which also drops
   the fragment and every `utm_*` parameter and lower-cases the host);
2. `socket.getaddrinfo` resolves the host, and **every** returned address is rejected if
   `is_private`, `is_loopback`, `is_link_local`, `is_reserved`, `is_multicast` or
   `is_unspecified`; an unparseable address is treated as unsafe;
3. the check is skipped only for hosts in `WEB_ALLOWED_PRIVATE_HOSTS`, or entirely when
   `WEB_ALLOW_PRIVATE_HOSTS=true` — which exists so PTPTN can deliberately point the
   scraper at an intranet portal.

Where it runs: `routers/web_sources.py` on create and on any update touching the URL
(rejection is **400** with the validator's own message), and in the worker before *every*
fetch — the seed, every discovered link, every `robots.txt`, and every redirect target.
That last one is why redirects are followed by hand (`follow_redirects=False`, max 5 hops)
instead of letting httpx do it: httpx would connect to the redirect target before we ever
saw it, which is exactly the request an attacker wants. This box also runs llama-server on
`127.0.0.1:8080` and open-webui on `:8081`.

Measured: registering `http://127.0.0.1:8080/v1/models` is rejected with
`400 "URL resolves to a private or loopback address"`.

Crawls additionally honour `robots.txt` (`WEB_RESPECT_ROBOTS`; a 4xx or unreachable
`robots.txt` means allow-all, per the standard interpretation), a per-host crawl delay
(`max(WEB_CRAWL_DELAY_S, robots crawl-delay)`), and a hard `WEB_MAX_BYTES` cut-off applied
while streaming the body.

### Upload allow-list

`app/formats.py:ACCEPTED_EXTENSIONS` is derived from Docling's `FormatToExtensions`. `.txt`
is accepted and handled as `InputFormat.MD` (there is no `InputFormat.TXT`); `.log`, `.rtf`,
arbitrary `.json` and the OpenDocument family are deliberately **not** accepted. A rejected
extension is a **415** whose detail names the offending extension and the whole accepted
list (`formats.accepted_list()`). Other upload rejections: no filename → 400, empty file →
400, over `MAX_UPLOAD_MB` → 413. Uploads stream to disk in 1 MiB blocks with the SHA-256
computed on the way past, so a 200 MB PDF never exists twice in memory, and any rejection
unlinks the partial file first.

### Duplicate-sha 409 scoping

The live `sha256` unique index is **global**, so identical bytes can already live in a
department the caller cannot see. `_live_sha_owner()` therefore returns
`(document_id, visible_to_caller)` and the 409 detail is chosen accordingly:

* inside the caller's departments → `"An identical file is already stored as document <id>"`
* anywhere else → `"An identical file is already stored in another department"`

The department boundary also covers "does this document exist". The rejected copy is
`unlink`ed rather than trashed: identical content is already on disk under the owning
document, so there is nothing to preserve for the audit trail. Everything else — a replaced
file, a deleted document, a superseded crawl artefact — is moved to
`storage/.trash/<doc_id>-<filename>` and never unlinked.

---

## 7. Deployment topology

```
/opt/rag
├── .env                      mode 600, systemd EnvironmentFile for rag-api and rag-worker
├── .venv/                    Python virtualenv (requirements.txt + CPU-only torch index)
├── backend/                  app/, migrations/, tsearch/, eval/{questions.yaml,history.csv}
├── frontend/                 Angular workspace; dist/rag-web/browser is what FRONTEND_DIST points at
├── deploy/                   install.sh, deploy.sh, env.example, the three .service files
├── models/
│   ├── Qwen3-Embedding-0.6B-Q8_0.gguf     (~609 MiB) loaded by rag-embed
│   └── qwen3-emb-tokenizer/               EMBED_MODEL_PATH, used by HybridChunker
├── docling-models/           layout + tableformer + easyocr weights (~530 MB)
├── hf/                       HF_HOME
├── logs/                     created by install.sh; the units themselves log to the journal
└── storage/                  mode 750, STORAGE_ROOT
    ├── <yyyy>/<mm>/<uuid4><ext>          uploads
    ├── web/<yyyy>/<mm>/<uuid4>.md        extracted page content (normally what gets ingested)
    ├── web/<yyyy>/<mm>/<uuid4>.html      raw page: audit trail + link source for future 304s
    └── .trash/<doc_id>-<filename>        replaced/deleted files, never unlinked
```

Which of the two web files is *ingested* is decided by `services/scraper.py`: the
trafilatura-extracted Markdown wins when it is at least 200 characters
(`_MIN_EXTRACT_CHARS`), otherwise the raw page is handed to Docling's HTML backend rather
than indexing a near-empty file. So `documents.filepath` ending in `.md` means extraction
succeeded; ending in `.html` means the fallback ran — typically on a navigation-only landing
page. The `.html` copy is always written regardless, because it is both the audit trail and
the link source used when a later fetch answers `304`. See `docs/operations.md` §5.13 for the
measured PTPTN case and the two remedies.

Ports: `8088` API+UI (`0.0.0.0`), `8091` embeddings (`127.0.0.1`), `8080` shared chat
router (`127.0.0.1`), `5432` PostgreSQL. `8081` is open-webui, unrelated to this project.

### What this project must never touch

* `/opt/llama.cpp/models.ini` and `/opt/llama.cpp/serve-router.sh` — the shared chat
  router's configuration. Editing or restarting it interrupts open-webui and every other
  consumer. This project has **never** restarted or reconfigured the `:8080` router. If
  PTPTN later wants a dedicated chat model for RAG, add a fourth systemd unit; do not edit
  `models.ini`.
* The `:8080` router process itself. `rag-embed` exists precisely so the RAG embedding model
  has its own process on its own port.
* Everything that only exists on the server: `.env`, `storage/`, `models/`,
  `docling-models/`, `hf/`, `.venv/`, `node_modules/`, `frontend/dist/` and
  `backend/eval/history.csv`. `deploy/deploy.sh` uses `rsync --delete`, so those paths are
  in a load-bearing exclude list.

The `rag-embed` unit binary and flags:

```
/opt/llama.cpp/llama-b10441/llama-server \
  --model /opt/rag/models/Qwen3-Embedding-0.6B-Q8_0.gguf --alias qwen3-embedding-0.6b \
  --embedding --pooling last --ctx-size 8192 --batch-size 8192 --ubatch-size 8192 \
  --n-gpu-layers 99 --embd-normalize 2 --host 127.0.0.1 --port 8091 --threads-http 8 --no-webui
```

with `LD_LIBRARY_PATH=/opt/llama.cpp/llama-b10441`, `GGML_VK_VISIBLE_DEVICES=0` and
`SupplementaryGroups=render video`. It carries **no** `EnvironmentFile`: it depends on the
GGUF and nothing else, which is why `install.sh` never restarts it.

---

## 8. Decisions and their consequences

| Decision | Why | Consequence you will live with |
|---|---|---|
| Raw SQL, no ORM | The hybrid statement is the product. Its CTE shapes, repeated filters and `SET LOCAL` are what make HNSW usable; an ORM would fight all three | No lazy loading, no autogenerated migrations. A column change must be made in the migration *and* in every hand-written projection (`_DOC_COLUMNS`, `_COLUMNS`, `_SOURCE_COLUMNS`, `_USER_COLUMNS`) |
| Numbered migration files + `schema_migrations` | Readable, reviewable, ordered, applicable to a fresh database in one pass. Applied by `install.sh` with `psql -v ON_ERROR_STOP=1 -v dim=$EMBED_DIM` | A file is recorded only after it succeeds, so a failed migration is simply re-attempted on the next run. Files must stay re-runnable (`IF NOT EXISTS`, `pg_constraint` guards) and forward-only: `006` needs `ALTER TABLE` for a FK whose target arrives after `003` |
| `($n::text)::vector`, `($n::text)::citext` | asyncpg has no codec for extension types; the short cast makes PostgreSQL resolve the *parameter* to `vector` and the statement fails at prepare time with `no encoder for OID` | Every new statement touching an embedding or a username must use the double cast. `db.vector_literal()` is the only serialiser |
| `CHAT_REASONING_EFFORT=none` | Both routed models think by default and can spend the entire `max_tokens` budget on `reasoning_content`, returning `finish_reason: length` with empty `content`. Observed: query expansion silently degraded on every question | Answers are grounded and first-token latency is low, but the models do no visible reasoning. Re-enable with `low\|medium\|high` and raise `CHAT_MAX_TOKENS` / `EXPANSION_MAX_TOKENS` together; `llm.complete`'s `reasoning_content` fallback keeps both modes working |
| Angular sanitizer + `<span class="cite-chip">` | Angular's HTML sanitizer strips `<button>` and every `data-*` attribute from `[innerHTML]`, so a chip cannot be a button and cannot carry its index in an attribute | The source number is read back from the chip's **text content** in `markdown.component.ts:onClick`. Anything that changes chip text must change that parse. With `showSources` off the chips are never emitted and `[n]` renders as plain text |
| No `@angular/animations` | Angular 22 + Material 22 animate with native CSS; `provideAnimationsAsync` was removed from `app.config.ts` because the deprecated package is not a dependency | A snippet copied from older Angular docs that calls `provideAnimations*` fails the build with a missing-package error. Bundle today: ~767 kB initial plus lazy route chunks |
| `httpx==0.28.*` | The plan's `0.27.*` is unsatisfiable: `docling 2.121.0` requires `httpx>=0.28` | pip resolves cleanly. When bumping Docling, re-check this pin rather than pinning httpx back |
| Vendored GPL-3.0 Malay dictionary | apt ships no `ms_MY` hunspell, and Indonesian `hunspell-id` is explicitly rejected — different orthography and affix inventory, worse stemming for PTPTN terminology | `backend/tsearch/ms_my.affix` and `ms_my.dict` are GPL-3.0 (SyafiqHadzir/Hunspell-MS, DBP/MIMOS-derived). They are redistributed unmodified in substance, with all three edits recorded in `backend/tsearch/NOTICE`. The GPL applies to the **dictionary data only**: the application source merely reads the files at runtime through PostgreSQL. If PTPTN redistributes this repository, those files must keep the NOTICE and remain GPL-3.0; shipping them without their licence is the violation |
| Scraped pages are ordinary `documents` rows | One chunking, embedding, retrieval, citation, scoping and deletion path instead of two | Web-specific state lives on `web_sources`/`web_source_runs` plus five columns on `documents`. A crawl may only touch documents belonging to its own source, or unclaimed ones in its own department; anything else is counted as a conflict rather than silently reassigned |
| Soft delete + `.trash`, never `unlink` | Audit requirement | Disk grows monotonically. `storage/.trash` is part of the backup set and needs a retention decision from PTPTN; nothing in the code prunes it |
