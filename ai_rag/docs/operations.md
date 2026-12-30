# Operations runbook — PTPTN RAG Hybrid Knowledge Base

Everything an operator needs, without reading code. Host `ainux`, application directory
`/opt/rag`, service user `ramizal`. Units: `rag-embed`, `rag-api`, `rag-worker`.

Two conventions used throughout:

* Commands prefixed `on ainux` run on the server as `ramizal`.
* `$TOKEN` and `$DB` are set up once per shell:

```bash
# on ainux — the API/DB credentials come out of /opt/rag/.env (mode 600, owned by ramizal)
DB="$(grep -m1 '^DATABASE_URL=' /opt/rag/.env | cut -d= -f2- | tr -d "\"'")"

TOKEN="$(curl -s -X POST http://127.0.0.1:8088/api/auth/login \
  -H 'content-type: application/json' \
  -d '{"username":"admin","password":"<admin-password>"}' \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')"
```

Never `source /opt/rag/.env` in a shell: `WEB_USER_AGENT` contains spaces and parentheses,
which systemd's `EnvironmentFile` parser accepts bare but `sh` does not. `install.sh`
normalises quoting through its own `render_env` helper for exactly this reason; for ad-hoc
use, `grep` the one key you need as above.

---

## 1. First install and redeploy

### From the workstation

```bash
cd <repo root>
bash deploy/deploy.sh                      # -> ainux:/opt/rag, install, restart, health check
bash deploy/deploy.sh --no-build           # skip the Angular build on the host (SKIP_FRONTEND=1)
bash deploy/deploy.sh --host other-host --dir /srv/rag
```

`deploy.sh` does four things: `rsync -az --delete` the repository to
`${RAG_HOST:-ainux}:${RAG_DIR:-/opt/rag}`, run `bash deploy/install.sh` there, restart
`rag-api rag-worker`, then poll `http://127.0.0.1:8088/api/health` for up to 60 s and print
it. The `--delete` exclude list is load-bearing — `.git`, `.venv`, `node_modules`,
`frontend/dist`, `.angular`, `storage`, `models`, `docling-models`, `hf`, `logs`,
`__pycache__`, `.env`, `backend/eval/history.csv`, `.DS_Store`. Everything that exists only
on the server is in it. Do not remove entries.

`rag-embed` is deliberately **not** restarted by either script: it depends on the GGUF file
and nothing else.

### What `install.sh` does, step by step

Run directly on the host with `cd /opt/rag && bash deploy/install.sh`. Every step is
guarded by an "is it already done?" check, so a re-run is fast and destroys nothing.

| Step | Action | Notes |
|---|---|---|
| 1 `step_sanity` | Refuses to run as root; requires `sudo -n`, `psql`, `python3`, `openssl`. Creates `/opt/rag/.env` from `deploy/env.example` if absent, with a generated `JWT_SECRET` (`openssl rand -hex 32`) and `RAG_DB_PASSWORD` (`openssl rand -hex 24`) substituted into `DATABASE_URL`; `chmod 600` either way. Loads the file through the quoting normaliser and asserts `RAG_DB_PASSWORD`, `DATABASE_URL`, `JWT_SECRET` are non-empty | On a fresh `.env` it prints a warning telling you to review departments, chat models and retrieval tuning **before** production |
| 2 `step_pgvector` | Installs `postgresql-16-pgvector` unless `vector.control` already exists in the cluster's extension directory | |
| 3 `step_node` | Installs Node 22 from `deb.nodesource.com` if `node -v` is below 22 | Angular 22 rejects Node 18 |
| 4 `step_dirs` | Creates `storage`, `storage/.trash`, `storage/web`, `models`, `docling-models`, `hf`, `logs`; `chmod 750 storage` | |
| 5 `step_database` | Creates or re-syncs the `rag` role's password from `.env`, creates the `rag` database owned by it, then creates the five extensions **as `postgres`** (`sudo -u postgres psql -d rag`), then verifies `DATABASE_URL` authenticates | `CREATE EXTENSION` is refused for a non-superuser owner; migration 001 keeps its `IF NOT EXISTS` statements and simply no-ops with a NOTICE |
| 6 `step_venv` | Creates `.venv`, installs `backend/requirements.txt` with `--extra-index-url https://download.pytorch.org/whl/cpu`. Skipped when the SHA-256 of `requirements.txt` matches `.venv/.requirements.sha256` | The CPU-only index avoids multi-GB CUDA wheels that are useless on this Vulkan/CPU box |
| 7 `step_tsearch` | `sudo install -m 644` of `ms_my.affix`, `ms_my.dict`, `malay.stop` into `/usr/share/postgresql/16/tsearch_data/`, skipping files already byte-identical | The only directory PostgreSQL will look in |
| 8 `step_models` | Downloads `Qwen3-Embedding-0.6B-Q8_0.gguf` (~609 MiB) and the tokenizer files into `models/`, and the Docling layout + tableformer + easyocr weights (~530 MB) into `docling-models/`, each only if missing | Needs internet on first install |
| 9 `step_migrations` | Creates `schema_migrations`, applies every unapplied `backend/migrations/*.sql` in sort order with `psql -v ON_ERROR_STOP=1 -v dim=$EMBED_DIM`, records each filename only after it succeeded, then **probes the `malay` configuration** over the whole ASCII alphabet plus bilingual English/Malay text | The probe exists because a bad affix flag surfaces lazily, at first ingest, not at `CREATE DICTIONARY`. See §5.3 |
| 10 `step_frontend` | `npm ci` (or `npm install`) when `package-lock.json` changed, then `npx ng build --configuration production` | `SKIP_FRONTEND=1` skips the whole step and leaves the existing bundle |
| 11 `step_units` | `sudo install -m 644 deploy/*.service /etc/systemd/system/`, `daemon-reload`, `enable --now` all three, then restarts only the Python units that were already running | A first install therefore does not start anything twice |
| 12 `probe_eos` + `step_summary` | Waits for `:8091`, calls `/tokenize` and reports the last token piece with the matching `EMBED_APPEND_EOS` advice; then prints unit states, `GET /api/health`, and the admin-account count with the `create_admin` command if there is none | The probe **reports**, it never rewrites `.env` |

Environment knobs for `install.sh`: `SKIP_FRONTEND=1`, `RAG_DB_USER` (default `rag`),
`RAG_DB_NAME` (default `rag`).

### First administrator

```bash
# on ainux
cd /opt/rag/backend && /opt/rag/.venv/bin/python -m app.scripts.create_admin \
  --username admin --full-name 'Administrator' --password '<choose-one>'
```

Optional flags: `--email`, `--role viewer|editor|admin` (default `admin`), `--dept CODE`
(repeatable; default is every active department), `--all-depts`. Minimum password length 8.
The command is **idempotent**: re-running it for an existing username rotates the password
and role instead of failing on the unique index — that is the recovery path for an operator
locked out of the box.

### Where `.env` lives

`/opt/rag/.env`, mode 600, owned by `ramizal`. It is the `EnvironmentFile` for `rag-api` and
`rag-worker` (`rag-embed` has none), and `app/config.py` also reads it directly, so the same
file serves the units and any `python -m app.scripts.*` invocation. Keys are
case-insensitive and unknown keys are ignored.

Quoting rule: values containing any of `space tab ( ) $ ` & | ; < > * ? # ~ ! { } [ ] \ " '`
must be quoted, because `install.sh` re-reads the file through a shell. `install.sh` adds
single quotes automatically when it renders `env.example`; if you hand-edit `.env`, keep
`WEB_USER_AGENT` quoted:

```
WEB_USER_AGENT="PTPTN-RAG/1.0 (+internal knowledge base)"
```

Two generated secrets must never be regenerated casually: changing `JWT_SECRET` invalidates
every issued token (all users must sign in again), and changing `RAG_DB_PASSWORD` requires a
re-run of `install.sh` so the role password is re-synced.

---

## 2. Configuration — every `.env` key

Grouped exactly as in `deploy/env.example`. "Default" is the value in `app/config.py`, which
applies when the key is absent. Keys marked *(not in env.example)* are settable but not
shipped in the template.

### database

| Key | Default | Meaning and effect of changing it |
|---|---|---|
| `RAG_DB_PASSWORD` | — | Password for the `rag` role. Read by `install.sh`, which re-syncs the role password on every run. Must match the password inside `DATABASE_URL`. |
| `DATABASE_URL` | `postgresql://rag:rag@127.0.0.1:5432/rag` | The DSN asyncpg and every script use. Change host/port/database here only; there is no second place. |
| `RAG_DB_USER` / `RAG_DB_NAME` *(not in env.example)* | `rag` / `rag` | Consumed by `install.sh` when creating the role and database. Must agree with `DATABASE_URL`. |
| `DB_POOL_MIN` / `DB_POOL_MAX` *(not in env.example)* | `2` / `10` | asyncpg pool bounds **per process**. With `--workers 2` plus the worker, the ceiling is 3 × `DB_POOL_MAX` connections. Raise only alongside PostgreSQL's `max_connections`. |

### auth

