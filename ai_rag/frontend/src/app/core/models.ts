/**
 * Wire types. These mirror `backend/app/schemas.py` one for one — if you change a field
 * here, change it there too.
 */

export type Role = 'viewer' | 'editor' | 'admin';
export type Rating = 'correct' | 'partial' | 'wrong';
export type Verdict = 'relevant' | 'irrelevant';
export type MatchedBy = 'vector' | 'keyword' | 'both';
export type ExportFormat = 'pdf' | 'docx' | 'xlsx' | 'pptx' | 'txt' | 'md';
export type DocStatus = 'pending' | 'processing' | 'ready' | 'failed' | 'deleted';
/**
 * How a crawl decides which URLs to visit.
 * - `page`    just the seed URL.
 * - `site`    the seed plus links under its directory, to `max_depth`.
 * - `menu`    every destination under a named navigation item (`menu_label`).
 *             The only mode that can express PTPTN's "Produk Kami", whose own
 *             anchor is `href="#"` and whose 22 pages span eight path prefixes.
 * - `sitemap` every page listed in the site's robots.txt sitemaps.
 */
export type CrawlMode = 'page' | 'site' | 'menu' | 'sitemap';
export type Schedule = 'manual' | 'daily' | 'weekly';
export type RunStatus = 'running' | 'success' | 'partial' | 'failed';

export interface User {
  id: number;
  username: string;
  full_name: string;
  email?: string | null;
  role: Role;
  is_active: boolean;
  dept_ids: number[];
  created_at?: string | null;
  last_login_at?: string | null;
}

export interface LoginResponse {
  access_token: string;
  token_type: 'bearer';
  expires_in: number;
  user: User;
}

export interface Department {
  id: number;
  code: string;
  name: string;
  is_active: boolean;
  document_count?: number | null;
  user_count?: number | null;
}

export interface DocumentRow {
  id: number;
  title: string;
  description?: string | null;
  dept_id: number;
  dept_code?: string | null;
  uploader_id: number;
  uploader_name?: string | null;
  upload_datetime: string;
  original_filename: string;
  filepath: string;
  mime_type: string;
  size_bytes: number;
  sha256: string;
  page_count?: number | null;
  status: DocStatus;
  error_message?: string | null;
  chunk_count: number;
  ingested_at?: string | null;
  updated_at?: string | null;
  origin: 'upload' | 'web';
  source_url?: string | null;
  web_source_id?: number | null;
  last_fetched_at?: string | null;
}

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export interface Citation {
  n: number;
  chunk_id: number;
  document_id: number;
  title: string;
  original_filename?: string | null;
  dept_id: number;
  dept_code?: string | null;
  page_no?: number | null;
  heading_path?: string | null;
  snippet: string;
  score: number;
  vec_rank?: number | null;
  fts_rank?: number | null;
  matched_by: MatchedBy;
  origin: 'upload' | 'web';
  source_url?: string | null;
}

export interface CuratedHit {
  id: number;
  question: string;
  answer_md: string;
  dept_id: number;
  dept_code?: string | null;
  cosine: number;
  score: number;
  source: 'manual' | 'import';
  curated_by?: string | null;
  updated_at?: string | null;
}

export interface SearchResponse {
  query: string;
  expanded?: Record<string, string> | null;
  results: Citation[];
  curated: CuratedHit[];
}

export interface QueryLog {
  id: number;
  user_id: number;
  username?: string | null;
  asked_at: string;
  question: string;
  dept_ids: number[];
  model: string;
  expanded?: Record<string, string> | null;
  answer_md?: string | null;
  citations?: Citation[] | null;
  curated_answer_id?: number | null;
  latency_ms?: number | null;
  error?: string | null;
  my_rating?: Rating | null;
  latest_rating?: Rating | null;
  rating_count: number;
  has_curated: boolean;
}

