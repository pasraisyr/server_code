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
import { Department, DocumentRow } from '../../core/models';

export interface DocumentEditDialogData {
  doc: DocumentRow;
  departments: Department[];
}

@Component({
  selector: 'app-document-edit-dialog',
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
    form {
      min-width: min(30rem, 78vw);
    }
    .field {
      width: 100%;
      margin-top: 0.5rem;
    }
    .filename {
      margin: 0 0 0.75rem;
      font-family: var(--rag-mono-font);
      font-size: 0.76rem;
      color: var(--rag-ink-soft);
      overflow-wrap: anywhere;
    }
    .note {
      display: flex;
      align-items: flex-start;
      gap: 0.4rem;
      margin: 0.4rem 0 0;
      color: var(--rag-warm);
      font-size: 0.82rem;
      line-height: 1.45;
    }
    .note mat-icon,
    .err mat-icon {
      flex: none;
      font-size: 1.1rem;
      width: 1.1rem;
      height: 1.1rem;
    }
    .err {
      display: flex;
      align-items: flex-start;
      gap: 0.4rem;
      margin: 0.75rem 0 0;
      color: var(--rag-bad);
      font-size: 0.85rem;
    }
  `,
  template: `
    <h2 mat-dialog-title>Sunting dokumen / Edit document</h2>
    <mat-dialog-content>
      <form [formGroup]="form" (ngSubmit)="save()">
        <p class="filename">{{ doc.original_filename }}</p>

        <mat-form-field class="field" appearance="outline">
          <mat-label>Tajuk / Title</mat-label>
          <input matInput formControlName="title" maxlength="300" />
          @if (form.controls.title.hasError('required') && form.controls.title.touched) {
            <mat-error>Tajuk diperlukan / Title is required</mat-error>
          }
        </mat-form-field>

        <mat-form-field class="field" appearance="outline">
          <mat-label>Keterangan / Description</mat-label>
          <textarea matInput rows="3" formControlName="description"></textarea>
        </mat-form-field>

        <mat-form-field class="field" appearance="outline">
          <mat-label>Jabatan / Department</mat-label>
          <mat-select formControlName="dept_id">
            @for (d of departments(); track d.id) {
              <mat-option [value]="d.id">{{ d.code }} — {{ d.name }}</mat-option>
            }
          </mat-select>
        </mat-form-field>

        @if (deptChanged()) {
          <p class="note">
            <mat-icon aria-hidden="true">swap_horiz</mat-icon>
            <span>
              Menukar jabatan memindahkan {{ doc.chunk_count }} cebisan dokumen ini juga / Moving
              this document moves its {{ doc.chunk_count }} chunks too, so it will only be
              retrievable by that department.
            </span>
          </p>
        }

        @if (error(); as message) {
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
      <button mat-flat-button type="button" [disabled]="busy()" (click)="save()">
        Simpan / Save
      </button>
    </mat-dialog-actions>
  `,
})
export class DocumentEditDialog {
  private readonly api = inject(ApiService);
  private readonly auth = inject(AuthService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly ref = inject<MatDialogRef<DocumentEditDialog, DocumentRow>>(MatDialogRef);
  private readonly data = inject<DocumentEditDialogData>(MAT_DIALOG_DATA);

  readonly doc = this.data.doc;
  readonly busy = signal(false);
  readonly error = signal<string | null>(null);

  readonly departments = computed<Department[]>(() => {
    const allowed = this.auth.user()?.dept_ids ?? [];
    if (this.auth.isAdmin() || allowed.length === 0) return this.data.departments;
    // Keep the current department listed even if membership changed, so a save that only
    // touches the title does not silently move the document.
    return this.data.departments.filter((d) => allowed.includes(d.id) || d.id === this.doc.dept_id);
  });

  readonly form = new FormGroup({
    title: new FormControl(this.doc.title, {
      nonNullable: true,
      validators: [Validators.required],
    }),
    description: new FormControl(this.doc.description ?? '', { nonNullable: true }),
    dept_id: new FormControl(this.doc.dept_id, {
      nonNullable: true,
      validators: [Validators.required],
    }),
  });

  readonly deptChanged = signal(false);

  constructor() {
    this.form.controls.dept_id.valueChanges
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((deptId) => this.deptChanged.set(deptId !== this.doc.dept_id));
  }

  save(): void {
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      return;
    }
    const { title, description, dept_id } = this.form.getRawValue();
    const trimmed = description.trim();
    this.busy.set(true);
    this.error.set(null);
    this.api
      .updateDocument(this.doc.id, {
        title: title.trim(),
        description: trimmed.length ? trimmed : null,
        dept_id,
      })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (updated) => {
          this.busy.set(false);
          this.ref.close(updated);
        },
        error: (err: HttpErrorResponse) => {
          this.busy.set(false);
          this.error.set(editErrorMessage(err));
        },
      });
  }

  cancel(): void {
    this.ref.close();
  }
}

function editErrorMessage(err: HttpErrorResponse): string {
  const body: unknown = err.error;
  if (typeof body === 'string' && body.trim()) return body;
  if (body && typeof body === 'object' && 'detail' in body) {
    const detail: unknown = body.detail;
    if (typeof detail === 'string' && detail.trim()) return detail;
  }
  if (err.status === 403)
    return 'Tiada kebenaran untuk jabatan itu / Not allowed for that department.';
  if (err.status === 0) return 'Tiada sambungan ke pelayan / Cannot reach the server.';
  return `Simpan gagal / Save failed (${err.status}).`;
}
