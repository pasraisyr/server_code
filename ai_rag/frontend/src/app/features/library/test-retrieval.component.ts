import { HttpErrorResponse } from '@angular/common/http';
import { Component, DestroyRef, computed, inject, input, output, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';
import { MatSliderModule } from '@angular/material/slider';

import { ApiService } from '../../core/api.service';
import { Citation, Department, MatchedBy, SearchResponse } from '../../core/models';

const LANG_LABEL: Record<string, string> = { ms: 'Melayu', en: 'English' };

interface Expansion {
  lang: string;
  label: string;
  text: string;
}

/**
 * Diagnostic retrieval panel: runs `POST /api/search` with the same hybrid settings the
 * answer path uses and prints the ranked chunks with their fused scores, so an editor can
 * see *why* a document is or is not being cited. Deliberately dense and tabular — this is
 * an instrument, not a landing page.
 */
@Component({
  selector: 'app-test-retrieval',
  imports: [
    ReactiveFormsModule,
    MatButtonModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
    MatProgressBarModule,
    MatSelectModule,
    MatSliderModule,
  ],
  styles: `
    :host {
      display: block;
      padding: 1.25rem 1.25rem 2rem;
      width: min(32rem, 92vw);
      color: var(--rag-ink);
      font-family: var(--rag-body-font);
    }
    .head {
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 0.75rem;
      border-bottom: 1px solid var(--rag-line);
      padding-bottom: 0.6rem;
      margin-bottom: 1rem;
    }
    .head h2 {
      font-family: var(--rag-display-font);
      font-size: 1.18rem;
      font-weight: 600;
      margin: 0.1rem 0 0;
    }
    .field {
      width: 100%;
    }
    .topk {
      display: grid;
      grid-template-columns: auto 1fr 2.5rem;
      align-items: center;
      gap: 0.5rem;
      margin: 0 0 0.9rem;
    }
    .topk label {
      font-size: 0.82rem;
      color: var(--rag-ink-soft);
    }
    .topk .value {
      font-family: var(--rag-mono-font);
      font-size: 0.9rem;
      text-align: right;
    }
    .expansion {
      border: 1px solid var(--rag-line);
      border-radius: var(--rag-radius);
      background: var(--rag-paper);
      padding: 0.6rem 0.75rem;
      margin: 1rem 0 0.5rem;
    }
    .expansion dl {
      display: grid;
      grid-template-columns: 5rem 1fr;
      gap: 0.25rem 0.6rem;
      margin: 0.35rem 0 0;
      font-size: 0.85rem;
    }
    .expansion dt {
      color: var(--rag-ink-soft);
    }
    .expansion dd {
      margin: 0;
    }
    .count {
      font-family: var(--rag-mono-font);
      font-size: 0.78rem;
      color: var(--rag-ink-soft);
      margin: 1.1rem 0 0.35rem;
    }
    ol.hits {
      list-style: none;
      margin: 0;
      padding: 0;
      border-top: 1px solid var(--rag-line);
    }
    ol.hits li {
      display: grid;
      grid-template-columns: 1.9rem 1fr;
      gap: 0 0.6rem;
      padding: 0.6rem 0;
      border-bottom: 1px solid var(--rag-line);
    }
    .rank {
      font-family: var(--rag-mono-font);
      font-size: 0.95rem;
      color: var(--rag-accent);
      text-align: right;
    }
    .hit-head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.4rem;
      margin-bottom: 0.15rem;
    }
    .hit-title {
      font-weight: 600;
      font-size: 0.92rem;
    }
    .score {
      font-family: var(--rag-mono-font);
      font-size: 0.82rem;
      color: var(--rag-warm);
    }
    .meta {
      font-size: 0.78rem;
      color: var(--rag-ink-soft);
      margin: 0 0 0.2rem;
    }
    .snippet {
      font-size: 0.84rem;
      line-height: 1.5;
      color: var(--rag-ink-soft);
      margin: 0;
    }
    .err {
      display: flex;
      align-items: center;
      gap: 0.4rem;
      color: var(--rag-bad);
      font-size: 0.85rem;
    }
  `,
  template: `
    <div class="head">
      <div>
        <p class="rag-eyebrow">Diagnostik</p>
        <h2>Uji perolehan / Test retrieval</h2>
      </div>
      <button mat-icon-button type="button" aria-label="Tutup / Close" (click)="closed.emit()">
        <mat-icon>close</mat-icon>
      </button>
    </div>

    <mat-form-field class="field" appearance="outline">
      <mat-label>Soalan ujian / Test query</mat-label>
      <textarea matInput rows="3" [formControl]="query" (keydown.control.enter)="run()"></textarea>
    </mat-form-field>

    <mat-form-field class="field" appearance="outline">
      <mat-label>Jabatan / Departments</mat-label>
      <mat-select multiple [formControl]="deptIds">
        @for (d of departments(); track d.id) {
          <mat-option [value]="d.id">{{ d.code }} — {{ d.name }}</mat-option>
        }
      </mat-select>
      <mat-hint>Kosong = semua jabatan anda</mat-hint>
    </mat-form-field>

    <div class="topk">
      <label for="topk-slider">Top-K</label>
      <mat-slider min="1" max="20" step="1" discrete>
        <input id="topk-slider" matSliderThumb [formControl]="topK" />
      </mat-slider>
      <span class="value">{{ topK.value }}</span>
    </div>

    <button mat-flat-button type="button" [disabled]="busy()" (click)="run()">Cari / Search</button>

    @if (busy()) {
      <mat-progress-bar mode="indeterminate" />
    }

    @if (error(); as message) {
      <p class="err">
        <mat-icon>error_outline</mat-icon>
        <span>{{ message }}</span>
        <button mat-button type="button" (click)="run()">Cuba lagi / Retry</button>
      </p>
    }

    @if (expansions().length) {
      <div class="expansion">
        <p class="rag-eyebrow">Pengembangan soalan</p>
        <dl>
          @for (e of expansions(); track e.lang) {
            <dt>{{ e.label }}</dt>
            <dd>{{ e.text }}</dd>
          }
        </dl>
      </div>
    }

    @if (result(); as res) {
      @if (res.results.length) {
        <p class="count">{{ res.results.length }} cebisan / chunks</p>
        <ol class="hits">
          @for (hit of res.results; track hit.chunk_id; let i = $index) {
            <li>
              <span class="rank">{{ i + 1 }}</span>
              <div>
                <div class="hit-head">
                  <span class="hit-title">{{ hit.title }}</span>
                  <span class="score">{{ hit.score.toFixed(3) }}</span>
                  <span class="rag-pill {{ matchedClass[hit.matched_by] }}">
                    {{ matchedLabel[hit.matched_by] }}
                  </span>
                </div>
                @if (metaLine(hit); as meta) {
                  <p class="meta">{{ meta }}</p>
                }
                <p class="snippet">{{ hit.snippet }}</p>
              </div>
            </li>
          }
        </ol>
      } @else {
        <p class="rag-empty">Tiada cebisan dipadankan / No chunks matched.</p>
      }
    }
  `,
})
export class TestRetrievalComponent {
  private readonly api = inject(ApiService);
  private readonly destroyRef = inject(DestroyRef);

  readonly departments = input<Department[]>([]);
  readonly closed = output<void>();

  readonly query = new FormControl('', { nonNullable: true, validators: [Validators.required] });
  readonly deptIds = new FormControl<number[]>([], { nonNullable: true });
  readonly topK = new FormControl(8, { nonNullable: true });

  readonly busy = signal(false);
  readonly error = signal<string | null>(null);
  readonly result = signal<SearchResponse | null>(null);

  readonly matchedLabel: Record<MatchedBy, string> = {
    vector: 'Vektor',
    keyword: 'Kata kunci',
    both: 'Kedua-dua',
  };
  readonly matchedClass: Record<MatchedBy, string> = {
    vector: 'is-busy',
    keyword: 'is-warn',
    both: 'is-ok',
  };

  readonly expansions = computed<Expansion[]>(() => {
    const expanded = this.result()?.expanded;
    if (!expanded) return [];
    return Object.entries(expanded).map(([lang, text]) => ({
      lang,
      label: LANG_LABEL[lang] ?? lang.toUpperCase(),
      text,
    }));
  });

  run(): void {
    const query = this.query.value.trim();
    if (!query) {
      this.query.markAsTouched();
      this.error.set('Masukkan soalan ujian / Enter a test query.');
      return;
    }
    const depts = this.deptIds.value;
    this.busy.set(true);
    this.error.set(null);
    this.api
      .search({
        query,
        dept_ids: depts.length ? depts : undefined,
        top_k: this.topK.value,
        expand: true,
      })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (res) => {
          this.result.set(res);
          this.busy.set(false);
        },
        error: (err: HttpErrorResponse) => {
          this.result.set(null);
          this.error.set(apiDetail(err, 'Perolehan gagal / Retrieval failed'));
          this.busy.set(false);
        },
      });
  }

  /** Department code · page · heading path · origin, skipping whatever the chunk lacks. */
  metaLine(hit: Citation): string {
    const bits: string[] = [];
    if (hit.dept_code) bits.push(hit.dept_code);
    if (hit.page_no) bits.push(`hlm. ${hit.page_no}`);
    if (hit.heading_path) bits.push(hit.heading_path);
    if (hit.origin === 'web') bits.push('web');
    return bits.join(' · ');
  }
}

/** Unwraps FastAPI's `{detail: ...}` error body, which is what every 4xx here carries. */
function apiDetail(err: HttpErrorResponse, fallback: string): string {
  const body: unknown = err.error;
  if (typeof body === 'string' && body.trim()) return body;
  if (body && typeof body === 'object' && 'detail' in body) {
    const detail: unknown = body.detail;
    if (typeof detail === 'string' && detail.trim()) return detail;
  }
  return err.status === 0 ? fallback : `${fallback} (${err.status})`;
}
