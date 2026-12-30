"""Chat completion client and prompt assembly.

Two deliberate constraints shape this module.

First, it must not import ``retrieval``: the dependency edge runs
``retrieval -> expansion -> llm``, so a runtime import here would close a cycle. The chunk
and curated objects are therefore consumed structurally (title/text/score attributes) and
typed only under ``TYPE_CHECKING``.

Second, the context budget is enforced with a character heuristic (3.6 characters per
token) instead of a real tokenizer. Loading a tokenizer into the API process would cost
hundreds of megabytes of RSS per uvicorn worker for a value that only decides how many
sources to drop; 3.6 is deliberately conservative for mixed Malay/English text, where
tokenizers average closer to 4 characters per token, so the estimate overshoots and the
server-side context window is never the thing that fails.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Sequence
from typing import TYPE_CHECKING, Any

import httpx

from ..config import settings

if TYPE_CHECKING:  # pragma: no cover - typing only, never imported at runtime
    from .retrieval import CuratedMatch, RetrievedChunk

log = logging.getLogger("rag.llm")

SYSTEM_PROMPT = (
    "You are the PTPTN knowledge assistant. Answer **only** from the numbered sources "
    "below. Cite every claim with its source marker like `[3]`. If the sources do not "
    "contain the answer, say so plainly and do not guess. **Reply in the same language as "
    "the user's question** (Bahasa Melayu or English). Sources marked `[V]` are answers "
    "verified by a PTPTN editor — prefer them over document extracts when they conflict."
)

CHARS_PER_TOKEN = 3.6

_client: httpx.AsyncClient | None = None
_client_lock = asyncio.Lock()


class ChatError(RuntimeError):
    """Raised when the chat server answers with a non-200 status or unusable body."""


def estimate_tokens(text: str) -> int:
    """Character-based token estimate; see the module docstring for why it is not exact."""
    return int(len(text) / CHARS_PER_TOKEN) + 1


def resolve_model(model: str | None) -> str:
    """Return a model the chat server actually serves.

    An unknown name is never forwarded: the shared llama-server router would answer 404
    and the user would lose the answer over a stale dropdown value.
    """
    allowed = settings.chat_model_list
    if model and model in allowed:
        return model
    if model:
        log.warning("requested model %r is not in CHAT_MODELS; using %s", model, settings.chat_model)
    if settings.chat_model in allowed or not allowed:
        return settings.chat_model
    return allowed[0]


def _render_curated(index: int, match: Any) -> str:
    question = str(getattr(match, "question", "") or "").strip()
    answer = str(getattr(match, "answer_md", "") or "").strip()
    head = f"[V{index}] Jawapan disahkan / Verified answer"
    if question:
        head = f"{head} — {question}"
    return f"{head}\n{answer}"


def _render_chunk(n: int, chunk: Any) -> str:
    title = str(getattr(chunk, "title", "") or "").strip() or "(untitled)"
    heading = getattr(chunk, "heading_path", None)
    page = getattr(chunk, "page_no", None)
    head = f"[{n}] {title}"
    if heading:
        head = f"{head} — {heading}"
    if page is not None:
        head = f"{head} (p.{page})"
    body = str(getattr(chunk, "text", "") or "").strip()
    return f"{head}\n{body}"


def _score_of(item: Any) -> float:
    try:
        return float(getattr(item, "score", 0.0) or 0.0)
    except (TypeError, ValueError):
        return 0.0


def build_messages(
    question: str,
    chunks: Sequence[RetrievedChunk] | Sequence[Any],
    curated: Sequence[CuratedMatch] | Sequence[Any],
) -> list[dict[str, str]]:
    """Render the prompt, dropping the lowest-scoring sources until it fits the budget.

    Source numbers are the position in ``chunks`` as received, so they stay aligned with
    the ``citations`` event the UI renders even when a source is dropped from the prompt:
    a citation the model never saw is confusing, a citation whose number points at the
    wrong document is wrong.
    """
    curated_blocks = [(i + 1, _render_curated(i + 1, m), _score_of(m)) for i, m in enumerate(curated)]
    chunk_blocks = [(i + 1, _render_chunk(i + 1, c), _score_of(c)) for i, c in enumerate(chunks)]

    overhead = estimate_tokens(SYSTEM_PROMPT) + estimate_tokens(question) + 64
    budget = max(256, settings.chat_context_tokens - overhead)

    def total(items: list[tuple[int, str, float]]) -> int:
        return sum(estimate_tokens(block) + 2 for _, block, _ in items)

    # Verified answers are pinned: document extracts give way first, cheapest source of
    # slack and the one whose loss costs the least answer quality.
    droppable = sorted(chunk_blocks, key=lambda item: (item[2], -item[0]))
    kept_chunks = list(chunk_blocks)
    while droppable and total(curated_blocks) + total(kept_chunks) > budget:
        victim = droppable.pop(0)
        kept_chunks = [item for item in kept_chunks if item[0] != victim[0]]

    kept_curated = list(curated_blocks)
    while len(kept_curated) > 1 and total(kept_curated) + total(kept_chunks) > budget:
        kept_curated.pop()

    parts: list[str] = []
    if kept_curated:
        parts.append("\n\n".join(block for _, block, _ in kept_curated))
    if kept_chunks:
        parts.append("\n\n".join(block for _, block, _ in kept_chunks))
    context = "\n\n".join(parts) if parts else "(no sources available)"

    # Last resort: a single pinned verified answer can be longer than the whole budget.
    # Truncating is better than letting the server reject the request outright.
    max_chars = int(budget * CHARS_PER_TOKEN)
    if len(context) > max_chars:
        context = context[:max_chars].rstrip() + "\n[…]"

    user = f"Sources:\n{context}\n\nQuestion: {question}"
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]


async def _http() -> httpx.AsyncClient:
    global _client
    if _client is None:
        async with _client_lock:
            if _client is None:
                _client = httpx.AsyncClient(
                    base_url=settings.chat_base_url.rstrip("/"),
                    timeout=settings.chat_timeout_s,
                )
    return _client


def _payload(
    messages: Sequence[dict[str, str]],
    *,
    model: str | None,
    temperature: float | None,
    max_tokens: int | None,
    stream: bool,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": resolve_model(model),
        "messages": list(messages),
        "temperature": settings.chat_temperature if temperature is None else temperature,
        "max_tokens": settings.chat_max_tokens if max_tokens is None else max_tokens,
        "stream": stream,
    }
    # The models behind the shared router are reasoning models: left alone they emit a
    # thinking block into `reasoning_content` and can exhaust `max_tokens` before writing
    # any `content` at all (observed: expansion returned finish_reason=length with an empty
    # content string). `reasoning_effort` is llama.cpp's switch for that; "none" keeps the
    # answer grounded in the supplied sources and cuts first-token latency. Set
    # CHAT_REASONING_EFFORT to low/medium/high to re-enable thinking.
    effort = settings.chat_reasoning_effort.strip()
    if effort:
        payload["reasoning_effort"] = effort
    return payload


def strip_thinking(text: str) -> str:
    """Drop a leading thinking block, whichever way the server framed it."""
    cleaned = text.strip()
    if cleaned.startswith("<think>"):
        _, _, cleaned = cleaned.partition("</think>")
    elif cleaned.startswith("</think>"):
        cleaned = cleaned[len("</think>") :]
    return cleaned.lstrip()


def _delta(raw: str) -> str | None:
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        log.warning("discarding unparseable SSE chunk from chat server")
        return None
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return None
    first = choices[0]
    delta = first.get("delta") if isinstance(first, dict) else None
    if isinstance(delta, dict):
        content = delta.get("content")
        if isinstance(content, str) and content:
            return content
    return None


async def stream_chat(
    messages: Sequence[dict[str, str]],
    *,
    model: str | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
) -> AsyncIterator[str]:
    """Yield content deltas from the chat server's SSE stream."""
    client = await _http()
    payload = _payload(
        messages, model=model, temperature=temperature, max_tokens=max_tokens, stream=True
    )
    async with client.stream("POST", "/v1/chat/completions", json=payload) as response:
        if response.status_code != 200:
            body = (await response.aread()).decode("utf-8", "replace")
            raise ChatError(f"chat server returned {response.status_code}: {body[:1000]}")
        async for line in response.aiter_lines():
            line = line.strip()
            if not line or not line.startswith("data:"):
                continue
            data = line[len("data:") :].strip()
            if data == "[DONE]":
                return
            chunk = _delta(data)
            if chunk:
                yield chunk