| Key | Default | Meaning and effect |
|---|---|---|
| `JWT_SECRET` | insecure placeholder | HS256 signing key, generated at install. Changing it logs everyone out immediately. |
| `JWT_TTL_HOURS` | `12` | Token lifetime. Lowering it forces more frequent sign-ins; it does **not** delay privilege changes, which take effect on the next request because role and departments are re-read from the database every time. |
| `JWT_ALGORITHM` *(not in env.example)* | `HS256` | Leave alone unless you are also changing key management. |

### storage

| Key | Default | Meaning and effect |
|---|---|---|
| `STORAGE_ROOT` | `/opt/rag/storage` | Root of uploads, crawled pages and `.trash`. Moving it orphans every existing `documents.filepath` — move the tree and update the column in the same maintenance window, or don't move it. |
| `MAX_UPLOAD_MB` | `200` | Upload ceiling, enforced while streaming; over-size uploads get 413 and the partial file is unlinked. Also the ceiling for an imported Q&A workbook. |

### embeddings

| Key | Default | Meaning and effect |
|---|---|---|
| `EMBED_PROVIDER` | `llama` | `llama` (the `rag-embed` server) or `mesolitica` (local `transformers` model, for the bake-off only). Any other value raises at first use. |
| `EMBED_BASE_URL` | `http://127.0.0.1:8091` | Where the OpenAI-compatible `/v1/embeddings` lives. Also what `/api/health` probes as `embed`. |
| `EMBED_MODEL` | `qwen3-embedding-0.6b` | The `model` field sent to the server; must match the unit's `--alias`. |
| `EMBED_DIM` | `1024` | Expected vector length, checked on every response, and the `:dim` typmod baked into `chunks.embedding` / `curated_answers.embedding` at migration time. **Changing this requires `app.scripts.reembed`** (§7); editing it alone breaks every insert. |
| `EMBED_APPEND_EOS` | `false` | Whether the client appends `<\|endoftext\|>`. Correct value is decided by the tokenize probe (§5.7). Wrong either way, cosines collapse into 0.1–0.3 and retrieval quietly degrades. |
| `EMBED_MODEL_PATH` | `/opt/rag/models/qwen3-emb-tokenizer` | Tokenizer used by Docling's `HybridChunker` for token counting. Must match the embedding model, or chunks overrun the window. |
| `EMBED_BATCH_SIZE` *(not in env.example)* | `32` | Inputs per `/v1/embeddings` call, and the batch size used by the workbook import and `reembed`. |
| `EMBED_TIMEOUT_S` *(not in env.example)* | `120` | Per-request timeout. One retry with a 1.5 s backoff happens on transport errors and 5xx. |
| `MESOLITICA_MODEL` *(not in env.example)* | `mesolitica/mistral-embedding-191m-8k-contrastive` | Checkpoint used when `EMBED_PROVIDER=mesolitica`. |

### chat

| Key | Default | Meaning and effect |
|---|---|---|
| `CHAT_BASE_URL` | `http://127.0.0.1:8080` | The shared llama.cpp router. Probed by `/api/health` as `llm`. Never restart or reconfigure that service from here. |
| `CHAT_MODEL` | `hauhau-35b` | Default model. A request naming an unknown model falls back to this rather than 404-ing. |
| `CHAT_MODELS` | `hauhau-35b,hauhau-27b` | Allow-list offered in the UI dropdown. A model outside the list is never forwarded. |
| `CHAT_TEMPERATURE` | `0.2` | Sampling temperature for answers. Expansion always uses 0.0. |
| `CHAT_MAX_TOKENS` | `1500` | Answer ceiling. Raise for long policy answers; raise together with `CHAT_REASONING_EFFORT` if you re-enable thinking, or the thinking block eats the budget. |
| `CHAT_CONTEXT_TOKENS` | `12000` | Prompt budget. Lowering it drops more document extracts (verified `[V]` answers are pinned and dropped last). |
| `CHAT_REASONING_EFFORT` | `none` | llama.cpp `reasoning_effort`. `none` keeps answers grounded and fast. `low\|medium\|high` re-enable thinking. Empty string omits the field entirely. See §5.6 for what happens when the models think unbudgeted. |
| `CHAT_TIMEOUT_S` *(not in env.example)* | `300` | Upstream chat timeout. |

### retrieval

| Key | Default | Meaning and effect |
|---|---|---|
| `RETRIEVE_CANDIDATES` | `50` | Candidates taken from **each** channel before fusion. Higher = better recall, more work per query. |
| `TOP_K` | `8` | Chunks returned and offered to the model. |
| `RRF_K` | `60` | RRF constant. Larger flattens the rank curve (later ranks matter more). |
| `W_VEC` / `W_FTS` | `1.0` / `1.0` | Channel weights in the fused score. Raise `W_FTS` for exact-terminology corpora, `W_VEC` for paraphrase-heavy questions. |
| `W_FEEDBACK` | `0.25` | Amplitude of the bounded vote factor `1 + W_FEEDBACK·tanh((pos−neg)/3)`. At 0.25 and three net votes the effect is ±19%, saturating near ±25%. `0` disables feedback influence entirely without deleting any votes. |
| `HNSW_EF_SEARCH` | `100` | `SET LOCAL hnsw.ef_search` per retrieval transaction. Higher = more accurate vector recall, more CPU. |
| `QUERY_EXPANSION` | `true` | Bilingual translation of the question for the lexical channel. `false` removes one chat call per uncached question and costs some cross-language keyword recall; the dense channel is cross-lingual regardless. |
| `EXPANSION_TIMEOUT_S` | `5` | Expansion budget. On timeout retrieval proceeds without expansion. |
| `EXPANSION_MAX_TOKENS` | `256` | Token ceiling for the translation call. Do not lower below ~128. |
| `CURATED_EXACT_THRESHOLD` | `0.90` | Cosine at which the best curated answer is served as a `verified` event and recorded in `query_log.curated_answer_id`. Lowering it makes verified cards appear for looser paraphrases. |
| `CURATED_CONTEXT_THRESHOLD` | `0.75` | Cosine at which a curated answer is pinned into the prompt as `[V1..V3]`. |
| `CURATED_TOP_K` *(not in env.example)* | `3` | Maximum pinned verified answers. |

**No retrieval knob changes without an eval row.** See §7.4.

### ingestion

| Key | Default | Meaning and effect |
|---|---|---|
| `DOCLING_ARTIFACTS_PATH` | `/opt/rag/docling-models` | Local layout/table/OCR weights. Also set as an `Environment=` in the worker unit. Wrong path = Docling tries to download at first upload. |
| `HF_HOME` | `/opt/rag/hf` | HuggingFace cache. Read at import time, so it must be set before the worker starts (the unit does). |
| `CHUNK_MAX_TOKENS` | `1024` | `HybridChunker` window. Changing it changes chunk boundaries, so every document must be re-ingested for the corpus to be consistent — and it is a recorded column in `eval/history.csv`. |
| `WORKER_POLL_SECONDS` *(not in env.example)* | `2.0` | Idle poll interval for the worker's claim loop. |
| `DOCLING_TIMEOUT_S` *(not in env.example)* | `180` | Per-document conversion timeout; on expiry the document is `failed` with a retry-friendly message and the file is kept. |
| `DOCLING_THREADS` *(not in env.example)* | `8` | Docling accelerator threads (CPU device). The unit also sets `OMP_NUM_THREADS=8`. |

### web sources

| Key | Default | Meaning and effect |
|---|---|---|
| `WEB_USER_AGENT` | `PTPTN-RAG/1.0 (+internal knowledge base)` | Sent on every fetch and used for `robots.txt` matching. **Must be quoted** in `.env`. |
| `WEB_TIMEOUT_S` | `30` | Per-request timeout. |
| `WEB_MAX_BYTES` | `20971520` (20 MiB) | Hard cut-off applied while streaming a response; over-size pages are counted as failed. |
| `WEB_CRAWL_DELAY_S` | `1.0` | Minimum delay between fetches to one host. The effective delay is `max(this, robots crawl-delay)`. |
| `WEB_RESPECT_ROBOTS` | `true` | Honour `robots.txt`. Turning it off is a policy decision, not a technical one. |
| `WEB_ALLOW_PRIVATE_HOSTS` | `false` | Disables the SSRF guard **globally**. Only for a deliberate intranet deployment. |
| `WEB_ALLOWED_PRIVATE_HOSTS` | empty | Comma-separated host allow-list that bypasses the guard for those hosts only. The safe way to crawl one intranet portal. |

### frontend

| Key | Default | Meaning and effect |
|---|---|---|
| `FRONTEND_DIST` | `/opt/rag/frontend/dist/rag-web/browser` | Directory the API serves the SPA from. If it does not exist, `/` answers 404 with the path in the message and the API still serves `/api/**`. |

---

## 3. Daily operations

### Logs

```bash
journalctl -u rag-api -u rag-worker -u rag-embed -f          # all three, follow
journalctl -u rag-worker -n 200 --no-pager                    # last 200 worker lines
journalctl -u rag-api --since '1 hour ago' -p warning         # warnings and worse
journalctl -u rag-worker -g 'document [0-9]+ ready' --since today
```

The worker logs one line per claimed document (`document 12 claimed (fail.pdf)`) and one per
completion (`document 12 ready: 37 chunks, 9 pages, 21.4s (success)`), and one summary line
per crawl run.

### Units

