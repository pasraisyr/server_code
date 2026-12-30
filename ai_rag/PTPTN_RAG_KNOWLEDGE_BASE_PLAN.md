# PTPTN RAG Hybrid Knowledge Base — Execution Plan

## Context

Build a bilingual (Bahasa Melayu + English) Retrieval-Augmented Generation knowledge base:

- **Ingest** office documents (PDF, DOCX, XLSX, PPTX, MD, HTML, CSV, images, TXT) through **Docling**, chunk, embed, store in **PostgreSQL 16 + pgvector**.
- **Hybrid search**: dense vector + Postgres full-text (English *and* Malaysian Malay analyzers) fused with Reciprocal Rank Fusion.
- **Web UI in Angular** for upload/management and for asking questions; answers stream in and can be exported as **PDF / DOCX / TXT / XLSX / PPTX / MD**.
- **Roles**: `viewer` (search only), `editor` (upload/update/delete documents in own departments), `admin` (users, departments, all documents).
- **Department is a hard access boundary.** A user may belong to multiple departments; retrieval only ever touches documents in those departments. Admin sees all.
- **Uploads record**: upload datetime, uploader, department, description, server file path (plus title, original filename, MIME, size, SHA-256).
- **Web sources**: editors and admins register URLs (single page or bounded site crawl) that the worker fetches on a schedule; extracted page content becomes ordinary knowledge-base documents. Sources can be added, edited, disabled and deleted.
- **Source attribution**: every answer shows exactly which documents it came from — title, department, page, heading, matched snippet, and how the chunk matched (vector / keyword / both) — behind a **"Tunjuk sumber / Show sources"** toggle in the answer toolbar that also controls whether exports include the Sources section.
- **Rating & review**: thumb-up / thumb-down (plus a "partly correct" option) on every answer. Editors and admins get a **past-prompts history page** where they can walk through earlier questions and rate or correct them after the fact; wrong answers feed a curation queue where the verified answer is written.
- **Sample Q&A import**: editors and admins can upload PTPTN's existing standard question-and-answer spreadsheets (XLSX); each pair becomes a verified answer that is retrieved alongside documents and doubles as the benchmark set for measuring retrieval quality.
- Verified answers are re-injected into future retrieval, chunk-level votes bias ranking, and an offline eval harness measures whether any change actually improves results.

Source repo + documentation live in `/Users/muhamadramizalmuhsin/remywork/ptptn/training/ptai/rag` (currently empty, not a git repo). Deployment target is `ainux:/opt/rag`.

Weight fine-tuning of the LLM is explicitly **not** part of this system — the chat models are served by a shared llama.cpp router that other services use. "Getting better" is implemented as retrieval curation + feedback-weighted ranking + measurable eval, described in **Step 9**.

---

## Verified environment (all confirmed this session)

### Target host `ainux` (ssh alias `ainux`, user `ramizal`)

| Fact | Value |
|---|---|
| OS | Ubuntu 24.04.4 LTS, kernel 7.0.0-30-generic, x86_64 |
| CPU / RAM / disk | 32 cores, 123 GB RAM, 1.3 TB free on `/` |
| GPU | AMD Strix Halo iGPU; llama.cpp uses the **Vulkan** backend (`GGML_VK_VISIBLE_DEVICES=0`), ROCm 6.4.1 also installed |
| sudo | passwordless (`sudo -n true` succeeds) |
| `/opt` | mode `0777`, so `mkdir /opt/rag` works as `ramizal` without sudo |
| PostgreSQL | 16.15 (`postgresql@16-main.service` active), listening `127.0.0.1:5432` |
| `pg_hba.conf` | `local all all peer`; `host all all 127.0.0.1/32 scram-sha-256` |
| Existing DB precedent | database `video_gen` owned by role `video_gen` |
| pgvector | **NOT installed**; `postgresql-16-pgvector` **0.6.0** available in `noble/universe` |
| contrib extensions present | `pg_trgm`, `unaccent`, `btree_gin`, `citext` (in `/usr/share/postgresql/16/extension/`) |
| llama.cpp | `/opt/llama.cpp/llama-b10441/llama-server`, router user-unit `llama-qwen3.service`, config `/opt/llama.cpp/models.ini`, launcher `/opt/llama.cpp/serve-router.sh` |
| Chat endpoint | `http://127.0.0.1:8080/v1` (also 0.0.0.0:8080), **no API key**, models `hauhau-35b` (MoE, PP 886 t/s, TG 66 t/s) and `hauhau-27b` (dense, TG 20 t/s) |
| VRAM budget | 64 GiB unified; 56.1 GiB already used by the two chat models, ~7.9 GiB spare |
| Node.js | v18.19.1 (too old for Angular 22) — `deb.nodesource.com` reachable (HTTP 200) |
| Ports in use | 22, 3000, 5000, 5001, 5432, 8080 (llama router), 8081 (open-webui), 8443 |
| Ports free (verified) | **8088**, 8090, **8091** |
| Internet | huggingface.co, pypi.org, deb.nodesource.com, apt.postgresql.org all reachable |
| systemd convention | units in `/etc/systemd/system`, `User=ramizal`, `Group=ramizal`, `WorkingDirectory=/opt/<app>`, `Restart=on-failure`; GPU units add `SupplementaryGroups=render video` (see `/etc/systemd/system/video_gen.service`) |
| Malay hunspell in apt | **absent** (`hunspell-id` and `hunspell-ml` exist; no `ms_MY`) |

### Developer workstation (macOS)

Node v22.23.0, Angular CLI 22.1.5, git 2.33.1, Python 3.14.5. Latest `@angular/cli` 22.1.5, `@angular/material` 22.1.3, `docling` 2.121.0.

### Port assignment for this project

| Service | Bind | Purpose |
|---|---|---|
| `rag-api` | `0.0.0.0:8088` | FastAPI: REST + SSE + serves the built Angular bundle |
| `rag-embed` | `127.0.0.1:8091` | dedicated llama-server instance, embeddings only |
| `rag-worker` | — | ingestion worker, no socket |
| existing llama router | `127.0.0.1:8080` | chat completions (reused, **not** modified) |

---

## Technology decisions (locked)

