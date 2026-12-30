"""Embedding providers.

The query/document asymmetry is load-bearing, not cosmetic: Qwen3-Embedding was trained
with an instruction prefix on the *query* side only, and the reference cosine between the
prefixed query "What is the capital of China?" and the unprefixed document "The capital of
China is Beijing." is 0.7646. Prefixing both sides, or neither, collapses that to the
0.1-0.3 range and hybrid search silently degrades to keyword-only quality. The prefix is
therefore defined once, here, and must stay byte-identical everywhere it is used
(ingestion, retrieval, the eval harness).

Second invariant: llama.cpp with ``--pooling last`` reads the hidden state of the final
token, so a missing ``<|endoftext|>`` changes the vector materially (llama.cpp #14234).
Whether the server already appends it is a deploy-time probe recorded in
``EMBED_APPEND_EOS``; the client honours the flag and never guesses.

Third invariant: a wrong dimension must fail loudly. Writing a 768-dim vector into a
``vector(1024)`` column raises in Postgres, but writing a truncated or padded vector of the
right length would silently corrupt the index, so the length is checked on every response.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal, Protocol, cast

import httpx

from ..config import settings

log = logging.getLogger("rag.embeddings")

QUERY_PREFIX = (
    "Instruct: Given a web search query, retrieve relevant passages that answer the query\n"
    "Query:"
)
EOS_TOKEN = "<|endoftext|>"

EmbedKind = Literal["query", "document"]

_RETRY_BACKOFF_S = 1.5


class EmbeddingError(RuntimeError):
    """Raised when embeddings could not be produced after the single retry."""


class EmbeddingProvider(Protocol):
    dim: int

    async def embed(self, texts: list[str], *, kind: EmbedKind) -> list[list[float]]: ...

    async def aclose(self) -> None: ...


def decorate(text: str, kind: EmbedKind) -> str:
    """Apply the query instruction prefix and the optional EOS terminator."""
    body = QUERY_PREFIX + text if kind == "query" else text
    return body + EOS_TOKEN if settings.embed_append_eos else body


def _batched(texts: list[str], size: int) -> list[list[str]]:
    size = max(1, size)
    return [texts[i : i + size] for i in range(0, len(texts), size)]


class LlamaEmbeddingProvider:
    """OpenAI-compatible ``/v1/embeddings`` client for the dedicated llama-server.

    Vectors arrive L2-normalized (``--embd-normalize 2``), so they are passed through
    untouched: renormalizing a normalized vector is a no-op at best and, with the ``%.7g``
    rendering used for pgvector literals, a source of avoidable drift.
    """

    def __init__(self) -> None:
        self.dim = settings.embed_dim
        self._base_url = settings.embed_base_url.rstrip("/")
        self._client: httpx.AsyncClient | None = None
        self._lock = asyncio.Lock()

    async def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            async with self._lock:
                if self._client is None:
                    self._client = httpx.AsyncClient(
                        base_url=self._base_url,
                        timeout=settings.embed_timeout_s,
                    )
        return self._client

    async def _post_batch(self, inputs: list[str]) -> list[list[float]]:
        client = await self._http()
        payload = {
            "model": settings.embed_model,
            "input": inputs,
            "encoding_format": "float",
        }
        last_error: str = "unknown error"
        for attempt in (0, 1):
            try:
                response = await client.post("/v1/embeddings", json=payload)
            except httpx.TransportError as exc:  # includes TimeoutException
                last_error = f"{type(exc).__name__}: {exc}"
            else:
                if response.status_code < 500:
                    if response.status_code != 200:
                        raise EmbeddingError(
                            f"embedding server returned {response.status_code}: "
                            f"{response.text[:500]}"
                        )
                    return self._parse(response.json(), len(inputs))
                last_error = f"HTTP {response.status_code}: {response.text[:500]}"
            if attempt == 0:
                log.warning("embedding request failed (%s); retrying once", last_error)
                await asyncio.sleep(_RETRY_BACKOFF_S)
        raise EmbeddingError(f"embedding request failed after one retry: {last_error}")

    def _parse(self, body: Any, expected: int) -> list[list[float]]:
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, list) or len(data) != expected:
            raise EmbeddingError(
                f"embedding server returned {len(data) if isinstance(data, list) else 'no'} "
                f"vectors for {expected} inputs"
            )
        ordered = sorted(data, key=lambda item: int(item.get("index", 0)))
        vectors: list[list[float]] = []
        for item in ordered:
            raw = item.get("embedding")
            if isinstance(raw, list) and raw and isinstance(raw[0], list):
                # llama.cpp returns [[...]] when pooling yields a single row per input.
                raw = raw[0]
            if not isinstance(raw, list):
                raise EmbeddingError("embedding server returned a non-list embedding")
            if len(raw) != self.dim:
                raise EmbeddingError(
                    f"embedding dimension mismatch: server returned {len(raw)}, "
                    f"EMBED_DIM is {self.dim}"
                )
            vectors.append([float(x) for x in raw])
        return vectors

    async def embed(self, texts: list[str], *, kind: EmbedKind) -> list[list[float]]:
        if not texts:
            return []
        out: list[list[float]] = []
        for batch in _batched([decorate(t, kind) for t in texts], settings.embed_batch_size):
            out.extend(await self._post_batch(batch))
        return out

    async def aclose(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            await client.aclose()


class MesoliticaEmbeddingProvider:
    """Local ``transformers`` provider for the Step 9.5 embedding bake-off.

    The model is sync and CPU-bound, so every call runs in a worker thread; the model is
    loaded on first use because the API process must not pay ~800 MB of RSS for a provider
    it may never touch. No instruction prefix exists for this model, and its own
    contrastive recipe pools the last hidden state with an attention-mask mean, which is
    reproduced here rather than trusting a pooler head that the checkpoint may not carry.
    Outputs are L2-normalized client-side, matching the llama path's contract.
    """

    def __init__(self) -> None:
        self.dim = settings.embed_dim
        self._model: Any = None
        self._tokenizer: Any = None
        self._lock = asyncio.Lock()

    def _load(self) -> None:
        from transformers import AutoModel, AutoTokenizer

        name = settings.mesolitica_model
        tokenizer = AutoTokenizer.from_pretrained(name, trust_remote_code=True)
        model = AutoModel.from_pretrained(name, trust_remote_code=True)
        model.to("cpu")
        model.eval()
        self._tokenizer = tokenizer
        self._model = model
        log.info("loaded local embedding model %s", name)

    def _encode(self, texts: list[str]) -> list[list[float]]:
        import torch

        tokenizer, model = self._tokenizer, self._model
        batch = tokenizer(
            texts,
            padding=True,
            truncation=True,
            max_length=8192,
            return_tensors="pt",
        )
        with torch.no_grad():
            output = model(**batch)
        hidden = getattr(output, "last_hidden_state", None)
        if hidden is None:
            hidden = output[0]
        mask = batch["attention_mask"].unsqueeze(-1).to(hidden.dtype)
        summed = (hidden * mask).sum(dim=1)
        counts = mask.sum(dim=1).clamp(min=1e-9)
        pooled = summed / counts
        pooled = torch.nn.functional.normalize(pooled, p=2, dim=1)
        vectors = pooled.to(torch.float32).cpu().tolist()
        for vec in vectors:
            if len(vec) != self.dim:
                raise EmbeddingError(
                    f"embedding dimension mismatch: {settings.mesolitica_model} returned "
                    f"{len(vec)}, EMBED_DIM is {self.dim}"
                )
        return cast(list[list[float]], vectors)

    async def embed(self, texts: list[str], *, kind: EmbedKind) -> list[list[float]]:
        # `kind` is accepted for interface parity: this model has no query instruction.
        del kind
        if not texts:
            return []
        if self._model is None:
            async with self._lock:
                if self._model is None:
                    await asyncio.to_thread(self._load)
        out: list[list[float]] = []
        for batch in _batched(list(texts), settings.embed_batch_size):
            out.extend(await asyncio.to_thread(self._encode, batch))
        return out

    async def aclose(self) -> None:
        self._model = None
        self._tokenizer = None


_provider: EmbeddingProvider | None = None


def get_provider() -> EmbeddingProvider:
    """Return the process-wide provider selected by ``EMBED_PROVIDER``."""
    global _provider
    if _provider is None:
        name = settings.embed_provider.strip().lower()
        if name == "llama":
            _provider = LlamaEmbeddingProvider()
        elif name == "mesolitica":
            _provider = MesoliticaEmbeddingProvider()
        else:
            raise EmbeddingError(
                f"unknown EMBED_PROVIDER {settings.embed_provider!r}; "
                "expected 'llama' or 'mesolitica'"
            )
    return _provider


async def embed_query(text: str) -> list[float]:
    vectors = await get_provider().embed([text], kind="query")
    if not vectors:
        raise EmbeddingError("embedding provider returned no vector for the query")
    return vectors[0]


async def embed_queries(texts: list[str]) -> list[list[float]]:
    return await get_provider().embed(list(texts), kind="query")


async def embed_documents(texts: list[str]) -> list[list[float]]:
    return await get_provider().embed(list(texts), kind="document")


async def aclose() -> None:
    global _provider
    provider, _provider = _provider, None
    if provider is not None:
        await provider.aclose()
