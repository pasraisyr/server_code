import { HttpErrorResponse } from '@angular/common/http';
import { Component, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';
import { Observable } from 'rxjs';

import { ApiService } from '../../core/api.service';
import { Department, Role, User } from '../../core/models';

export interface UserDialogData {
  /** `null` creates, otherwise the row being edited. */
  user: User | null;
  departments: Department[];
}

const ROLES: ReadonlyArray<{ value: Role; label: string }> = [
  { value: 'viewer', label: 'Pembaca / Viewer' },
  { value: 'editor', label: 'Penyunting / Editor' },
  { value: 'admin', label: 'Pentadbir / Admin' },
];

/**
 * Create / edit form for a system account. The username is immutable once the row exists
 * because it is the login identity; the password field is required on create and means
 * "leave unchanged" when blank on edit.
 */
@Component({
  selector: 'app-user-dialog',
  imports: [
    ReactiveFormsModule,
    MatButtonModule,
    MatDialogModule,
    MatFormFieldModule,
    MatInputModule,
    MatProgressBarModule,
    MatSelectModule,
  ],
  styles: `
    .grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 0.25rem 1rem;
      min-width: 34rem;
    }
    .span-2 {
      grid-column: 1 / -1;
    }
    .form-error {
      grid-column: 1 / -1;
      margin: 0 0 0.75rem;
      padding: 0.6rem 0.75rem;
      border: 1px solid var(--rag-bad);
      border-left-width: 3px;
      border-radius: var(--rag-radius);
      color: var(--rag-bad);
      font-size: 0.86rem;
    }
    @media (max-width: 640px) {
      .grid {
        grid-template-columns: minmax(0, 1fr);
        min-width: 0;
      }
    }
  `,
  template: `
    <h2 mat-dialog-title>
      {{ editing ? 'Sunting pengguna / Edit user' : 'Tambah pengguna / Add user' }}
    </h2>
    @if (saving()) {
      <mat-progress-bar mode="indeterminate" />
    }
    <mat-dialog-content>
      <form class="grid" [formGroup]="form" (ngSubmit)="save()">
        @if (error()) {
          <p class="form-error">{{ error() }}</p>
        }

        <mat-form-field appearance="outline">
          <mat-label>Nama pengguna / Username</mat-label>
          <input matInput formControlName="username" autocomplete="off" />
          @if (editing) {
            <mat-hint>Tidak boleh diubah / Cannot be changed</mat-hint>
          }
          @if (form.controls.username.hasError('taken')) {
            <mat-error>Nama pengguna sudah digunakan / Username already taken</mat-error>
          } @else if (form.controls.username.hasError('required')) {
            <mat-error>Wajib / Required</mat-error>
          } @else if (form.controls.username.hasError('minlength')) {
            <mat-error>Sekurang-kurangnya 3 aksara / At least 3 characters</mat-error>
          }
        </mat-form-field>

        <mat-form-field appearance="outline">
          <mat-label>Nama penuh / Full name</mat-label>
          <input matInput formControlName="full_name" />
          @if (form.controls.full_name.hasError('required')) {
            <mat-error>Wajib / Required</mat-error>
          }
        </mat-form-field>

        <mat-form-field appearance="outline">
          <mat-label>E-mel / Email</mat-label>
          <input matInput formControlName="email" type="email" autocomplete="off" />
          @if (form.controls.email.hasError('email')) {
            <mat-error>E-mel tidak sah / Invalid email</mat-error>
          }
        </mat-form-field>

        <mat-form-field appearance="outline">
          <mat-label>Kata laluan / Password</mat-label>
          <input matInput formControlName="password" type="password" autocomplete="new-password" />
          @if (editing) {
            <mat-hint>Biar kosong untuk kekalkan / Leave blank to keep</mat-hint>
          } @else {
            <mat-hint>Minimum 8 aksara / At least 8 characters</mat-hint>
          }
          @if (form.controls.password.hasError('required')) {
            <mat-error>Wajib / Required</mat-error>
          } @else if (form.controls.password.hasError('minlength')) {
            <mat-error>Minimum 8 aksara / At least 8 characters</mat-error>
          }
        </mat-form-field>

        <mat-form-field appearance="outline">
          <mat-label>Peranan / Role</mat-label>
          <mat-select formControlName="role">
            @for (role of roles; track role.value) {
              <mat-option [value]="role.value">{{ role.label }}</mat-option>
            }
          </mat-select>
        </mat-form-field>

        <mat-form-field appearance="outline">
          <mat-label>Jabatan / Departments</mat-label>
          <mat-select formControlName="dept_ids" multiple>
            @for (dept of data.departments; track dept.id) {
              <mat-option [value]="dept.id">{{ dept.code }} — {{ dept.name }}</mat-option>
            }
          </mat-select>
          <mat-hint>Skop dokumen dan soalan / Scopes documents and questions</mat-hint>
        </mat-form-field>
      </form>
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      <button mat-button type="button" [disabled]="saving()" (click)="cancel()">
        Batal / Cancel
      </button>
      <button mat-flat-button type="button" [disabled]="saving()" (click)="save()">
        Simpan / Save
      </button>
    </mat-dialog-actions>
  `,
})
export class UserDialog {
  readonly data = inject<UserDialogData>(MAT_DIALOG_DATA);
  private readonly ref = inject<MatDialogRef<UserDialog, User>>(MatDialogRef);
  private readonly api = inject(ApiService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly fb = inject(FormBuilder);

  readonly roles = ROLES;
  readonly editing = this.data.user !== null;
  readonly saving = signal(false);
  readonly error = signal<string | null>(null);

  readonly form = this.fb.nonNullable.group({
    username: ['', [Validators.required, Validators.minLength(3)]],
    full_name: ['', Validators.required],
    email: ['', Validators.email],
    password: ['', [Validators.required, Validators.minLength(8)]],
    role: ['viewer' as Role, Validators.required],
    dept_ids: [[] as number[]],
  });

  constructor() {
    const user = this.data.user;
    if (user) {
      this.form.patchValue({
        username: user.username,
        full_name: user.full_name,
        email: user.email ?? '',
        role: user.role,
        dept_ids: [...user.dept_ids],
      });
      this.form.controls.username.disable();
      this.form.controls.password.setValidators([Validators.minLength(8)]);
      this.form.controls.password.updateValueAndValidity();
    }
  }

  save(): void {
    this.form.markAllAsTouched();
    if (this.form.invalid) return;
    const value = this.form.getRawValue();
    const email = value.email.trim() === '' ? null : value.email.trim();
    const password = value.password.trim();
    const existing = this.data.user;

    const request: Observable<User> = existing
      ? this.api.updateUser(existing.id, {
          full_name: value.full_name.trim(),
          email,
          role: value.role,
          dept_ids: value.dept_ids,
          ...(password === '' ? {} : { password }),
        })
      : this.api.createUser({
          username: value.username.trim(),
          full_name: value.full_name.trim(),
          email,
          password,
          role: value.role,
          dept_ids: value.dept_ids,
        });

    this.saving.set(true);
    this.error.set(null);
    request.pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: (user) => {
        this.saving.set(false);
        this.ref.close(user);
      },
      error: (err: unknown) => {
        this.saving.set(false);
        if (err instanceof HttpErrorResponse && err.status === 409) {
          this.form.controls.username.setErrors({ taken: true });
        }
        this.error.set(detailOf(err, 'Gagal menyimpan pengguna / Could not save the user'));
      },
    });
  }

  cancel(): void {
    this.ref.close();
  }
}

/** Pulls FastAPI's `{detail: …}` out of an error response. */
function detailOf(err: unknown, fallback: string): string {
  if (err instanceof HttpErrorResponse) {
    const body = err.error as { detail?: unknown } | null;
    const detail = body?.detail;
    if (typeof detail === 'string' && detail !== '') return detail;
    if (err.message !== '') return `${fallback} (HTTP ${err.status})`;
  }
  return fallback;
}
