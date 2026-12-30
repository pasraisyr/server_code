"""Pydantic request/response models — the contract shared by every router."""

from __future__ import annotations

import datetime as dt
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Role = Literal["viewer", "editor", "admin"]
Rating = Literal["correct", "partial", "wrong"]
Verdict = Literal["relevant", "irrelevant"]
MatchedBy = Literal["vector", "keyword", "both"]
ExportFormat = Literal["pdf", "docx", "xlsx", "pptx", "txt", "md"]


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --------------------------------------------------------------------------------- auth


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=512)


class UserOut(ORMModel):
    id: int
    username: str
    full_name: str
    email: str | None = None
    role: Role
    is_active: bool
    dept_ids: list[int] = Field(default_factory=list)
    created_at: dt.datetime | None = None
    last_login_at: dt.datetime | None = None


class LoginResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserOut


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1)
    new_password: str = Field(min_length=8, max_length=512)


class UserCreate(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    full_name: str = Field(min_length=1, max_length=256)
    email: str | None = None
    password: str = Field(min_length=8, max_length=512)
    role: Role = "viewer"
    dept_ids: list[int] = Field(default_factory=list)


class UserUpdate(BaseModel):
    full_name: str | None = None
    email: str | None = None
    password: str | None = Field(default=None, min_length=8, max_length=512)
    role: Role | None = None
    is_active: bool | None = None
    dept_ids: list[int] | None = None


# -------------------------------------------------------------------------- departments


class DepartmentOut(ORMModel):
    id: int
    code: str
    name: str
    is_active: bool
    document_count: int | None = None
    user_count: int | None = None


class DepartmentCreate(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=256)


class DepartmentUpdate(BaseModel):
    code: str | None = Field(default=None, min_length=1, max_length=32)
    name: str | None = Field(default=None, min_length=1, max_length=256)
    is_active: bool | None = None


# ---------------------------------------------------------------------------- documents

DocStatus = Literal["pending", "processing", "ready", "failed", "deleted"]


class DocumentOut(ORMModel):
    id: int
    title: str
    description: str | None = None
    dept_id: int
    dept_code: str | None = None
    uploader_id: int
    uploader_name: str | None = None
    upload_datetime: dt.datetime
    original_filename: str
    filepath: str
    mime_type: str
    size_bytes: int
    sha256: str
    page_count: int | None = None
    status: DocStatus
    error_message: str | None = None
    chunk_count: int = 0
    ingested_at: dt.datetime | None = None
    updated_at: dt.datetime | None = None
    origin: Literal["upload", "web"] = "upload"
    source_url: str | None = None
    web_source_id: int | None = None
    last_fetched_at: dt.datetime | None = None


class DocumentPage(BaseModel):
    items: list[DocumentOut]
    total: int
    page: int
    page_size: int


class DocumentAccepted(BaseModel):
    id: int
    status: DocStatus


class DocumentUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=512)
    description: str | None = None
    dept_id: int | None = None


# ----------------------------------------------------------------------------- search


class Citation(BaseModel):
    n: int
    chunk_id: int
    document_id: int
    title: str
    original_filename: str | None = None
    dept_id: int
    dept_code: str | None = None
    page_no: int | None = None
    heading_path: str | None = None
    snippet: str
    score: float
    vec_rank: int | None = None
    fts_rank: int | None = None
    matched_by: MatchedBy
    origin: Literal["upload", "web"] = "upload"
    source_url: str | None = None


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    dept_ids: list[int] | None = None
    top_k: int | None = Field(default=None, ge=1, le=50)
    expand: bool | None = None


class SearchResponse(BaseModel):
    query: str
    expanded: dict[str, str] | None = None
    results: list[Citation]
    curated: list[CuratedHit] = Field(default_factory=list)


class CuratedHit(BaseModel):
    id: int
    question: str
    answer_md: str
    dept_id: int
    dept_code: str | None = None
    cosine: float
    score: float
    source: Literal["manual", "import"]
    curated_by: str | None = None
    updated_at: dt.datetime | None = None


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    dept_ids: list[int] | None = None
    model: str | None = None
    top_k: int | None = Field(default=None, ge=1, le=50)