| Decision | Choice | Reason |
|---|---|---|
| Backend | **Python 3.12 + FastAPI + uvicorn**, `asyncpg` for Postgres | Docling is Python-only; no JVM installed on ainux, and Spring Boot would need a separate Python sidecar anyway |
| DB access | raw SQL via `asyncpg` (no ORM) | the hybrid-search query is hand-written SQL; an ORM adds nothing |
| Migrations | plain numbered `.sql` files applied by `psql` from `deploy/install.sh`, tracked in a `schema_migrations` table | one server, one operator; Alembic is overhead here |
| Embeddings | **`Qwen/Qwen3-Embedding-0.6B-GGUF`** served by a dedicated `llama-server` on 127.0.0.1:8091 | Apache-2.0, 2025 multilingual model with strong Malay + cross-lingual retrieval, 1024-dim (fits pgvector HNSW's 2000-dim limit), reuses the llama.cpp binary already on the box — no torch inference service to run |
| Alt. embeddings | pluggable provider; `mesolitica/mistral-embedding-191m-8k-contrastive` (768-dim, `trust_remote_code`) implemented as a second provider and compared by the eval harness in Step 9 | user asked for Mesolitica to be considered. `mesolitica/llama2-embedding-1b-8k` is **rejected**: hidden_size 4096 → exceeds pgvector's 2000-dim index limit. All Mesolitica repos declare **no license** on the HF model card — flag this to PTPTN before adopting one in production |
| Chat model | `hauhau-35b` default, `hauhau-27b` selectable per query in the UI | 3.3x faster generation; both already loaded |
| Frontend | **Angular 22** standalone components + Angular Material 22 | latest, matches the workstation CLI |
| Web server | FastAPI serves the Angular bundle and the API on one port | no nginx on the box; open-webui sets the same precedent |
| Malay full-text | Postgres `ispell` dictionary built from the **Malaysian** ms_MY hunspell (`https://github.com/SyafiqHadzir/Hunspell-MS`, DBP/MIMOS-derived, GPLv3) + curated Malay stopword list | apt has no ms_MY; Indonesian `hunspell-id` is explicitly rejected by the user |
| Auth | local accounts in Postgres, Argon2id hashes (`argon2-cffi` via `passlib`), JWT HS256 bearer tokens (12 h) | chosen by the user |

---

## Repository layout (created in the current folder, rsynced to `/opt/rag`)

```
rag/
  README.md
  .gitignore                       # .venv, node_modules, dist, storage/, *.env, models/
  docs/
    architecture.md                # components, data flow, hybrid-search maths
    operations.md                  # install, restart, backup, troubleshooting runbook
    feedback-loop.md               # how curation + eval make answers better
  backend/
    requirements.txt
    app/
      __init__.py
      main.py                      # FastAPI app factory, static mount, /api router
      config.py                    # pydantic-settings Settings
      db.py                        # asyncpg pool, migration runner helper
      security.py                  # argon2 hashing, JWT encode/decode, role deps
      schemas.py                   # pydantic request/response models
      text.py                      # language heuristics, tsquery builder
      routers/{auth,departments,documents,search,chat,exports,feedback,curated,web_sources,admin}.py
      services/
        embeddings.py              # EmbeddingProvider protocol + Llama/Mesolitica impls
        llm.py                     # chat completions client (stream + non-stream)
        retrieval.py               # hybrid RRF query, curated-answer lookup
        ingest.py                  # docling convert + chunk + embed (worker-side)
        expansion.py               # bilingual query expansion + cache
        scraper.py                 # URL validation, fetch, crawl, trafilatura extraction
        qa_import.py               # XLSX sample Q&A parsing + dedupe
        exporters/{__init__,blocks,pdf,docx,xlsx,pptx,txt}.py
      worker.py                    # worker process: document ingestion + web source runs
      scripts/{create_admin,reembed,eval}.py
    migrations/
      001_extensions.sql
      002_textsearch_malay.sql
      003_core_schema.sql
      004_feedback_schema.sql
      005_seed.sql
      006_web_sources.sql
    tsearch/                       # vendored Malaysian Malay dictionary (GPLv3, see NOTICE)
      ms_my.affix  ms_my.dict  malay.stop  NOTICE
    eval/
      questions.yaml               # bilingual eval set
      history.csv                  # appended by scripts/eval.py
  frontend/                        # Angular 22 workspace (`ng new rag-web`)
  deploy/
    install.sh                     # idempotent host provisioning + migrations + build
    deploy.sh                      # rsync from workstation -> ainux:/opt/rag, restart units
    rag-api.service  rag-worker.service  rag-embed.service
    env.example
```

`git init` in the repo root, initial commit after Step 1. `storage/`, `.venv/`, `node_modules/`, `frontend/dist/`, `models/` and `.env` are git-ignored; they exist only on the server.

---

## Approach

Steps are ordered so the tree builds and the system is startable after each one. Steps 5 and 8 are independent of each other and may be done in either order; everything else is sequential.

### Step 1 — Repo scaffold

1. `git init`; create the directory tree above with `.gitignore` and a `README.md` that states purpose, host, ports, and the three systemd units.
2. `backend/requirements.txt` — pinned:
   ```
   fastapi==0.115.*
   uvicorn[standard]==0.32.*
   asyncpg==0.30.*
   pydantic==2.*
   pydantic-settings==2.*
   python-multipart==0.0.*
   passlib[argon2]==1.7.4
   pyjwt==2.*
   httpx==0.27.*
   docling==2.121.0
   docling-core==2.92.0
   easyocr==1.7.*
   transformers==4.*
   pyyaml==6.*
   markdown-it-py==3.*
   trafilatura==2.2.0
   reportlab==4.*
   python-docx==1.*
   openpyxl==3.*
   python-pptx==1.*
   numpy==2.*
   ```
   Install command is **`pip install -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cpu`** — the default PyPI `torch` wheel drags in multi-GB CUDA runtime packages on Linux that are useless here (llama.cpp uses Vulkan, and Docling runs on CPU).
3. `deploy/env.example` with every key the app reads (see Step 7.1). `deploy.sh` and `install.sh` written in Step 10.

### Step 2 — Provision the host (`deploy/install.sh`, idempotent)

Run on ainux as `ramizal`. Each block must be safe to re-run.

1. `sudo apt-get install -y postgresql-16-pgvector` (0.6.0 from noble/universe).
2. Node 22 for the Angular build: `curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash - && sudo apt-get install -y nodejs`. Verify `node -v` reports v22.x — Angular 22 rejects the system's Node 18.19.1.
3. Directories: `/opt/rag/{storage,storage/.trash,models,docling-models,hf,logs}`; `chmod 750 /opt/rag/storage`.
4. Database (via `sudo -u postgres psql`), password read from `/opt/rag/.env`:
   ```sql
   CREATE ROLE rag LOGIN PASSWORD '<RAG_DB_PASSWORD>';
   CREATE DATABASE rag OWNER rag;
   ```
   Connection string `postgresql://rag:<pw>@127.0.0.1:5432/rag` (host auth is scram-sha-256; peer auth is not usable because the OS user is `ramizal`).
5. Python venv: `python3 -m venv /opt/rag/.venv` then the pip command from Step 1.2.
6. Embedding model:
   ```bash
   /opt/rag/.venv/bin/hf download Qwen/Qwen3-Embedding-0.6B-GGUF \
     Qwen3-Embedding-0.6B-Q8_0.gguf --local-dir /opt/rag/models
   ```
   (609.5 MiB; the repo contains only Q8_0 and f16 — no Q4.) The `hf` binary comes from `huggingface_hub`, installed transitively by `transformers`; on older `huggingface_hub` use `huggingface-cli download` with the same arguments.
7. Tokenizer for chunking (tokenizer files only, ~16 MB; the GGUF repo has none):
   ```bash
   HF_HOME=/opt/rag/hf /opt/rag/.venv/bin/hf download Qwen/Qwen3-Embedding-0.6B \
     tokenizer.json tokenizer_config.json vocab.json merges.txt \
     --local-dir /opt/rag/models/qwen3-emb-tokenizer
   ```
8. Docling weights (~530 MB for the layout + tableformer + EasyOCR set actually used):
   ```bash
   DOCLING_ARTIFACTS_PATH=/opt/rag/docling-models \
   /opt/rag/.venv/bin/docling-tools models download -o /opt/rag/docling-models \
     layout tableformer easyocr --easyocr-lang en --easyocr-lang ms
   ```
9. Apply migrations in filename order with `psql -v ON_ERROR_STOP=1 -v dim=$EMBED_DIM -f`, recording each filename in `schema_migrations(filename text primary key, applied_at timestamptz default now())` and skipping already-applied files.

### Step 3 — Bilingual full-text configuration (`migrations/002_textsearch_malay.sql` + `backend/tsearch/`)

Postgres ships no Malay dictionary and apt has no `ms_MY` hunspell, so vendor one.

1. Fetch `ms_MY.aff` and `ms_MY.dic` from `https://github.com/SyafiqHadzir/Hunspell-MS` (DBP/MIMOS-derived Malaysian Malay, GPLv3 — record the licence in `backend/tsearch/NOTICE`). Convert to what Postgres requires: `iconv -f ISO-8859-1 -t UTF-8`, rewrite the `SET ISO8859-1` line to `SET UTF-8`, save as `backend/tsearch/ms_my.affix` and `backend/tsearch/ms_my.dict`. **Do not use `hunspell-id`** — Indonesian is explicitly excluded.
2. Author `backend/tsearch/malay.stop` with Malay function words: `yang dan di ke dari untuk dengan pada dalam ini itu adalah ialah akan tidak bukan atau juga oleh kerana serta boleh dapat telah sudah masih hanya saja lagi bagi kepada daripada oleh itu iaitu` (one per line).
3. `install.sh` copies the three files into `/usr/share/postgresql/16/tsearch_data/` (`sudo install -m 644`).
4. `002_textsearch_malay.sql`:
   ```sql
   CREATE TEXT SEARCH DICTIONARY malay_ispell (
     TEMPLATE = ispell, DictFile = ms_my, AffFile = ms_my, StopWords = malay);
   CREATE TEXT SEARCH CONFIGURATION malay (COPY = simple);
   ALTER TEXT SEARCH CONFIGURATION malay
     ALTER MAPPING FOR asciiword, word, hword, hword_part, asciihword, hword_asciipart
     WITH malay_ispell, simple;
   ```
5. **Acceptance for this step**: `SELECT to_tsvector('malay', 'pembiayaan pendidikan yang ditawarkan kepada pelajar');` must return stemmed roots (e.g. `biaya`, `didik`, `tawar`, `ajar`) and must not contain `yang`/`kepada`.
   **Pre-decided fallback**: if `CREATE TEXT SEARCH DICTIONARY` errors on an affix directive, or the acceptance query returns unstemmed tokens, replace the body of `002` with `CREATE TEXT SEARCH CONFIGURATION malay (COPY = simple);` plus a stopword-only `simple`-template dictionary. The configuration **name stays `malay`**, so no other SQL or code changes. Record which branch was taken in `docs/operations.md`.
6. Rationale for two configurations rather than one: the `english` config stems English (`payments` → `payment`) but mangles Malay; `malay` handles Malay affixes and leaves English mostly intact. Indexing both and OR-ing the two tsqueries gives recall in either language for the lexical half of hybrid search, while the dense half (Qwen3, multilingual) covers cross-lingual matches — a Malay question can retrieve an English passage and vice versa.

### Step 4 — Database schema

`003_core_schema.sql` (`:dim` is the psql variable set from `EMBED_DIM`, default 1024):

```sql
CREATE TABLE departments (
  id     serial PRIMARY KEY,
  code   text UNIQUE NOT NULL,
  name   text NOT NULL,
  is_active boolean NOT NULL DEFAULT true);

CREATE TABLE users (
  id            bigserial PRIMARY KEY,
  username      citext UNIQUE NOT NULL,
  full_name     text NOT NULL,
  email         citext,
  password_hash text NOT NULL,
  role          text NOT NULL CHECK (role IN ('viewer','editor','admin')),
  is_active     boolean NOT NULL DEFAULT true,
  created_at    timestamptz NOT NULL DEFAULT now(),
  last_login_at timestamptz);

CREATE TABLE user_departments (
  user_id bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  dept_id int    NOT NULL REFERENCES departments(id) ON DELETE RESTRICT,
  PRIMARY KEY (user_id, dept_id));

CREATE TABLE documents (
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
  deleted_by        bigint REFERENCES users(id));
CREATE UNIQUE INDEX documents_sha256_live_uk ON documents (sha256) WHERE deleted_at IS NULL;
CREATE INDEX documents_dept_status_idx ON documents (dept_id, status);

CREATE TABLE chunks (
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
CREATE INDEX chunks_tsv_gin  ON chunks USING gin (tsv);
CREATE INDEX chunks_hnsw     ON chunks USING hnsw (embedding vector_cosine_ops)
                               WITH (m = 16, ef_construction = 64);
CREATE INDEX chunks_dept_idx ON chunks (dept_id);
```

`004_feedback_schema.sql`:

```sql
CREATE TABLE query_log (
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
CREATE INDEX query_log_user_time_idx ON query_log (user_id, asked_at DESC);

CREATE TABLE answer_feedback (
  id         bigserial PRIMARY KEY,
  query_id   bigint NOT NULL REFERENCES query_log(id) ON DELETE CASCADE,
  user_id    bigint NOT NULL REFERENCES users(id),
  rating     text NOT NULL CHECK (rating IN ('correct','partial','wrong')),
  comment    text,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (query_id, user_id));

CREATE TABLE chunk_feedback (
  query_id   bigint NOT NULL REFERENCES query_log(id) ON DELETE CASCADE,
  chunk_id   bigint NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
  user_id    bigint NOT NULL REFERENCES users(id),
  verdict    text NOT NULL CHECK (verdict IN ('relevant','irrelevant')),
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (query_id, chunk_id, user_id));

CREATE TABLE chunk_stats (
  chunk_id   bigint PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE,
  pos_votes  int NOT NULL DEFAULT 0,
  neg_votes  int NOT NULL DEFAULT 0,
  updated_at timestamptz NOT NULL DEFAULT now());

CREATE TABLE curated_answers (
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
CREATE INDEX curated_hnsw ON curated_answers USING hnsw (embedding vector_cosine_ops);
CREATE INDEX curated_tsv_gin ON curated_answers USING gin (tsv);
CREATE INDEX curated_dept_idx ON curated_answers (dept_id) WHERE is_active;
CREATE UNIQUE INDEX curated_question_dept_uk
  ON curated_answers (dept_id, question_norm) WHERE is_active;

CREATE TABLE query_expansion_cache (
  question_sha256 char(64) PRIMARY KEY,
  ms text NOT NULL, en text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now());
```

`005_seed.sql` inserts the departments supplied at install time (default single row `('UMUM','Umum / General')`) and nothing else; the first admin is created by `scripts/create_admin.py` so the password is hashed by the same code path the app uses.

`chunk_stats` is maintained by two PL/pgSQL triggers in `004`. On `chunk_feedback` insert/update/delete, that chunk's row is recomputed with `INSERT … ON CONFLICT DO UPDATE`. On `answer_feedback` insert/update, the answer-level rating is applied to every chunk id listed in that query's `citations` (`correct` → pos, `wrong` → neg, `partial` → no change). Both weight a vote by the rater's role: `CASE users.role WHEN 'viewer' THEN 1 ELSE 2 END`, so an editor or admin correction moves ranking twice as fast as an end-user vote.


### Step 5 — Embedding service

**5.1 `deploy/rag-embed.service`** — dedicated llama-server; the existing router on :8080 is **not** touched.

```ini
[Unit]
Description=RAG embedding server (Qwen3-Embedding-0.6B)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=ramizal
Group=ramizal
SupplementaryGroups=render video
WorkingDirectory=/opt/rag
Environment=LD_LIBRARY_PATH=/opt/llama.cpp/llama-b10441
Environment=GGML_VK_VISIBLE_DEVICES=0
ExecStart=/opt/llama.cpp/llama-b10441/llama-server \
  --model /opt/rag/models/Qwen3-Embedding-0.6B-Q8_0.gguf \
  --alias qwen3-embedding-0.6b \
  --embedding --pooling last \
  --ctx-size 8192 --batch-size 8192 --ubatch-size 8192 \
  --n-gpu-layers 99 --embd-normalize 2 \
  --host 127.0.0.1 --port 8091 --threads-http 8 --no-webui
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

Flag rationale, all verified against llama.cpp b10441 source:
- `--pooling last` is **mandatory**. The GGUF does not carry a pooling type; without the flag llama.cpp falls back to `NONE` and `/v1/embeddings` returns *"Pooling type 'none' is not OAI compatible"*.
- `--batch-size` must equal `--ubatch-size`: `cparams.n_ubatch = min(n_batch, n_ubatch)` silently clamps `-ub` down to the 2048 default of `-b`.
- `--parallel` is deliberately **omitted**. Left at auto it resolves to 4 slots *with* `kv_unified=true`; passing `-np 4` explicitly leaves KV non-unified and shrinks each slot's context to `n_ctx/4`, silently capping inputs at 2048 tokens.
- `--embd-normalize 2` (the default) L2-normalizes outputs; stated explicitly for auditability.
- GPU headroom: the two chat models already hold 56.1 of the 64 GiB unified budget; this model is 609.5 MiB plus an 8192-token activation buffer. **Contingency**: if the unit fails to allocate on Vulkan, change `--n-gpu-layers 99` to `0` — a 0.6B model runs acceptably on 32 CPU cores, and embedding is pure prompt-processing.

**5.2 Deploy-time EOS probe (blocking — do this before indexing anything).** llama.cpp issue #14234, reproduced on a Vulkan backend, shows Qwen3-Embedding GGUF vectors diverging badly unless `<|endoftext|>` terminates the input, because last-token pooling reads the final token's hidden state. The current GGUF may already set `add_eos_token`. Probe once:
```bash
curl -s 127.0.0.1:8091/tokenize -d '{"content":"test","add_special":true,"with_pieces":true}'
```
If the last piece is **not** `<|endoftext|>`, set `EMBED_APPEND_EOS=true` in `.env` so the client appends the literal string to every input; if it is, leave it `false` (appending would duplicate it). Record the observed result in `docs/operations.md`.

**5.3 `services/embeddings.py`** — provider protocol:
```python
class EmbeddingProvider(Protocol):
    dim: int
    async def embed(self, texts: list[str], *, kind: Literal["query","document"]) -> list[list[float]]: ...
```
`LlamaEmbeddingProvider` (default) POSTs `{EMBED_BASE_URL}/v1/embeddings` with `{"model": EMBED_MODEL, "input": [...], "encoding_format": "float"}`, batches of 32, `httpx.AsyncClient(timeout=120)`, one retry on 5xx/timeout. The query/document asymmetry is **load-bearing** for Qwen3:
- `kind="query"` → prefix each text with exactly
  `Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery:`
  (no space after `Query:`; keep it byte-identical everywhere, including in the eval harness).
- `kind="document"` → **no prefix**.
- If `EMBED_APPEND_EOS`, append `<|endoftext|>` after the text in both cases.
Vectors come back L2-normalized, so no client-side normalization.

`MesoliticaEmbeddingProvider` (selected by `EMBED_PROVIDER=mesolitica`) loads `mesolitica/mistral-embedding-191m-8k-contrastive` (768-dim) with `AutoModel.from_pretrained(..., trust_remote_code=True)` on CPU, pools per the model's own `mistral_contrastive.py`, and L2-normalizes client-side. It exists so Step 9's eval can compare it against Qwen3 on real PTPTN content. Switching providers requires re-embedding (Step 9.4). `mesolitica/llama2-embedding-1b-8k` is **not** implemented: its 4096-dim output exceeds pgvector's 2000-dim index limit.

**5.4 Sanity check before any indexing** (Qwen publishes this reference value): cosine between the *prefixed* query `What is the capital of China?` and the *unprefixed* document `The capital of China is Beijing.` must be ≈ **0.7646**. A value in the 0.1–0.3 range means pooling or EOS handling is wrong — stop and fix before ingesting.

### Step 6 — Ingestion worker (`app/worker.py`, `services/ingest.py`)

Separate process (`rag-worker.service`) because Docling loads torch models (~1 GB RSS) and a conversion blocks for tens of seconds.

**6.1 Claim loop.** Every 2 s:
```sql
UPDATE documents SET status='processing', error_message=NULL
WHERE id = (SELECT id FROM documents WHERE status='pending'
            ORDER BY upload_datetime FOR UPDATE SKIP LOCKED LIMIT 1)
RETURNING *;
```
`FOR UPDATE SKIP LOCKED` keeps this correct if a second worker is ever started. Concurrency stays at **one conversion at a time**: Docling's `StandardPdfPipeline` mutates a per-instance `_page_sizes_by_no` dict during `_build_document` and serializes all PDF access behind a process-global `pypdfium2_lock`, so parallel `convert()` calls on one converter are a real data race with no throughput benefit.

**6.2 Converter, built once at worker start:**
```python
pipeline_options = PdfPipelineOptions(
    do_ocr=True,
    ocr_options=EasyOcrOptions(lang=["en", "ms"]),
    do_table_structure=True,
    table_structure_options=TableStructureOptions(mode=TableFormerMode.ACCURATE),
    document_timeout=180.0,
    accelerator_options=AcceleratorOptions(device=AcceleratorDevice.CPU, num_threads=8),
    artifacts_path="/opt/rag/docling-models",
)
converter = DocumentConverter(
    allowed_formats=[InputFormat.PDF, InputFormat.DOCX, InputFormat.DOC, InputFormat.PPTX,
                     InputFormat.PPT, InputFormat.XLSX, InputFormat.XLS, InputFormat.MD,
                     InputFormat.CSV, InputFormat.HTML, InputFormat.ASCIIDOC,
                     InputFormat.IMAGE, InputFormat.EPUB, InputFormat.EMAIL, InputFormat.VTT],
    format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options)},
)
converter.initialize_pipeline(InputFormat.PDF)   # load models at startup, not on first upload
```
Setting `ocr_options` explicitly is **required**: the default `OcrAutoOptions` probes for engines and, with the packages this project installs, would land on RapidOCR with a Chinese recognizer.

**6.3 Format policy** (from Docling's `FormatToExtensions`, verified):
- Accepted upload extensions: `pdf, docx, dotx, docm, dotm, doc, dot, pptx, potx, ppsx, pptm, potm, ppsm, ppt, pot, pps, xlsx, xlsm, xls, xlt, md, txt, text, csv, html, htm, xhtml, adoc, asciidoc, asc, epub, eml, msg, vtt, jpg, jpeg, png, tif, tiff, bmp, webp`.
- `.txt` **is** supported — Docling maps it to `InputFormat.MD`. There is no `InputFormat.TXT`.
- `.log` and `.rtf` are **not** supported and are rejected at upload with HTTP 415 listing the accepted extensions. (Docling refuses `.log` deliberately: unknown extensions must not be silently treated as Markdown.)
- Arbitrary `.json` is **not** supported (`InputFormat.JSON_DOCLING` accepts only Docling's own serialization) — rejected at upload.
- `.odt/.ods/.odp` are **not** enabled: they need the `odfdo` package, which `docling[standard]` does not install. If PTPTN needs them later, add `odfdo` to requirements and the three `InputFormat` members here.

**6.4 Convert, chunk, embed.**
```python
res = converter.convert(Path(doc["filepath"]), raises_on_error=False)
if res.status not in (ConversionStatus.SUCCESS, ConversionStatus.PARTIAL_SUCCESS):
    -> status='failed', error_message = "; ".join(str(e) for e in res.errors)[:2000]
