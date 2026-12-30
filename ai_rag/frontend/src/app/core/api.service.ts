import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';

import {
  AdminStats,
  Citation,
  Curated,
  Department,
  DocumentRow,
  ExportFormat,
  ImportReport,
  LoginResponse,
  Page,
  QueryLog,
  Rating,
  SearchResponse,
  User,
  Verdict,
  WebSource,
  WebSourcePreview,
  WebSourcePreviewRequest,
  WebSourceRun,
} from './models';

/** Typed wrappers over the REST surface. Streaming chat lives in `chat.service.ts`. */
@Injectable({ providedIn: 'root' })
export class ApiService {
  private readonly http = inject(HttpClient);
  readonly base = '/api';

  private params(values: Record<string, unknown>): HttpParams {
    let params = new HttpParams();
    for (const [key, value] of Object.entries(values)) {
      if (value === undefined || value === null || value === '') continue;
      if (Array.isArray(value)) {
        for (const item of value) params = params.append(key, String(item));
      } else {
        params = params.set(key, String(value));
      }
    }
    return params;
  }

  // ------------------------------------------------------------------ auth
  login(username: string, password: string): Observable<LoginResponse> {
    return this.http.post<LoginResponse>(`${this.base}/auth/login`, { username, password });
  }

  me(): Observable<User> {
    return this.http.get<User>(`${this.base}/auth/me`);
  }

  changePassword(current_password: string, new_password: string): Observable<void> {
    return this.http.post<void>(`${this.base}/auth/change-password`, {
      current_password,
      new_password,
    });
  }

  // ----------------------------------------------------------- departments
  departments(): Observable<Department[]> {
    return this.http.get<Department[]>(`${this.base}/departments`);
  }

  createDepartment(body: { code: string; name: string }): Observable<Department> {
    return this.http.post<Department>(`${this.base}/departments`, body);
  }

  updateDepartment(id: number, body: Partial<Department>): Observable<Department> {
    return this.http.patch<Department>(`${this.base}/departments/${id}`, body);
  }

  // ------------------------------------------------------------- documents
  documents(query: {
    dept_id?: number;
    status?: string;
    q?: string;
    origin?: string;
    web_source_id?: number;
    page?: number;
    page_size?: number;
  }): Observable<Page<DocumentRow>> {
    return this.http.get<Page<DocumentRow>>(`${this.base}/documents`, {
      params: this.params(query),
    });
  }

  document(id: number): Observable<DocumentRow> {
    return this.http.get<DocumentRow>(`${this.base}/documents/${id}`);
  }

  uploadDocument(form: FormData): Observable<{ id: number; status: string }> {
    return this.http.post<{ id: number; status: string }>(`${this.base}/documents`, form);
  }

  updateDocument(
    id: number,
    body: { title?: string; description?: string | null; dept_id?: number },
  ): Observable<DocumentRow> {
    return this.http.patch<DocumentRow>(`${this.base}/documents/${id}`, body);
  }

  replaceDocumentFile(id: number, form: FormData): Observable<{ id: number; status: string }> {
    return this.http.post<{ id: number; status: string }>(
      `${this.base}/documents/${id}/file`,
      form,
    );
  }

  reindexDocument(id: number): Observable<{ id: number; status: string }> {
    return this.http.post<{ id: number; status: string }>(
      `${this.base}/documents/${id}/reindex`,
      {},
    );
  }

  deleteDocument(id: number): Observable<void> {
    return this.http.delete<void>(`${this.base}/documents/${id}`);
  }

  documentDownloadUrl(id: number): string {
    return `${this.base}/documents/${id}/download`;
  }

  /** Downloads through XHR so the bearer token can be attached by the interceptor. */
  downloadDocument(id: number): Observable<Blob> {
    return this.http.get(`${this.base}/documents/${id}/download`, { responseType: 'blob' });
  }

  // ---------------------------------------------------------------- search
  search(body: {
    query: string;
    dept_ids?: number[];
    top_k?: number;
    expand?: boolean;
  }): Observable<SearchResponse> {
    return this.http.post<SearchResponse>(`${this.base}/search`, body);
  }

  // -------------------------------------------------------------- feedback
  rateAnswer(body: { query_id: number; rating: Rating; comment?: string }): Observable<void> {
    return this.http.post<void>(`${this.base}/feedback/answer`, body);
  }

  rateChunk(body: {
    query_id: number;
    chunk_id: number;
    verdict: Verdict;
  }): Observable<void> {
    return this.http.post<void>(`${this.base}/feedback/chunk`, body);
  }

  queries(query: {
    from?: string;
    to?: string;
    user_id?: number;
    dept_id?: number;
    rating?: string;
    curated?: string;
    q?: string;
    page?: number;
    page_size?: number;
  }): Observable<Page<QueryLog>> {
    return this.http.get<Page<QueryLog>>(`${this.base}/queries`, { params: this.params(query) });
  }

