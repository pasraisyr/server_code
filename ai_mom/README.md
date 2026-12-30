# MoM — Teams Meeting → Minit Mesyuarat

Turns Microsoft Teams meeting audio into formal minutes of meeting (minit mesyuarat). It handles **Bahasa Melayu Malaysia** (not Indonesian), **English**, and code‑switched BM/English. Everything runs **on‑prem on ptgpu2** with open‑weight models, so no meeting audio or text goes to a cloud AI service.

```
Teams recording / live call
   → Malaysian Whisper (speech‑to‑text, language = ms)
   → pyannote (who spoke when)
   → Malaysian‑Qwen3 LLM via vLLM (writes the minutes)
   → minit mesyuarat .docx (human review before issue)
```

## Documentation
| Doc | What's in it |
|---|---|
| [docs/01-requirements.md](docs/01-requirements.md) | Everything you need: hardware, M365/Entra, network, software, test data |
| [docs/02-models.md](docs/02-models.md) | Which models and why; how we keep output Malaysian Malay, not Indonesian |
| [docs/03-architecture.md](docs/03-architecture.md) | Components, data flow, GPU budget on ptgpu2, minutes format |
| [docs/04-m365-setup.md](docs/04-m365-setup.md) | Step‑by‑step for the tenant admin: app registration, permissions, access policy |
| [docs/05-roadmap.md](docs/05-roadmap.md) | Build phases and how each one is verified |
| [docs/06-network.md](docs/06-network.md) | Firewall request for the network team: hostnames ptgpu2 must reach |

## Quick start (ptgpu2)
```bash
cd ~/mom
export HF_HOME=/AI-DATA/hf-cache HF_HUB_OFFLINE=1
PY=/AI-DATA/venvs/mom-env/bin/python

$PY scripts/21-mom-check.py                     # pre-flight: GPU, models, LLM, diarization

# synthetic 1-minute test meeting from voice_chat's Malaysian TTS
python3 scripts/23-make-test-meeting.py out/test-meeting.wav

# whole pipeline: audio → transcript → minutes → .docx (LLM: mom-llm on :8002)
$PY -m mom run out/test-meeting.wav --out out \
  --title "Mesyuarat Jawatankuasa Projek" --date "28 Oktober 2026" \
  --chair "Puan Idayu" --present out/present.txt --logo ~/voice_chat/logo_ptptn.png

# re-run only the LLM (e.g. compare with the 14B), or re-render after editing the JSON
LLM_URL=http://127.0.0.1:8001/v1 LLM_MODEL=malaysian-voice \
  $PY -m mom minutes out/test-meeting.transcript.json --out out --title "..."
$PY -m mom docx out/test-meeting.minutes.json --out out
```
Outputs in `out/`: `*.transcript.json|txt`, `*.minutes.json` (minutes + map notes + Indonesian‑word check), `*.docx`.

Services: `systemctl --user status mom-llm` (log `/AI-DATA/logs/mom/mom-llm.log`). Environment: `scripts/19-lock-and-wheels.sh` (on a machine with internet) → `scripts/20-install-mom.sh`. Network check: `scripts/25-net-check.sh`.

Unit tests (no GPU needed): `python -m pytest`.

## Web app (Phase 2)
`mom-api` (127.0.0.1:8010) + `mom-worker`, installed by `scripts/27-install-mom-web.sh`. Upload a recording → progress → edit transcript (speaker names, find/replace, click a timestamp to hear it) → edit minutes → download .docx. Admin page: users, glossary, audit log.

```bash
# first admin account (prompts for the password)
/AI-DATA/venvs/mom-env/bin/python scripts/26-mom-user.py add <username> --name "<Nama Penuh>" --admin
```
Users reach it at **https://ai2.ptptn.gov.my/mom/** (nginx: `configs/nginx-mom.conf` → `/etc/nginx/mom-locations.inc`).

## Status
**Phase 1 runs end‑to‑end on ptgpu2** from `mom-env`, with the 32B `mom-llm`. 1.1 min of test audio → transcript in 12 s → minutes in ~17 s.

- Malaysian Malay works. The Indonesian check catches Whisper's "Desember" and the retry fixes it to "Disember".
- The glossary fixes ASR slips (Keminjam → Peminjam, Koperas → Korporat).
- The 32B puts actions under the right agenda item and owner, which the 14B got wrong. Its minit phrasing is plainer, so tune it on real recordings.
- Network opened 2026‑10‑28 ([docs/06-network.md](docs/06-network.md)). Speaker diarization works (3/3 speakers correct on the test meeting, 4 s for 1.1 min). Tenant: `tabung` (ID `9f4d3266-…`).
- **Phase 3 Teams import runs** (2026‑10‑29, `mom-graph`): a real Teams recording was found, downloaded, and turned into minutes with the subject, time and attendees filled in. Organisers are added on the Pentadbir page or with `scripts/28-teams-source.py`; each one needs the Teams access policy ([docs/04-m365-setup.md](docs/04-m365-setup.md)).