```
`raises_on_error=False` plus an explicit status branch is required — the default raises `ConversionError` and would kill the loop.

Chunker, built once at worker start:
```python
tokenizer = HuggingFaceTokenizer(
    tokenizer=AutoTokenizer.from_pretrained("/opt/rag/models/qwen3-emb-tokenizer"),
    max_tokens=1024)                     # REQUIRED: Qwen3-Embedding ships no sentence_bert_config.json,
                                         # so docling's auto-derivation raises RuntimeError
chunker = HybridChunker(tokenizer=tokenizer, merge_peers=True)
```
Per chunk: `text = chunker.contextualize(chunk=ch)` (headings + body — this is what gets embedded and stored in `chunks.text`), `heading_path = " > ".join(ch.meta.headings or [])`, `page_no = min({p.page_no for it in ch.meta.doc_items for p in it.prov}, default=None)` — `prov` is empty for non-paginated formats (MD, HTML, CSV, TXT), so guard it. `token_count` from the tokenizer.

Embed with `kind="document"` in batches of 32, then one transaction: `DELETE FROM chunks WHERE document_id=$1`, insert the new rows, `UPDATE documents SET status='ready', chunk_count=…, page_count=res.input.page_count, ingested_at=now()`.

**6.5 Failure and edge handling.** Zero chunks produced (empty file, or an image with no OCR text) → `status='failed'`, `error_message='No extractable text'`. Timeout (`res.has_timeout_errors()`) → `failed` with a timeout message; the file is kept so an editor can retry. Any unexpected exception is caught per document, logged with the document id, marks the row `failed`, and the loop continues. On worker start, rows stuck in `processing` (crash mid-ingest) are reset to `pending`.

### Step 7 — Backend API

**7.1 Configuration** (`app/config.py`, `pydantic-settings`, reads `/opt/rag/.env`), with defaults:
```
DATABASE_URL=postgresql://rag:...@127.0.0.1:5432/rag
JWT_SECRET=<32-byte hex>          JWT_TTL_HOURS=12
STORAGE_ROOT=/opt/rag/storage     MAX_UPLOAD_MB=200
EMBED_PROVIDER=llama              EMBED_BASE_URL=http://127.0.0.1:8091
EMBED_MODEL=qwen3-embedding-0.6b  EMBED_DIM=1024   EMBED_APPEND_EOS=false
CHAT_BASE_URL=http://127.0.0.1:8080   CHAT_MODEL=hauhau-35b
CHAT_MODELS=hauhau-35b,hauhau-27b     CHAT_TEMPERATURE=0.2   CHAT_MAX_TOKENS=1500
CHAT_CONTEXT_TOKENS=12000
RETRIEVE_CANDIDATES=50   TOP_K=8   RRF_K=60   W_VEC=1.0   W_FTS=1.0   W_FEEDBACK=0.25
HNSW_EF_SEARCH=100
QUERY_EXPANSION=true     EXPANSION_TIMEOUT_S=5
CURATED_EXACT_THRESHOLD=0.90   CURATED_CONTEXT_THRESHOLD=0.75
DOCLING_ARTIFACTS_PATH=/opt/rag/docling-models   HF_HOME=/opt/rag/hf
WEB_USER_AGENT=PTPTN-RAG/1.0 (+internal knowledge base)
WEB_TIMEOUT_S=30   WEB_MAX_BYTES=20971520   WEB_CRAWL_DELAY_S=1.0
WEB_RESPECT_ROBOTS=true   WEB_ALLOW_PRIVATE_HOSTS=false   WEB_ALLOWED_PRIVATE_HOSTS=
```

**7.2 Auth & authorization.** `POST /api/auth/login` → `{access_token, token_type:"bearer", user}`; JWT claims `sub` (user id), `role`, `depts` (int list), `exp`. FastAPI dependencies: `current_user`, `require_role("editor")`, `require_role("admin")`, and `dept_scope(user) -> list[int]` returning the user's department ids, or **all active department ids for admins**. Every document and retrieval query takes that list — the department boundary is enforced in SQL, never in the frontend. Also `GET /api/auth/me`, `POST /api/auth/change-password`.

**7.3 Documents** (all dept-scoped):
| Method + path | Role | Behaviour |
|---|---|---|
| `GET /api/documents` | viewer | filters `dept_id`, `status`, `q` (ILIKE on title/filename), paging |
| `POST /api/documents` | editor | multipart `file`,`title`,`description`,`dept_id`; validates extension + `MAX_UPLOAD_MB`, streams to `STORAGE_ROOT/<yyyy>/<mm>/<uuid4><ext>`, computes SHA-256 while streaming, inserts row `status='pending'`, returns **202** `{id, status}` |
| `GET /api/documents/{id}` | viewer | metadata + last error |
| `PATCH /api/documents/{id}` | editor | title/description/dept_id; changing `dept_id` also updates `chunks.dept_id` in the same transaction |
| `POST /api/documents/{id}/file` | editor | replace file: new path, new sha, `status='pending'`, old file moved to `storage/.trash/` |
| `POST /api/documents/{id}/reindex` | editor | delete chunks, `status='pending'` |
| `DELETE /api/documents/{id}` | editor | `deleted_at=now()`, `deleted_by`, `status='deleted'`, chunks deleted, file moved to `storage/.trash/<id>-<filename>` (never unlinked — audit) |
| `GET /api/documents/{id}/download` | viewer | `FileResponse` with the original filename |

Editors are restricted to their own departments; admins to all. Duplicate upload (same SHA-256, not deleted) → **409** with the existing document id.

**7.4 Hybrid retrieval** (`services/retrieval.py`). One SQL statement, preceded by `SET LOCAL hnsw.ef_search = :HNSW_EF_SEARCH`. Filters are repeated inside both branches rather than factored into a shared CTE, because a CTE referenced twice is materialized and would defeat the HNSW index:

```sql
WITH vec AS (
  SELECT c.id, ROW_NUMBER() OVER (ORDER BY c.embedding <=> $1::vector) AS rnk
  FROM chunks c JOIN documents d ON d.id = c.document_id
  WHERE d.status='ready' AND d.deleted_at IS NULL AND c.dept_id = ANY($3::int[])
  ORDER BY c.embedding <=> $1::vector
  LIMIT $4),