# ---------------------------------------------------------------------------- feedback


class AnswerFeedbackRequest(BaseModel):
    query_id: int
    rating: Rating
    comment: str | None = Field(default=None, max_length=4000)


class ChunkFeedbackRequest(BaseModel):
    query_id: int
    chunk_id: int
    verdict: Verdict


class QueryLogOut(ORMModel):
    id: int
    user_id: int
    username: str | None = None
    asked_at: dt.datetime
    question: str
    dept_ids: list[int]
    model: str
    expanded: dict[str, Any] | None = None
    answer_md: str | None = None
    citations: list[dict[str, Any]] | None = None
    curated_answer_id: int | None = None
    latency_ms: int | None = None
    error: str | None = None
    my_rating: Rating | None = None
    latest_rating: Rating | None = None
    rating_count: int = 0
    has_curated: bool = False


class QueryLogPage(BaseModel):
    items: list[QueryLogOut]
    total: int
    page: int
    page_size: int


# ------------------------------------------------------------------------ curated Q&A


class CuratedOut(ORMModel):
    id: int
    question: str
    answer_md: str
    dept_id: int
    dept_code: str | None = None
    source_document_ids: list[int] = Field(default_factory=list)
    origin_query_id: int | None = None
    source: Literal["manual", "import"]
    ext_ref: str | None = None
    in_eval: bool = True
    is_active: bool = True
    created_by: int
    created_by_name: str | None = None
    created_at: dt.datetime
    updated_at: dt.datetime


class CuratedPage(BaseModel):
    items: list[CuratedOut]
    total: int
    page: int
    page_size: int


