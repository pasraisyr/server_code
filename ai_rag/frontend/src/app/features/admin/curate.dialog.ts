import { HttpErrorResponse } from '@angular/common/http';
import { Component, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatChipsModule } from '@angular/material/chips';
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';
import {
  Observable,
  Subject,
  catchError,
  debounceTime,
  forkJoin,
  map,
  of,
  switchMap,
} from 'rxjs';

import { ApiService } from '../../core/api.service';
import { Curated, Department, DocumentRow, QueryLog } from '../../core/models';
import { MarkdownComponent } from '../../shared/markdown.component';

export interface CurateDialogData {
  /** Set when editing an existing library row. */
  curated: Curated | null;
  /** Set when curating a logged answer; seeds the question, answer and sources. */
  query: QueryLog | null;
  departments: Department[];
}

interface SourcePick {
  id: number;
  title: string;
}

/**
 * The curation surface: turn a generated (or imported) answer into verified knowledge.
 * A saved row is retrieved by the same hybrid search as documents, so it takes effect on
 * the next question without a reindex.
 */
@Component({
  selector: 'app-curate-dialog',
  imports: [
    ReactiveFormsModule,
    MarkdownComponent,
    MatButtonModule,
    MatCheckboxModule,
    MatChipsModule,
    MatDialogModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
    MatProgressBarModule,
    MatSelectModule,
  ],
  styles: `
    .split {
      display: grid;
      grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
      gap: 1.5rem;
      min-width: min(72rem, 82vw);
    }
    @media (max-width: 960px) {
      .split {
        grid-template-columns: minmax(0, 1fr);
        min-width: 0;
      }
    }
    .full {
      width: 100%;
    }
    textarea.answer {
      font-family: var(--rag-mono-font);
      font-size: 0.88rem;
      line-height: 1.55;
    }
    .preview {
      border: 1px solid var(--rag-line);
      border-radius: var(--rag-radius);
      background: var(--rag-paper);
      padding: 1rem 1.1rem;
      max-height: 26rem;
      overflow: auto;
    }
    .preview-empty {
      color: var(--rag-ink-soft);
      font-size: 0.85rem;
      margin: 0;
    }
    .row {
      display: flex;
      gap: 1rem;
      align-items: flex-start;
      flex-wrap: wrap;
    }
    .row mat-form-field {
      flex: 1;
      min-width: 12rem;
    }
    .picker-results {
      border: 1px solid var(--rag-line);
      border-radius: var(--rag-radius);
      max-height: 12rem;
      overflow: auto;
      margin: 0.25rem 0 0.75rem;
    }
    .picker-results button {
      display: block;
      width: 100%;
      text-align: left;
      border: 0;
      border-bottom: 1px solid var(--rag-line);
      background: transparent;
      color: inherit;
      font: inherit;
      padding: 0.5rem 0.7rem;
      cursor: pointer;
    }
    .picker-results button:last-child {
      border-bottom: 0;
    }
    .picker-results button:hover:not([disabled]) {
      background: var(--rag-accent-soft);
    }
    .picker-results button[disabled] {
      color: var(--rag-ink-soft);
      cursor: default;
    }
    .picker-meta {
      display: block;
      color: var(--rag-ink-soft);
      font-size: 0.76rem;
    }
    .form-error {
      margin: 0 0 0.85rem;
      padding: 0.6rem 0.75rem;
      border: 1px solid var(--rag-bad);
      border-left-width: 3px;
      border-radius: var(--rag-radius);
      color: var(--rag-bad);
      font-size: 0.86rem;
    }
    .hint {
      color: var(--rag-ink-soft);
      font-size: 0.8rem;
      margin: 0 0 0.6rem;
    }
    .in-eval {
      margin: 0.35rem 0 1rem;
    }
    .section-gap {
      margin-top: 1.25rem;
    }
    .picker-field {
      margin-top: 0.75rem;
    }
  `,
  template: `
    <h2 mat-dialog-title>
      {{
        data.curated
          ? 'Sunting jawapan disahkan / Edit verified answer'
          : 'Perbaiki jawapan / Curate answer'
      }}
    </h2>
    @if (saving() || resolving()) {
      <mat-progress-bar mode="indeterminate" />
    }
    <mat-dialog-content>
      <div class="split" [formGroup]="form">
        <div>
          @if (error(); as message) {
            <p class="form-error">{{ message }}</p>
          }

          <mat-form-field appearance="outline" class="full">
            <mat-label>Soalan / Question</mat-label>
            <textarea matInput rows="2" formControlName="question"></textarea>
            @if (form.controls.question.hasError('duplicate')) {
              <mat-error>{{ duplicateMessage() }}</mat-error>
            } @else if (form.controls.question.hasError('required')) {
              <mat-error>Wajib / Required</mat-error>
            }
          </mat-form-field>

          <mat-form-field appearance="outline" class="full">
            <mat-label>Jawapan (Markdown) / Answer</mat-label>
            <textarea matInput class="answer" rows="14" formControlName="answer_md"></textarea>
            @if (form.controls.answer_md.hasError('required')) {
              <mat-error>Wajib / Required</mat-error>
            } @else if (form.controls.answer_md.hasError('minlength')) {
              <mat-error>Terlalu pendek / Too short</mat-error>
            }
          </mat-form-field>

          <div class="row">
            <mat-form-field appearance="outline">
              <mat-label>Jabatan / Department</mat-label>
              <mat-select formControlName="dept_id">
                @for (dept of data.departments; track dept.id) {
                  <mat-option [value]="dept.id">{{ dept.code }} — {{ dept.name }}</mat-option>
                }
              </mat-select>
              @if (form.controls.dept_id.hasError('required')) {
                <mat-error>Wajib / Required</mat-error>
              }
            </mat-form-field>

            <mat-form-field appearance="outline">
              <mat-label>Rujukan luar / External ref</mat-label>
              <input matInput formControlName="ext_ref" />
              <mat-hint>Pekeliling, nombor fail / Circular, file number</mat-hint>
            </mat-form-field>
          </div>

          <mat-checkbox class="in-eval" formControlName="in_eval">
            Masukkan dalam set penilaian / Include in the eval set
          </mat-checkbox>
        </div>

        <div>
          <p class="rag-eyebrow">Pratonton</p>
          <div class="preview">
            @if (answerPreview().trim().length) {
              <app-markdown [markdown]="answerPreview()" [showSources]="false" />
            } @else {
              <p class="preview-empty">Tiada kandungan / Nothing to preview yet.</p>
            }
          </div>

          <p class="rag-eyebrow section-gap">Dokumen sumber</p>
          <p class="hint">
            Dokumen yang menyokong jawapan ini / Documents backing this answer.
          </p>
          @if (picked().length) {
            <mat-chip-set>
              @for (doc of picked(); track doc.id) {
                <mat-chip [removable]="true" (removed)="removeSource(doc.id)">
                  {{ doc.title }}
                  <button matChipRemove aria-label="Buang / Remove">
                    <mat-icon>cancel</mat-icon>
                  </button>
                </mat-chip>
              }
            </mat-chip-set>
          } @else {
            <p class="hint">Tiada dokumen dipilih / No documents selected.</p>
          }

          <mat-form-field appearance="outline" class="full picker-field">
            <mat-label>Cari dokumen / Search documents</mat-label>
            <input
              matInput
              #searchInput
              [value]="term()"
              (input)="onSearch(searchInput.value)"
              autocomplete="off"
            />
            <mat-icon matSuffix>search</mat-icon>
          </mat-form-field>
          @if (searching()) {
            <mat-progress-bar mode="indeterminate" />
          }
          @if (searchError(); as message) {
            <p class="form-error">{{ message }}</p>
          } @else if (term().trim().length && !searching() && results().length === 0) {
            <p class="hint">Tiada dokumen sepadan / No matching documents.</p>
          } @else if (results().length) {
            <div class="picker-results">
              @for (doc of results(); track doc.id) {
                <button type="button" [disabled]="isPicked(doc.id)" (click)="addSource(doc)">
                  {{ doc.title }}
                  <span class="picker-meta rag-mono">
                    {{ doc.dept_code ?? '—' }} · {{ doc.original_filename }}
                    @if (isPicked(doc.id)) {
                      · sudah dipilih
                    }
                  </span>
                </button>
              }
            </div>
          }
        </div>
      </div>
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      <button mat-button type="button" [disabled]="saving()" (click)="cancel()">
        Batal / Cancel
      </button>
      <button mat-flat-button type="button" [disabled]="saving()" (click)="save()">
        Simpan jawapan / Save answer
      </button>
    </mat-dialog-actions>
  `,
})
export class CurateDialog {
  readonly data = inject<CurateDialogData>(MAT_DIALOG_DATA);
  private readonly ref = inject<MatDialogRef<CurateDialog, Curated>>(MatDialogRef);
  private readonly api = inject(ApiService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly fb = inject(FormBuilder);

  readonly saving = signal(false);
  readonly resolving = signal(false);
  readonly error = signal<string | null>(null);
  readonly duplicateMessage = signal('Soalan serupa sudah ada / A similar question exists');

  readonly picked = signal<SourcePick[]>([]);
  readonly results = signal<DocumentRow[]>([]);
  readonly term = signal('');
  readonly searching = signal(false);
  readonly searchError = signal<string | null>(null);

  private readonly search$ = new Subject<string>();

  readonly form = this.fb.nonNullable.group({
    question: ['', Validators.required],
    answer_md: ['', [Validators.required, Validators.minLength(10)]],
    dept_id: [null as number | null, Validators.required],
    ext_ref: [''],
    in_eval: [true],
  });

  readonly answerPreview = toSignal(this.form.controls.answer_md.valueChanges, {
    initialValue: '',
  });

  constructor() {
    const { curated, query } = this.data;
    if (curated) {
      this.form.patchValue({
        question: curated.question,
        answer_md: curated.answer_md,
        dept_id: curated.dept_id,
        ext_ref: curated.ext_ref ?? '',
        in_eval: curated.in_eval,
      });
      this.resolveSources(curated.source_document_ids);
    } else if (query) {
      this.form.patchValue({
        question: query.question,
        answer_md: query.answer_md ?? '',
        dept_id: query.dept_ids[0] ?? null,
        in_eval: true,
      });
      const seeded: SourcePick[] = [];
      for (const citation of query.citations ?? []) {
        if (seeded.some((pick) => pick.id === citation.document_id)) continue;
        seeded.push({ id: citation.document_id, title: citation.title });
      }
      this.picked.set(seeded);
    }

    this.search$
      .pipe(
        debounceTime(300),
        switchMap((term): Observable<DocumentRow[]> => {
          const trimmed = term.trim();
          if (trimmed === '') {
            this.searching.set(false);
            return of<DocumentRow[]>([]);
          }
          this.searching.set(true);
          this.searchError.set(null);
          return this.api.documents({ q: trimmed, page_size: 20 }).pipe(
            map((page) => page.items),
            catchError((err: unknown) => {
              this.searchError.set(detailOf(err, 'Carian dokumen gagal / Document search failed'));
              return of<DocumentRow[]>([]);
            }),
          );
        }),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe((items) => {
        this.searching.set(false);
        this.results.set(items);
      });
  }

  onSearch(value: string): void {
    this.term.set(value);
    this.search$.next(value);
  }

  isPicked(id: number): boolean {
    return this.picked().some((pick) => pick.id === id);
  }

  addSource(doc: { id: number; title: string }): void {
    if (this.isPicked(doc.id)) return;
    this.picked.update((picks) => [...picks, { id: doc.id, title: doc.title }]);
  }

  removeSource(id: number): void {
    this.picked.update((picks) => picks.filter((pick) => pick.id !== id));
  }

  save(): void {
    this.form.markAllAsTouched();
    if (this.form.invalid) return;
    const value = this.form.getRawValue();
    const deptId = value.dept_id;
    if (deptId === null) return;

    const extRef = value.ext_ref.trim();
    const sourceIds = this.picked().map((pick) => pick.id);
    const existing = this.data.curated;

    const request: Observable<Curated> = existing
      ? this.api.updateCurated(existing.id, {
          question: value.question.trim(),
          answer_md: value.answer_md,
          dept_id: deptId,
          source_document_ids: sourceIds,
          ext_ref: extRef === '' ? null : extRef,
          in_eval: value.in_eval,
        })
      : this.api.createCurated({
          question: value.question.trim(),
          answer_md: value.answer_md,
          dept_id: deptId,
          source_document_ids: sourceIds,
          origin_query_id: this.data.query?.id ?? null,
          ext_ref: extRef === '' ? null : extRef,
          in_eval: value.in_eval,
        });

    this.saving.set(true);
    this.error.set(null);
    request.pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: (curated) => {
        this.saving.set(false);
        this.ref.close(curated);
      },
      error: (err: unknown) => {
        this.saving.set(false);
        const message = detailOf(err, 'Gagal menyimpan jawapan / Could not save the answer');
        if (err instanceof HttpErrorResponse && err.status === 409) {
          this.duplicateMessage.set(message);
          this.form.controls.question.setErrors({ duplicate: true });
          return;
        }
        this.error.set(message);
      },
    });
  }

  cancel(): void {
    this.ref.close();
  }

  /** Existing rows only carry document ids, so titles are fetched for the chips. */
  private resolveSources(ids: number[]): void {
    if (ids.length === 0) return;
    this.resolving.set(true);
    forkJoin(
      ids.map((id) =>
        this.api.document(id).pipe(catchError(() => of(null))),
      ),
    )
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((docs) => {
        this.resolving.set(false);
        this.picked.set(
          docs.map((doc, index) =>
            doc === null
              ? { id: ids[index], title: `Dokumen #${ids[index]}` }
              : { id: doc.id, title: doc.title },
          ),
        );
      });
  }
}

/** Pulls FastAPI's `{detail: …}` out of an error response. */
function detailOf(err: unknown, fallback: string): string {
  if (err instanceof HttpErrorResponse) {
    const body = err.error as { detail?: unknown } | null;
    const detail = body?.detail;
    if (typeof detail === 'string' && detail !== '') return detail;
    return `${fallback} (HTTP ${err.status})`;
  }
  return fallback;
}
