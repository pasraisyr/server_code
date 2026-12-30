"""Application settings.

Every value is read from the environment, which on the server is populated from
``/opt/rag/.env`` (systemd ``EnvironmentFile``) or from ``deploy/env.example`` during
development. Keys mirror ``deploy/env.example`` one for one.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=("/opt/rag/.env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- database ---
    database_url: str = "postgresql://rag:rag@127.0.0.1:5432/rag"
    db_pool_min: int = 2
    db_pool_max: int = 10

    # --- auth ---
    jwt_secret: str = "dev-insecure-secret-change-me"
    jwt_ttl_hours: int = 12
    jwt_algorithm: str = "HS256"

    # --- storage ---
    storage_root: Path = Path("/opt/rag/storage")
    max_upload_mb: int = 200

    # --- embeddings ---
    embed_provider: str = "llama"
    embed_base_url: str = "http://127.0.0.1:8091"
    embed_model: str = "qwen3-embedding-0.6b"
    embed_dim: int = 1024
    embed_append_eos: bool = False
    embed_batch_size: int = 32
    embed_timeout_s: float = 120.0
    embed_model_path: str = "/opt/rag/models/qwen3-emb-tokenizer"
    mesolitica_model: str = "mesolitica/mistral-embedding-191m-8k-contrastive"

    # --- chat ---
    chat_base_url: str = "http://127.0.0.1:8080"
    chat_model: str = "hauhau-35b"
    chat_models: str = "hauhau-35b,hauhau-27b"
    chat_temperature: float = 0.2
    chat_max_tokens: int = 1500
    chat_context_tokens: int = 12000
    chat_timeout_s: float = 300.0
    # llama.cpp `reasoning_effort`. The routed models think by default and can spend the
    # whole token budget on a thinking block, leaving `content` empty; "none" keeps answers
    # grounded and fast. low|medium|high re-enable thinking, "" omits the field entirely.
    chat_reasoning_effort: str = "none"
    # --- retrieval ---
    retrieve_candidates: int = 50
    top_k: int = 8
    rrf_k: int = 60
    w_vec: float = 1.0
    w_fts: float = 1.0
    w_feedback: float = 0.25
    hnsw_ef_search: int = 100
    query_expansion: bool = True
    expansion_timeout_s: float = 5.0
    expansion_max_tokens: int = 256
    curated_exact_threshold: float = 0.90
    curated_context_threshold: float = 0.75
    curated_top_k: int = 3

    # --- ingestion ---
    docling_artifacts_path: str = "/opt/rag/docling-models"
    hf_home: str = "/opt/rag/hf"
    chunk_max_tokens: int = 1024
    worker_poll_seconds: float = 2.0
    docling_timeout_s: float = 180.0
    docling_threads: int = 8

    # --- web sources ---
    web_user_agent: str = "PTPTN-RAG/1.0 (+internal knowledge base)"
    web_timeout_s: float = 30.0
    web_max_bytes: int = 20 * 1024 * 1024
    web_crawl_delay_s: float = 1.0
    web_respect_robots: bool = True
    web_allow_private_hosts: bool = False
    web_allowed_private_hosts: str = ""

    # --- frontend ---
    frontend_dist: Path = Field(default=Path("/opt/rag/frontend/dist/rag-web/browser"))

    @field_validator("storage_root", "frontend_dist", mode="before")
    @classmethod
    def _expand(cls, v: object) -> object:
        if isinstance(v, str):
            return Path(v).expanduser()
        return v

    @property
    def chat_model_list(self) -> list[str]:
        return [m.strip() for m in self.chat_models.split(",") if m.strip()]

    @property
    def allowed_private_hosts(self) -> set[str]:
        return {h.strip().lower() for h in self.web_allowed_private_hosts.split(",") if h.strip()}

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