fts AS (
  SELECT c.id, ROW_NUMBER() OVER (ORDER BY ts_rank_cd(c.tsv, $2::tsquery) DESC) AS rnk
  FROM chunks c JOIN documents d ON d.id = c.document_id
  WHERE d.status='ready' AND d.deleted_at IS NULL AND c.dept_id = ANY($3::int[])
    AND c.tsv @@ $2::tsquery
  ORDER BY ts_rank_cd(c.tsv, $2::tsquery) DESC
  LIMIT $4),
fused AS (
  SELECT COALESCE(v.id, f.id) AS chunk_id, v.rnk AS vec_rank, f.rnk AS fts_rank,
         $5::float / ($7::float + COALESCE(v.rnk, 1000000)) +
         $6::float / ($7::float + COALESCE(f.rnk, 1000000)) AS base
  FROM vec v FULL OUTER JOIN fts f ON f.id = v.id)
SELECT c.id AS chunk_id, c.document_id, c.text, c.heading_path, c.page_no,
       d.title, d.dept_id, d.original_filename, d.upload_datetime,
       fu.vec_rank, fu.fts_rank,
       fu.base * (1 + $8::float *
           tanh((COALESCE(s.pos_votes,0) - COALESCE(s.neg_votes,0)) / 3.0)) AS score
