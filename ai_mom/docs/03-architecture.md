# 03 — Architecture

## Data flow
```
                ┌──────────────────────────── ptgpu2 ─────────────────────────────┐
Teams cloud ──▶ │ mom-graph poller  (app creds, polls every 5 min)                 │
 recording      │   downloads MP4 + attendee list ──┐                              │
                │                                   ▼                              │
Upload (UI) ──▶ │ mom-api (FastAPI :8010, nginx 443 /mom/) ──▶ jobs table (SQLite)│
                │                                   ▼                              │
DMZ Windows ──▶ │ mom-worker                                                       │
 bot (live PCM, │   1. decode (PyAV) → 16 kHz mono                                │
 Phase 4)       │   2. diarize (pyannote)  → speaker turns                         │
                │   3. transcribe turns (Malaysian Whisper, language=ms)           │
                │   4. map speakers → names (attendee list / UI)                   │
                │   5. LLM map‑reduce → minutes JSON  ──▶ vLLM mom-llm :8002       │
                │   6. Indonesian‑word check (+1 retry)                             │
                │   7. render .docx (python‑docx, PTPTN template)                  │
                │                                                                  │
                │ SQLite /AI-DATA/mom/data/mom.db: users, meetings, jobs, audit   │
                │ /AI-DATA/mom/data/meetings/<id>/: media, transcript, minutes    │
                └──────────────────────────────────────────────────────────────────┘
```

## Long meetings
A 2‑hour meeting produces roughly 40k tokens of transcript, more than the model's 32k context. The worker therefore uses **map‑reduce**:
1. **Map:** split the transcript into ~15‑minute chunks. Each chunk yields notes: topics discussed, decisions, and actions (what / who / when).
2. **Reduce:** merge all chunk notes into the final minutes, grouping them into agenda items.

Meeting metadata (title, date, time, place, chairperson, attendees) comes from Teams/Graph or the user, **never from the LLM**, so it can't be hallucinated.

## GPU budget (shared H100, 94 GB)
Applied 2026‑10‑28. Before that, voice vLLM had 0.72 (67 GB), but its metrics showed only 16 requests in 46 days.

| Process | Port | Setting | GPU memory (measured) |
|---|---|---|---|
| vLLM `malaysian-voice` (Qwen3‑14B), `voice-llm.service` | 8001 | util 0.36, max‑model‑len 16384, ~21k‑token KV | 32.4 GB |
| voice_chat speech service | 8081 | — | 6.6–7.5 GB |
| **vLLM `mom-llm`** (Malaysian‑Qwen2.5‑32B FP8), `mom-llm.service` | 8002 | util 0.46, max‑model‑len 32768, 36,752‑token KV | 43.4 GB |
| **mom-worker** (Whisper + pyannote), per job | — | one job at a time | ~2–5 GB |
| Headroom | | | ~5 GB |

Start order matters, because vLLM checks free memory at startup: voice-llm → voice-speech → mom-llm. `mom-llm.service` is ordered `After=` the voice units but doesn't `Require` them, so MoM can never take voice chat down. To give voice chat its memory back, stop mom-llm and set voice util back to 0.72 (the backup is `malaysian-voice.yaml.bak-20261028`).

Ports: 8001 voice LLM, 8002 MoM LLM, 8010 MoM API/UI.

## Web app (Phase 2)
| Unit | What it does | Log |
|---|---|---|
| `mom-api.service` | uvicorn `server.app:app` on 127.0.0.1:8010. Pages, JSON API, uploads streamed straight to disk | `/AI-DATA/logs/mom/mom-api.log` |
| `mom-worker.service` | `python -m server.worker`: takes one job at a time from the `jobs` table. Loads Whisper/pyannote per job and frees them, so it holds no GPU memory between jobs | `/AI-DATA/logs/mom/mom-worker.log` |

- **Why SQLite, not Redis + PostgreSQL:** one GPU runs one job at a time, so a table polled by one worker is the whole queue. There's nothing extra to install as root or operate, and WAL mode lets the API read while the worker writes. Moving to PostgreSQL later only touches `server/db.py`.
- **Jobs:** `process` (recording → transcript → minutes) and `minutes` (edited transcript → minutes). A job left `running` by a crashed worker is marked failed on restart, not retried, so a bad file can't crash‑loop the worker.
- **Data:** `/AI-DATA/mom/data` (mode 700). The glossary edited on the admin page lives there too (`glossary.txt`, seeded from `configs/glossary.txt`), so a redeploy never overwrites it.
- **Sign‑in:** local accounts (scrypt‑hashed) until the Entra app registration exists; then Entra SSO on the same registration. Users see their own meetings; admins see all.
- **CSRF:** every state‑changing `/api` call needs the `X-MoM: 1` header, which a cross‑site form can't send.
- **Measured** on the 1.1‑min test meeting through the web app: 48 s from upload to finished minutes; voice_chat health check passed during the job.

nginx: `configs/nginx-mom.conf` (root needed, see the file). The app reads its `/mom` prefix from `X-Forwarded-Prefix`, so no `sub_filter` rewriting is needed.

## Minutes format (output)
Malaysian government style, in BM (or English if chosen):

1. Header: **MINIT MESYUARAT** · tajuk · bilangan
2. Tarikh · Masa · Tempat (Microsoft Teams)
3. **Kehadiran**: Pengerusi, Hadir, Turut Hadir, Tidak Hadir
4. Numbered agenda items, each with:
   - Perbincangan (points)
   - **Keputusan**
   - **Tindakan**: oleh (pegawai/bahagian) · tarikh sasaran
5. Hal‑hal Lain
6. Penangguhan
7. Consolidated action table: Bil · Perkara · Tindakan Oleh · Tarikh
8. Footer: *Draf dijana secara automatik — perlu disemak sebelum diedarkan.*

## Repository layout
Follows the `voice_chat` conventions on ptgpu2:
```
mom/
  README.md
  docs/                  this documentation
  configs/               glossary, prompts, docx template
  mom/                   python package
    config.py            env‑var configuration
    audio.py             decode any media → 16 kHz mono
    asr.py               Malaysian Whisper
    diarize.py           pyannote
    transcript.py        segments, rendering, chunking
    minutes.py           LLM prompts, map‑reduce, JSON schema
    indonesian.py        Indonesian‑word detector
    export_docx.py       .docx renderer
    cli.py               `python -m mom run meeting.mp4`
    graph.py             Phase 3 — Graph client, Teams transcript → speaker names
    terms.py             English technical terms translated by mistake (server → pelayan)
    pipeline.py          transcribe() / write_minutes(), shared by CLI and worker
  server/                Phase 2 — web app
    app.py               FastAPI pages + JSON API
    worker.py            GPU job runner
    teams.py             Phase 3 — Teams poller (systemd mom-graph)
    db.py, store.py      SQLite schema/queue, per-meeting files
    auth.py              scrypt password hashing
    templates/, static/  Jinja pages, vanilla JS editors
  bot/                   Phase 4 — .NET media bot
  scripts/               numbered install / check / benchmark scripts
  tests/
```

## Security
- Services bind to `127.0.0.1` except the nginx front (TLS). The UI requires sign‑in (local accounts now, Entra SSO once the app registration exists).
- Graph uses a least‑privilege app restricted by the Teams Application Access Policy. The client secret is kept in `~/.config/mom/graph.env` (mode 600) on ptgpu2, not in the repo.
- Audio and transcripts stay on `/AI-DATA`, with a retention job deleting audio after the agreed period.
- An audit log records who viewed, edited, or exported which minutes.
