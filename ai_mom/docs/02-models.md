# 02 — Models

All models are open‑weight and run locally on ptgpu2.

## Speech‑to‑text: `mesolitica/Malaysian-whisper-large-v3-turbo-v3`
- OpenAI Whisper large‑v3‑turbo, **fine‑tuned by Mesolitica (Malaysia)** on Malaysian Malay, Manglish, and BM/English code‑switching.
- Already downloaded on ptgpu2 and used by `voice_chat`. Needs ~1.7 GB GPU in bf16.
- **Always run with `language="ms"`.** Vanilla Whisper's language auto‑detect often labels Malaysian speech as Indonesian, and then spells words the Indonesian way.
- Baseline for comparison: `openai/whisper-large-v3` with `language="ms"`.

## Speaker diarization: `pyannote/speaker-diarization-community-1` (pyannote.audio 4)
- Splits the audio into "who spoke when" (Penutur 1, Penutur 2, …). Names are then mapped using the Teams attendee list or by the secretary in the UI.
- ~1.5 GB GPU. Gated on Hugging Face, so it needs a token. Not yet on ptgpu2 (see [06-network.md](06-network.md)).
- Audio is passed in memory, so pyannote 4 works without torchcodec/ffmpeg.
- The live bot (Phase 4) receives separate audio per participant, so it often doesn't need diarization.

## Minutes writer (LLM)
| Role | Model | Notes |
|---|---|---|
| **Default** (`mom-llm`, :8002) | **`mesolitica/Malaysian-Qwen2.5-32B-Instruct-FP8`** | Own vLLM instance since 2026‑10‑28. On the synthetic test it put every action under the right agenda item with the right owner, which the 14B got wrong |
| Comparison | `mesolitica/Malaysian-Qwen3-14B` (`malaysian-voice`, :8001) | Better minit phrasing ("Mesyuarat dimaklumkan bahawa…") but misattributed actions. Select with `LLM_URL=http://127.0.0.1:8001/v1 LLM_MODEL=malaysian-voice` |
| Comparison | `Qwen/Qwen3.6-27B-FP8` | On disk. Would replace mom-llm in `configs/mom-llm.yaml` for a test |

The first comparison is a single synthetic 1‑minute meeting, so treat it as a hint, not a result. Decide on real PTPTN recordings.

Settings: thinking off (`chat_template_kwargs: {enable_thinking: false}`), low temperature (0.2–0.3), and JSON‑schema structured output so the minutes always parse.

GPU split between the two vLLM instances: [03-architecture.md](03-architecture.md#gpu-budget-shared-h100-94-gb).

## Keeping it Malaysian Malay, not Indonesian
1. **Malaysian‑tuned models at both steps.** Both the speech model and the LLM come from Mesolitica.
2. **Forced language** `ms` in speech‑to‑text; no auto‑detect.
3. **System prompt in DBP Malay**: *"Tulis dalam Bahasa Melayu Malaysia baku (DBP), bukan Bahasa Indonesia."* It includes contrast pairs:

   | Use (Malaysia) | Never (Indonesia) |
   |---|---|
   | mesyuarat | rapat |
   | pejabat | kantor |
   | kerajaan | pemerintah |
   | dasar | kebijakan |
   | boleh | bisa |
   | percuma | gratis |
   | wang | uang |
   | jadual | jadwal |
   | tarikh | tanggal |
   | berjaya | berhasil |
   | pengurusan | manajemen |
   | kualiti / aktiviti / universiti | kualitas / aktivitas / universitas |
   | Isnin / Khamis / Jumaat | Senin / Kamis / Jumat |
   | Mac / Jun / Julai / Ogos / Disember | Maret / Juni / Juli / Agustus / Desember |
4. **Few‑shot examples**: 2–3 real PTPTN minutes show the register and format.
5. **Automatic check**: the output is scanned for Indonesian‑only words. If any are found, the model regenerates once with the words listed; anything left is flagged to the reviewer.
6. **Glossary**: PTPTN terms and attendee names are fed to the LLM, and to the speech model when supported.
7. **Human review** before minutes are issued. The document is marked *draf dijana AI*.

## How we pick the final models
On the PTPTN test set:
- **Speech‑to‑text:** WER/CER per model (`jiwer`). Mesolitica must clearly beat vanilla Whisper.
- **LLM:**
  - Count of Indonesian‑only words (target 0).
  - Secretariat score 1–5 on decisions, action items, owners/dates, and language register.
  - Time per 1‑hour meeting.