```bash
systemctl status rag-embed rag-api rag-worker
sudo systemctl restart rag-api                # API only, no model reload
sudo systemctl restart rag-worker             # finishes the current item first, then exits
sudo systemctl restart rag-embed rag-api rag-worker   # full restart; rag-embed reloads the GGUF
```

`rag-worker` handles SIGTERM by finishing the current item and closing the pool; anything
left in `processing` after an unclean kill is reset to `pending` on the next start.

### Health

```bash
curl -s http://127.0.0.1:8088/api/health; echo
# expected: {"db":"ok","embed":"ok","llm":"ok"}
```

`db` is a `SELECT 1`; `embed` and `llm` are `GET /v1/models` against `:8091` and `:8080`.
A non-`ok` field never raises — it carries the reason as a string.

### Ingestion queue

```bash
psql -X "$DB" -c "SELECT status, count(*) FROM documents WHERE deleted_at IS NULL
                  GROUP BY status ORDER BY status"

psql -X "$DB" -c "SELECT id, dept_id, status, left(title,50) AS title, upload_datetime
                  FROM documents WHERE status IN ('pending','processing')
                  ORDER BY upload_datetime"

psql -X "$DB" -c "SELECT id, left(title,40) AS title, left(error_message,120) AS error
                  FROM documents WHERE status='failed' AND deleted_at IS NULL ORDER BY id"
```

A queue that does not drain and a `rag-worker` that is not `active` are the same problem
(§5.4).

### Retry a failed document

```bash
curl -s -X POST http://127.0.0.1:8088/api/documents/12/reindex \
  -H "Authorization: Bearer $TOKEN"
# 202 {"id":12,"status":"pending"}
```

This clears `error_message`, deletes the old chunks and requeues. The source file was never
deleted, so a retry after fixing the cause is always possible. To replace the *file* instead:

```bash
curl -s -X POST http://127.0.0.1:8088/api/documents/12/file \
  -H "Authorization: Bearer $TOKEN" -F file=@/path/to/better.pdf
```

The previous file moves to `storage/.trash/12-<name>` only after the row points at the new one.

### Move a document between departments

```bash
curl -s -X PATCH http://127.0.0.1:8088/api/documents/12 \
  -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"dept_id":2}'
```

Requires write permission on **both** departments. `chunks.dept_id` is rewritten inside the
same transaction, so retrieval scoping follows immediately — no reindex needed.

### Delete a document, and where the file goes

```bash
curl -s -o /dev/null -w '%{http_code}\n' -X DELETE \
  http://127.0.0.1:8088/api/documents/12 -H "Authorization: Bearer $TOKEN"   # 204
```

Soft delete: `status='deleted'`, `deleted_at`/`deleted_by` set, `chunk_count=0`, all chunks
removed, and the file **moved** to `storage/.trash/12-<filename>` — never unlinked. Admins
can still see the row (`GET /api/documents?include_deleted=true`); everyone else gets 404.
Nothing prunes `.trash`; that retention decision belongs to PTPTN.

### Users and departments

```bash
# list / create / update users (admin only)
curl -s http://127.0.0.1:8088/api/admin/users -H "Authorization: Bearer $TOKEN"

curl -s -X POST http://127.0.0.1:8088/api/admin/users \
  -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"username":"editor1","full_name":"Editor Satu","password":"<min-8-chars>",
       "role":"editor","dept_ids":[1]}'

curl -s -X PATCH http://127.0.0.1:8088/api/admin/users/3 \
  -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"is_active":false}'          # 409 if this is the last active administrator

# departments
curl -s http://127.0.0.1:8088/api/departments -H "Authorization: Bearer $TOKEN"
curl -s -X POST http://127.0.0.1:8088/api/departments \
  -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"code":"UJIAN","name":"Ujian / Test"}'
curl -s -X PATCH http://127.0.0.1:8088/api/departments/2 \
  -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"is_active":false}'
```

Departments are deactivated, never deleted (`user_departments.dept_id` is
`ON DELETE RESTRICT`). Password resets go through the same `PATCH` with
`{"password":"<new-password>"}`, or `app.scripts.create_admin` for a locked-out account.
A user changes their own password with `POST /api/auth/change-password`.

### Web sources

```bash
# register (editor); 400 if the URL fails the SSRF guard, 409 if this dept already has it
curl -s -X POST http://127.0.0.1:8088/api/web-sources \
  -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"url":"https://www.ptptn.gov.my/","title":"Portal PTPTN","dept_id":1,
       "mode":"site","max_depth":1,"max_pages":25,"schedule":"weekly",
       "follow_documents":true,
       "exclude_patterns":["/en/$"]}'

# run now (queues it for the worker); 409 if disabled or a run is already in progress
curl -s -X POST http://127.0.0.1:8088/api/web-sources/1/run -H "Authorization: Bearer $TOKEN"

# run history, newest first
curl -s http://127.0.0.1:8088/api/web-sources/1/runs -H "Authorization: Bearer $TOKEN"

# disable without deleting anything
curl -s -X PATCH http://127.0.0.1:8088/api/web-sources/1 \
  -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"is_enabled":false}'

# delete; purge_documents defaults to true (soft-deletes the pages it produced)
curl -s -X DELETE 'http://127.0.0.1:8088/api/web-sources/1?purge_documents=false' \
  -H "Authorization: Bearer $TOKEN"
```

Schedules: `manual` (`next_run_at = infinity`, only the Run button fires it), `daily`,
`weekly`. The worker takes a due source only when no document is pending, and leases it for
an hour so a long crawl is not re-claimed on the next tick.

---

## 4. Verification suite V1–V11

This section replaces the plan's verification chapter. Run it after any upgrade, migration,
model change or retrieval-tuning change. Values shown as *measured* are what this
installation produced; they are the acceptance targets.

Setup: `$DB` and `$TOKEN` as in the header. Some checks need a viewer account in a second
department — this box has `ujian1` in `UJIAN` for that purpose.

### V1 — Malay and English full-text search

```bash
psql -X "$DB" -c "SELECT to_tsvector('malay','pembiayaan pendidikan yang ditawarkan kepada pelajar')"
psql -X "$DB" -c "SELECT to_tsvector('english','the loan repayments were deferred')"
psql -X "$DB" -c "SELECT dictname FROM pg_ts_dict WHERE dictname LIKE 'malay%'"
```

Measured: `'biaya':1 'didik':2 'lajar':6 'pelajar':6 'tawar':4` — stemmed, with `yang` and
`kepada` dropped. The third query returns `malay_ispell`, confirming the **ispell branch** is
live (the fallback would return `malay_simple`).

### V2 — Embedding cosine (query/document asymmetry)

```bash
cd /opt/rag/backend && /opt/rag/.venv/bin/python - <<'PY'
import asyncio
from app.services.embeddings import QUERY_PREFIX, aclose, embed_documents, embed_query

async def main():
    q = await embed_query("What is the capital of China?")
    d = (await embed_documents(["The capital of China is Beijing."]))[0]
    print("dim      :", len(q))
    print("prefix   :", QUERY_PREFIX.splitlines()[0])
    print("cosine   :", round(sum(a*b for a, b in zip(q, d)), 4))
    await aclose()

asyncio.run(main())
PY
```

Measured: `dim 1024`, cosine **0.7663** (published reference 0.7646). Vectors arrive
L2-normalised, so the dot product *is* the cosine. Anything in the 0.1–0.3 range means the
prefix or the EOS setting is wrong — go to §5.7.

### V3 — Ingestion and format rejection

```bash
curl -s -X POST http://127.0.0.1:8088/api/documents -H "Authorization: Bearer $TOKEN" \
  -F file=@/tmp/ujian.pdf -F title='Ujian PDF' -F dept_id=1
# 202 {"id":<n>,"status":"pending"}

printf 'not ingestable\n' > /tmp/ujian.log
curl -s -X POST http://127.0.0.1:8088/api/documents -H "Authorization: Bearer $TOKEN" \
  -F file=@/tmp/ujian.log -F title='Ujian log' -F dept_id=1
# 415 {"detail":"Unsupported file type 'log'. Accepted extensions: adoc, asc, ..."}

psql -X "$DB" -c "SELECT id, status, chunk_count, page_count FROM documents ORDER BY id DESC LIMIT 5"
```

Measured: three uploads reached `ready`; the `.log` upload was rejected 415 with the full
accepted-extension list. Re-uploading identical bytes returns 409.

### V4 — Hybrid retrieval, cross-language

```bash
# Malay question against an English document
curl -s -X POST http://127.0.0.1:8088/api/search -H "Authorization: Bearer $TOKEN" \
  -H 'content-type: application/json' \
  -d '{"query":"Bagaimana cara membayar balik pinjaman pendidikan?","top_k":5}' \
| python3 -m json.tool | head -40

# verbatim keyword query — must produce an FTS hit
curl -s -X POST http://127.0.0.1:8088/api/search -H "Authorization: Bearer $TOKEN" \
  -H 'content-type: application/json' \
  -d '{"query":"<exact phrase copied from a stored document>","top_k":5}' \
| python3 -c 'import json,sys; r=json.load(sys.stdin)["results"];
print([(x["n"], x["matched_by"], round(x["score"],4)) for x in r])'
```

