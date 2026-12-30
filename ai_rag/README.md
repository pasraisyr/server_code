# PTPTN RAG Hybrid Knowledge Base

Bilingual (Bahasa Melayu + English) retrieval-augmented knowledge base for PTPTN.

- Office documents (PDF, DOCX, XLSX, PPTX, MD, TXT, HTML, CSV, images) are converted with
  **Docling**, chunked, embedded with **Qwen3-Embedding-0.6B** and stored in
  **PostgreSQL 16 + pgvector**.
- Retrieval is **hybrid**: dense cosine (pgvector HNSW) + Postgres full-text search in two
  configurations (`english` and a vendored Malaysian Malay `malay`), fused with Reciprocal
  Rank Fusion and biased by chunk-level feedback votes.
- Answers stream from the shared llama.cpp chat router, always with source attribution, and
  can be exported as PDF / DOCX / TXT / MD / XLSX / PPTX.
- Web sources (single page or bounded site crawl) are fetched on a schedule and become
  ordinary knowledge-base documents.
- Curated ("verified") answers — hand-written or imported from PTPTN's sample Q&A
  workbooks — are retrieved alongside documents and double as the eval benchmark set.

## Roles

| Role | Capability |
|---|---|
| `viewer` | ask questions, search, download documents, rate answers |
| `editor` | + upload/update/delete documents and web sources, review history, curate answers |
| `admin` | + users, departments, all departments' data |

**Department is a hard access boundary**, enforced in SQL on every query. A user may belong
to several departments; an admin implicitly belongs to all active ones.

## Host and ports

Deployment target `ainux:/opt/rag` (Ubuntu 24.04, Postgres 16, llama.cpp Vulkan).

| Service | Bind | Unit |
|---|---|---|
| API + Angular bundle | `0.0.0.0:8088` | `rag-api.service` |
| embedding llama-server | `127.0.0.1:8091` | `rag-embed.service` |
| ingestion + scraper worker | — | `rag-worker.service` |
| existing chat router (reused, never modified) | `127.0.0.1:8080` | `llama-qwen3.service` |

## Layout

```
backend/     FastAPI app, worker, migrations, Malay tsearch data, eval harness
frontend/    Angular 22 workspace (built bundle is served by the API)
deploy/      install.sh, deploy.sh, systemd units, env.example
docs/        architecture.md, operations.md, feedback-loop.md
```

## Quick start

```bash
# from the workstation
bash deploy/deploy.sh            # rsync -> ainux:/opt/rag, install, restart units
# on ainux
sudo systemctl status rag-embed rag-api rag-worker
curl -s localhost:8088/api/health
```

First admin account:

```bash
cd /opt/rag/backend && /opt/rag/.venv/bin/python -m app.scripts.create_admin \
  --username admin --full-name "Administrator" --password '...'
```

See `docs/operations.md` for the runbook and `docs/feedback-loop.md` for how answers are
curated and measured.
