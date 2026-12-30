import { HttpErrorResponse } from '@angular/common/http';
import { Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';

import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { Department } from '../../core/models';

/**
 * Docling's `FormatToExtensions` set, as fixed by plan step 6.3. The server rejects
 * anything else with 415; checking here too means the user finds out before a 20 MB
 * upload, not after.
 */
const ACCEPTED = [
  'pdf',
  'docx',
  'dotx',
  'docm',
  'dotm',
  'doc',
  'dot',
  'pptx',
  'potx',
  'ppsx',
  'pptm',
  'potm',
  'ppsm',
  'ppt',
  'pot',
  'pps',
  'xlsx',
  'xlsm',
  'xls',
  'xlt',
  'md',
  'txt',
  'text',
  'csv',
  'html',
  'htm',
  'xhtml',
  'adoc',
  'asciidoc',
  'asc',
  'epub',
  'eml',
  'msg',
  'vtt',
  'jpg',
  'jpeg',
  'png',
  'tif',
  'tiff',
  'bmp',
  'webp',
] as const;

const ACCEPT_ATTR = ACCEPTED.map((ext) => `.${ext}`).join(',');

export interface UploadDialogData {
  departments: Department[];
  defaultDeptId?: number | null;
}

@Component({
  selector: 'app-upload-dialog',
  imports: [
    ReactiveFormsModule,
    MatButtonModule,
    MatDialogModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
    MatProgressBarModule,
    MatSelectModule,
  ],
  styles: `
    :host {
      display: block;
      color: var(--rag-ink);
      font-family: var(--rag-body-font);
    }
    .drop {
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 0.35rem;
      width: 100%;
      padding: 1.4rem 1rem;
      border: 1px dashed var(--rag-line);
      border-radius: var(--rag-radius);
      background: var(--rag-paper);
      color: var(--rag-ink-soft);
      font: inherit;
      font-size: 0.88rem;
      text-align: center;
      cursor: pointer;
      transition: border-color 160ms cubic-bezier(0.22, 1, 0.36, 1);
    }
    .drop:hover,
    .drop:focus-visible {
      border-color: var(--rag-accent);
      outline: none;
    }
    .drop.over {
      border-color: var(--rag-accent);
      border-style: solid;
      background: var(--rag-accent-soft);
    }
    .drop mat-icon {
      color: var(--rag-accent);
    }
    .picked {
      display: flex;
      align-items: center;
      gap: 0.5rem;
      margin-top: 0.75rem;
      padding: 0.5rem 0.65rem;
      border: 1px solid var(--rag-line);
      border-radius: var(--rag-radius);
      background: var(--rag-paper-raised);
      font-size: 0.88rem;
    }
    .picked .name {
      font-family: var(--rag-mono-font);
      overflow-wrap: anywhere;
    }
    .picked .size {
      margin-left: auto;
      font-family: var(--rag-mono-font);
      font-size: 0.8rem;
      color: var(--rag-ink-soft);
      white-space: nowrap;
    }
    .exts {
      margin: 0.6rem 0 0;
      font-family: var(--rag-mono-font);
      font-size: 0.72rem;
      line-height: 1.5;
      color: var(--rag-ink-soft);
      overflow-wrap: anywhere;
    }
    .field {
      width: 100%;
      margin-top: 0.5rem;
    }
    .err {
      display: flex;
      align-items: flex-start;
      gap: 0.4rem;
      margin: 0.75rem 0 0;
      color: var(--rag-bad);
      font-size: 0.85rem;
    }
    .err mat-icon {
      flex: none;
      font-size: 1.1rem;
      width: 1.1rem;
      height: 1.1rem;
    }
    form {
      min-width: min(30rem, 78vw);
    }
    input[type='file'] {
      display: none;
    }
  `,
  template: `
    <h2 mat-dialog-title>Muat naik dokumen / Upload document</h2>
    <mat-dialog-content>
      <form [formGroup]="form" (ngSubmit)="submit()">
        <div
          class="drop"
          role="button"
          tabindex="0"
          [class.over]="dragging()"
          (click)="picker.click()"
          (keydown.enter)="picker.click()"
          (keydown.space)="picker.click()"
          (dragover)="onDragOver($event)"
          (dragleave)="dragging.set(false)"
          (drop)="onDrop($event)"
        >
          <mat-icon aria-hidden="true">upload_file</mat-icon>
          <span>Lepaskan fail di sini atau klik untuk pilih / Drop a file here or click</span>
        </div>
        <input #picker type="file" [accept]="acceptAttr" (change)="onPicked($event)" />

        @if (file(); as picked) {
          <p class="picked">
            <mat-icon aria-hidden="true">description</mat-icon>
            <span class="name">{{ picked.name }}</span>
            <span class="size">{{ sizeLabel() }}</span>
          </p>
        }

        @if (fileError(); as message) {
          <p class="err">
            <mat-icon aria-hidden="true">block</mat-icon>
            <span>{{ message }}</span>
          </p>
        }

        <p class="exts">Sambungan diterima / Accepted: {{ acceptedList }}</p>

        <mat-form-field class="field" appearance="outline">
          <mat-label>Tajuk / Title</mat-label>
          <input matInput formControlName="title" maxlength="300" />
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

        @if (serverError(); as message) {
          <p class="err">
            <mat-icon aria-hidden="true">error_outline</mat-icon>
            <span>{{ message }}</span>
          </p>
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
      <button mat-flat-button type="button" [disabled]="busy() || !file()" (click)="submit()">
        Muat naik / Upload
      </button>
    </mat-dialog-actions>
  `,
})
export class UploadDialog {
  private readonly api = inject(ApiService);
  private readonly auth = inject(AuthService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly ref = inject<MatDialogRef<UploadDialog, number>>(MatDialogRef);
  private readonly data = inject<UploadDialogData>(MAT_DIALOG_DATA);

  readonly acceptAttr = ACCEPT_ATTR;
  readonly acceptedList = ACCEPTED.join(', ');

  /** Uploading into a department the caller does not belong to is a 403; do not offer it. */
  readonly departments = computed<Department[]>(() => {
    const allowed = this.auth.user()?.dept_ids ?? [];
    if (this.auth.isAdmin() || allowed.length === 0) return this.data.departments;
    return this.data.departments.filter((d) => allowed.includes(d.id));
  });

  readonly file = signal<File | null>(null);
  readonly dragging = signal(false);
  readonly fileError = signal<string | null>(null);
  readonly serverError = signal<string | null>(null);
  readonly busy = signal(false);

  readonly sizeLabel = computed(() => {
    const bytes = this.file()?.size ?? 0;
    return bytes >= 1_048_576
      ? `${(bytes / 1_048_576).toFixed(1)} MB`
      : `${Math.max(1, Math.round(bytes / 1024))} KB`;
  });

  readonly form = new FormGroup({
    title: new FormControl('', { nonNullable: true, validators: [Validators.required] }),
    description: new FormControl('', { nonNullable: true }),
    dept_id: new FormControl<number | null>(null, { validators: [Validators.required] }),
  });

  constructor() {
    const preset = this.data.defaultDeptId ?? this.departments()[0]?.id ?? null;
    this.form.controls.dept_id.setValue(preset);
  }

  onDragOver(event: DragEvent): void {
    event.preventDefault();
    this.dragging.set(true);
  }

  onDrop(event: DragEvent): void {
    event.preventDefault();
    this.dragging.set(false);
    const dropped = event.dataTransfer?.files.item(0);
    if (dropped) this.accept(dropped);
  }

  onPicked(event: Event): void {
    const input = event.target;
    if (!(input instanceof HTMLInputElement)) return;
    const picked = input.files?.item(0);
    if (picked) this.accept(picked);
    // Clear so re-picking the same file still fires `change`.
    input.value = '';
  }

  submit(): void {
    const picked = this.file();
    if (!picked) {
      this.fileError.set('Pilih fail dahulu / Choose a file first.');
      return;
    }
    if (this.fileError()) return;
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      return;
    }

    const { title, description, dept_id } = this.form.getRawValue();
    if (dept_id === null) return;

    const body = new FormData();
    body.append('file', picked, picked.name);
    body.append('title', title.trim());
    const note = description.trim();
    if (note) body.append('description', note);
    body.append('dept_id', String(dept_id));

    this.busy.set(true);
    this.serverError.set(null);
    this.form.disable();
    this.api
      .uploadDocument(body)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (created) => {
          this.busy.set(false);
          this.ref.close(created.id);
        },
        error: (err: HttpErrorResponse) => {
          this.busy.set(false);
          this.form.enable();
          this.serverError.set(uploadErrorMessage(err));
        },
      });
  }

  cancel(): void {
    this.ref.close();
  }

  private accept(picked: File): void {
    this.serverError.set(null);
    const dot = picked.name.lastIndexOf('.');
    const ext = dot > 0 ? picked.name.slice(dot + 1).toLowerCase() : '';
    const supported = (ACCEPTED as readonly string[]).includes(ext);
    this.file.set(picked);
    this.fileError.set(
      supported
        ? null
        : ext
          ? `Sambungan .${ext} tidak disokong / Extension .${ext} is not supported. ` +
            `Gunakan salah satu daripada / Use one of: ${ACCEPTED.join(', ')}`
          : 'Fail tanpa sambungan tidak disokong / A file without an extension is not supported.',
    );
    if (!this.form.controls.title.value.trim()) {
      this.form.controls.title.setValue(dot > 0 ? picked.name.slice(0, dot) : picked.name);
    }
  }
}

/** 415 / 409 / 413 all answer with a `detail` string worth showing verbatim. */
function uploadErrorMessage(err: HttpErrorResponse): string {
  const body: unknown = err.error;
  if (typeof body === 'string' && body.trim()) return body;
  if (body && typeof body === 'object' && 'detail' in body) {
    const detail: unknown = body.detail;
    if (typeof detail === 'string' && detail.trim()) return detail;
  }
  if (err.status === 413) return 'Fail terlalu besar / File too large (413).';
  if (err.status === 409) return 'Dokumen serupa sudah ada / A duplicate document exists (409).';
  if (err.status === 415) return 'Jenis fail tidak disokong / Unsupported file type (415).';
  if (err.status === 0) return 'Tiada sambungan ke pelayan / Cannot reach the server.';
  return `Muat naik gagal / Upload failed (${err.status}).`;
}