Measured: the Malay question retrieves the English document at **rank 1** with
`matched_by: both`; the verbatim query produces rows whose `matched_by` is `keyword` or
`both` (`fts_rank` not null). `expanded` in the response shows the `{ms, en}` pair, which is
also the fastest confirmation that expansion is alive.

### V5 — Department boundary

Use a **viewer** token for an account that belongs to exactly one department. Call that
department **A** (`dept_id` = `$A`) and any other active department **B** (`dept_id` = `$B`);
this box has `ujian1` for exactly this purpose.

```bash
VT="$(curl -s -X POST http://127.0.0.1:8088/api/auth/login -H 'content-type: application/json' \
  -d '{"username":"ujian1","password":"<pw>"}' | python3 -c 'import json,sys;print(json.load(sys.stdin)["access_token"])')"

# which departments does this token actually see?
curl -s http://127.0.0.1:8088/api/departments -H "Authorization: Bearer $VT" \
| python3 -c 'import json,sys; print([(d["id"], d["code"]) for d in json.load(sys.stdin)])'

# search restricted to department B (not a member) -> 403
curl -s -o /dev/null -w '%{http_code}\n' -X POST http://127.0.0.1:8088/api/search \
  -H "Authorization: Bearer $VT" -H 'content-type: application/json' \
  -d '{"query":"pinjaman","dept_ids":[<B>]}'                   # 403

# a document in department B -> 404, never 403 (existence is not leaked)
curl -s -o /dev/null -w '%{http_code}\n' \
  http://127.0.0.1:8088/api/documents/<id-in-B> -H "Authorization: Bearer $VT"   # 404

# any write as a viewer -> 403 (role check fires before the department check)
curl -s -o /dev/null -w '%{http_code}\n' -X POST http://127.0.0.1:8088/api/documents \
  -H "Authorization: Bearer $VT" -F file=@/tmp/ujian.pdf -F title=x -F dept_id=<B>   # 403

# unrestricted search must return chunks from department A only
curl -s -X POST http://127.0.0.1:8088/api/search -H "Authorization: Bearer $VT" \
  -H 'content-type: application/json' -d '{"query":"pinjaman","top_k":20}' \
| python3 -c 'import json,sys; print(sorted({r["dept_id"] for r in json.load(sys.stdin)["results"]}))'
```

Measured: a viewer scoped to one department sees **zero** chunks from the other department
(the last command printed only its own `dept_id`), 404 on a document in the other
department, and 403 on both a write and a foreign-department search.

### V6 — UI and exports

In the browser at `http://ainux:8088/`:

1. Sign in, ask a Malay question, watch the answer stream token by token.
2. Inline `[n]` markers render as citation chips; clicking one expands, scrolls to and
   flashes the matching card in **Sumber / Sources**.
3. Each source card shows a `matched_by` badge — `Vektor` / `Kata kunci` / `Kedua-dua` — the
   department code, the page number and the fused score.
4. Toggle **Tunjuk sumber / Show sources** off: the panel disappears and the chips
   neutralise into plain `[n]` text. Reload the page — the setting survives (persisted under
   `rag_show_sources`).

Then verify all six export formats against the recorded `query_id`:

```bash
QID=<query_id from the done event>
for f in pdf docx xlsx pptx txt md; do
  curl -s -o "/tmp/jawapan-$QID.$f" \
    "http://127.0.0.1:8088/api/exports/$QID?format=$f&include_sources=true" \
    -H "Authorization: Bearer $TOKEN"
done
file /tmp/jawapan-$QID.*
# and again with include_sources=false
```

Measured: all six formats byte-valid with **and** without the Sources section. The export is
re-rendered from the stored `answer_md` and `citations`, never from a fresh retrieval, so a
downloaded file always matches what was audited for that query id.

### V7 — Feedback loop

```bash
# viewer thumb-down and editor thumb-up on the SAME query id
curl -s -X POST http://127.0.0.1:8088/api/feedback/answer -H "Authorization: Bearer $VT" \
  -H 'content-type: application/json' \
  -d "{\"query_id\":$QID,\"rating\":\"wrong\",\"comment\":\"tiada rujukan\"}"

curl -s -X POST http://127.0.0.1:8088/api/feedback/answer -H "Authorization: Bearer $TOKEN" \
  -H 'content-type: application/json' -d "{\"query_id\":$QID,\"rating\":\"correct\"}"

# per-source verdict (chunk must be one of that query's citations, else 400)
curl -s -X POST http://127.0.0.1:8088/api/feedback/chunk -H "Authorization: Bearer $TOKEN" \
  -H 'content-type: application/json' \
  -d "{\"query_id\":$QID,\"chunk_id\":<cited chunk>,\"verdict\":\"relevant\"}"

psql -X "$DB" -c "SELECT query_id, user_id, rating FROM answer_feedback WHERE query_id = $QID"
psql -X "$DB" -c "SELECT chunk_id, pos_votes, neg_votes FROM chunk_stats ORDER BY updated_at DESC LIMIT 5"
```

Measured: both ratings stored for one query (ratings are per user — `UNIQUE (query_id,
user_id)` — so an editor's verdict never overwrites the end user's), and `chunk_stats`
reflects the **role-weighted** totals (viewer 1, editor/admin 2).

Then curate the answer at `/admin/review` (**Perlu Semakan / Needs review** → *Perbaiki
jawapan / Curate*) and ask the same question again:

```bash
curl -N -s -X POST http://127.0.0.1:8088/api/chat -H "Authorization: Bearer $TOKEN" \
  -H 'content-type: application/json' -d '{"question":"<the same question>"}' | head -20
psql -X "$DB" -c "SELECT id, curated_answer_id FROM query_log ORDER BY id DESC LIMIT 1"
```

Measured: the curated answer is served as an SSE `verified` event on the next ask, and the
new `query_log` row carries `curated_answer_id`. No reindex, no restart.

### V8 — Eval harness

```bash
cd /opt/rag/backend && /opt/rag/.venv/bin/python -m app.scripts.eval --top-k 10
```

Measured baseline for this installation:

```
recall@5                  : 1.000
recall@10                 : 1.000
MRR                       : 0.590
answer pass rate (>=0.75) : 0.600 over 20 golden answers
```

recall/MRR are computed over the 5 curated pairs that carry `source_document_ids`; pairs
without expected document ids are still scored for answer similarity but contribute nothing
to recall. Exactly **one** row is appended to `backend/eval/history.csv` per run.

Useful variants: `--no-answers` (retrieval metrics only, fast), `--source yaml|db|both`,
`--dept CODE` (repeatable), `--set eval/questions.yaml`, `--out eval/history.csv`.

### V9 — Restart resilience

```bash
sudo systemctl restart rag-embed rag-api rag-worker
sleep 20
curl -s http://127.0.0.1:8088/api/health; echo
systemctl is-active rag-embed rag-api rag-worker
journalctl -u rag-worker -n 20 --no-pager | grep 'startup reset'
```

Measured: `{"db":"ok","embed":"ok","llm":"ok"}` after a full restart, all three units
`active`, and the worker logs its startup reset of stranded `processing` rows and `running`
crawl runs.

### V10 — Q&A workbook import

```bash
curl -s "http://127.0.0.1:8088/api/curated/template.xlsx" -H "Authorization: Bearer $TOKEN" \
  -o /tmp/templat-soalan-jawapan.xlsx

curl -s -X POST http://127.0.0.1:8088/api/curated/import -H "Authorization: Bearer $TOKEN" \
  -F file=@/tmp/soalan-ptptn.xlsx -F dept_id=1 -F in_eval=true | python3 -m json.tool
```

Measured: `created 4, updated 1, errors 1`. Asking the imported question verbatim then
returns the verified card. Columns are `soalan, jawapan, jabatan, dokumen_sumber, rujukan`
(English aliases accepted); only `soalan` and `jawapan` are required.

### V11 — Web scraping

```bash
# 1. register a site crawl, depth 1
curl -s -X POST http://127.0.0.1:8088/api/web-sources -H "Authorization: Bearer $TOKEN" \
  -H 'content-type: application/json' \
  -d '{"url":"https://www.ptptn.gov.my/","title":"Portal PTPTN","dept_id":1,
       "mode":"site","max_depth":1,"max_pages":10,"schedule":"manual"}'

# 2. run and watch
curl -s -X POST http://127.0.0.1:8088/api/web-sources/1/run -H "Authorization: Bearer $TOKEN"
journalctl -u rag-worker -f          # one summary line per run

# 3. results
curl -s http://127.0.0.1:8088/api/web-sources/1/runs -H "Authorization: Bearer $TOKEN" \
  | python3 -m json.tool | head -30
psql -X "$DB" -c "SELECT id, status, origin, left(source_url,60) AS url, chunk_count
                  FROM documents WHERE origin='web' ORDER BY id"
ls -l /opt/rag/storage/web/*/*/

# 4. SSRF guard
curl -s -X POST http://127.0.0.1:8088/api/web-sources -H "Authorization: Bearer $TOKEN" \
  -H 'content-type: application/json' \
  -d '{"url":"http://127.0.0.1:8080/v1/models","title":"nope","dept_id":1}'
# 400 {"detail":"URL resolves to a private or loopback address"}

# 5. disabled source
curl -s -X PATCH http://127.0.0.1:8088/api/web-sources/1 -H "Authorization: Bearer $TOKEN" \
  -H 'content-type: application/json' -d '{"is_enabled":false}'
curl -s -X POST http://127.0.0.1:8088/api/web-sources/1/run -H "Authorization: Bearer $TOKEN"
# 409 {"detail":"Web source is disabled; enable it before running"} — and no run row is created
```

