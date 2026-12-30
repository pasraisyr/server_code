# 01 — Requirements (items needed)

## 1. GPU server — ptgpu2 (already available)
Checked on the live server (`aigpu2-devp`):

| Item | Current state | Needed for MoM |
|---|---|---|
| OS | RHEL 9.7, 16 vCPU, 125 GB RAM | OK |
| GPU | NVIDIA H100 NVL vGPU, 94 GB, shared. Since 2026‑10‑28: voice vLLM 0.36, MoM vLLM 0.46 (table in [03-architecture.md](03-architecture.md#gpu-budget-shared-h100-94-gb)) | ~10 GiB left for the MoM worker (needs ~5) |
| LLM servers | voice_chat: `Malaysian-Qwen3-14B` on `:8001`. **MoM: `mom-llm` = `Malaysian-Qwen2.5-32B-Instruct-FP8` on `:8002`** (`mom-llm.service`) | Running |
| Python env | **`/AI-DATA/venvs/mom-env`**: torch 2.13 cu130, transformers 5.15, pyannote.audio 4.0.7, built from `requirements.lock` | Done |
| Speech model | `mesolitica/Malaysian-whisper-large-v3-turbo-v3` in `/AI-DATA/hf-cache` | Reused, already downloaded |
| Disk | `/AI-DATA` 1 TB, 760 GB free | Store audio and outputs here |
| Containers | No Docker | Deploy as Python venv + systemd (same as `voice_chat`) |
| Outbound internet | Opened 2026‑10‑28: Microsoft sign‑in, Graph, PyPI, PyTorch/NVIDIA, Hugging Face (list in [06-network.md](06-network.md)) | All open, including SharePoint (`tabung`) |

### Offline installs
ptgpu2 can now reach PyPI, `pypi.nvidia.com`, `download.pytorch.org` and Hugging Face directly. The offline route below stays as a fallback for when the firewall changes:
- **Python packages (`mom-env`):** on a machine with internet, run `scripts/19-lock-and-wheels.sh`. It compiles `requirements.in` → `requirements.lock` and downloads all 127 Linux wheels (~2.8 GB, mostly CUDA). Copy them with `rsync -a wheels/ ptgpu2:/AI-DATA/mom/wheels/`, then run `scripts/20-install-mom.sh` on ptgpu2. The install is fully offline (`--no-index`). Once PyPI is open, use `USE_PYPI=1 scripts/20-install-mom.sh` instead.
- **pyannote model:** on a machine with internet, run `HF_HOME=./hf hf download pyannote/speaker-diarization-community-1` with an HF token that has accepted the model's conditions. Copy `./hf/hub/models--pyannote--speaker-diarization-community-1` into `/AI-DATA/hf-cache/hub/` and run with `HF_HUB_OFFLINE=1`.
- **Services:** every unit that loads Hugging Face models needs `HF_HUB_OFFLINE=1`, or startup hangs retrying huggingface.co. `voice-speech.service` got a drop‑in for this (`~/.config/systemd/user/voice-speech.service.d/hf-offline.conf`) after it hung on restart on 2026‑10‑28.

### To install on ptgpu2
- [x] `/AI-DATA/venvs/mom-env` (offline from the wheelhouse)
- [x] `mom-llm.service` (32B minutes model), with voice_chat cut to 0.36
- [x] Speaker‑diarization model `pyannote/speaker-diarization-community-1` in `/AI-DATA/hf-cache` (downloaded 2026‑10‑28; loads offline, no token needed at runtime)
- [x] Network request in [06-network.md](06-network.md) (all hosts open, including SharePoint)
- [x] Phase 2 web app: `mom-api` + `mom-worker` services, data in `/AI-DATA/mom/data` (SQLite, no PostgreSQL/Redis needed)
- [x] **nginx route `/mom/`** (2026‑10‑30): `configs/nginx-mom.conf` installed as `/etc/nginx/mom-locations.inc`, included from the 443 server block of `/etc/nginx/conf.d/voice.conf`

## 2. Microsoft 365 / Entra ID (tenant admin)
Details in [04-m365-setup.md](04-m365-setup.md).
- [x] Entra ID **app registration** (client ID + secret or certificate): "PTPTN-AI-Devp"
- [x] Graph **application** permissions + admin consent: `OnlineMeetings.Read.All`, `OnlineMeetingRecording.Read.All`, `OnlineMeetingTranscript.Read.All`, `OnlineMeetingArtifact.Read.All` (attendance report), `User.Read.All`
- [x] Teams **Application Access Policy** granted to the users whose meetings are processed (pilot: m.muslim@ptptn.gov.my)
- [ ] Teams meeting policy: **cloud recording enabled**
- [ ] Web UI sign‑in: an Entra app for SSO (can be the same registration)

## 3. Live meeting bot (Phase 4 only)
- [ ] **Windows Server VM in the DMZ** with a public DNS name + TLS certificate. Microsoft's real‑time media SDK runs only on Windows/.NET, and Microsoft must be able to reach the bot from outside.
- [ ] Internal network path from the bot VM → ptgpu2 (audio stream)
- [ ] **Azure Bot** resource with Teams channel + calling enabled
- [ ] Extra Graph permissions: `Calls.JoinGroupCall.All`, `Calls.AccessMedia.All`
- [ ] Decision on how participants are notified. The bot must show the recording notice (`updateRecordingStatus`); this also covers PDPA consent.

## 4. Data and people
- [ ] **2–3 hours of real PTPTN meeting recordings** (BM, English, mixed), with **hand‑corrected transcripts** for measuring accuracy
- [ ] **2–3 approved past minutes** in the official PTPTN format, used as examples and for the .docx template
- [ ] **Glossary**: acronyms, unit/department names, product names (PTPTN, SSPN‑i, …), names of regular attendees
- [ ] A secretariat reviewer to score generated minutes during testing
- [ ] Data‑protection sign‑off: retention period for audio/transcripts, who can access them