export interface Curated {
  id: number;
  question: string;
  answer_md: string;
  dept_id: number;
  dept_code?: string | null;
  source_document_ids: number[];
  origin_query_id?: number | null;
  source: 'manual' | 'import';
  ext_ref?: string | null;
  in_eval: boolean;
  is_active: boolean;
  created_by: number;
  created_by_name?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ImportRowResult {
  row: number;
  status: 'created' | 'updated' | 'skipped' | 'error';
  message?: string | null;
  curated_id?: number | null;
}

export interface ImportReport {
  created: number;
  updated: number;
  skipped: number;
  errors: number;
  rows: ImportRowResult[];
}

export interface WebSourceRun {
  id: number;
  web_source_id: number;
  started_at: string;
  finished_at?: string | null;
  status: RunStatus;
  pages_fetched: number;
  pages_changed: number;
  pages_failed: number;
  documents_created: number;
  documents_updated: number;
  documents_deleted: number;
  error?: string | null;
}

export interface WebSource {
  id: number;
  url: string;
  title: string;
  description?: string | null;
  dept_id: number;
  dept_code?: string | null;
  mode: CrawlMode;
  menu_label?: string | null;
  seed_urls?: string[];
  max_depth: number;
  max_pages: number;
  include_patterns: string[];
  exclude_patterns: string[];
  follow_documents: boolean;
  schedule: Schedule;
  is_enabled: boolean;
  created_by: number;
  created_by_name?: string | null;
  created_at: string;
  updated_at: string;
  last_run_at?: string | null;
  next_run_at?: string | null;
  last_status?: string | null;
  last_error?: string | null;
  document_count: number;
  last_run?: WebSourceRun | null;
}

export interface RatingDay {
  day: string;
  correct: number;
  partial: number;
  wrong: number;
  unrated: number;
}

export interface DownvotedChunk {
  chunk_id: number;
  document_id: number;
  title: string;
  dept_id: number;
  page_no?: number | null;
  heading_path?: string | null;
  snippet: string;
  pos_votes: number;
  neg_votes: number;
}

export interface UncitedDocument {
  id: number;
  title: string;
  dept_id: number;
  upload_datetime: string;
  chunk_count: number;
}

export interface AdminStats {
  documents_total: number;
  documents_ready: number;
  documents_failed: number;
  chunks_total: number;
  curated_total: number;
  queries_total: number;
  unreviewed_queries: number;
  ratings_by_day: RatingDay[];
  most_downvoted_chunks: DownvotedChunk[];
  uncited_documents: UncitedDocument[];
}

/** SSE frames emitted by `POST /api/chat`. */
export type ChatEvent =
  | { kind: 'verified'; curated: CuratedHit }
  | { kind: 'citations'; citations: Citation[] }
  | { kind: 'token'; text: string }
  | { kind: 'done'; queryId: number; latencyMs: number }
  | { kind: 'error'; message: string };


/** One page fetched and extracted during a dry-run preview. */
export interface WebSourceSample {
  url: string;
  ok: boolean;
  status?: number | null;
  title?: string | null;
  strategy?: string | null;
  chars: number;
  qa_pairs: number;
  tables: number;
  linked_documents: number;
  excerpt?: string | null;
  error?: string | null;
}

/**
 * What a crawl with the current settings *would* do — resolved seed list plus a
 * content sample from the first few pages. Nothing is written to the knowledge base.
 */
export interface WebSourcePreview {
  seed_count: number;
  seeds: string[];
  truncated: boolean;
  note?: string | null;
  samples: WebSourceSample[];
  menus_found: string[];
}

/** Request body for the dry run; mirrors the crawl settings on the dialog form. */
export interface WebSourcePreviewRequest {
  url: string;
  mode: CrawlMode;
  menu_label?: string | null;
  seed_urls?: string[];
  max_depth: number;
  max_pages: number;
  include_patterns: string[];
  exclude_patterns: string[];
  sample_limit?: number;
}