Measured: 5 pages fetched → 5 documents `ready`, with `.md` and `.html` files on disk; a
second immediate run reported `pages_changed 0` and created nothing (conditional
`If-None-Match` / `If-Modified-Since` produced 304s); the loopback URL was rejected 400; the
disabled source's run attempt was rejected 409 with no run row.

---

## 5. Troubleshooting

### 5.1 pgvector missing

**Symptom.** Migration `001` fails with `ERROR: could not open extension control file
".../vector.control": No such file or directory`, or `type "vector" does not exist` while
applying `003`.

**Diagnose.**

```bash
ls /usr/share/postgresql/16/extension/vector.control
psql -X "$DB" -c "SELECT extname, extversion FROM pg_extension ORDER BY extname"
```

**Fix.**

```bash
sudo apt-get update && sudo DEBIAN_FRONTEND=noninteractive apt-get install -y postgresql-16-pgvector
cd /opt/rag && bash deploy/install.sh
```

Expected on this host: `vector 0.6.0`, alongside `pg_trgm`, `unaccent`, `citext`,
`btree_gin`.

### 5.2 `CREATE EXTENSION` permission denied

**Symptom.** `ERROR: permission denied to create extension "vector"` / `HINT: Must have
CREATE privilege on current database` (or `must be superuser`).

**Cause.** The `rag` role owns the database but is not a superuser, and `CREATE EXTENSION`
for these extensions requires superuser. Migrations run as `rag`.

**Diagnose.**

```bash
psql -X "$DB" -c "SELECT current_user, rolsuper FROM pg_roles WHERE rolname = current_user"
```

**Fix.** Create the extensions as `postgres`, then re-run the installer — which is exactly
what `install.sh:step_database` already does:

```bash
sudo -u postgres psql -Xq -v ON_ERROR_STOP=1 -d rag \
  -c "CREATE EXTENSION IF NOT EXISTS vector" \
  -c "CREATE EXTENSION IF NOT EXISTS pg_trgm" \
  -c "CREATE EXTENSION IF NOT EXISTS unaccent" \
  -c "CREATE EXTENSION IF NOT EXISTS citext" \
  -c "CREATE EXTENSION IF NOT EXISTS btree_gin"
cd /opt/rag && bash deploy/install.sh
```

Never make `rag` a superuser to work around this.

### 5.3 `ConfigFileError: invalid affix flag` — the lazy affix-flag trap

**Symptom.** Documents fail during ingestion, days after a clean install, with an
`error_message` like:

```
ConfigFileError: invalid affix flag "l" with "long" flag value
```

Classically it appears when the **first English document** is indexed, not the first Malay
one.

**Cause.** PostgreSQL parses a word's affix flag set *lazily*, on the first lookup of that
word. A malformed dictionary entry therefore survives `CREATE TEXT SEARCH DICTIONARY` and
detonates later, inside the `INSERT` that computes `chunks.tsv`. The historical instance was
upstream `ms_MY.dic` line 491 `a/l`: a one-character flag set under `FLAG long`, where every
flag must be exactly two characters — triggered by the token `a`. It is repaired to `a` in
the vendored copy. **`backend/tsearch/NOTICE` documents this, the two other edits, and the
upstream/converted SHA-256 sums. Read it before changing the dictionary.**

**Diagnose.**

```bash
# the install-time probe, run by hand: the whole ASCII alphabet plus bilingual text
psql -X "$DB" -c "SELECT to_tsvector('malay','a b c d e f g h i j k l m n o p q r s t u v w x y z')"
psql -X "$DB" -c "SELECT to_tsvector('malay','Borrowers repay a PTPTN education loan through salary deduction')"
# find the offending odd-length flag sets in a candidate dictionary
awk -F'/' 'NF>1 && length($2)%2==1 {print NR": "$0}' /usr/share/postgresql/16/tsearch_data/ms_my.dict
```

**Fix.** Repair the entry (drop the malformed flag, keep the word), reinstall the file, then
force PostgreSQL to reload the dictionary:

```bash
sudo install -m 644 /opt/rag/backend/tsearch/ms_my.dict /usr/share/postgresql/16/tsearch_data/
sudo systemctl restart postgresql          # dictionaries are cached per backend
cd /opt/rag && bash deploy/install.sh      # re-runs the alphabet probe
```

`install.sh:step_migrations` now runs that probe after every migration pass, so this class
of failure becomes an install-time failure instead of a "documents stuck in failed" report
weeks later. If the probe fails, the installer dies with the exact fallback instructions
(§5.11).

### 5.4 Documents stuck `pending` — the worker is down

**Symptom.** `documents.status` stays `pending`; nothing appears in the Sources panel for
new uploads.

**Diagnose.**

```bash
systemctl is-active rag-worker
journalctl -u rag-worker -n 100 --no-pager
psql -X "$DB" -c "SELECT status, count(*) FROM documents WHERE deleted_at IS NULL GROUP BY status"
```

Common causes and fixes:

| In the log | Fix |
|---|---|
| unit inactive / repeated restarts | `sudo systemctl restart rag-worker`; check `Restart=always` did not exhaust — `systemctl status rag-worker` |
| `docling-tools` weights missing, or Docling tries to download | verify `DOCLING_ARTIFACTS_PATH=/opt/rag/docling-models` is populated; re-run `install.sh` |
| `EmbeddingError` / connection refused to `:8091` | `systemctl status rag-embed`, then §5.9 |
| rows stuck in `processing` after a crash | they are reset to `pending` on the next worker start; `sudo systemctl restart rag-worker` |

### 5.5 Documents `failed` — triaging `error_message`

```bash
psql -X "$DB" -c "SELECT id, left(title,40) AS title, left(error_message,200) AS error
                  FROM documents WHERE status='failed' AND deleted_at IS NULL ORDER BY id DESC"
```

| `error_message` | Meaning | Fix |
|---|---|---|
| `No extractable text` | Docling converted the file but the chunker produced nothing — a scanned image with no OCR-able text, an empty spreadsheet, a near-empty page | Check the file opens; for scans confirm the OCR languages (`en`, `ms`) suit it; consider uploading a text-bearing version. Then `POST /api/documents/{id}/reindex` |
| `Conversion timed out after 180s; the file was kept so it can be retried.` | Exceeded `DOCLING_TIMEOUT_S` | Raise `DOCLING_TIMEOUT_S`, restart `rag-worker`, reindex. For a very large PDF, split it |
| `ConfigFileError: invalid affix flag ...` | The dictionary trap | §5.3 |
| `File is missing on disk: /opt/rag/storage/...` | `STORAGE_ROOT` moved, or the file was removed outside the app | Restore the file from backup or `.trash`, or replace it via `POST /api/documents/{id}/file` |
| `Embedding count mismatch: N vectors for M chunks` | The embedding server returned a short batch | Check `journalctl -u rag-embed`, then reindex |
| `embedding dimension mismatch: server returned N, EMBED_DIM is M` | Model and `EMBED_DIM` disagree | §7.3 — this needs `reembed`, not a reindex |

Retry is always `POST /api/documents/{id}/reindex`; the source file was never deleted.

### 5.6 Empty answers, or expansion silently missing

**Symptom.** The answer streams zero tokens, or `expanded` is always `null` in
`POST /api/search` responses, or `journalctl -u rag-api` shows
`query expansion reply was not usable JSON` / `query expansion timed out`.

**Cause.** Both models behind the shared router are reasoning models. Left alone they emit a
thinking block into `reasoning_content` and can exhaust `max_tokens` before writing any
`content` — observed as `finish_reason: length` with an empty `content` string, which made
expansion degrade on **every** question without any error.

**Diagnose.** Reproduce the upstream call directly and look at which field is populated:

```bash
curl -s http://127.0.0.1:8080/v1/chat/completions -H 'content-type: application/json' \
  -d '{"model":"hauhau-35b","max_tokens":256,"temperature":0,"reasoning_effort":"none",
       "messages":[{"role":"system","content":"Reply with JSON only: {\"ms\":\"...\",\"en\":\"...\"}"},
                   {"role":"user","content":"Bagaimana cara membayar balik pinjaman?"}]}' \
| python3 -m json.tool

grep -E '^(CHAT_REASONING_EFFORT|EXPANSION_MAX_TOKENS|CHAT_MAX_TOKENS)=' /opt/rag/.env
journalctl -u rag-api --since '15 min ago' | grep -i expansion
```

**Fix.** Keep `CHAT_REASONING_EFFORT=none` and `EXPANSION_MAX_TOKENS=256` (the shipped
defaults) and restart `rag-api`. If you deliberately want thinking, raise the budgets
together:

```
CHAT_REASONING_EFFORT=low
CHAT_MAX_TOKENS=3000
EXPANSION_MAX_TOKENS=512
```

`llm.complete` also falls back to `reasoning_content` when `content` is empty, so a thinking
model still yields an answer — but latency and the risk of truncation both rise.

### 5.7 Cosine near 0.1–0.3 — pooling or EOS is wrong

