import { HttpErrorResponse } from '@angular/common/http';
import { Component, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';

import { ApiService } from '../../core/api.service';
import { Department, ImportReport, ImportRowResult } from '../../core/models';
import { saveBlob } from '../../shared/download';

export interface QaImportDialogData {
  departments: Department[];
}

const ROW_STATUS: Record<ImportRowResult['status'], { label: string; modifier: string }> = {
  created: { label: 'Dicipta', modifier: 'is-ok' },
  updated: { label: 'Dikemas kini', modifier: 'is-ok' },
  skipped: { label: 'Dilangkau', modifier: 'is-warn' },
  error: { label: 'Ralat', modifier: 'is-bad' },
};

/**
 * XLSX import of PTPTN's existing sample Q&A workbooks. The dialog stays open after a run
 * so the operator can read the per-row report; a header mismatch comes back as a 400 and
 * is quoted verbatim, because it names the headers the server actually found.
 */
@Component({
  selector: 'app-qa-import-dialog',
  imports: [
    FormsModule,
    MatButtonModule,
    MatCheckboxModule,
    MatDialogModule,
    MatFormFieldModule,
    MatIconModule,
    MatProgressBarModule,
    MatSelectModule,
  ],
  styles: `
    .body {
      min-width: min(46rem, 84vw);
    }
    .file-row {
      display: flex;
      align-items: center;
      gap: 0.75rem;
      flex-wrap: wrap;
      margin-bottom: 0.75rem;
    }
    .file-name {
      font-family: var(--rag-mono-font);
      font-size: 0.82rem;
    }
    .file-none {
      color: var(--rag-ink-soft);
      font-size: 0.82rem;
    }
    .hint {
      color: var(--rag-ink-soft);
      font-size: 0.82rem;
      margin: 0 0 1rem;
      max-width: 58ch;
    }
    .options {
      display: flex;
      align-items: center;
      gap: 1.25rem;
      flex-wrap: wrap;
    }
    .options mat-form-field {
      min-width: 15rem;
    }
    .error {
      margin: 0 0 1rem;
      padding: 0.7rem 0.85rem;
      border: 1px solid var(--rag-bad);
      border-left-width: 3px;
      border-radius: var(--rag-radius);
      color: var(--rag-bad);
      font-size: 0.86rem;
    }
    .error.prominent {
      border-left-width: 6px;
      font-size: 0.95rem;
    }
    .error strong {
      display: block;
      margin-bottom: 0.25rem;
      font-family: var(--rag-display-font);
    }
    .summary {
      display: flex;
      gap: 1.5rem;
      flex-wrap: wrap;
      margin: 1.25rem 0 0.75rem;
      padding: 0.75rem 0.9rem;
      border-top: 1px solid var(--rag-line);
      border-bottom: 1px solid var(--rag-line);
    }
    .summary div {
      display: flex;
      flex-direction: column;
    }
    .summary .n {
      font-family: var(--rag-mono-font);
      font-size: 1.3rem;
      line-height: 1.1;
    }
    .rows {
      max-height: 18rem;
      overflow: auto;
      border: 1px solid var(--rag-line);
      border-radius: var(--rag-radius);
    }
    table {
      width: 100%;
      border-collapse: collapse;
      font-size: 0.85rem;
    }
    th {
      position: sticky;
      top: 0;
      background: var(--rag-paper);
      text-align: left;
      font-weight: 600;
      letter-spacing: 0.06em;
      text-transform: uppercase;
      font-size: 0.7rem;
      padding: 0.45rem 0.7rem;
      border-bottom: 1px solid var(--rag-line);
    }
    td {
      padding: 0.4rem 0.7rem;
      border-bottom: 1px solid var(--rag-line);
      vertical-align: top;
    }
    tr:last-child td {
      border-bottom: 0;
    }
    .num {
      font-family: var(--rag-mono-font);
      width: 4rem;
    }
    .id {
      font-family: var(--rag-mono-font);
      width: 5rem;
    }
  `,
  template: `
    <h2 mat-dialog-title>Import XLSX — Soalan & Jawapan</h2>
    @if (uploading()) {
      <mat-progress-bar mode="indeterminate" />
    }
    <mat-dialog-content>
      <div class="body">
        <p class="hint">
          Baris pertama ialah tajuk lajur: <span class="rag-mono">soalan</span>,
          <span class="rag-mono">jawapan</span>, dan pilihan
          <span class="rag-mono">jabatan</span>, <span class="rag-mono">dokumen_sumber</span>,
          <span class="rag-mono">rujukan</span>. Soalan yang sama dalam jabatan yang sama akan
          dikemas kini, bukan diduplikasi.
        </p>

        @if (headerError(); as message) {
          <div class="error prominent">
            <strong>Tajuk lajur tidak diterima / Header rejected</strong>
            {{ message }}
          </div>
        }
        @if (error(); as message) {
          <div class="error">{{ message }}</div>
        }

        <div class="file-row">
          <input
            type="file"
            accept=".xlsx"
            hidden
            #fileInput
            (change)="pick(fileInput.files)"
          />
          <button mat-stroked-button type="button" (click)="fileInput.click()">
            <mat-icon>attach_file</mat-icon>
            Pilih fail / Choose file
          </button>
          @if (file(); as chosen) {
            <span class="file-name">{{ chosen.name }}</span>
          } @else {
            <span class="file-none">Belum ada fail dipilih / No file chosen</span>
          }
          <button mat-button type="button" [disabled]="downloading()" (click)="template()">
            <mat-icon>download</mat-icon>
            Muat turun templat / Download template
          </button>
        </div>

        <div class="options">
          <mat-form-field appearance="outline" subscriptSizing="dynamic">
            <mat-label>Jabatan lalai / Default department</mat-label>
            <mat-select name="deptId" [(ngModel)]="deptId">
              <mat-option [value]="null">Ikut lajur jabatan / From the sheet</mat-option>
              @for (dept of data.departments; track dept.id) {
                <mat-option [value]="dept.id">{{ dept.code }} — {{ dept.name }}</mat-option>
              }
            </mat-select>
          </mat-form-field>
          <mat-checkbox name="inEval" [(ngModel)]="inEval">
            Masukkan dalam set penilaian / Include in the eval set
          </mat-checkbox>
        </div>

        @if (report(); as result) {
          <div class="summary">
            <div>
              <span class="rag-eyebrow">Dicipta</span>
              <span class="n">{{ result.created }}</span>
            </div>
            <div>
              <span class="rag-eyebrow">Dikemas kini</span>
              <span class="n">{{ result.updated }}</span>
            </div>
            <div>
              <span class="rag-eyebrow">Dilangkau</span>
              <span class="n">{{ result.skipped }}</span>
            </div>
            <div>
              <span class="rag-eyebrow">Ralat</span>
              <span class="n">{{ result.errors }}</span>
            </div>
          </div>
          @if (result.rows.length) {
            <div class="rows">
              <table>
                <thead>
                  <tr>
                    <th class="num">Baris</th>
                    <th>Status</th>
                    <th>Mesej</th>
                    <th class="id">ID</th>
                  </tr>
                </thead>
                <tbody>
                  @for (row of result.rows; track row.row) {
                    <tr>
                      <td class="num">{{ row.row }}</td>
                      <td>
                        <span class="rag-pill {{ rowStatus[row.status].modifier }}">
                          {{ rowStatus[row.status].label }}
                        </span>
                      </td>
                      <td>{{ row.message || '—' }}</td>
                      <td class="id">{{ row.curated_id ?? '—' }}</td>
                    </tr>
                  }
                </tbody>
              </table>
            </div>
          } @else {
            <div class="rag-empty">
              <p>Tiada baris diproses / No rows processed.</p>
            </div>
          }
        }
      </div>
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      <button mat-button type="button" (click)="close()">Tutup / Close</button>
      <button
        mat-flat-button
        type="button"
        [disabled]="uploading() || file() === null"
        (click)="submit()"
      >
        <mat-icon>upload_file</mat-icon>
        Import
      </button>
    </mat-dialog-actions>
  `,
})
export class QaImportDialog {
  readonly data = inject<QaImportDialogData>(MAT_DIALOG_DATA);
  private readonly ref = inject<MatDialogRef<QaImportDialog, ImportReport>>(MatDialogRef);
  private readonly api = inject(ApiService);
  private readonly destroyRef = inject(DestroyRef);

  readonly rowStatus = ROW_STATUS;

  readonly file = signal<File | null>(null);
  readonly uploading = signal(false);
  readonly downloading = signal(false);
  readonly report = signal<ImportReport | null>(null);
  readonly error = signal<string | null>(null);
  readonly headerError = signal<string | null>(null);

  deptId: number | null = null;
  inEval = true;

  pick(files: FileList | null): void {
    const chosen = files?.item(0) ?? null;
    this.error.set(null);
    this.headerError.set(null);
    if (chosen && !chosen.name.toLowerCase().endsWith('.xlsx')) {
      this.file.set(null);
      this.error.set('Hanya fail .xlsx diterima / Only .xlsx files are accepted');
      return;
    }
    this.file.set(chosen);
  }

  template(): void {
    this.downloading.set(true);
    this.api
      .curatedTemplate()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (blob) => {
          this.downloading.set(false);
          saveBlob(blob, 'templat-soalan-jawapan.xlsx');
        },
        error: (err: unknown) => {
          this.downloading.set(false);
          this.error.set(detailOf(err, 'Gagal memuat turun templat / Could not fetch the template'));
        },
      });
  }

  submit(): void {
    const chosen = this.file();
    if (chosen === null || this.uploading()) return;

    const form = new FormData();
    form.append('file', chosen, chosen.name);
    if (this.deptId !== null) form.append('dept_id', String(this.deptId));
    form.append('in_eval', String(this.inEval));

    this.uploading.set(true);
    this.error.set(null);
    this.headerError.set(null);
    this.api
      .importCurated(form)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (result) => {
          this.uploading.set(false);
          this.report.set(result);
        },
        error: (err: unknown) => {
          this.uploading.set(false);
          const message = detailOf(err, 'Import gagal / The import failed');
          if (err instanceof HttpErrorResponse && err.status === 400) {
            this.headerError.set(message);
            return;
          }
          this.error.set(message);
        },
      });
  }

  close(): void {
    this.ref.close(this.report() ?? undefined);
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