FROM fused fu
JOIN chunks c    ON c.id = fu.chunk_id
JOIN documents d ON d.id = c.document_id
LEFT JOIN chunk_stats s ON s.chunk_id = c.id
ORDER BY score DESC
LIMIT $9;
```
Parameters: `$1` query vector, `$2` tsquery, `$3` allowed dept ids, `$4` `RETRIEVE_CANDIDATES`, `$5` `W_VEC`, `$6` `W_FTS`, `$7` `RRF_K`, `$8` `W_FEEDBACK`, `$9` `TOP_K`. The feedback factor is bounded to [0.75, 1.25] by construction, so votes reorder near-ties but can never promote an irrelevant chunk over a strong match.

**7.5 Bilingual query handling** (`text.py`, `services/expansion.py`).
- tsquery = `websearch_to_tsquery('english', q_en) || websearch_to_tsquery('malay', q_ms) || websearch_to_tsquery('simple', q_raw)` (`||` is tsquery OR). If every branch is empty (stopword-only input), skip the `fts` branch and run vector-only.
- `q_ms`/`q_en` come from expansion: one non-streaming call to `CHAT_MODEL` with a fixed system prompt — *"Translate the user's question. Reply with JSON only: {\"ms\": \"<question in Bahasa Melayu>\", \"en\": \"<question in English>\"}. Keep proper nouns, numbers and acronyms unchanged."* — `temperature=0`, `EXPANSION_TIMEOUT_S=5`, result cached in `query_expansion_cache` keyed by SHA-256 of the question. On timeout, parse failure, or `QUERY_EXPANSION=false`, both fall back to the raw question; retrieval still works because the dense channel is cross-lingual on its own.
- The dense channel embeds **only the original question** (Qwen3 is cross-lingual; averaging translations blurs the vector).

**7.6 Chat** — `POST /api/chat` returns `text/event-stream`. Sequence:
1. Expand (7.5), embed the question with `kind="query"`, run 7.4.
2. Retrieve `curated_answers` hybridly within the user's departments (Step 9.4), keep the top 3. If the best cosine ≥ `CURATED_EXACT_THRESHOLD`, emit a `verified` SSE event carrying that answer, its curator and its timestamp, and pin it into the LLM context as `[V1]`; anything ≥ `CURATED_CONTEXT_THRESHOLD` is pinned as `[V1..V3]` without the event.
3. Emit the `citations` event — this is the "where did this come from" payload the UI renders (Step 8.3). Each entry:
   `{n, chunk_id, document_id, title, original_filename, dept_code, page_no, heading_path, snippet, score, vec_rank, fts_rank, matched_by}` where `matched_by` is `"vector"`, `"keyword"`, or `"both"`, derived from which of `vec_rank`/`fts_rank` is non-null. `snippet` is the first 320 characters of the chunk text.
4. Stream `POST {CHAT_BASE_URL}/v1/chat/completions` with `stream:true`, emitting a `token` event per delta.
5. Emit `done` with `{query_id, latency_ms}` and write the `query_log` row (question, dept_ids, model, expanded, answer_md, citations, retrieved, curated_answer_id).

System prompt (fixed, in `services/llm.py`):
> You are the PTPTN knowledge assistant. Answer **only** from the numbered sources below. Cite every claim with its source marker like `[3]`. If the sources do not contain the answer, say so plainly and do not guess. **Reply in the same language as the user's question** (Bahasa Melayu or English). Sources marked `[V]` are answers verified by a PTPTN editor — prefer them over document extracts when they conflict.

Each source is rendered into the prompt as `[n] {title} — {heading_path} (p.{page_no})\n{text}`. Context is capped at `CHAT_CONTEXT_TOKENS` by dropping the lowest-scoring sources first.

Errors mid-stream emit an `error` event and are stored in `query_log.error`. Because the browser must send a bearer token, the frontend consumes this with `fetch` + `ReadableStream`, not `EventSource`.

`POST /api/search` runs steps 1 and 3 only and returns the ranked chunks as JSON — used by the Library "test retrieval" panel and by the eval harness.

**7.7 Exports** — `GET /api/exports/{query_id}?format=pdf|docx|xlsx|pptx|txt|md&include_sources=true|false`. The answer is re-rendered from the stored `query_log.answer_md` and `query_log.citations`, so an export always matches what was recorded and audited. `include_sources` defaults to `true` and is passed from the UI's source toggle. 404 if the query belongs to another user (admins may export any).

`exporters/blocks.py` parses the answer once with `markdown-it-py` into a block list — `heading(level,text)`, `paragraph(spans)`, `bullet_list(items)`, `ordered_list(items)`, `code(text)`, `table(header,rows)` — and each writer consumes that list:
- `pdf.py` — reportlab platypus (`SimpleDocTemplate`, `Paragraph`, `ListFlowable`, `Table`), A4, header with question + timestamp + user, and a numbered **"Sumber / Sources"** section listing document title, department, page, heading path and snippet for every citation.
- `docx.py` — python-docx with built-in `Heading 1..3`, `List Bullet`, `List Number` styles; same Sources section.
- `xlsx.py` — openpyxl: sheet `Answer` (col A block type, col B text, wrapped) and sheet `Sources` (n, document, department, page, heading, snippet, matched_by, score).
- `pptx.py` — python-pptx: title slide (question), one bullet slide per H2 section (max 6 bullets, overflow onto a new slide), final Sources slide.
- `txt.py` — raw markdown for `md`; plain-text flattening for `txt` (headings underlined, bullets `- `, tables as TSV), with a `Sumber / Sources` block appended.
When `include_sources=false` the Sources section/sheet/slide is omitted entirely. All return `StreamingResponse` with `Content-Disposition: attachment; filename="jawapan-{query_id}.{ext}"`.

**7.8 Feedback, history and curated Q&A endpoints** (behaviour in Step 9):
| Method + path | Role | Behaviour |
|---|---|---|
| `POST /api/feedback/answer` | viewer | upsert `answer_feedback` for `{query_id, rating, comment?}`; 403 if the query is outside the caller's departments |
| `POST /api/feedback/chunk` | viewer | upsert `chunk_feedback` for `{query_id, chunk_id, verdict}` |
| `GET /api/queries` | editor | paged past-prompt history, dept-scoped, filters `from,to,user_id,dept_id,rating,curated,q` |
| `GET /api/feedback/queue` | editor | past prompts whose latest rating is `wrong`/`partial` with no curated answer, oldest first |
| `GET /api/curated` | editor | paged list of curated Q&A, filters `dept_id`, `source`, `q`, `is_active` |
| `POST /api/curated` | editor | create from a curation dialog (`source='manual'`), embeds the question |
| `PATCH /api/curated/{id}` / `DELETE /api/curated/{id}` | editor | edit (re-embeds if the question changed) / deactivate |
| `POST /api/curated/import` | editor | XLSX bulk import, returns a per-row report |
| `GET /api/curated/template.xlsx` | editor | generated import template |
| `GET /api/admin/stats` | editor | dashboard counters |

Viewers may rate only their own queries; editors and admins may rate and curate anything inside their departments.



### Step 8 — Angular frontend (`frontend/`)

`ng new rag-web --standalone --routing --style=scss --ssr=false`, then `ng add @angular/material`. Build output `frontend/dist/rag-web/browser` is what FastAPI serves. `proxy.conf.json` maps `/api` → `http://ainux:8088` for `ng serve` during development.

**8.1 Core.** `core/auth.service.ts` (login, token in `localStorage` under `rag_token`, decoded user signal), `core/auth.interceptor.ts` (adds `Authorization: Bearer`, redirects to `/login` on 401), `core/role.guard.ts` (`canActivate` with a `roles` route data array), `core/api.service.ts` (typed wrappers).

**8.2 Routes.**
| Path | Component | Guard |
|---|---|---|
| `/login` | `LoginComponent` | — |
| `/ask` (default) | `AskComponent` | authenticated |
| `/library` | `LibraryComponent` | authenticated (upload/edit controls only for editor/admin) |
| `/admin/users` | `UsersComponent` | admin |
| `/admin/departments` | `DepartmentsComponent` | admin |
| `/admin/review` | `ReviewComponent` (tabs: Sejarah, Perlu Semakan, Perpustakaan Soalan) | editor, admin |
| `/web-sources` | `WebSourcesComponent` | editor, admin |