  reviewQueue(query: { page?: number; page_size?: number }): Observable<Page<QueryLog>> {
    return this.http.get<Page<QueryLog>>(`${this.base}/feedback/queue`, {
      params: this.params(query),
    });
  }

  // --------------------------------------------------------------- exports
  exportAnswer(
    queryId: number,
    format: ExportFormat,
    includeSources: boolean,
  ): Observable<Blob> {
    return this.http.get(`${this.base}/exports/${queryId}`, {
      params: this.params({ format, include_sources: includeSources }),
      responseType: 'blob',
    });
  }

  // ----------------------------------------------------------- curated Q&A
  curatedList(query: {
    dept_id?: number;
    source?: string;
    q?: string;
    is_active?: boolean;
    page?: number;
    page_size?: number;
  }): Observable<Page<Curated>> {
    return this.http.get<Page<Curated>>(`${this.base}/curated`, { params: this.params(query) });
  }

  createCurated(body: {
    question: string;
    answer_md: string;
    dept_id: number;
    source_document_ids?: number[];
    origin_query_id?: number | null;
    ext_ref?: string | null;
    in_eval?: boolean;
  }): Observable<Curated> {
    return this.http.post<Curated>(`${this.base}/curated`, body);
  }

  updateCurated(id: number, body: Partial<Curated>): Observable<Curated> {
    return this.http.patch<Curated>(`${this.base}/curated/${id}`, body);
  }

  deleteCurated(id: number): Observable<void> {
    return this.http.delete<void>(`${this.base}/curated/${id}`);
  }

  importCurated(form: FormData): Observable<ImportReport> {
    return this.http.post<ImportReport>(`${this.base}/curated/import`, form);
  }

  curatedTemplate(): Observable<Blob> {
    return this.http.get(`${this.base}/curated/template.xlsx`, { responseType: 'blob' });
  }

  // ------------------------------------------------------------ web sources
  webSources(query: {
    dept_id?: number;
    is_enabled?: boolean;
    q?: string;
  }): Observable<WebSource[]> {
    return this.http.get<WebSource[]>(`${this.base}/web-sources`, { params: this.params(query) });
  }

  /**
   * Dry-run a source's settings: resolves the seed set and extracts a few pages
   * without writing documents, run rows or the source itself. Lets an editor see
   * that a menu label still matches and that extraction returns real content
   * before committing to a crawl.
   */
  previewWebSource(body: WebSourcePreviewRequest): Observable<WebSourcePreview> {
    return this.http.post<WebSourcePreview>(`${this.base}/web-sources/preview`, body);
  }

  createWebSource(body: Partial<WebSource>): Observable<WebSource> {
    return this.http.post<WebSource>(`${this.base}/web-sources`, body);
  }

  updateWebSource(id: number, body: Partial<WebSource>): Observable<WebSource> {
    return this.http.patch<WebSource>(`${this.base}/web-sources/${id}`, body);
  }

  deleteWebSource(id: number, purgeDocuments: boolean): Observable<void> {
    return this.http.delete<void>(`${this.base}/web-sources/${id}`, {
      params: this.params({ purge_documents: purgeDocuments }),
    });
  }

  runWebSource(id: number): Observable<WebSource> {
    return this.http.post<WebSource>(`${this.base}/web-sources/${id}/run`, {});
  }

  webSourceRuns(id: number): Observable<WebSourceRun[]> {
    return this.http.get<WebSourceRun[]>(`${this.base}/web-sources/${id}/runs`);
  }

  // ----------------------------------------------------------------- admin
  users(): Observable<User[]> {
    return this.http.get<User[]>(`${this.base}/admin/users`);
  }

  createUser(body: {
    username: string;
    full_name: string;
    email?: string | null;
    password: string;
    role: string;
    dept_ids: number[];
  }): Observable<User> {
    return this.http.post<User>(`${this.base}/admin/users`, body);
  }

  updateUser(
    id: number,
    body: {
      full_name?: string;
      email?: string | null;
      password?: string;
      role?: string;
      is_active?: boolean;
      dept_ids?: number[];
    },
  ): Observable<User> {
    return this.http.patch<User>(`${this.base}/admin/users/${id}`, body);
  }

  stats(): Observable<AdminStats> {
    return this.http.get<AdminStats>(`${this.base}/admin/stats`);
  }

  health(): Observable<{ db: string; embed: string; llm: string }> {
    return this.http.get<{ db: string; embed: string; llm: string }>(`${this.base}/health`);
  }

  /** Convenience used by the sources panel and the library. */
  citationLabel(c: Citation): string {
    const bits = [c.title];
    if (c.page_no) bits.push(`hlm. ${c.page_no}`);
    return bits.join(' · ');
  }
}
