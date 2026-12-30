import { HttpErrorResponse } from '@angular/common/http';
import { Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import {
  AbstractControl,
  FormControl,
  FormGroup,
  ReactiveFormsModule,
  ValidationErrors,
  Validators,
} from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatChipInputEvent, MatChipsModule } from '@angular/material/chips';
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatExpansionModule } from '@angular/material/expansion';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';
import { Observable } from 'rxjs';

import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import {
  CrawlMode,
  Department,
  Schedule,
  WebSource,
  WebSourcePreview,
} from '../../core/models';

export interface WebSourceDialogData {
  source?: WebSource | null;
  departments: Department[];
}

/** Same rule as the server's `validate_url()` first clause, checked before the round trip. */
function httpUrl(control: AbstractControl): ValidationErrors | null {
  const value: unknown = control.value;
  const raw = typeof value === 'string' ? value.trim() : '';
  if (!raw) return null;
  let parsed: URL;
  try {
    parsed = new URL(raw);
  } catch {
    return { shape: 'URL tidak sah / Not a valid absolute URL (e.g. https://www.ptptn.gov.my/…)' };
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    return { shape: 'Hanya http dan https dibenarkan / Only http and https URLs are allowed' };
  }
  if (!parsed.hostname.length) {
    return { shape: 'URL tidak sah / Not a valid absolute URL' };
  }
  return null;
}