**Symptom.** V2 reports a cosine far below 0.76; retrieval feels keyword-only; Malay
questions never surface English documents.

**Diagnose.** First confirm the server's pooling and whether it already appends EOS:

```bash
systemctl show rag-embed -p ExecStart | tr ' ' '\n' | grep -E 'pooling|embd-normalize|n-gpu-layers'

curl -s 127.0.0.1:8091/tokenize -H 'content-type: application/json' \
  -d '{"content":"test","add_special":true,"with_pieces":true}' | python3 -m json.tool
```

Measured on this host: the pieces are `["test", "<|endoftext|>"]` — the server already
appends EOS, so `EMBED_APPEND_EOS=false` is correct here.

**Fix.**

* Pieces end with `<|endoftext|>` → `EMBED_APPEND_EOS=false`.
* They do **not** → `EMBED_APPEND_EOS=true`, then
  `sudo systemctl restart rag-api rag-worker`, re-run V2, and **re-embed** if anything was
  already indexed with the wrong setting (§7.3).
* The unit must keep `--pooling last` and `--embd-normalize 2`. Without last-token pooling
  the vectors are simply wrong for this model.
* Never add the query prefix to documents. The asymmetry is the whole mechanism.

**Re-run the tokenize probe after any llama.cpp or GGUF upgrade** — the answer is a property
of the server build plus the model file, not of this application.

### 5.8 `no encoder for OID` — the pgvector bind rule

**Symptom.** A statement fails at prepare time:

```
asyncpg.exceptions.InternalClientError: no binary format encoder for type vector (OID 16xxx)
```

**Cause.** A vector (or `citext`) parameter was bound as `$n::vector`. That makes PostgreSQL
resolve the *parameter's own* type to the extension type, and asyncpg has no codec for it.

**Fix.** Always double-cast, and serialise with the one helper:

```python
# right
"... WHERE c.embedding <=> ($1::text)::vector ..."     # value: db.vector_literal(vec)
"... WHERE u.username = ($1::text)::citext ..."        # value: plain str

# wrong
"... WHERE c.embedding <=> $1::vector ..."
```

Grep before shipping any new statement:

```bash
grep -rn '\$[0-9]\+::vector\|\$[0-9]\+::citext' /opt/rag/backend/app   # must return nothing
```

### 5.9 VRAM exhaustion on `rag-embed`

**Symptom.** `rag-embed` fails to start or dies during load; the journal shows a Vulkan
allocation failure (`failed to allocate`, `device memory`, `out of memory`);
`/api/health` reports `"embed":"error: ConnectError"`.

**Diagnose.**

```bash
journalctl -u rag-embed -n 80 --no-pager
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8091/v1/models
```

The two chat models on the shared router occupy the bulk of the unified VRAM budget, leaving
a small margin — so a router change can starve this unit without anything here changing.

**Fix (contingency).** Move the embedding model to CPU. It is a 0.6B model; CPU is
comfortably fast enough:

```bash
sudo systemctl edit rag-embed        # or edit /etc/systemd/system/rag-embed.service
# change   --n-gpu-layers 99   to   --n-gpu-layers 0
sudo systemctl daemon-reload && sudo systemctl restart rag-embed
curl -s http://127.0.0.1:8088/api/health; echo
```

Then re-run V2 — the numbers must be unchanged; CPU versus GPU changes speed, not vectors.
**Do not** free VRAM by restarting or reconfiguring the `:8080` router: that interrupts
open-webui and every other consumer, and this project has never touched it.

### 5.10 Web source rejected for a private host

**Symptom.** Registering or updating a source returns
`400 {"detail":"URL resolves to a private or loopback address"}` (or
`"Only http and https URLs are allowed"`, or `"URL host cannot be resolved: <host>"`). In a
crawl, the worker logs `skipping <url> (URL resolves to a private or loopback address)` and
the page is simply not fetched.

**Cause.** The SSRF guard. Every URL — the seed, each discovered link, each `robots.txt`,
each redirect target — is resolved with `getaddrinfo` and rejected if **any** returned
address is private, loopback, link-local, reserved, multicast or unspecified. This box also
runs llama-server on `127.0.0.1:8080` and open-webui on `:8081`; without the guard an editor
could aim the fetcher at them.

**Diagnose.**

```bash
getent ahosts portal.dalaman.ptptn.gov.my
grep -E '^WEB_ALLOW(ED)?_PRIVATE_HOSTS=' /opt/rag/.env
journalctl -u rag-worker --since '30 min ago' | grep -i 'skipping\|rejected'
```

**Fix.** If the target genuinely is an internal PTPTN portal, allow that host and nothing
else:

```
WEB_ALLOWED_PRIVATE_HOSTS=portal.dalaman.ptptn.gov.my,intranet.ptptn.gov.my
```

then `sudo systemctl restart rag-api rag-worker`. `WEB_ALLOW_PRIVATE_HOSTS=true` disables the
guard **globally** and should be a deliberate, documented decision — never a quick fix for
one URL.

### 5.11 Malay dictionary fallback procedure

Use this only if a future dictionary refuses to load and cannot be repaired. The fallback
keeps the configuration **name** `malay` (mandatory — `chunks.tsv` and
`curated_answers.tsv` are generated columns referencing it) and swaps the ispell dictionary
for a stopword-only `simple` one. Malay lexical recall degrades to exact-word matching;
English stemming and the cross-lingual dense channel keep bilingual search working.

The obstacle is that `chunks.tsv` and `curated_answers.tsv` **depend** on the configuration,
so it cannot be dropped while they exist. Drop those two generated columns first and add
them back afterwards: PostgreSQL computes a `STORED` generated column for every existing row
when it is added, so the vectors are rebuilt from the `text` / `question` columns that are
still there. **No re-ingest and no re-embed is needed.** On a database that has no tables yet
(a fresh install that failed in migration 002) skip steps 3 and 5 entirely.

```bash
# 1. edit the migration: replace the body of 002 with the stopword-only branch, keeping the
#    configuration NAME 'malay' (branch B is already written in the file — keep only that part)
$EDITOR /opt/rag/backend/migrations/002_textsearch_malay.sql

# 2. forget that the migration was applied — this is the ONLY row to delete
psql -X "$DB" -c "DELETE FROM schema_migrations WHERE filename = '002_textsearch_malay.sql'"

# 3. drop the dependent generated columns (their GIN indexes go with them)
sudo systemctl stop rag-api rag-worker
psql -X "$DB" -v ON_ERROR_STOP=1 \
  -c "ALTER TABLE chunks DROP COLUMN tsv" \
  -c "ALTER TABLE curated_answers DROP COLUMN tsv"

# 4. drop the configuration and the failed dictionary, then re-apply migration 002
psql -X "$DB" -v ON_ERROR_STOP=1 \
  -c "DROP TEXT SEARCH CONFIGURATION IF EXISTS malay" \
  -c "DROP TEXT SEARCH DICTIONARY IF EXISTS malay_ispell"
cd /opt/rag && bash deploy/install.sh

# 5. add the columns back, exactly as migrations 003 and 004 declare them
psql -X "$DB" -v ON_ERROR_STOP=1 \
  -c "ALTER TABLE chunks ADD COLUMN tsv tsvector GENERATED ALWAYS AS (
        to_tsvector('english', coalesce(heading_path,'') || ' ' || text) ||
        to_tsvector('malay',   coalesce(heading_path,'') || ' ' || text)) STORED" \
  -c "CREATE INDEX IF NOT EXISTS chunks_tsv_gin ON chunks USING gin (tsv)" \
  -c "ALTER TABLE curated_answers ADD COLUMN tsv tsvector GENERATED ALWAYS AS (
        to_tsvector('english', question || ' ' || answer_md) ||
        to_tsvector('malay',   question || ' ' || answer_md)) STORED" \
  -c "CREATE INDEX IF NOT EXISTS curated_tsv_gin ON curated_answers USING gin (tsv)"
sudo systemctl start rag-api rag-worker

# 6. verify: the simple branch is live, and lexical search still answers
psql -X "$DB" -c "SELECT dictname FROM pg_ts_dict WHERE dictname LIKE 'malay%'"   # malay_simple
psql -X "$DB" -c "SELECT to_tsvector('malay','pembiayaan pendidikan yang ditawarkan kepada pelajar')"
psql -X "$DB" -c "SELECT count(*) FROM chunks WHERE tsv IS NOT NULL"
```

In the fallback branch the sample query returns the unstemmed words with the stopwords
removed (`pembiayaan`, `pendidikan`, `ditawarkan`, `pelajar`) instead of the stems shown in
V1 — that difference **is** the degradation, and it is the expected result here.

Then run V1, V4 and V8 and record in §8 that the `simple` branch is now live.

### 5.12 Angular build fails on a missing `@angular/animations`

**Symptom.** `npx ng build --configuration production` (or `install.sh:step_frontend`) fails
with something like `Could not resolve "@angular/animations"` or
`provideAnimationsAsync is not exported`.

**Cause.** `@angular/animations` is **deliberately not a dependency**. Angular 22 and
Material 22 animate with native CSS, and `provideAnimationsAsync` was removed from
`app.config.ts`. The error means new code (or a snippet copied from older Angular docs)
imported the package or called `provideAnimations*`.

**Diagnose.**

