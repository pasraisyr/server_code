import { HttpErrorResponse } from '@angular/common/http';
import { Component, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSlideToggle, MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatSnackBar } from '@angular/material/snack-bar';
import { MatTableModule } from '@angular/material/table';
import { MatTooltipModule } from '@angular/material/tooltip';

import { ApiService } from '../../core/api.service';
import { Department } from '../../core/models';
import { ConfirmData, ConfirmDialog, ConfirmResult } from '../../shared/confirm.dialog';

/**
 * `/admin/departments` — the scoping table every other feature depends on: a document, a
 * user and a curated answer all belong to a department, so codes are created here and
 * never deleted, only deactivated.
 */
@Component({
  selector: 'app-departments',
  imports: [
    FormsModule,
    MatButtonModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
    MatProgressBarModule,
    MatSlideToggleModule,
    MatTableModule,
    MatTooltipModule,
  ],
  styles: `
    .head-row {
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      gap: 1rem;
      flex-wrap: wrap;
      margin-bottom: 1.25rem;
    }
    h1 {
      font-family: var(--rag-display-font);
      font-size: 1.6rem;
      font-weight: 600;
      margin: 0.2rem 0 0;
    }
    .lede {
      color: var(--rag-ink-soft);
      margin: 0.35rem 0 0;
      max-width: 46ch;
      font-size: 0.88rem;
    }
    .table-wrap {
      overflow-x: auto;
    }
    table {
      width: 100%;
      background: transparent;
    }
    .col-num {
      width: 8rem;
      text-align: right;
    }
    .col-actions {
      width: 6rem;
      text-align: right;
    }
    .col-toggle {
      width: 7rem;
    }
    .code {
      font-family: var(--rag-mono-font);
      letter-spacing: 0.04em;
      text-transform: uppercase;
    }
    .name {
      font-family: var(--rag-display-font);
      font-size: 1rem;
    }
    .num {
      font-family: var(--rag-mono-font);
      font-size: 0.86rem;
      text-align: right;
      display: block;
    }
    .inline-edit {
      display: flex;
      align-items: center;
      gap: 0.4rem;
    }
    .inline-edit mat-form-field {
      flex: 1;
      min-width: 12rem;
    }
    .create-row td {
      vertical-align: top;
      padding-top: 0.9rem;
      padding-bottom: 0.4rem;
      border-top: 1px solid var(--rag-line);
    }
    .create-error {
      margin: 0.1rem 0 0.6rem;
      color: var(--rag-bad);
      font-size: 0.82rem;
    }
    .create-label {
      display: block;
      margin-bottom: 0.35rem;
    }
    .inactive td {
      opacity: 0.62;
    }
  `,
  template: `
    <section class="rag-page">
      <div class="head-row">
        <div>
          <p class="rag-eyebrow">Pentadbiran</p>
          <h1>Jabatan / Departments</h1>
          <p class="lede">
            Kod jabatan mengehadkan dokumen, pengguna dan jawapan disahkan. Jabatan tidak
            dipadam — hanya dinyahaktifkan.
          </p>
        </div>
        <button mat-stroked-button (click)="reload()">
          <mat-icon>refresh</mat-icon>
          Muat semula / Refresh
        </button>
      </div>

      <div class="rag-card">
        @if (loading()) {
          <mat-progress-bar mode="indeterminate" />
        }
        @if (error(); as message) {
          <div class="rag-empty">
            <p>{{ message }}</p>
            <button mat-stroked-button (click)="reload()">Cuba lagi / Retry</button>
          </div>
        } @else {
          <div class="table-wrap">
            <table mat-table [dataSource]="departments()">
              <ng-container matColumnDef="code">
                <th mat-header-cell *matHeaderCellDef>Kod</th>
                <td mat-cell *matCellDef="let row">
                  <span class="code">{{ row.code }}</span>
                </td>
                <td mat-footer-cell *matFooterCellDef>
                  <span class="rag-eyebrow create-label">Jabatan baharu</span>
                  <mat-form-field appearance="outline" subscriptSizing="dynamic">
                    <mat-label>Kod</mat-label>
                    <input
                      matInput
                      name="newCode"
                      [(ngModel)]="newCode"
                      maxlength="16"
                      autocomplete="off"
                      (keyup.enter)="create()"
                    />
                  </mat-form-field>
                </td>
              </ng-container>

              <ng-container matColumnDef="name">
                <th mat-header-cell *matHeaderCellDef>Nama</th>
                <td mat-cell *matCellDef="let row">
                  @if (editingId() === row.id) {
                    <div class="inline-edit">
                      <mat-form-field appearance="outline" subscriptSizing="dynamic">
                        <input
                          matInput
                          name="editName"
                          [(ngModel)]="editName"
                          (keyup.enter)="saveName(row)"
                          (keyup.escape)="cancelEdit()"
                        />
                      </mat-form-field>
                      <button
                        mat-icon-button
                        matTooltip="Simpan / Save"
                        [disabled]="busyId() === row.id"
                        (click)="saveName(row)"
                      >
                        <mat-icon>check</mat-icon>
                      </button>
                      <button mat-icon-button matTooltip="Batal / Cancel" (click)="cancelEdit()">
                        <mat-icon>close</mat-icon>
                      </button>
                    </div>
                  } @else {
                    <span class="name">{{ row.name }}</span>
                  }
                </td>
                <td mat-footer-cell *matFooterCellDef>
                  <span class="rag-eyebrow create-label">&nbsp;</span>
                  <mat-form-field appearance="outline" subscriptSizing="dynamic">
                    <mat-label>Nama</mat-label>
                    <input
                      matInput
                      name="newName"
                      [(ngModel)]="newName"
                      autocomplete="off"
                      (keyup.enter)="create()"
                    />
                  </mat-form-field>
                  @if (createError(); as message) {
                    <p class="create-error">{{ message }}</p>
                  }
                </td>
              </ng-container>

              <ng-container matColumnDef="document_count">
                <th mat-header-cell *matHeaderCellDef class="col-num">Dokumen</th>
                <td mat-cell *matCellDef="let row" class="col-num">
                  <span class="num">{{ row.document_count ?? 0 }}</span>
                </td>
                <td mat-footer-cell *matFooterCellDef class="col-num"></td>
              </ng-container>

              <ng-container matColumnDef="user_count">
                <th mat-header-cell *matHeaderCellDef class="col-num">Pengguna</th>
                <td mat-cell *matCellDef="let row" class="col-num">
                  <span class="num">{{ row.user_count ?? 0 }}</span>
                </td>
                <td mat-footer-cell *matFooterCellDef class="col-num"></td>
              </ng-container>

              <ng-container matColumnDef="is_active">
                <th mat-header-cell *matHeaderCellDef class="col-toggle">Aktif</th>
                <td mat-cell *matCellDef="let row" class="col-toggle">
                  <mat-slide-toggle
                    #toggle="matSlideToggle"
                    [checked]="row.is_active"
                    [disabled]="busyId() === row.id"
                    (change)="toggleActive(row, toggle)"
                  >
                    <span class="rag-pill" [class.is-ok]="row.is_active" [class.is-warn]="!row.is_active">
                      {{ row.is_active ? 'Aktif' : 'Nyahaktif' }}
                    </span>
                  </mat-slide-toggle>
                </td>
                <td mat-footer-cell *matFooterCellDef class="col-toggle"></td>
              </ng-container>

              <ng-container matColumnDef="actions">
                <th mat-header-cell *matHeaderCellDef class="col-actions">Tindakan</th>
                <td mat-cell *matCellDef="let row" class="col-actions">
                  <button
                    mat-icon-button
                    matTooltip="Namakan semula / Rename"
                    [disabled]="editingId() === row.id || busyId() === row.id"
                    (click)="startEdit(row)"
                  >
                    <mat-icon>edit</mat-icon>
                  </button>
                </td>
                <td mat-footer-cell *matFooterCellDef class="col-actions">
                  <span class="rag-eyebrow create-label">&nbsp;</span>
                  <button
                    mat-flat-button
                    [disabled]="creating() || newCode.trim() === '' || newName.trim() === ''"
                    (click)="create()"
                  >
                    <mat-icon>add</mat-icon>
                    Tambah
                  </button>
                </td>
              </ng-container>

              <tr mat-header-row *matHeaderRowDef="columns"></tr>
              <tr
                mat-row
                *matRowDef="let row; columns: columns"
                [class.inactive]="!row.is_active"
              ></tr>
              <tr mat-footer-row *matFooterRowDef="columns" class="create-row"></tr>
            </table>
          </div>
          @if (!loading() && departments().length === 0) {
            <div class="rag-empty">
              <p>Belum ada jabatan / No departments yet — tambah yang pertama di bawah.</p>
            </div>
          }
        }
      </div>
    </section>
  `,
})
export class DepartmentsComponent {
  private readonly api = inject(ApiService);
  private readonly dialog = inject(MatDialog);
  private readonly snack = inject(MatSnackBar);
  private readonly destroyRef = inject(DestroyRef);