@Component({
  selector: 'app-web-source-dialog',
  imports: [
    ReactiveFormsModule,
    MatButtonModule,
    MatCheckboxModule,
    MatChipsModule,
    MatDialogModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
    MatExpansionModule,
    MatProgressBarModule,
    MatSelectModule,
  ],
  styles: `
    :host {
      display: block;
      color: var(--rag-ink);
      font-family: var(--rag-body-font);
    }
    form {
      min-width: min(34rem, 80vw);
    }
    .field {
      width: 100%;
      margin-top: 0.35rem;
    }
    .pair {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 0 0.75rem;
    }
    .section {
      margin: 1rem 0 0.25rem;
    }
    .hint {
      margin: 0 0 0.5rem;
      font-size: 0.8rem;
      color: var(--rag-ink-soft);
    }
    .mono-chip {
      font-family: var(--rag-mono-font);
      font-size: 0.78rem;
    }
    .err {
      display: flex;
      align-items: flex-start;
      gap: 0.4rem;
      margin: 0.5rem 0 0;
      color: var(--rag-bad);
      font-size: 0.85rem;
      line-height: 1.45;
    }
    .err mat-icon {
      flex: none;
      font-size: 1.1rem;
      width: 1.1rem;
      height: 1.1rem;
    }
    .preview {
      margin-top: 0.75rem;
    }
    .preview .summary {
      margin: 0 0 0.5rem;
      font-size: 0.9rem;
    }
    .preview .warn {
      margin: 0 0 0.5rem;
      color: var(--rag-warn, #9a6400);
      font-size: 0.85rem;
    }
    .preview .panel {
      margin-bottom: 0.4rem;
    }
    .preview mat-panel-title {
      align-items: center;
      gap: 0.4rem;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .preview mat-icon.ok {
      color: var(--rag-good, #2e7d32);
    }
    .preview mat-icon.bad {
      color: var(--rag-bad);
    }
    .preview .meta {
      margin: 0 0 0.5rem;
      font-size: 0.78rem;
      color: var(--rag-ink-soft);
      word-break: break-all;
    }
    .preview .urls {
      margin: 0;
      padding-left: 1.4rem;
      font-family: var(--rag-mono-font);
      font-size: 0.75rem;
      line-height: 1.6;
      word-break: break-all;
    }
    /* The excerpt is raw extracted Markdown: keep it scrollable so a long FAQ page
       cannot stretch the dialog past the viewport. */
    .preview .excerpt {
      max-height: 16rem;
      overflow: auto;
      margin: 0;
      padding: 0.6rem;
      border-radius: 0.4rem;
      background: var(--rag-surface-sunken, rgb(0 0 0 / 4%));
      font-family: var(--rag-mono-font);
      font-size: 0.75rem;
      line-height: 1.5;
      white-space: pre-wrap;
      word-break: break-word;
    }
  `,
  template: `
    <h2 mat-dialog-title>
      {{ editing ? 'Sunting sumber web / Edit web source' : 'Tambah URL / Add URL' }}
    </h2>
    <mat-dialog-content>
      <form [formGroup]="form" (ngSubmit)="save()">
        <mat-form-field class="field" appearance="outline">
          <mat-label>URL</mat-label>
          <input matInput formControlName="url" placeholder="https://www.ptptn.gov.my/…" />
          @if (form.controls.url.hasError('required') && form.controls.url.touched) {
            <mat-error>URL diperlukan / URL is required</mat-error>
          } @else if (form.controls.url.hasError('shape')) {
            <mat-error>{{ form.controls.url.getError('shape') }}</mat-error>
          } @else if (form.controls.url.hasError('api')) {
            <mat-error>{{ form.controls.url.getError('api') }}</mat-error>
          }
        </mat-form-field>

        <mat-form-field class="field" appearance="outline">
          <mat-label>Tajuk / Title</mat-label>
          <input matInput formControlName="title" maxlength="512" />
          @if (form.controls.title.hasError('required') && form.controls.title.touched) {
            <mat-error>Tajuk diperlukan / Title is required</mat-error>
          }
        </mat-form-field>

        <mat-form-field class="field" appearance="outline">
          <mat-label>Keterangan / Description</mat-label>
          <textarea matInput rows="2" formControlName="description"></textarea>
        </mat-form-field>

        <mat-form-field class="field" appearance="outline">
          <mat-label>Jabatan / Department</mat-label>
          <mat-select formControlName="dept_id">
            @for (d of departments(); track d.id) {
              <mat-option [value]="d.id">{{ d.code }} — {{ d.name }}</mat-option>
            }
          </mat-select>
          @if (form.controls.dept_id.hasError('required') && form.controls.dept_id.touched) {
            <mat-error>Pilih jabatan / Choose a department</mat-error>
          }
        </mat-form-field>

        <div class="pair">
          <mat-form-field appearance="outline">
            <mat-label>Mod / Mode</mat-label>
            <mat-select formControlName="mode">
              <mat-option value="page">Satu halaman / Single page</mat-option>
              <mat-option value="site">Laman penuh / Site crawl</mat-option>
              <mat-option value="menu">Menu navigasi / Navigation menu</mat-option>
              <mat-option value="sitemap">Peta laman / Sitemap</mat-option>
            </mat-select>
          </mat-form-field>

          <mat-form-field appearance="outline">
            <mat-label>Jadual / Schedule</mat-label>
            <mat-select formControlName="schedule">
              <mat-option value="manual">Manual</mat-option>
              <mat-option value="daily">Harian / Daily</mat-option>
              <mat-option value="weekly">Mingguan / Weekly</mat-option>
            </mat-select>
          </mat-form-field>

          <mat-form-field appearance="outline">
            <mat-label>Kedalaman maksimum / Max depth</mat-label>
            <input matInput type="number" min="0" max="5" formControlName="max_depth" />
            <mat-hint>0–5, hanya untuk mod laman penuh</mat-hint>
            @if (form.controls.max_depth.invalid) {
              <mat-error>0–5</mat-error>
            }
          </mat-form-field>

          <mat-form-field appearance="outline">
            <mat-label>Halaman maksimum / Max pages</mat-label>
            <input matInput type="number" min="1" max="2000" formControlName="max_pages" />
            <mat-hint>1–2000</mat-hint>
            @if (form.controls.max_pages.invalid) {
              <mat-error>1–2000</mat-error>
            }
          </mat-form-field>
        </div>

        @if (form.controls.mode.value === 'menu') {
          <mat-form-field class="field" appearance="outline">
            <mat-label>Label menu / Menu label</mat-label>
            <input matInput formControlName="menu_label" placeholder="Produk Kami" maxlength="200" />
            <mat-hint>
              Nama item menu di laman ini; padanan abaikan huruf besar/kecil. Contoh: Produk Kami
            </mat-hint>
            @if (form.controls.menu_label.hasError('required')) {
              <mat-error>Label menu diperlukan / A menu label is required</mat-error>
            }
          </mat-form-field>
        }

        <p class="rag-eyebrow section">Corak URL (regex)</p>
        <p class="hint">
          Satu regex setiap cip; tekan Enter untuk tambah / One regex per chip, press Enter to add.
          Kosong = benarkan semua di bawah laluan URL.
        </p>

        <mat-form-field class="field" appearance="outline">
          <mat-label>Sertakan / Include</mat-label>
          <mat-chip-grid #includeGrid aria-label="Corak sertakan / Include patterns">
            @for (pattern of includePatterns(); track pattern) {
              <mat-chip-row class="mono-chip" (removed)="removePattern('include', pattern)">
                {{ pattern }}
                <button matChipRemove [attr.aria-label]="'Buang ' + pattern">
                  <mat-icon>cancel</mat-icon>
                </button>
              </mat-chip-row>
            }
            <input
              [matChipInputFor]="includeGrid"
              [matChipInputAddOnBlur]="true"
              (matChipInputTokenEnd)="addPattern('include', $event)"
            />
          </mat-chip-grid>
        </mat-form-field>
        @if (includeError(); as message) {
          <p class="err">
            <mat-icon aria-hidden="true">error_outline</mat-icon>
            <span>{{ message }}</span>
          </p>
        }

        <mat-form-field class="field" appearance="outline">
          <mat-label>Kecualikan / Exclude</mat-label>
          <mat-chip-grid #excludeGrid aria-label="Corak kecualikan / Exclude patterns">
            @for (pattern of excludePatterns(); track pattern) {
              <mat-chip-row class="mono-chip" (removed)="removePattern('exclude', pattern)">
                {{ pattern }}
                <button matChipRemove [attr.aria-label]="'Buang ' + pattern">
                  <mat-icon>cancel</mat-icon>
                </button>
              </mat-chip-row>
            }
            <input
              [matChipInputFor]="excludeGrid"
              [matChipInputAddOnBlur]="true"
              (matChipInputTokenEnd)="addPattern('exclude', $event)"
            />
          </mat-chip-grid>
        </mat-form-field>
        @if (excludeError(); as message) {
          <p class="err">
            <mat-icon aria-hidden="true">error_outline</mat-icon>
            <span>{{ message }}</span>
          </p>
        }

        <mat-checkbox formControlName="follow_documents">
          Ikut pautan dokumen (pdf, docx, xlsx, pptx) / Follow linked documents
        </mat-checkbox>

        @if (generalError(); as message) {
          <p class="err">
            <mat-icon aria-hidden="true">report</mat-icon>
            <span>{{ message }}</span>
          </p>
        }

        <p class="rag-eyebrow section">Pratonton / Preview</p>
        <p class="hint">
          Uji tetapan ini tanpa menyimpan apa-apa — lihat URL yang akan diambil dan contoh
          kandungan yang diekstrak / Dry-run these settings: see which URLs would be crawled and
          a sample of the extracted content. Nothing is saved.
        </p>
        <button mat-stroked-button type="button" [disabled]="busy()" (click)="preview()">
          <mat-icon>travel_explore</mat-icon>
          Jalankan pratonton / Run preview
        </button>

        @if (previewError(); as message) {
          <p class="err">
            <mat-icon aria-hidden="true">error_outline</mat-icon>
            <span>{{ message }}</span>
          </p>
        }

        @if (previewResult(); as result) {
          <div class="preview">
            <p class="summary">
              <strong>{{ result.seed_count }}</strong> URL akan diambil / would be crawled
              @if (result.truncated) {
                <span class="warn">
                  — melebihi had {{ form.controls.max_pages.value }} halaman / exceeds the page
                  limit
                </span>
              }
            </p>

            @if (result.note; as note) {
              <p class="warn">{{ note }}</p>
            }

            @if (result.menus_found.length) {
              <p class="hint">
                Menu dikesan / Menus found: {{ result.menus_found.join(' · ') }}
              </p>
            }

            @if (result.seeds.length) {
              <mat-expansion-panel class="panel">
                <mat-expansion-panel-header>
                  <mat-panel-title>Senarai URL / URL list</mat-panel-title>
                </mat-expansion-panel-header>
                <ol class="urls">
                  @for (seed of result.seeds; track seed) {
                    <li>{{ seed }}</li>
                  }
                </ol>
              </mat-expansion-panel>
            }

            @for (sample of result.samples; track sample.url) {
              <mat-expansion-panel class="panel">
                <mat-expansion-panel-header>
                  <mat-panel-title>
                    @if (sample.ok) {
                      <mat-icon class="ok" aria-hidden="true">check_circle</mat-icon>
                    } @else {
                      <mat-icon class="bad" aria-hidden="true">error</mat-icon>
                    }
                    {{ sample.title || sample.url }}
                  </mat-panel-title>
                  <mat-panel-description>
                    @if (sample.ok) {
                      {{ sample.chars }} aksara · {{ sample.qa_pairs }} S&J ·
                      {{ sample.tables }} jadual
                    } @else {
                      {{ sample.error }}
                    }
                  </mat-panel-description>
                </mat-expansion-panel-header>
                <p class="meta">
                  {{ sample.url }}
                  @if (sample.strategy) {
                    · kaedah/strategy: <code>{{ sample.strategy }}</code>
                  }
                  @if (sample.linked_documents) {
                    · {{ sample.linked_documents }} dokumen dipaut / linked documents
                  }
                </p>
                @if (sample.excerpt) {
                  <pre class="excerpt">{{ sample.excerpt }}</pre>
                }
              </mat-expansion-panel>
            }
          </div>
        }
      </form>
    </mat-dialog-content>

    @if (busy()) {
      <mat-progress-bar mode="indeterminate" />
    }

    <mat-dialog-actions align="end">
      <button mat-button type="button" [disabled]="busy()" (click)="cancel()">
        Batal / Cancel
      </button>
      <button mat-flat-button type="button" [disabled]="busy()" (click)="save()">
        {{ editing ? 'Simpan / Save' : 'Tambah / Add' }}
      </button>
    </mat-dialog-actions>
  `,
})
export class WebSourceDialog {
  private readonly api = inject(ApiService);
  private readonly auth = inject(AuthService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly ref = inject<MatDialogRef<WebSourceDialog, WebSource>>(MatDialogRef);
  private readonly data = inject<WebSourceDialogData>(MAT_DIALOG_DATA);

  readonly source = this.data.source ?? null;
  readonly editing = this.source !== null;

  readonly busy = signal(false);
  readonly generalError = signal<string | null>(null);
  readonly includeError = signal<string | null>(null);
  readonly excludeError = signal<string | null>(null);
  readonly previewError = signal<string | null>(null);
  readonly previewResult = signal<WebSourcePreview | null>(null);
  readonly includePatterns = signal<string[]>(this.source?.include_patterns ?? []);
  readonly excludePatterns = signal<string[]>(this.source?.exclude_patterns ?? []);

  readonly departments = computed<Department[]>(() => {
    const allowed = this.auth.user()?.dept_ids ?? [];
    if (this.auth.isAdmin() || allowed.length === 0) return this.data.departments;
    return this.data.departments.filter(
      (d) => allowed.includes(d.id) || d.id === this.source?.dept_id,
    );
  });

  readonly form = new FormGroup({
    url: new FormControl(this.source?.url ?? '', {
      nonNullable: true,
      validators: [Validators.required, httpUrl],
    }),
    title: new FormControl(this.source?.title ?? '', {
      nonNullable: true,
      validators: [Validators.required],
    }),
    description: new FormControl(this.source?.description ?? '', { nonNullable: true }),
    dept_id: new FormControl<number | null>(this.source?.dept_id ?? null, {
      validators: [Validators.required],
    }),
    mode: new FormControl<CrawlMode>(this.source?.mode ?? 'page', { nonNullable: true }),
    menu_label: new FormControl(this.source?.menu_label ?? '', { nonNullable: true }),
    max_depth: new FormControl(this.source?.max_depth ?? 2, {
      nonNullable: true,
      validators: [Validators.required, Validators.min(0), Validators.max(5)],
    }),
    max_pages: new FormControl(this.source?.max_pages ?? 50, {
      nonNullable: true,
      validators: [Validators.required, Validators.min(1), Validators.max(2000)],
    }),
    follow_documents: new FormControl(this.source?.follow_documents ?? true, {
      nonNullable: true,
    }),
    schedule: new FormControl<Schedule>(this.source?.schedule ?? 'weekly', { nonNullable: true }),
  });

  constructor() {
    // `menu` and `sitemap` resolve a seed *set*, then optionally follow links from each
    // one — so depth applies to every mode except a single-page fetch.
    const depth = this.form.controls.max_depth;
    const label = this.form.controls.menu_label;
    this.applyMode(this.form.controls.mode.value, depth, label);
    this.form.controls.mode.valueChanges
      .pipe(takeUntilDestroyed())
      .subscribe((mode) => {
        this.applyMode(mode, depth, label);
        // The resolved seed set depends on the mode, so a stale preview would be
        // actively misleading rather than merely out of date.
        this.previewResult.set(null);
        this.previewError.set(null);
      });

    // A server-side rejection stays pinned to its field (Angular re-runs the validators on
    // the next keystroke, which drops the manual `api` error) instead of vanishing like a
    // toast. The free-form message has no field, so clear it explicitly.
    this.form.controls.url.valueChanges
      .pipe(takeUntilDestroyed())
      .subscribe(() => this.generalError.set(null));

    if (!this.editing) {
      this.form.controls.dept_id.setValue(this.departments()[0]?.id ?? null);
    }
  }

  /** Enable only the controls the chosen mode actually uses, and require what it needs. */
  private applyMode(
    mode: CrawlMode,
    depth: FormControl<number>,
    label: FormControl<string>,
  ): void {
    if (mode === 'page') depth.disable();
    else depth.enable();
    if (mode === 'menu') {
      label.enable();
      label.setValidators([Validators.required]);
    } else {
      label.clearValidators();
      label.disable();
    }
    label.updateValueAndValidity({ emitEvent: false });
  }

  /**
   * Dry-run the current settings. Deliberately does not require the whole form to be
   * valid — the point is to check the crawl settings before bothering with a title and
   * department — so only the URL and the mode's own requirements are enforced.
   */
  preview(): void {
    const url = this.form.controls.url;
    const label = this.form.controls.menu_label;
    if (url.invalid || label.invalid) {
      url.markAsTouched();
      label.markAsTouched();
      return;
    }
    const raw = this.form.getRawValue();
    this.busy.set(true);
    this.previewError.set(null);
    this.previewResult.set(null);
    this.api
      .previewWebSource({
        url: raw.url.trim(),
        mode: raw.mode,
        menu_label: raw.mode === 'menu' ? raw.menu_label.trim() : null,
        seed_urls: [],
        max_depth: raw.max_depth,
        max_pages: raw.max_pages,
        include_patterns: this.includePatterns(),
        exclude_patterns: this.excludePatterns(),
        sample_limit: 3,
      })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (result) => {
          this.busy.set(false);
          this.previewResult.set(result);
        },
        error: (err: HttpErrorResponse) => {
          this.busy.set(false);
          this.previewError.set(errorDetail(err));
        },
      });
  }

  addPattern(which: 'include' | 'exclude', event: MatChipInputEvent): void {
    const value = event.value.trim();
    event.chipInput.clear();
    if (!value) return;
    const target = which === 'include' ? this.includePatterns : this.excludePatterns;
    if (which === 'include') this.includeError.set(null);
    else this.excludeError.set(null);
    if (target().includes(value)) return;
    target.update((list) => [...list, value]);
  }

  removePattern(which: 'include' | 'exclude', pattern: string): void {
    const target = which === 'include' ? this.includePatterns : this.excludePatterns;
    target.update((list) => list.filter((item) => item !== pattern));
  }

  save(): void {
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      return;
    }
    const raw = this.form.getRawValue();
    if (raw.dept_id === null) return;

    const description = raw.description.trim();
    const body: Partial<WebSource> = {
      url: raw.url.trim(),
      title: raw.title.trim(),
      description: description.length ? description : null,
      dept_id: raw.dept_id,
      mode: raw.mode,
      menu_label: raw.mode === 'menu' ? raw.menu_label.trim() : null,
      // A page-mode source never follows links, but the column is NOT NULL; keep the
      // stored value so switching back to a crawling mode does not lose the setting.
      max_depth: raw.mode === 'page' ? (this.source?.max_depth ?? 2) : raw.max_depth,
      max_pages: raw.max_pages,
      include_patterns: this.includePatterns(),
      exclude_patterns: this.excludePatterns(),
      follow_documents: raw.follow_documents,
      schedule: raw.schedule,
    };

    const request: Observable<WebSource> =
      this.source === null
        ? this.api.createWebSource(body)
        : this.api.updateWebSource(this.source.id, body);

    this.busy.set(true);
    this.generalError.set(null);
    this.includeError.set(null);
    this.excludeError.set(null);
    request.pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: (saved) => {
        this.busy.set(false);
        this.ref.close(saved);
      },
      error: (err: HttpErrorResponse) => {
        this.busy.set(false);
        this.showRejection(err);
      },
    });
  }

  cancel(): void {
    this.ref.close();
  }

  /**
   * The API rejects a URL for three reasons the user can act on — bad scheme, SSRF guard
   * (`URL resolves to a private or loopback address`) and the per-department uniqueness
   * conflict — plus per-field regex errors. Each is rendered where it belongs and stays
   * until the offending field changes.
   */
  private showRejection(err: HttpErrorResponse): void {
    const detail = errorDetail(err);
    if (detail.includes('include_patterns')) {
      this.includeError.set(detail);
      return;
    }
    if (detail.includes('exclude_patterns')) {
      this.excludeError.set(detail);
      return;
    }
    if (err.status === 400 || err.status === 409) {
      this.form.controls.url.setErrors({ api: detail });
      this.form.controls.url.markAsTouched();
      return;
    }
    this.generalError.set(detail);
  }
}

function errorDetail(err: HttpErrorResponse): string {
  const body: unknown = err.error;
  if (typeof body === 'string' && body.trim()) return body;
  if (body && typeof body === 'object' && 'detail' in body) {
    const detail: unknown = body.detail;
    if (typeof detail === 'string' && detail.trim()) return detail;
    // Pydantic 422 bodies carry a list of `{loc, msg}` entries.
    if (Array.isArray(detail)) {
      const messages = detail
        .map((item) =>
          item && typeof item === 'object' && 'msg' in item && typeof item.msg === 'string'
            ? item.msg
            : null,
        )
        .filter((msg): msg is string => msg !== null);
      if (messages.length) return messages.join('; ');
    }
  }
  if (err.status === 0) return 'Tiada sambungan ke pelayan / Cannot reach the server.';
  return `Permintaan gagal / Request failed (${err.status}).`;
}