```bash
grep -rn "@angular/animations\|provideAnimations" /opt/rag/frontend/src
grep -n animations /opt/rag/frontend/package.json      # expect no match
```

**Fix.** Remove the import and the provider — do **not** add the deprecated package back.
Then rebuild:

```bash
cd /opt/rag/frontend && npx ng build --configuration production
```

Sanity check: the production build emits roughly 767 kB initial plus lazy route chunks into
`dist/rag-web/browser`, which is what `FRONTEND_DIST` points at.

### 5.13 A crawled page ingested as raw HTML (thin extraction)

**Symptom.** A `origin='web'` document whose stored file is `<uuid>.html` rather than
`<uuid>.md`, with a large `size_bytes` and chunks that read like navigation menus rather than
prose. The worker logged `thin extraction on <url>, ingesting raw HTML`.

**Cause.** This is the documented fallback, not a bug. `services/scraper.py` ingests the
trafilatura-extracted Markdown only when it is at least 200 characters; otherwise it hands
the raw page to Docling's HTML backend rather than indexing a near-empty Markdown file.
Measured on PTPTN's site: trafilatura extracts almost nothing from the landing pages —
`https://www.ptptn.gov.my/` yields **119 characters** and `https://www.ptptn.gov.my/en/`
yields **121** (`favor_recall` makes no difference) — while content pages are fine:
`/korporat/` 8342 characters, `/integriti/` 2801, `/peta-laman/` 1198. The two landing pages
therefore took the fallback and were ingested as raw HTML, 12 navigation-heavy chunks each.

**Storage-layout consequence.** The raw `.html` is *always* written as the audit trail and
the link source for future 304s. What tells you which path ran is the ingested file:
a `.md` sibling present and referenced by `documents.filepath` means extraction succeeded;
`filepath` pointing at the `.html` means the fallback ran.

**Diagnose.**

```bash
# every web document that took the fallback
psql -X "$DB" -c "SELECT id, left(source_url,60) AS url, filepath, size_bytes, chunk_count
                  FROM documents
                  WHERE origin='web' AND deleted_at IS NULL AND filepath LIKE '%.html'
                  ORDER BY id"

journalctl -u rag-worker --since '1 day ago' | grep 'thin extraction'

# re-run the extractor on the stored raw HTML to confirm the character count
/opt/rag/.venv/bin/python - <<'PY'
import trafilatura
path = "/opt/rag/storage/web/2026/08/<uuid>.html"
html = open(path, encoding="utf-8", errors="replace").read()
md = trafilatura.extract(html, output_format="markdown", include_tables=True,
                         include_comments=False)
print("extracted characters:", len(md or ""), "(floor is 200)")
PY
```

**Fix — prefer `mode='menu'`; the two configuration remedies below still apply.**

Since `services/extract.py` landed, the extractor strips site chrome itself and expands
Elementor toggles and tabs, so a landing page now yields its own content rather than the
navigation menu. Measured across the 22 Produk Kami pages: extracted characters rose from
357 111 to 534 391 (1.50x) and 851 FAQ question/answer pairs that were previously discarded
are now captured. `https://www.ptptn.gov.my/kalkulator-pinjaman/` *dropped* from 3 151 to
238 characters, and that is the fix working — the old 3 151 were the navigation menu.

The cleanest remedy for a landing page is now to stop seeding it at all: `mode='menu'`
crawls exactly the pages under a named navigation item and drops the page that merely
carries the menu. See **5.14**.

1. Exclude the *discovered* menu pages with an `exclude_patterns` regex on the web source
   (patterns are Python regexes, `re.search`-matched against the whole normalised URL):

   ```bash
   curl -s -X PATCH http://127.0.0.1:8088/api/web-sources/1 \
     -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
     -d '{"exclude_patterns":["ptptn\\.gov\\.my/en/$","/tag/","/search"]}'
   ```

   **Important limit:** the include/exclude patterns are applied only to links *discovered*
   during a crawl. **The seed URL is always visited.** So a pattern can keep
   `https://www.ptptn.gov.my/en/` out of the corpus, but it cannot suppress
   `https://www.ptptn.gov.my/` while that is the source's own URL — for the seed you need
   remedy 2.

2. Point the source at content sections instead of the landing page — one source per section,
   which also gives tighter `max_depth` control and removes the thin seed entirely:

   ```bash
   curl -s -X POST http://127.0.0.1:8088/api/web-sources \
     -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
     -d '{"url":"https://www.ptptn.gov.my/korporat/","title":"Korporat","dept_id":1,
          "mode":"site","max_depth":1,"max_pages":25,"schedule":"weekly"}'
   ```

Then delete the menu-only documents the way you delete any document
(`DELETE /api/documents/{id}`; the file moves to `.trash`). An invalid regex is rejected at
`POST`/`PATCH` time with 400, so a bad pattern can never break a crawl. Note that a page
which stays registered will be re-fetched on the next run and re-created, so delete the
documents *after* changing the source, not before.

### 5.14 Crawling a navigation menu (`mode='menu'`)

**When to use it.** A product or policy section is described by a dropdown menu whose own
anchor is `href="#"` and whose pages live under unrelated path prefixes. PTPTN's "Produk
Kami" is the canonical case: 22 pages spread across `/pinjaman-pendidikan/`, `/simpan-sspn/`,
`/borang/`, `/bayaran-balik/`, `/mywaqafptptn/`, `/soalan-lazim/` and two more. `mode='site'`
cannot express that — the frontier scopes to one directory prefix, so the only way to reach
all of them is to seed `/` and crawl the whole portal, which spends `max_pages` on news and
tender pages first.

`mode='menu'` fetches the seed page, resolves the named menu item, and crawls every
destination beneath it. The seed page itself is **not** ingested when resolution succeeds:
it carries the menu, it is not part of it.

```bash
curl -s -X POST http://127.0.0.1:8088/api/web-sources -H "Authorization: Bearer $TOKEN" \
  -H 'content-type: application/json' \
  -d '{"url":"https://www.ptptn.gov.my/","title":"PTPTN — Produk Kami","dept_id":1,
       "mode":"menu","menu_label":"Produk Kami","max_depth":0,"max_pages":120,
       "schedule":"weekly"}'
```

`max_depth: 0` is the right default: the menu already names every page worth having, and
following links from each one pulls in campaign microsites that dilute retrieval.

Label matching ignores case and punctuation, so `produk kami`, `PRODUK KAMI` and `Produk
Kami` are equivalent. `mode='sitemap'` is the same idea driven by `robots.txt`'s `Sitemap:`
directives instead of a menu; it skips image and asset URLs, which is most of what Yoast
lists (662 entries on this site).

**Registering PTPTN's product pages in one step:**

```bash
cd /opt/rag/backend
/opt/rag/.venv/bin/python -m app.scripts.seed_ptptn_sources --dry-run     # no DB needed
/opt/rag/.venv/bin/python -m app.scripts.seed_ptptn_sources --dept UMUM \
    --created-by admin --run-now
```

The dry run prints the resolved URL list without writing anything, and does not open a
database connection — so it works from a laptop, which is where you want to check a menu
label after a site redesign.

### 5.15 Previewing a source before you crawl it

Two failures used to be invisible until after a crawl had run: the seed set silently
collapsing to one page (a menu label that no longer matches), and extraction silently
returning navigation furniture. Both showed up as a green run row over an empty knowledge
base. `POST /api/web-sources/preview` dry-runs both — it resolves the real seed set and
extracts the first few pages, writing no documents, no run rows and no source.

```bash
curl -s -X POST http://127.0.0.1:8088/api/web-sources/preview -H "Authorization: Bearer $TOKEN" \
  -H 'content-type: application/json' \
  -d '{"url":"https://www.ptptn.gov.my/","mode":"menu","menu_label":"Produk Kami",
       "max_depth":0,"max_pages":120,"include_patterns":[],"exclude_patterns":[],
       "sample_limit":3}' | python3 -m json.tool | head -40
```

The response carries `seed_count`, the `seeds` list, a `truncated` flag when the seed set
exceeds `max_pages`, and per-page samples with `chars`, `qa_pairs`, `tables`, `strategy` and
an `excerpt` of the extracted Markdown. When a menu label misses, `note` says so and
`menus_found` lists the labels that *do* exist on the page, so correcting it is not
guesswork. The **Pratonton / Preview** button in the web-source dialog calls this same
endpoint.

---

## 6. Backup and restore

### Must be backed up

| Path / object | Why | How |
|---|---|---|
| `/opt/rag/.env` | Irreplaceable secrets: `JWT_SECRET`, `RAG_DB_PASSWORD`. Losing it means every token is invalid and the database password must be reset | `install -m 600 /opt/rag/.env <secure backup>` |
| the `rag` database | All metadata, users, chunks, embeddings, feedback, curated answers, query history | `pg_dump` (below) |
| `/opt/rag/storage` **including `.trash`** | Source files. `chunks` can be regenerated *from these*, not from the database. `.trash` is the audit trail of replaced and deleted files | `tar` or `rsync` of the whole tree |
| `backend/eval/history.csv` | The before/after record for every tuning change. `deploy.sh` excludes it from rsync precisely so it survives; back it up too | copy the file |

