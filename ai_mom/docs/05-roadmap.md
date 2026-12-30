# 05 — Roadmap

## Phase 1 — Core pipeline (CLI)
Input a recording file, get minutes as .docx.
- `python -m mom run meeting.mp4 --title "…" --date 2026-10-27 --attendees attendees.txt`
- Outputs: `transcript.json`, `transcript.txt` (timestamps + speakers), `minutes.json`, `minit.docx`
- Benchmark scripts for the ASR and LLM comparisons
- **Done when:**
  - a 1‑hour PTPTN recording produces reviewable minutes in under ~10 min
  - the minutes contain zero Indonesian‑only words
  - Mesolitica WER beats vanilla Whisper on the test set

## Phase 2 — Web app (built 2026‑10‑28)
- FastAPI + SQLite job queue + one GPU worker, behind nginx (TLS). Local accounts now, Entra SSO when the app registration exists
- PDF export not yet: needs LibreOffice on ptgpu2 (root install). Users can save the .docx as PDF in Word
- Upload; job progress; **transcript editor** (fix words, rename speakers); **minutes editor**; regenerate; export .docx/PDF
- Glossary admin; audit log; systemd units (`mom-api`, `mom-worker`)
- **Done when:** the secretariat can process a meeting end‑to‑end without the CLI, and `voice_chat` health checks stay green during a job

## Phase 3 — Graph auto‑fetch (built 2026‑10‑29)
- `mom-graph` poller (`server/teams.py`, `mom/graph.py`): every 5 min, for each organiser on the Pentadbir page, finds new recordings from the last 7 days. It downloads the MP4, takes the subject, times and attendance list, and queues a job. Verified on a real PTPTN Teams recording.
- Speaker names: when Teams transcription was on, its transcript names our diarized speakers by time overlap. People sharing one device are left for the secretary.
- Organizer gets a link to the draft when it's ready (email/Teams message: optional)
- **Done when:** a test Teams meeting's draft minutes appear in the UI ≤10 min after the recording is available

## Phase 4 — Live meeting bot
- .NET bot on the DMZ Windows VM joins the meeting and streams per‑speaker audio to ptgpu2
- Streaming ASR endpoint; live transcript in the UI; minutes generated when the call ends
- Recording/compliance notice via `updateRecordingStatus`
- **Done when:** the bot joins a test call, the live transcript appears with speaker names, and the minutes are produced at hang‑up

## Verification summary
| Check | Method | Target |
|---|---|---|
| ASR accuracy | WER/CER vs hand‑corrected transcripts (`jiwer`) | Mesolitica < vanilla Whisper; track per meeting type |
| Malaysian Malay | Indonesian‑word detector on minutes | 0 words |
| Minutes quality | Secretariat 1–5 rubric: decisions, actions, owners/dates, register | ≥4 average |
| Speed | Wall time for 1‑h meeting | ≤10 min |
| No impact on voice chat | `nvidia-smi`, `voice_chat/scripts/13-healthcheck.py` during jobs | healthy |