async def complete(
    messages: Sequence[dict[str, str]],
    *,
    model: str | None = None,
    temperature: float | None = 0.0,
    max_tokens: int | None = None,
    timeout: float | None = None,
) -> str:
    """Non-streaming completion; returns the assistant message content."""
    client = await _http()
    payload = _payload(
        messages, model=model, temperature=temperature, max_tokens=max_tokens, stream=False
    )
    kwargs: dict[str, Any] = {"json": payload}
    if timeout is not None:
        kwargs["timeout"] = timeout
    response = await client.post("/v1/chat/completions", **kwargs)
    if response.status_code != 200:
        raise ChatError(f"chat server returned {response.status_code}: {response.text[:1000]}")
    body = response.json()
    choices = body.get("choices") if isinstance(body, dict) else None
    if not isinstance(choices, list) or not choices:
        raise ChatError("chat server returned no choices")
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str) and content.strip():
        return strip_thinking(content)
    # A reasoning model that spent its whole budget thinking leaves `content` empty; the
    # answer, if there is one, is at the tail of the thinking block.
    reasoning = message.get("reasoning_content") if isinstance(message, dict) else None
    if isinstance(reasoning, str) and reasoning.strip():
        return reasoning.strip()
    if isinstance(content, str):
        return content
    raise ChatError("chat server returned no message content")


async def aclose() -> None:
    global _client
    client, _client = _client, None
    if client is not None:
        await client.aclose()