```bash
# on ainux
STAMP="$(date +%Y%m%d-%H%M)"
pg_dump "$DB" --format=custom --file="/var/backups/rag-$STAMP.dump"
tar -C /opt/rag -czf "/var/backups/rag-storage-$STAMP.tar.gz" storage
install -m 600 /opt/rag/.env "/var/backups/rag-env-$STAMP"
cp /opt/rag/backend/eval/history.csv "/var/backups/rag-eval-history-$STAMP.csv"
```

### Reproducible, do not bother backing up

`models/` (re-downloaded by `install.sh`), `docling-models/`, `hf/`, `.venv/`,
`frontend/node_modules/`, `frontend/dist/` (rebuilt by `install.sh`), and `chunks`/`tsv`
themselves — the worker regenerates every chunk from the stored source files.

### Restore order

Order matters: extensions and dictionary files must exist before the dump is loaded, because
`chunks.tsv` and `curated_answers.tsv` are generated columns that call `to_tsvector('malay',
...)` and the vector columns need the `vector` type.

```bash
# 1. base host: repo in place, then provision (creates role, database, extensions, dictionary
#    files, venv, models, units) — it also creates a *fresh* .env, which step 2 overwrites
cd /opt/rag && bash deploy/install.sh

# 2. restore the secrets, so DATABASE_URL and JWT_SECRET match the dump
sudo install -o ramizal -g ramizal -m 600 /var/backups/rag-env-<stamp> /opt/rag/.env

# 3. re-sync the role password from the restored .env and confirm connectivity
cd /opt/rag && bash deploy/install.sh
psql -X "$DB" -c "SELECT 1"

# 4. restore the database into the empty schema
sudo systemctl stop rag-api rag-worker
psql -X "$DB" -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
sudo -u postgres psql -Xq -d rag \
  -c "CREATE EXTENSION IF NOT EXISTS vector" -c "CREATE EXTENSION IF NOT EXISTS pg_trgm" \
  -c "CREATE EXTENSION IF NOT EXISTS unaccent" -c "CREATE EXTENSION IF NOT EXISTS citext" \
  -c "CREATE EXTENSION IF NOT EXISTS btree_gin"
pg_restore --dbname="$DB" --no-owner --no-privileges /var/backups/rag-<stamp>.dump

# 5. restore the files
sudo -u ramizal tar -C /opt/rag -xzf /var/backups/rag-storage-<stamp>.tar.gz
cp /var/backups/rag-eval-history-<stamp>.csv /opt/rag/backend/eval/history.csv

# 6. start and verify
sudo systemctl start rag-api rag-worker
curl -s http://127.0.0.1:8088/api/health; echo
```

Then run V1, V2, V4 and V8. If the dump predates a migration, `bash deploy/install.sh` once
more applies the missing files. If `storage` was lost but the database survived, every
document will fail with `File is missing on disk` — the metadata alone cannot rebuild chunks.

---

## 7. Upgrades

### 7.1 Ordinary code or frontend change

```bash
# from the workstation
bash deploy/deploy.sh
```

Then `curl -s http://127.0.0.1:8088/api/health` and run V1, V2, V4, V9. `rag-embed` is not
restarted, so embedding behaviour cannot change under you.

### 7.2 Adding a migration

1. Create `backend/migrations/007_<name>.sql`. Keep it re-runnable (`IF NOT EXISTS`, and a
   `pg_constraint` guard for any `ADD CONSTRAINT`, as `006` does).
2. Use `:dim` only where a pgvector column is declared; it is the only psql variable
   available.
3. Deploy: `bash deploy/deploy.sh`. `install.sh` applies unapplied files in sort order and
   records each filename **only after it succeeded**, so a failure is safe to fix and re-run.
4. Verify: `psql -X "$DB" -c "SELECT filename, applied_at FROM schema_migrations ORDER BY filename"`.

Never edit an already-applied migration in place on a live database; add a new numbered file.

### 7.3 Changing `EMBED_DIM` or the embedding provider

A dimension change is not an ordinary migration: pgvector cannot cast a `vector(1024)` value
into a `vector(768)` column, so the vectors must disappear before the column type can move.

```bash
cd /opt/rag/backend
# dry run — prints the plan and changes nothing
EMBED_PROVIDER=mesolitica EMBED_DIM=768 /opt/rag/.venv/bin/python -m app.scripts.reembed

# execute
EMBED_PROVIDER=mesolitica EMBED_DIM=768 /opt/rag/.venv/bin/python -m app.scripts.reembed --confirm
```

`--confirm` is **destructive**: it verifies the provider actually returns vectors of the
target dimension, drops `chunks_hnsw` and `curated_hnsw`, **`DELETE`s every row from
`chunks`**, retypes `chunks.embedding` and `curated_answers.embedding`, recreates both HNSW
indexes, sets **every live document back to `status='pending'`** so the worker re-ingests
them, and re-embeds every curated answer in place through the same `kind="query"` path the
curation API uses. `--curated-only` touches curated answers alone. `--dim` / `--provider`
override the environment for one run.

Afterwards:

1. Persist the new values in `/opt/rag/.env` (`EMBED_DIM`, `EMBED_PROVIDER`, and
   `EMBED_MODEL` / `EMBED_BASE_URL` / `EMBED_MODEL_PATH` as applicable).
2. `sudo systemctl restart rag-api rag-worker` and keep `rag-worker` running until the queue
   drains (§3).
3. Re-run V2 and V8 and compare the new `history.csv` row against the previous one.

### 7.4 Retrieval tuning — the hard rule

**No retrieval knob changes without a before/after row in `backend/eval/history.csv`.**
That covers `W_VEC`, `W_FTS`, `RRF_K`, `W_FEEDBACK`, `RETRIEVE_CANDIDATES`, `TOP_K`,
`HNSW_EF_SEARCH`, `QUERY_EXPANSION`, `CHUNK_MAX_TOKENS`, the curated thresholds, and the
embedding provider or model.

```bash
cd /opt/rag/backend
/opt/rag/.venv/bin/python -m app.scripts.eval --top-k 10      # BEFORE row
$EDITOR /opt/rag/.env                                          # change exactly one knob
sudo systemctl restart rag-api rag-worker
/opt/rag/.venv/bin/python -m app.scripts.eval --top-k 10      # AFTER row
tail -3 eval/history.csv
```

Each row records `timestamp, git_commit, embed_provider, embed_model, chunk_max_tokens,
w_vec, w_fts, rrf_k, w_feedback, questions, recall_at_5, recall_at_10, mrr,
answer_similarity_pass_rate`. If the AFTER row is not better, revert. An unmeasured metric is
written blank rather than `0.0`, so a corpus with no `source_document_ids` does not look like
total retrieval failure.

### 7.5 Test corpus on the box

This installation currently holds a test corpus: 3 uploaded test documents, 5 crawled
`ptptn.gov.my` pages, users `admin`, `editor1`, `ujian1`, departments `UMUM` and `UJIAN`, and
5 curated answers. **Delete it before handover if PTPTN wants a clean start** — remove the
documents through `DELETE /api/documents/{id}` (files land in `.trash`), deactivate the test
curated answers, deactivate `UJIAN`, and deactivate the test users. Keep at least one active
administrator.

---

## 8. Recorded operational facts (this installation)

| Fact | Value | How to re-check |
|---|---|---|
| Text-search branch live | **ispell** (`malay_ispell`), not the `simple` fallback | `SELECT dictname FROM pg_ts_dict WHERE dictname LIKE 'malay%'` |
| Malay stemming sample | `to_tsvector('malay','pembiayaan pendidikan yang ditawarkan kepada pelajar')` → `'biaya':1 'didik':2 'lajar':6 'pelajar':6 'tawar':4` | V1 |
| Dictionary provenance | SyafiqHadzir/Hunspell-MS, GPL-3.0, 30856 entries, three recorded edits | `backend/tsearch/NOTICE` |
| Observed EOS token piece | `/tokenize` of `"test"` returns pieces `["test", "<|endoftext|>"]` — the server appends EOS, so `EMBED_APPEND_EOS=false` is correct | §5.7; **re-run after any llama.cpp or GGUF upgrade** |
| Embedding reference cosine | **0.7663** (published reference 0.7646), dim 1024 | V2 |
| Health after full restart | `{"db":"ok","embed":"ok","llm":"ok"}` | V9 |
| Eval baseline | recall@5 1.000, recall@10 1.000, MRR 0.590 over 5 curated pairs with `source_document_ids`; answer-similarity pass rate 0.600 over 20 golden answers | V8 |
| Requirements deviation | `httpx==0.28.*` — `docling 2.121.0` requires `httpx>=0.28`, so the plan's `0.27.*` is unsatisfiable | `backend/requirements.txt` |
| Frontend bundle | Angular 22.1.5 + Material 22.1.3, no `@angular/animations`; ~767 kB initial plus lazy route chunks | `npx ng build --configuration production` |
| Trafilatura on PTPTN landing pages | `/` 119 chars, `/en/` 121 chars (below the 200-char floor → raw-HTML fallback, 12 navigation-heavy chunks each); `/korporat/` 8342, `/integriti/` 2801, `/peta-laman/` 1198 | §5.13 |
| Shared chat router | `127.0.0.1:8080`, models `hauhau-35b` (default) and `hauhau-27b`; **never restarted or reconfigured by this project**, and `/opt/llama.cpp/models.ini` is never edited | — |