  readonly columns = ['code', 'name', 'document_count', 'user_count', 'is_active', 'actions'];

  readonly departments = signal<Department[]>([]);
  readonly loading = signal(true);
  readonly error = signal<string | null>(null);
  readonly createError = signal<string | null>(null);
  readonly creating = signal(false);
  readonly busyId = signal<number | null>(null);
  readonly editingId = signal<number | null>(null);

  newCode = '';
  newName = '';
  editName = '';

  constructor() {
    this.reload();
  }

  reload(): void {
    this.loading.set(true);
    this.error.set(null);
    this.api
      .departments()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (rows) => {
          this.departments.set(rows);
          this.loading.set(false);
        },
        error: (err: unknown) => {
          this.loading.set(false);
          this.error.set(detailOf(err, 'Gagal memuatkan jabatan / Could not load departments'));
        },
      });
  }

  create(): void {
    const code = this.newCode.trim().toUpperCase();
    const name = this.newName.trim();
    if (code === '' || name === '' || this.creating()) return;
    this.creating.set(true);
    this.createError.set(null);
    this.api
      .createDepartment({ code, name })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (created) => {
          this.creating.set(false);
          this.newCode = '';
          this.newName = '';
          this.departments.update((rows) => [...rows, created]);
          this.snack.open(`Jabatan ${created.code} ditambah / created`, 'Tutup', {
            duration: 4000,
          });
        },
        error: (err: unknown) => {
          this.creating.set(false);
          const message =
            err instanceof HttpErrorResponse && err.status === 409
              ? detailOf(err, `Kod ${code} sudah digunakan / Code already in use`)
              : detailOf(err, 'Gagal menambah jabatan / Could not create the department');
          this.createError.set(message);
          this.snack.open(message, 'Tutup', { duration: 6000 });
        },
      });
  }

  startEdit(dept: Department): void {
    this.editingId.set(dept.id);
    this.editName = dept.name;
  }

  cancelEdit(): void {
    this.editingId.set(null);
    this.editName = '';
  }

  saveName(dept: Department): void {
    const name = this.editName.trim();
    if (name === '' || name === dept.name) {
      this.cancelEdit();
      return;
    }
    this.patch(dept, { name }, 'Nama jabatan dikemas kini / Department renamed');
  }

  toggleActive(dept: Department, toggle: MatSlideToggle): void {
    if (dept.is_active) {
      const data: ConfirmData = {
        title: 'Nyahaktif jabatan / Deactivate department',
        message:
          `${dept.code} — ${dept.name} akan disembunyikan daripada penapis dan pilihan baharu. ` +
          'Dokumen dan jawapan yang ada kekal. / It disappears from filters and new pickers; ' +
          'existing documents and answers stay.',
        confirmLabel: 'Nyahaktif / Deactivate',
        destructive: true,
      };
      this.dialog
        .open<ConfirmDialog, ConfirmData, ConfirmResult>(ConfirmDialog, { data })
        .afterClosed()
        .pipe(takeUntilDestroyed(this.destroyRef))
        .subscribe((result) => {
          if (!result?.confirmed) {
            toggle.checked = dept.is_active;
            return;
          }
          this.patch(
            dept,
            { is_active: false },
            'Jabatan dinyahaktifkan / Department deactivated',
            toggle,
          );
        });
      return;
    }
    this.patch(dept, { is_active: true }, 'Jabatan diaktifkan / Department reactivated', toggle);
  }

  private patch(
    dept: Department,
    body: Partial<Department>,
    success: string,
    toggle?: MatSlideToggle,
  ): void {
    this.busyId.set(dept.id);
    this.api
      .updateDepartment(dept.id, body)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (updated) => {
          this.busyId.set(null);
          this.cancelEdit();
          this.departments.update((rows) =>
            rows.map((row) => (row.id === updated.id ? { ...row, ...updated } : row)),
          );
          this.snack.open(success, 'Tutup', { duration: 4000 });
        },
        error: (err: unknown) => {
          this.busyId.set(null);
          if (toggle) toggle.checked = dept.is_active;
          const message = detailOf(
            err,
            'Gagal mengemas kini jabatan / Could not update the department',
          );
          this.snack.open(message, 'Tutup', { duration: 6000 });
        },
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
