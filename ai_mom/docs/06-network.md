# 06 — Network access request (for the network team)

**Server:** ptgpu2 (`aigpu2-devp`, 172.73.204.7) · **Direction:** outbound only · **Protocol:** HTTPS, TCP 443

Please allow these **by hostname (FQDN / wildcard), not by IP**. Most of them sit behind CDNs or Microsoft front doors whose IPs rotate. On 2026‑10‑28 several hosts flipped between open and blocked across tests minutes apart (`login.microsoftonline.com`, `download.pytorch.org`, `cas-bridge.xethub.hf.co`), which is the signature of an IP‑based allow‑list.

## Required

| # | Purpose | Hostnames | Status 2026‑10‑28 (after opening) |
|---|---|---|---|
| 1 | Microsoft sign‑in (token for Graph API) | `login.microsoftonline.com` | **open**, HTTPS 200 |
| 2 | Microsoft Graph (meeting info, recordings, attendance) | `graph.microsoft.com` | **open**, HTTPS 200 |
| 3 | Teams recording downloads (stored in SharePoint/OneDrive) | `tabung.sharepoint.com`, `tabung-my.sharepoint.com` (or `*.sharepoint.com`) | **open**, 3/3 |
| 4 | Python packages | `pypi.org`, `files.pythonhosted.org` | **open**, HTTPS 200 |
| 5 | PyTorch / NVIDIA CUDA packages | `download.pytorch.org`, `pypi.nvidia.com` | **open**, HTTPS 200 |
| 6 | Hugging Face models (speaker‑diarization model, future model updates) | `huggingface.co`, `*.huggingface.co`, `*.hf.co` (includes `cdn-lfs.hf.co`, `cdn-lfs-us-1.hf.co`, `cas-bridge.xethub.hf.co`, `cas-server.xethub.hf.co`, `transfer.xethub.hf.co`) | **open**, HTTPS 200 |

The old `cdn-lfs*.huggingface.co` names no longer exist in DNS; Hugging Face serves files from `*.hf.co`.

Simplest rule set: `login.microsoftonline.com`, `graph.microsoft.com`, `*.sharepoint.com`, `pypi.org`, `files.pythonhosted.org`, `download.pytorch.org`, `pypi.nvidia.com`, `*.huggingface.co`, `huggingface.co`, `*.hf.co`.

Items 4–6 are needed only when installing or updating software and models. If a permanent rule is not acceptable, a time‑boxed window during maintenance also works. Until then, packages are carried in manually (see [01-requirements.md](01-requirements.md#offline-installs)).

## Ports summary

| Phase | From → To | Port | Why |
|---|---|---|---|
| 1–3 | ptgpu2 → Internet (hostnames above) | **TCP 443 outbound** | All of the above is HTTPS. Nothing else is needed |
| 1–3 | ptgpu2 → internal DNS (172.73.202.11/.13) | UDP/TCP 53 | Already works |
| 2 | PTPTN staff LAN → ptgpu2 | TCP 443 inbound (internal only) | Web UI through the existing nginx. Not exposed to the Internet |
| 4 | Internet / Microsoft → bot VM (DMZ) | TCP 443 inbound | Teams call signalling (webhook) |
| 4 | Microsoft media relays → bot VM | TCP 8445 inbound (assigned when the bot is built) | Real‑time meeting audio |
| 4 | bot VM → Microsoft media | UDP 3478–3481 and TCP 443 outbound, to 52.112.0.0/14 and 52.122.0.0/15 | Teams media relays |
| 4 | bot VM → Internet | TCP 80 outbound | Windows certificate revocation checks (CRL/OCSP) |
| 4 | bot VM → ptgpu2 | one internal TCP port (e.g. 8010) | Streams audio to the MoM service |

## Later (Phase 4: live meeting bot)
This is not for ptgpu2. It's for the separate Windows bot VM in the DMZ:
- **Inbound** from Microsoft Teams media relays to the bot's public HTTPS endpoint and media ports (exact ranges from Microsoft's "Microsoft 365 URLs and IP address ranges", Teams media section).
- **Internal**: bot VM → ptgpu2 audio stream port (to be assigned).

## How to verify
On ptgpu2:
```bash
TENANT=tabung ~/mom/scripts/25-net-check.sh
```
Each host is tried three times and reported as OPEN (3/3), PARTIAL or BLOCKED. Everything above should show **OPEN (3/3)**.