**8.3 `AskComponent` — the answer surface.**
- Prompt textarea, department multi-select (defaults to all of the user's departments), model select (`hauhau-35b` / `hauhau-27b`), Ask button.
- `chat.service.ts` calls `POST /api/chat` with `fetch` + `ReadableStream`, parses SSE frames, and appends deltas to a signal. `EventSource` cannot carry the bearer token, so it is not used.
- Answer rendered from markdown with `marked` + `DomSanitizer.sanitize`. Inline `[n]` markers are turned into clickable chips that scroll to and highlight source *n*.
- **Source display toggle** (the requested control): a `mat-slide-toggle` labelled **"Tunjuk sumber / Show sources"** in the answer toolbar, bound to `showSources`, persisted in `localStorage` under `rag_show_sources`, default **on**.
  - On → a "Sumber / Sources" panel under the answer, one expandable card per citation showing `[n]`, document title, department code, page number, heading path, the matched snippet, a `matched_by` badge (`Vektor` / `Kata kunci` / `Kedua-dua`), the relevance score, plus **Buka dokumen** (`GET /api/documents/{id}/download`) and per-source *relevant / not relevant* buttons (Step 9.1).
  - Off → the panel is hidden and the inline `[n]` chips render as plain text; the citation data is still received and still stored server-side.
  - The toggle state is also sent as `include_sources` on export requests, so a hidden-sources view exports without the Sources section.
- A `verified` event renders a distinct **"Jawapan Disahkan / Verified answer"** card above the streamed answer, showing who curated it and when.
- Feedback row under every answer, rendered by the shared `RatingComponent` (`@Input() queryId`, `@Input() current: 'correct'|'partial'|'wrong'|null`, `@Output() rated`): a **thumb-up** icon button, a **thumb-down** icon button, and a **"Separa betul"** chip; the selected state is highlighted, clicking the active one again is a no-op, clicking the other switches the rating, and thumb-down opens an optional comment field. This same component is reused on the history rows and in the curation dialog (Step 9.2), so rating behaviour is identical everywhere.
- Export split-button → PDF / DOCX / TXT / MD / XLSX / PPTX, hitting `GET /api/exports/{query_id}?format=…&include_sources=…` and triggering a browser download.

**8.4 `LibraryComponent`.** `mat-table` of documents: title, department, uploader, upload datetime, size, status chip, chunk count. Filters for department, status and free text. Editors get an upload dialog (file picker with the accepted-extension list, title, description, department), plus row actions Edit, Replace file, Reindex, Delete (confirm dialog), and a Test-retrieval drawer that calls `POST /api/search` and shows ranked chunks with their scores. Rows in `pending`/`processing` poll `GET /api/documents/{id}` every 3 s until terminal.

**8.5 Admin.** `UsersComponent`: create/edit user (username, full name, password, role, department multi-select), deactivate. `DepartmentsComponent`: create/rename/deactivate. `ReviewComponent`: the three tabs and the stats strip described in Step 9.2, 9.3 and 9.6 — history of past prompts with inline thumb rating and a curate action, the needs-review queue, and the Q&A library with XLSX import and template download.

### Step 9 — Feedback, curation, and measurable improvement

This is the answer to *"how do I tell the system an answer is right or wrong, and how does it get better?"* There is no weight training: the chat models are shared with other services on the box, and for a document QA system the wins come from retrieval quality and curated knowledge, both of which are immediate and reversible.

**9.1 Capture — thumbs, everywhere an answer is shown.**
- *Answer level*: `POST /api/feedback/answer` `{query_id, rating: 'correct'|'partial'|'wrong', comment?}` → upsert into `answer_feedback` (unique per `query_id`+`user_id`, so re-clicking changes a rating instead of stacking). The UI control is a **thumb-up** button (`correct`), a **thumb-down** button (`wrong`) and a smaller **"Separa betul"** chip (`partial`), with an optional comment box that opens on thumb-down. The same control component is reused in three places: under a freshly streamed answer in `/ask`, on every row of the history list, and inside the curation dialog.
- *Source level*: `POST /api/feedback/chunk` `{query_id, chunk_id, verdict: 'relevant'|'irrelevant'}` → upsert into `chunk_feedback`. These buttons live on each source card in the Sources panel, so a user who can see where an answer came from can also say which parts were actually useful.
- **Anyone with access to the query may rate it**: the author rates their own answers; editors and admins rate any query inside their departments, including old ones (9.2). Ratings are per user, so an editor's verdict never overwrites the original user's.
- Votes are **role-weighted** in the `chunk_stats` triggers: a `viewer` rating contributes 1, an `editor` or `admin` rating contributes 2. Rationale: the review pages exist so knowledge owners can correct the crowd, and their judgement should move ranking faster than an end user's.

**9.2 Review past prompts — `/admin/review` (editor + admin, department-scoped).** One page, two tabs, backed by two endpoints:
- `GET /api/queries?from=&to=&user_id=&dept_id=&rating=up|down|partial|unrated|any&curated=yes|no&q=&page=` — paged history of `query_log` joined with its latest ratings and curation state, newest first, restricted to the caller's departments. Each row expands to show the full question, the stored answer (rendered markdown), the stored sources, who asked and when, the model used, and latency.
  The **Sejarah / History** tab renders this list with the filter bar, the thumb controls from 9.1 inline on each row, and a **Perbaiki jawapan / Curate** button.
- `GET /api/feedback/queue` — the subset that needs attention: latest rating is `wrong` or `partial` and no `curated_answers` row references the query. The **Perlu Semakan / Needs review** tab renders this, oldest-first so nothing rots.
Both tabs open the same curation dialog: pre-filled with the question and the generated answer, editable answer body, department, and a document picker for `source_document_ids`. Saving calls `POST /api/curated`, which embeds the question with `kind="query"` and inserts a `curated_answers` row with `origin_query_id` and `source='manual'`. `PATCH`/`DELETE /api/curated/{id}` edit or deactivate. A new curated answer takes effect on the *next* question — no reindex, no restart.

**9.3 Import a standard question-and-answer workbook — `POST /api/curated/import`** (editor + admin; multipart `file` + optional `dept_id`, `sheet`, `in_eval` (default `true`)). This is how PTPTN's existing sample Q&A spreadsheets become system knowledge.
- Parsed with **openpyxl** (already a dependency). Row 1 is the header; matching is case-insensitive and whitespace-trimmed, and accepts either language:
  | Field | Accepted headers | Required |
  |---|---|---|
  | question | `question`, `soalan` | yes |
  | answer | `answer`, `jawapan` | yes |
  | department code | `dept_code`, `jabatan` | no — falls back to the `dept_id` form field |
  | source documents | `source_documents`, `dokumen_sumber` (comma-separated document ids or exact original filenames) | no |
  | external reference | `ref`, `rujukan` (stored in `curated_answers.ext_ref`) | no |
  Unknown columns are ignored. A missing `question`/`answer` header aborts the whole import with **400** naming the headers that were found.
- Per row: blank rows are skipped silently; an empty question or answer is reported as an error for that row and the rest continue; an unresolvable `dept_code`, or one outside the caller's departments, is an error for that row; unresolvable source-document references are dropped with a warning while the row still imports.
- **Dedupe rule, in order**: if an active curated answer in the same department has a question equal after `lower(btrim(regexp_replace(question,'\s+',' ','g')))` → update its answer, `updated_at`, and sources (`status: updated`); else if the new question's cosine to an existing active question in the same department is ≥ **0.97** → update that row (`status: updated`); else insert (`status: created`). Question embeddings for the whole file are computed in batches of 32 before the dedupe pass.
- Response `200`: `{created, updated, skipped, errors, rows: [{row, status, message, curated_id?}]}`, rendered as a result table in the upload dialog. The whole import runs in **one transaction**: any row-level error is reported but does not roll back the successful rows; only a header failure or a database error aborts.
- `GET /api/curated/template.xlsx` streams a generated workbook containing exactly the header row (`soalan`, `jawapan`, `jabatan`, `dokumen_sumber`, `rujukan`) plus one filled example row, so users never have to guess the format.
- Imported rows carry `source='import'` and `in_eval` from the form field, which puts them straight into the eval set (9.5).
- UI: a **Perpustakaan Soalan / Q&A Library** tab on `/admin/review` — table of `curated_answers` (question, department, source badge `manual`/`import`, in-eval flag, updated_at, active toggle), an **Import XLSX** button opening the upload dialog with a **Muat turun templat** link, plus inline edit and deactivate.

**9.4 Apply — how curated knowledge reaches an answer.** `curated_answers` is retrieved with the *same* hybrid method as documents (Step 7.4 restricted to `curated_answers`: cosine on `embedding` + `ts_rank_cd` on its `tsv`, fused with RRF), top 3 within the caller's departments:
1. Best cosine ≥ `CURATED_EXACT_THRESHOLD` (0.90) → the answer is shown directly as a **Jawapan Disahkan / Verified answer** card and pinned into the LLM context as `[V1]`.
2. Anything ≥ `CURATED_CONTEXT_THRESHOLD` (0.75) → pinned into the context as `[V1..V3]` without the card. The system prompt tells the model to prefer `[V]` sources on conflict.
3. **Vote-weighted ranking** on document chunks (Step 7.4): `score = rrf × (1 + 0.25·tanh((pos−neg)/3))`. Three net positive votes give a chunk ≈ +19 %, three net negatives ≈ −19 %; the factor saturates, so votes reorder near-ties and can never lift an irrelevant chunk into an unrelated answer.

**9.5 Measure — `backend/app/scripts/eval.py`.** Without this, "better" is a feeling.
- Eval questions come from two sources, `--source db|yaml|both` (default `both`): every `curated_answers` row with `in_eval = true` (this is what makes the imported PTPTN sample workbook the benchmark), and `backend/eval/questions.yaml` for hand-written cases (`- id: q001, question: "...", lang: ms|en, expected_document_ids: [12, 30], expected_answer: "..."`).
- `python -m app.scripts.eval --top-k 10` runs retrieval for every question as a synthetic admin (all departments) and reports, over the pairs that declare `expected_document_ids`/`source_document_ids`, **recall@5**, **recall@10** and **MRR**; and over *all* pairs, the **answer-similarity pass rate** — cosine between the embedding of the generated answer and of the golden answer, counted as a pass at ≥ **0.75**. `--no-answers` skips generation and reports retrieval metrics only (fast).
- Every run appends one row to `eval/history.csv`: timestamp, git commit, `EMBED_PROVIDER`, `EMBED_MODEL`, chunk `max_tokens`, `W_VEC`, `W_FTS`, `RRF_K`, `W_FEEDBACK`, question count, recall@5, recall@10, MRR, answer-similarity pass rate. Tuning any knob without a before/after row in this file is not allowed by the runbook.
- **Embedding bake-off procedure** (this is how the Mesolitica option gets decided on real data): run the eval on the Qwen3 index; then `EMBED_PROVIDER=mesolitica EMBED_DIM=768 python -m app.scripts.reembed --confirm`, which drops the `chunks`/`curated_answers` embeddings, alters both columns to `vector(768)`, rebuilds both HNSW indexes, requeues every document as `pending`, waits for the worker, re-embeds curated answers, and re-runs eval. **Decision rule: keep Mesolitica only if it beats Qwen3 by ≥ 3 points recall@5 on the bilingual set; otherwise revert to Qwen3.** Mesolitica repos carry no declared licence — clear that with PTPTN before adopting one.
- `docs/feedback-loop.md` documents the loop in plain language for operators: rate answers → review history weekly → curate the bad ones → import new sample Q&A workbooks → check `eval/history.csv` monthly → change weights or chunk size only with eval evidence.

**9.6 Admin visibility.** `GET /api/admin/stats` returns ratings by day for the last 30 days (up / partial / down / unrated), the 10 most down-voted chunks with their documents (candidates for a better source upload), documents never cited in any answer, and the count of unreviewed queries. Rendered as a stats strip at the top of `/admin/review`.

### Step 10 — Web sources (scraper)

Editors and admins register URLs; the worker fetches them, extracts the readable content, and feeds the result through the **existing** document pipeline, so scraped pages inherit chunking, embedding, hybrid search, department scoping, citations and deletion without any new retrieval code.

**10.1 Endpoints** (`routers/web_sources.py`, editor + admin, department-scoped exactly like documents):
| Method + path | Behaviour |
|---|---|
| `GET /api/web-sources` | list with `dept_id`, `is_enabled`, `q` filters; includes last run summary |
| `POST /api/web-sources` | create `{url, title, description, dept_id, mode, max_depth, max_pages, include_patterns, exclude_patterns, follow_documents, schedule}`; validates the URL (10.5) and returns **400** on rejection |
| `PATCH /api/web-sources/{id}` | update any of the above, including `is_enabled` (this is the disable switch) |
| `DELETE /api/web-sources/{id}?purge_documents=true` | delete the source; `purge_documents` (default `true`) soft-deletes its documents through the same path as a manual delete (chunks removed, files moved to `storage/.trash/`) |
| `POST /api/web-sources/{id}/run` | queue an immediate run: sets `next_run_at = now()`; **409** if the source is disabled or a run is already `running` |
| `GET /api/web-sources/{id}/runs` | last 50 runs with counters and error text |
| `GET /api/documents?web_source_id=` | existing endpoint gains this filter so the UI can show what a source produced |

**10.2 Schema** (`006_web_sources.sql`):
```sql
CREATE TABLE web_sources (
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

CREATE TABLE web_source_runs (
  id bigserial PRIMARY KEY,
  web_source_id bigint NOT NULL REFERENCES web_sources(id) ON DELETE CASCADE,
  started_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz,
  status text NOT NULL DEFAULT 'running'
         CHECK (status IN ('running','success','partial','failed')),
  pages_fetched int NOT NULL DEFAULT 0, pages_changed int NOT NULL DEFAULT 0,
  pages_failed  int NOT NULL DEFAULT 0, documents_created int NOT NULL DEFAULT 0,
  documents_updated int NOT NULL DEFAULT 0, documents_deleted int NOT NULL DEFAULT 0,
  error text);
CREATE INDEX web_source_runs_src_idx ON web_source_runs (web_source_id, started_at DESC);
```
`003_core_schema.sql` gains these columns on `documents`, because scraped pages are ordinary documents:
```sql
  origin        text NOT NULL DEFAULT 'upload' CHECK (origin IN ('upload','web')),
  source_url    text,
  web_source_id bigint REFERENCES web_sources(id) ON DELETE SET NULL,
  http_etag     text,
  http_last_modified text,
  last_fetched_at timestamptz
```
plus `CREATE UNIQUE INDEX documents_source_url_live_uk ON documents (source_url) WHERE source_url IS NOT NULL AND deleted_at IS NULL;`. `uploader_id` on a scraped document is the user who created the web source. Ordering note: `006` is applied after `003`, so the `web_source_id` foreign key is added there with `ALTER TABLE documents ADD CONSTRAINT …`.

**10.3 Fetch and extract** (`services/scraper.py`, run inside `rag-worker`):
1. Each loop tick, after document ingestion has nothing pending, claim one source with `SELECT … FROM web_sources WHERE is_enabled AND next_run_at <= now() ORDER BY next_run_at FOR UPDATE SKIP LOCKED LIMIT 1`, insert a `web_source_runs` row, and crawl. Document ingestion always has priority, so a large crawl never starves uploads.
2. Frontier: BFS from the seed URL. `mode='page'` visits only the seed. `mode='site'` follows links whose absolute URL has the **same host** and starts with the seed's directory path, up to `max_depth` and `max_pages`, in-order, applying `include_patterns` (if non-empty, at least one must match) then `exclude_patterns` (any match rejects). Links are extracted with `BeautifulSoup(html, "html.parser")` (`beautifulsoup4` is already installed as a Docling dependency), normalized with `urljoin` and stripped of fragments and of `utm_*` query parameters.
3. `robots.txt` is honoured when `WEB_RESPECT_ROBOTS=true` (default): fetched once per host with `urllib.robotparser`, using the configured user agent; a 4xx/unreachable `robots.txt` means allow-all, which is the standard interpretation.
4. Fetch with `httpx` — `follow_redirects=True`, `timeout=WEB_TIMEOUT_S`, `headers={"User-Agent": WEB_USER_AGENT}`, `If-None-Match`/`If-Modified-Since` from the stored document when re-crawling, streamed abort past `WEB_MAX_BYTES`, `WEB_CRAWL_DELAY_S` sleep between requests to the same host. **`WEB_USER_AGENT` must not be left at the library default**: `https://www.ptptn.gov.my/` returns **403** to curl's default agent and **200** to any custom agent (verified), so the default is `PTPTN-RAG/1.0 (+internal knowledge base)`.
5. `304 Not Modified`, or a body whose SHA-256 equals the stored `documents.sha256` → count as fetched, not changed; only `last_fetched_at` is updated. `404`/`410` on a URL that already has a document → soft-delete that document (chunks removed, file to `.trash/`) and increment `documents_deleted`. Other 4xx/5xx increment `pages_failed`; a run with any failure but at least one success ends `partial`, all-failed ends `failed`.
6. HTML bodies go through `trafilatura.extract(html, output_format="markdown", include_tables=True, include_comments=False, url=page_url)`. Boilerplate stripping matters: raw navigation and footers otherwise dominate the chunks. If extraction returns `None` or fewer than 200 characters, fall back to Docling's own HTML backend on the raw file. Both the extracted `<uuid>.md` (what gets ingested) and the raw `<uuid>.html` (audit trail) are written to `STORAGE_ROOT/web/<yyyy>/<mm>/`.
7. Non-HTML responses whose content type is a supported document type (`application/pdf`, the Office types) are saved with their real extension and ingested unchanged — only when `follow_documents` is true, and they count against `max_pages`. Any other content type is skipped.
8. For each changed page: upsert the `documents` row keyed on `source_url` (title from `<title>` or the trafilatura metadata, `description` = the source's description, `origin='web'`, `dept_id` from the source), set `status='pending'`, and let the normal ingestion loop pick it up. Counters land in the run row; `next_run_at` becomes `now() + 1 day` / `+ 7 days` / `NULL`-equivalent (`'infinity'`) for `manual`.

**10.4 Configuration keys** added to `.env`:
```
WEB_USER_AGENT=PTPTN-RAG/1.0 (+internal knowledge base)
WEB_TIMEOUT_S=30   WEB_MAX_BYTES=20971520   WEB_CRAWL_DELAY_S=1.0
WEB_RESPECT_ROBOTS=true   WEB_ALLOW_PRIVATE_HOSTS=false   WEB_ALLOWED_PRIVATE_HOSTS=
```

**10.5 URL validation (SSRF guard — mandatory).** This box also runs llama-server on `127.0.0.1:8080` and open-webui on `:8081`, so an unvalidated fetcher would let any editor read internal services. `validate_url()` runs on create, on update, and again on **every** URL before it is fetched (redirect targets and crawled links included):
- scheme must be `http` or `https`; anything else → 400 `"Only http and https URLs are allowed"`;
- resolve the host with `socket.getaddrinfo` and reject every address for which `ipaddress.ip_address(a).is_private / is_loopback / is_link_local / is_reserved / is_multicast` is true → 400 `"URL resolves to a private or loopback address"`;
- the check is skipped only for hosts listed in `WEB_ALLOWED_PRIVATE_HOSTS` (comma-separated), or entirely when `WEB_ALLOW_PRIVATE_HOSTS=true`, which exists so PTPTN can point the scraper at an intranet portal deliberately.

**10.6 UI — `/web-sources` (`WebSourcesComponent`, editor + admin).** `mat-table` of sources: title, URL (opens in a new tab), department, mode, schedule, **enabled** slide-toggle (immediate `PATCH`), last run status chip with timestamp, document count. Actions: **Tambah URL** (dialog with all creation fields, live validation errors from the API), Edit, **Jalankan sekarang / Run now**, Delete (confirm dialog with a "also remove its documents" checkbox, default checked), and an expandable run-history panel. Rows with a `running` status poll `GET /api/web-sources/{id}/runs` every 5 s. In the Library and in answer source cards, `origin='web'` documents show a link icon with the live `source_url` instead of the download link.

### Step 11 — Packaging and deployment

**11.1 `deploy/rag-api.service`** — `ExecStart=/opt/rag/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8088 --workers 2 --proxy-headers`, `WorkingDirectory=/opt/rag/backend`, `EnvironmentFile=/opt/rag/.env`, `User=ramizal`, `After=network-online.target postgresql.service rag-embed.service`.
**11.2 `deploy/rag-worker.service`** — `ExecStart=/opt/rag/.venv/bin/python -m app.worker`, same user/dir/env, `After=… rag-embed.service`, `Restart=always`, `RestartSec=5`. This process runs both document ingestion and web scraping.
**11.3 `deploy/deploy.sh`** (run from the workstation): `rsync -az --delete --exclude .git --exclude .venv --exclude node_modules --exclude 'frontend/dist' --exclude storage ./ ainux:/opt/rag/` then `ssh ainux 'cd /opt/rag && bash deploy/install.sh && sudo systemctl restart rag-api rag-worker'`.
**11.4 `install.sh` tail**: `npm ci && npx ng build --configuration production` in `frontend/`, `sudo install -m 644 deploy/*.service /etc/systemd/system/`, `sudo systemctl daemon-reload`, `sudo systemctl enable --now rag-embed rag-api rag-worker`.
**11.5 `main.py` static mount**: `/api/*` routers first, then `app.mount("/", StaticFiles(directory=".../frontend/dist/rag-web/browser", html=True))`, plus a catch-all that returns `index.html` for unknown non-`/api` paths so Angular's client-side routes deep-link correctly.


---

## Critical files & anchors

| Path | What lives there | Why it is easy to get wrong |
|---|---|---|
| `/opt/llama.cpp/models.ini`, `/opt/llama.cpp/serve-router.sh` | existing chat router config | **Read-only for this project.** Restarting or editing it interrupts open-webui and other consumers. The RAG embedding model gets its own process on :8091. |
| `backend/app/services/retrieval.py` | the hybrid SQL of Step 7.4 | filters must be repeated in both branches (a twice-referenced CTE is materialized and kills the HNSW index); `hnsw.ef_search` must be set per transaction |
| `backend/app/services/embeddings.py` | query prefix, EOS handling, batching | the `Instruct: …\nQuery:` prefix on queries and *no* prefix on documents is what makes Qwen3 retrieval work; the same prefix must be used by `scripts/eval.py` and `reembed.py` |
| `backend/migrations/002_textsearch_malay.sql` + `backend/tsearch/` | Malaysian Malay ispell dictionary and stopwords | the config **must** be named `malay` in both the primary and fallback branch, because `chunks.tsv` is a generated column referencing it; changing the config later requires dropping and recreating that column |
| `backend/app/worker.py`, `backend/app/services/scraper.py` | Docling converter/chunker lifetime; crawl loop and URL validation | build converter and chunker **once**, convert **one document at a time**, `raises_on_error=False`, `HuggingFaceTokenizer(max_tokens=…)` explicit for Qwen3; `validate_url()` must run again on every redirect target and crawled link, not only on create |

---

## Verification

Run in order on `ainux` unless noted. Every command assumes `set -a; . /opt/rag/.env; set +a`.

**V1 — pgvector and text search.**
```bash
psql "$DATABASE_URL" -c "SELECT extversion FROM pg_extension WHERE extname='vector';"      # 0.6.0
psql "$DATABASE_URL" -c "SELECT to_tsvector('malay','pembiayaan pendidikan yang ditawarkan kepada pelajar');"
psql "$DATABASE_URL" -c "SELECT to_tsvector('english','the loan repayments were deferred');"
```
Expect the Malay output to contain stemmed roots and to exclude `yang`/`kepada`. If the ispell dictionary refused to load, the Step 3.5 fallback must already be in place and `docs/operations.md` must say so.

**V2 — embedding server correctness.**
```bash
systemctl is-active rag-embed
curl -s 127.0.0.1:8091/v1/models | jq -r '.data[].id'          # qwen3-embedding-0.6b
/opt/rag/.venv/bin/python - <<'PY'
import httpx, numpy as np
P="Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery:"
r=httpx.post("http://127.0.0.1:8091/v1/embeddings",
  json={"model":"qwen3-embedding-0.6b",
        "input":[P+"What is the capital of China?","The capital of China is Beijing."]},
  timeout=60).json()
a,b=[np.array(d["embedding"]) for d in r["data"]]
print(len(a), float(a@b))
PY
```
Expect `1024` and a cosine of **≈0.76** (Qwen's published reference is 0.7646). Anything near 0.1–0.3 means pooling or EOS handling is wrong — fix before ingesting. Re-run after flipping `EMBED_APPEND_EOS` if the Step 5.2 probe said the EOS token is not added automatically.

**V3 — ingestion end to end.** Upload a real bilingual PTPTN PDF and a `.txt` file through the Library UI as an editor, then:
```bash
psql "$DATABASE_URL" -c "SELECT id,title,status,page_count,chunk_count,left(coalesce(error_message,''),80) FROM documents ORDER BY id DESC LIMIT 5;"
psql "$DATABASE_URL" -c "SELECT count(*) FROM chunks WHERE embedding IS NOT NULL;"
```
Both rows must reach `status='ready'` with `chunk_count > 0`. Also upload a `.log` file and confirm the API rejects it with **415** and a message listing the accepted extensions.

**V4 — hybrid retrieval, both languages, cross-lingual.** With a corpus containing an English document about loan repayment, ask in Malay and confirm the English document is retrieved:
```bash
TOKEN=$(curl -s -X POST http://127.0.0.1:8088/api/auth/login \
  -H 'content-type: application/json' -d '{"username":"admin","password":"..."}' | jq -r .access_token)
curl -s -X POST http://127.0.0.1:8088/api/search -H "Authorization: Bearer $TOKEN" \
  -H 'content-type: application/json' \
  -d '{"query":"Bagaimana cara membuat bayaran balik pinjaman?","top_k":5}' | jq '.[] | {title,page_no,score,matched_by}'
```
Pass criteria: ≥1 result, at least one entry with `matched_by` of `vector` or `both` pointing at the English document, and the same question asked in English returning an overlapping top-3. Then run the same query with a keyword that appears verbatim (e.g. an exact scheme name) and confirm at least one `keyword`/`both` hit — that proves the FTS branch is contributing, not just the vector branch.

**V5 — department boundary.** Create user `ujian1` (viewer, dept A only) and a document in dept B. `POST /api/search` as `ujian1` must return **zero** chunks from the dept-B document, and `GET /api/documents/{dept_B_id}` must return 404. This is the security-critical check; do not skip it.

**V6 — answer, sources toggle, export.** In a browser on `http://ainux:8088`, ask a question in Malay:
- the answer streams token by token and is written in Malay;
- inline `[n]` markers appear and the Sources panel lists each source with document title, department, page, heading path, snippet and a `matched_by` badge;
- toggling **Tunjuk sumber / Show sources** off hides the panel and neutralizes the inline chips, and the choice survives a page reload;
- **Buka dokumen** downloads the original file;
- exporting to each of PDF, DOCX, TXT, MD, XLSX, PPTX produces a file that opens cleanly and contains the answer text; with the toggle on, each contains the Sources section/sheet/slide; with it off, none of them do.

**V7 — feedback loop actually changes behaviour.** As a viewer, ask a question and click **👎**; confirm `answer_feedback.rating='wrong'` for that `query_id`. Then, as an editor, open `/admin/review` → **Sejarah** tab, find that same question in the list, rate it **👍** from there, and confirm a *second* `answer_feedback` row exists for the same `query_id` with the editor's `user_id`. Curate a corrected answer from the **Perlu Semakan** tab and ask the *same* question again: a **Jawapan Disahkan** card must appear with the curated text and `query_log.curated_answer_id` must be set on the new row. Separately, mark one source `irrelevant` from three different users and confirm `chunk_stats.neg_votes = 4` (viewer 1 + editor 2 + viewer 1 under the role weighting) and that the chunk drops in `POST /api/search`.

**V8 — eval harness baseline.** With ≥10 questions in `eval/questions.yaml`:
```bash
cd /opt/rag/backend && /opt/rag/.venv/bin/python -m app.scripts.eval --set eval/questions.yaml --top-k 10
```
Must print retrieval recall@5 / recall@10 / MRR **and** the answer-similarity pass rate, and append exactly one row to `eval/history.csv`. This row is the baseline every later tuning change is compared against.

**V9 — services survive reboot.** `sudo systemctl restart rag-embed rag-api rag-worker && sleep 20 && curl -s localhost:8088/api/health` → `{"db":"ok","embed":"ok","llm":"ok"}`, and `systemctl is-enabled rag-embed rag-api rag-worker` → `enabled` for all three.

**V10 — sample Q&A workbook import.** Download the template (`GET /api/curated/template.xlsx`), fill in 5 rows using the Malay headers (`soalan`, `jawapan`, `jabatan`), plus one row with an empty answer and one duplicate of an existing question. Upload it from **Perpustakaan Soalan** as an editor:
```bash
psql "$DATABASE_URL" -c "SELECT count(*) FROM curated_answers WHERE source='import' AND is_active;"
```
Expect the report to show `created: 4, updated: 1, error: 1` (the empty-answer row named with its row number), the counts to match the table, and every imported row to have a non-null `embedding` and `in_eval = true`. Then ask one of the imported questions verbatim in `/ask`: the **Jawapan Disahkan** card must show the imported answer. Finally re-run V8 and confirm the imported pairs are included in the eval totals.

**V11 — web source scraping.** As an editor on `/web-sources`, add `https://www.ptptn.gov.my/` with mode `site`, `max_depth=1`, `max_pages=5`, schedule `weekly`, department set, then press **Jalankan sekarang / Run now**.
```bash
psql "$DATABASE_URL" -c "SELECT status,pages_fetched,pages_changed,documents_created,left(coalesce(error,''),80) FROM web_source_runs ORDER BY id DESC LIMIT 1;"
psql "$DATABASE_URL" -c "SELECT id,title,origin,source_url,status,chunk_count FROM documents WHERE origin='web' ORDER BY id DESC LIMIT 5;"
ls /opt/rag/storage/web/$(date +%Y)/$(date +%m) | head
```
Expect the run to end `status='success'` with `pages_fetched ≥ 1`, the produced documents to reach `status='ready'` with `chunk_count > 0` and a populated `source_url`, and both an `.md` and an `.html` file per page on disk. Ask a question answerable only from that site and confirm the source card shows the page title with its URL. Press **Run now** a second time immediately: `pages_changed` must be `0` and no new documents may be created (unchanged-content skip).
Then attempt to add `http://127.0.0.1:8080/v1/models` as a web source — the API must reject it with **400 "URL resolves to a private or loopback address"** (SSRF guard). Finally disable the source, press Run now, and confirm the API refuses with **409** and no new run row appears.


---

## Assumptions & contingencies

- **`ainux` is the only environment.** No staging host, no containers — the deployment path is rsync + systemd, matching `open-webui.service` and `video_gen.service` on the same box.
- **The chat router on :8080 stays as it is.** If it is ever restarted with `--models-max 1`, answer latency will spike on model swaps but nothing breaks. If PTPTN later wants the RAG app to have a dedicated chat model, add a third systemd unit rather than editing `models.ini`.
- **VRAM.** ~7.9 GiB was free at planning time. If `rag-embed` cannot allocate, set `--n-gpu-layers 0` in the unit (CPU embedding, still fast for 0.6B); if that is not acceptable, drop the router to `--models-max 1`.
- **Malay ispell dictionary may not load into Postgres.** The pre-decided fallback in Step 3.5 keeps the `malay` configuration name with a `simple` + stopwords definition; no schema or code changes are required, and English stemming plus the cross-lingual dense channel still carry bilingual search.
- **Docling model download requires internet on first install** (~530 MB) — verified reachable. If PTPTN later air-gaps the host, copy `/opt/rag/docling-models` and `/opt/rag/hf` from a connected machine and set `HF_HUB_OFFLINE=1`.
- **Embedding model choice is reversible** via `scripts/reembed.py`; the decision rule is in Step 9.4. Re-embedding a corpus of a few thousand documents is an overnight job on this hardware, not a migration.
- **Answer language follows the question.** If PTPTN later wants every answer in Bahasa Melayu regardless of question language, that is a one-line change to the system prompt in `services/llm.py` plus a UI selector — not planned now.
- **Departments are seeded at install** with a single `UMUM` row; the real PTPTN department list is entered through `/admin/departments` by an admin after first login. If the list is supplied before implementation starts, put it in `005_seed.sql` instead.

