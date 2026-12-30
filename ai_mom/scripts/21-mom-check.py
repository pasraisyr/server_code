#!/usr/bin/env python3
"""Pre-flight for MoM: every dependency the pipeline touches, without running it.

    HF_HOME=/AI-DATA/hf-cache /AI-DATA/venvs/mom-env/bin/python scripts/21-mom-check.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mom import config  # noqa: E402

failed = False


def report(ok: bool, name: str, detail: str, required: bool = True) -> None:
    global failed
    mark = "ok  " if ok else ("FAIL" if required else "warn")
    print(f"[{mark}] {name}: {detail}")
    failed |= required and not ok


try:
    import torch

    cuda = torch.cuda.is_available()
    detail = f"torch {torch.__version__}, cuda={cuda}"
    if cuda:
        free, total = torch.cuda.mem_get_info()
        detail += f", GPU free {free / 2**30:.1f} of {total / 2**30:.1f} GiB"
        report(free > 5 * 2**30, "torch", detail)
    else:
        report(False, "torch", detail)
except ImportError as exc:
    report(False, "torch", str(exc))

try:
    import av

    report(True, "PyAV", av.__version__)
except ImportError as exc:
    report(False, "PyAV", str(exc))

try:
    from huggingface_hub import try_to_load_from_cache

    hit = try_to_load_from_cache(config.ASR_MODEL, "config.json")
    report(isinstance(hit, str), "ASR weights",
           f"{config.ASR_MODEL} {'cached' if isinstance(hit, str) else 'NOT in cache'} "
           f"(HF_HOME={os.getenv('HF_HOME', '~/.cache/huggingface')})")
except ImportError as exc:
    report(False, "ASR weights", str(exc))

try:
    import httpx

    r = httpx.get(f"{config.LLM_URL}/models", timeout=10)
    ids = [m["id"] for m in r.json().get("data", [])]
    report(config.LLM_MODEL in ids, "LLM", f"{config.LLM_URL} serves {ids}, want {config.LLM_MODEL}")
except Exception as exc:  # noqa: BLE001
    report(False, "LLM", f"{config.LLM_URL}: {exc}")

try:
    import pyannote.audio
    from huggingface_hub import try_to_load_from_cache

    cached = isinstance(try_to_load_from_cache(config.DIARIZE_MODEL, "config.yaml"), str)
    report(cached or bool(config.HF_TOKEN), "diarization",
           f"pyannote.audio {pyannote.audio.__version__}, {config.DIARIZE_MODEL} "
           f"{'cached' if cached else 'NOT cached'}, HF_TOKEN {'set' if config.HF_TOKEN else 'not set'}",
           required=False)
except ImportError:
    report(False, "diarization", "pyannote.audio not installed (transcripts will have no speakers)",
           required=False)

try:
    import docx  # noqa: F401

    report(True, "python-docx", "importable")
except ImportError as exc:
    report(False, "python-docx", str(exc))

sys.exit(1 if failed else 0)