class CuratedCreate(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    answer_md: str = Field(min_length=1)
    dept_id: int
    source_document_ids: list[int] = Field(default_factory=list)
    origin_query_id: int | None = None
    ext_ref: str | None = None
    in_eval: bool = True


class CuratedUpdate(BaseModel):
    question: str | None = Field(default=None, min_length=1, max_length=4000)
    answer_md: str | None = Field(default=None, min_length=1)
    dept_id: int | None = None
    source_document_ids: list[int] | None = None
    ext_ref: str | None = None
    in_eval: bool | None = None
    is_active: bool | None = None


class ImportRowResult(BaseModel):
    row: int
    status: Literal["created", "updated", "skipped", "error"]
    message: str | None = None
    curated_id: int | None = None


class ImportReport(BaseModel):
    created: int = 0
    updated: int = 0
    skipped: int = 0
    errors: int = 0
    rows: list[ImportRowResult] = Field(default_factory=list)


# -------------------------------------------------------------------------- web sources

# 'menu' and 'sitemap' resolve a seed *set* before crawling; see services/discovery.py.
CrawlMode = Literal["page", "site", "menu", "sitemap"]
Schedule = Literal["manual", "daily", "weekly"]
RunStatus = Literal["running", "success", "partial", "failed"]


class WebSourceRunOut(ORMModel):
    id: int
    web_source_id: int
    started_at: dt.datetime
    finished_at: dt.datetime | None = None
    status: RunStatus
    pages_fetched: int = 0
    pages_changed: int = 0
    pages_failed: int = 0
    documents_created: int = 0
    documents_updated: int = 0
    documents_deleted: int = 0
    error: str | None = None


class WebSourceOut(ORMModel):
    id: int
    url: str
    title: str
    description: str | None = None
    dept_id: int
    dept_code: str | None = None
    mode: CrawlMode
    menu_label: str | None = None
    seed_urls: list[str] = Field(default_factory=list)
    max_depth: int
    max_pages: int
    include_patterns: list[str] = Field(default_factory=list)
    exclude_patterns: list[str] = Field(default_factory=list)
    follow_documents: bool = True
    schedule: Schedule
    is_enabled: bool
    created_by: int
    created_by_name: str | None = None
    created_at: dt.datetime
    updated_at: dt.datetime
    last_run_at: dt.datetime | None = None
    next_run_at: dt.datetime | None = None
    last_status: str | None = None
    last_error: str | None = None
    document_count: int = 0
    last_run: WebSourceRunOut | None = None


class WebSourceCreate(BaseModel):
    url: str = Field(min_length=1, max_length=2000)
    title: str = Field(min_length=1, max_length=512)
    description: str | None = None
    dept_id: int
    mode: CrawlMode = "page"
    menu_label: str | None = Field(default=None, max_length=200)
    seed_urls: list[str] = Field(default_factory=list, max_length=100)
    max_depth: int = Field(default=2, ge=0, le=5)
    max_pages: int = Field(default=50, ge=1, le=2000)
    include_patterns: list[str] = Field(default_factory=list)
    exclude_patterns: list[str] = Field(default_factory=list)
    follow_documents: bool = True
    schedule: Schedule = "weekly"


class WebSourcePreviewRequest(BaseModel):
    """A dry run of a source's settings — nothing is written."""

    url: str = Field(min_length=1, max_length=2000)
    mode: CrawlMode = "page"
    menu_label: str | None = Field(default=None, max_length=200)
    seed_urls: list[str] = Field(default_factory=list, max_length=100)
    max_depth: int = Field(default=2, ge=0, le=5)
    max_pages: int = Field(default=50, ge=1, le=2000)
    include_patterns: list[str] = Field(default_factory=list)
    exclude_patterns: list[str] = Field(default_factory=list)
    # How many discovered pages to actually fetch and extract. Kept small: the point
    # is to prove extraction works, not to run the crawl twice.
    sample_limit: int = Field(default=3, ge=0, le=10)


class WebSourceSample(BaseModel):
    """One fetched-and-extracted page from a preview."""

    url: str
    ok: bool = True
    status: int | None = None
    title: str | None = None
    strategy: str | None = None
    chars: int = 0
    qa_pairs: int = 0
    tables: int = 0
    linked_documents: int = 0
    excerpt: str | None = None
    error: str | None = None


class WebSourcePreview(BaseModel):
    """What a crawl with these settings would do."""

    seed_count: int = 0
    seeds: list[str] = Field(default_factory=list)
    truncated: bool = False
    note: str | None = None
    samples: list[WebSourceSample] = Field(default_factory=list)
    menus_found: list[str] = Field(default_factory=list)


class WebSourceUpdate(BaseModel):
    url: str | None = Field(default=None, min_length=1, max_length=2000)
    title: str | None = Field(default=None, min_length=1, max_length=512)
    description: str | None = None
    dept_id: int | None = None
    mode: CrawlMode | None = None
    menu_label: str | None = Field(default=None, max_length=200)
    seed_urls: list[str] | None = Field(default=None, max_length=100)
    max_depth: int | None = Field(default=None, ge=0, le=5)
    max_pages: int | None = Field(default=None, ge=1, le=2000)
    include_patterns: list[str] | None = None
    exclude_patterns: list[str] | None = None
    follow_documents: bool | None = None
    schedule: Schedule | None = None
    is_enabled: bool | None = None


# -------------------------------------------------------------------------------- admin


class RatingDay(BaseModel):
    day: dt.date
    correct: int = 0
    partial: int = 0
    wrong: int = 0
    unrated: int = 0


class DownvotedChunk(BaseModel):
    chunk_id: int
    document_id: int
    title: str
    dept_id: int
    page_no: int | None = None
    heading_path: str | None = None
    snippet: str
    pos_votes: int
    neg_votes: int


class UncitedDocument(BaseModel):
    id: int
    title: str
    dept_id: int
    upload_datetime: dt.datetime
    chunk_count: int


class AdminStats(BaseModel):
    documents_total: int
    documents_ready: int
    documents_failed: int
    chunks_total: int
    curated_total: int
    queries_total: int
    unreviewed_queries: int
    ratings_by_day: list[RatingDay]
    most_downvoted_chunks: list[DownvotedChunk]
    uncited_documents: list[UncitedDocument]


class HealthResponse(BaseModel):
    db: str
    embed: str
    llm: str


SearchResponse.model_rebuild()
