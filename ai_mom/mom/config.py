"""Runtime configuration, all overridable by environment variable."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# --- LLM ----------------------------------------------------------------------
# mom-llm (configs/mom-llm.yaml): Malaysian-Qwen2.5-32B FP8 on its own vLLM.
# voice_chat's 14B stays reachable for comparison:
#   LLM_URL=http://127.0.0.1:8001/v1 LLM_MODEL=malaysian-voice
# 127.0.0.1, never localhost: localhost resolves to ::1 on ptgpu2 while vLLM
# binds IPv4, which fails with ECONNRESET.
LLM_URL = os.getenv("LLM_URL", "http://127.0.0.1:8002/v1")
LLM_MODEL = os.getenv("LLM_MODEL", "mom-llm")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
# A reduce over a 2-hour meeting is one long generation; give it room.
LLM_TIMEOUT = float(os.getenv("LLM_TIMEOUT", "900"))
# Minutes are factual extraction, not conversation: keep sampling tight.
TEMPERATURE = float(os.getenv("MOM_TEMPERATURE", "0.2"))
MAP_MAX_TOKENS = int(os.getenv("MOM_MAP_MAX_TOKENS", "3072"))
REDUCE_MAX_TOKENS = int(os.getenv("MOM_REDUCE_MAX_TOKENS", "8192"))

# Malaysian-Qwen3-14B is served with max-model-len 32768. A 15-minute chunk of
# BM speech is ~2-3k words; the char cap is the backstop for fast talkers so
# prompt + notes always fit with the system prompt and glossary on top.
CHUNK_MINUTES = float(os.getenv("MOM_CHUNK_MINUTES", "15"))
CHUNK_MAX_CHARS = int(os.getenv("MOM_CHUNK_MAX_CHARS", "24000"))

# --- speech-to-text ---------------------------------------------------------
# Same checkpoint voice_chat's speech service uses; already in /AI-DATA/hf-cache.
ASR_MODEL = os.getenv("ASR_MODEL", "mesolitica/Malaysian-whisper-large-v3-turbo-v3")
# Forced, never auto-detected: Whisper's language ID routinely labels
# Malaysian speech as Indonesian and then spells it the Indonesian way.
ASR_LANGUAGE = os.getenv("ASR_LANGUAGE", "ms")
ASR_DEVICE = os.getenv("ASR_DEVICE", "cuda:0")
ASR_BATCH_SIZE = int(os.getenv("ASR_BATCH_SIZE", "8"))
SAMPLE_RATE = 16_000

# --- diarization -------------------------------------------------------------
# pyannote.audio 4's recommended pipeline; one repo holds segmentation and
# embedding, so it is a single folder to carry into the offline HF cache.
DIARIZE_MODEL = os.getenv("DIARIZE_MODEL", "pyannote/speaker-diarization-community-1")
HF_TOKEN = os.getenv("HF_TOKEN", "")
# Whisper's short-form path takes at most 30 s; stay under it with margin.
MAX_SPAN_SECONDS = float(os.getenv("MOM_MAX_SPAN_SECONDS", "28"))
MIN_SPAN_SECONDS = float(os.getenv("MOM_MIN_SPAN_SECONDS", "0.4"))
# Same-speaker turns closer than this are one utterance with a breath in it.
MERGE_GAP_SECONDS = float(os.getenv("MOM_MERGE_GAP_SECONDS", "0.8"))

# --- prompt material ---------------------------------------------------------
GLOSSARY_PATH = Path(os.getenv("MOM_GLOSSARY", str(ROOT / "configs" / "glossary.txt")))
EXAMPLES_DIR = Path(os.getenv("MOM_EXAMPLES", str(ROOT / "configs" / "examples")))
EXAMPLE_MAX_CHARS = int(os.getenv("MOM_EXAMPLE_MAX_CHARS", "4000"))
MAX_EXAMPLES = int(os.getenv("MOM_MAX_EXAMPLES", "2"))
