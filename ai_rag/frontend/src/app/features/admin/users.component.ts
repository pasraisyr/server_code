import { HttpErrorResponse } from '@angular/common/http';
import { DatePipe } from '@angular/common';
import { Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSnackBar } from '@angular/material/snack-bar';
import { MatTableModule } from '@angular/material/table';
import { MatTooltipModule } from '@angular/material/tooltip';
import { forkJoin } from 'rxjs';

import { ApiService } from '../../core/api.service';
import { Department, Role, User } from '../../core/models';
import { ConfirmData, ConfirmDialog, ConfirmResult } from '../../shared/confirm.dialog';
import { UserDialog, UserDialogData } from './user.dialog';

const ROLE_LABEL: Record<Role, string> = {
  viewer: 'Pembaca',
  editor: 'Penyunting',
  admin: 'Pentadbir',
};

interface UserRow extends User {
  roleLabel: string;
  deptCodes: string[];
}

/**
 * `/admin/users` — the account register. Admin only (guarded by the route), so every
 * control here assumes admin rights; the only server rule the UI has to explain is the
 * refusal to deactivate the last active admin, which arrives as a 409.
 */
@Component({
  selector: 'app-users',
  imports: [
    DatePipe,
    MatButtonModule,
    MatIconModule,
    MatProgressBarModule,
    MatTableModule,
    MatTooltipModule,
  ],
  styles: `
    .table-wrap {
      overflow-x: auto;
    }
    table {
      width: 100%;
      background: transparent;
    }
    .col-actions {
      width: 6.5rem;
      text-align: right;
    }
    .cell-name {
      font-family: var(--rag-display-font);
      font-size: 1rem;
    }
    .cell-sub {
      color: var(--rag-ink-soft);
      font-size: 0.8rem;
    }
    .dept-codes {
      display: flex;
      flex-wrap: wrap;
      gap: 0.3rem;
    }
    .dept-chip {
      font-family: var(--rag-mono-font);
      font-size: 0.72rem;
      letter-spacing: 0.04em;
      padding: 0.12rem 0.42rem;
      border: 1px solid var(--rag-line);
      border-radius: var(--rag-radius);
      background: var(--rag-accent-soft);
      color: var(--rag-accent);
    }
    .none {
      color: var(--rag-ink-soft);
      font-size: 0.8rem;
    }
    .notice {
      margin: 0 0 1rem;
      padding: 0.7rem 0.9rem;
      border: 1px solid var(--rag-bad);
      border-left-width: 3px;
      border-radius: var(--rag-radius);
      color: var(--rag-bad);
      display: flex;
      align-items: flex-start;
      gap: 0.75rem;
    }
    .notice p {
      margin: 0;
      flex: 1;
    }
    .count {
      color: var(--rag-ink-soft);
      font-family: var(--rag-mono-font);
      font-size: 0.78rem;
    }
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
  `,
  template: `
    <section class="rag-page">
      <div class="head-row">
        <div>
          <p class="rag-eyebrow">Pentadbiran</p>
          <h1>Pengguna / Users</h1>
        </div>
        <div class="rag-toolbar-row">
          <span class="count">{{ rows().length }} akaun</span>
          <button mat-stroked-button (click)="reload()">
            <mat-icon>refresh</mat-icon>
            Muat semula / Refresh
          </button>
          <button mat-flat-button (click)="create()">
            <mat-icon>person_add</mat-icon>
            Tambah pengguna / Add user
          </button>
        </div>
      </div>

      @if (blocked(); as message) {
        <div class="notice">
          <mat-icon>report</mat-icon>
          <p>{{ message }}</p>
          <button mat-button (click)="blocked.set(null)">Tutup / Dismiss</button>
        </div>
      }

      <div class="rag-card">
        @if (loading()) {
          <mat-progress-bar mode="indeterminate" />
        }
        @if (error(); as message) {
          <div class="rag-empty">
            <p>{{ message }}</p>
            <button mat-stroked-button (click)="reload()">Cuba lagi / Retry</button>
          </div>
        } @else if (!loading() && rows().length === 0) {
          <div class="rag-empty">
            <p>Belum ada akaun selain anda / No accounts yet besides yours.</p>
            <button mat-flat-button (click)="create()">Tambah pengguna / Add user</button>
          </div>
        } @else {
          <div class="table-wrap">
            <table mat-table [dataSource]="rows()">
              <ng-container matColumnDef="username">
                <th mat-header-cell *matHeaderCellDef>Nama pengguna</th>
                <td mat-cell *matCellDef="let row">
                  <span class="rag-mono">{{ row.username }}</span>
                </td>
              </ng-container>

              <ng-container matColumnDef="full_name">
                <th mat-header-cell *matHeaderCellDef>Nama penuh</th>
                <td mat-cell *matCellDef="let row">
                  <div class="cell-name">{{ row.full_name }}</div>
                </td>
              </ng-container>

              <ng-container matColumnDef="email">
                <th mat-header-cell *matHeaderCellDef>E-mel</th>
                <td mat-cell *matCellDef="let row">
                  @if (row.email) {
                    <span class="cell-sub">{{ row.email }}</span>
                  } @else {
                    <span class="none">—</span>
                  }
                </td>
              </ng-container>

              <ng-container matColumnDef="role">
                <th mat-header-cell *matHeaderCellDef>Peranan</th>
                <td mat-cell *matCellDef="let row">
                  <span class="rag-pill" [class.is-ok]="row.role === 'admin'">
                    {{ row.roleLabel }}
                  </span>
                </td>
              </ng-container>

              <ng-container matColumnDef="depts">
                <th mat-header-cell *matHeaderCellDef>Jabatan</th>
                <td mat-cell *matCellDef="let row">
                  @if (row.deptCodes.length) {
                    <div class="dept-codes">
                      @for (code of row.deptCodes; track code) {
                        <span class="dept-chip">{{ code }}</span>
                      }
                    </div>
                  } @else {
                    <span class="none">Tiada / None</span>
                  }
                </td>
              </ng-container>

              <ng-container matColumnDef="is_active">
                <th mat-header-cell *matHeaderCellDef>Status</th>
                <td mat-cell *matCellDef="let row">
                  <span class="rag-pill" [class.is-ok]="row.is_active" [class.is-warn]="!row.is_active">
                    {{ row.is_active ? 'Aktif' : 'Nyahaktif' }}
                  </span>
                </td>
              </ng-container>

              <ng-container matColumnDef="last_login_at">
                <th mat-header-cell *matHeaderCellDef>Masuk terakhir</th>
                <td mat-cell *matCellDef="let row">
                  @if (row.last_login_at) {
                    <span class="cell-sub rag-mono">
                      {{ row.last_login_at | date: 'dd MMM yyyy, HH:mm' }}
                    </span>
                  } @else {
                    <span class="none">Belum pernah / Never</span>
                  }
                </td>
              </ng-container>

              <ng-container matColumnDef="actions">
                <th mat-header-cell *matHeaderCellDef class="col-actions">Tindakan</th>
                <td mat-cell *matCellDef="let row" class="col-actions">
                  <button
                    mat-icon-button
                    matTooltip="Sunting / Edit"
                    [disabled]="busyId() === row.id"
                    (click)="edit(row)"
                  >
                    <mat-icon>edit</mat-icon>
                  </button>
                  @if (row.is_active) {
                    <button
                      mat-icon-button
                      matTooltip="Nyahaktif / Deactivate"
                      [disabled]="busyId() === row.id"
                      (click)="deactivate(row)"
                    >
                      <mat-icon>person_off</mat-icon>
                    </button>
                  } @else {
                    <button
                      mat-icon-button
                      matTooltip="Aktifkan semula / Reactivate"
                      [disabled]="busyId() === row.id"
                      (click)="reactivate(row)"
                    >
                      <mat-icon>person_check</mat-icon>
                    </button>
                  }
                </td>
              </ng-container>

              <tr mat-header-row *matHeaderRowDef="columns"></tr>
              <tr mat-row *matRowDef="let row; columns: columns"></tr>
            </table>
          </div>
        }
      </div>
    </section>
  `,
})
export class UsersComponent {
  private readonly api = inject(ApiService);
  private readonly dialog = inject(MatDialog);
  private readonly snack = inject(MatSnackBar);
  private readonly destroyRef = inject(DestroyRef);

  readonly columns = [
    'username',
    'full_name',
    'email',
    'role',
    'depts',
    'is_active',
    'last_login_at',
    'actions',
  ];

  readonly users = signal<User[]>([]);
  readonly departments = signal<Department[]>([]);
  readonly loading = signal(true);
  readonly error = signal<string | null>(null);
  readonly busyId = signal<number | null>(null);
  /** Server refusals that must stay on screen, e.g. the last-active-admin 409. */
  readonly blocked = signal<string | null>(null);

  /** Table rows carry their resolved labels so the template does no lookups. */
  readonly rows = computed<UserRow[]>(() => {
    const codes = new Map<number, string>();
    for (const dept of this.departments()) codes.set(dept.id, dept.code);
    return this.users().map((user) => ({
      ...user,
      roleLabel: ROLE_LABEL[user.role],
      deptCodes: user.dept_ids.map((id) => codes.get(id) ?? `#${id}`),
    }));
  });

  constructor() {
    this.reload();
  }

  reload(): void {
    this.loading.set(true);
    this.error.set(null);
    forkJoin({ users: this.api.users(), departments: this.api.departments() })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (result) => {
          this.users.set(result.users);
          this.departments.set(result.departments);
          this.loading.set(false);
        },
        error: (err: unknown) => {
          this.loading.set(false);
          this.error.set(detailOf(err, 'Gagal memuatkan pengguna / Could not load users'));
        },
      });
  }

  create(): void {
    this.open({ user: null, departments: this.departments() }, 'Pengguna ditambah / User created');
  }

  edit(user: User): void {
    this.open({ user, departments: this.departments() }, 'Pengguna dikemas kini / User updated');
  }

  private open(data: UserDialogData, success: string): void {
    this.dialog
      .open<UserDialog, UserDialogData, User>(UserDialog, { data, width: '44rem' })
      .afterClosed()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((saved) => {
        if (!saved) return;
        this.snack.open(success, 'Tutup', { duration: 4000 });
        this.reload();
      });
  }

  deactivate(user: User): void {
    const data: ConfirmData = {
      title: 'Nyahaktif pengguna / Deactivate user',
      message:
        `${user.full_name} (${user.username}) tidak akan dapat masuk lagi. ` +
        'Rekod soalan dan penilaian kekal. / They will no longer be able to sign in; ' +
        'their queries and ratings are kept.',
      confirmLabel: 'Nyahaktif / Deactivate',
      destructive: true,
    };
    this.dialog
      .open<ConfirmDialog, ConfirmData, ConfirmResult>(ConfirmDialog, { data })
      .afterClosed()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((result) => {
        if (!result?.confirmed) return;
        this.setActive(user, false, 'Pengguna dinyahaktifkan / User deactivated');
      });
  }

  reactivate(user: User): void {
    this.setActive(user, true, 'Pengguna diaktifkan / User reactivated');
  }

  private setActive(user: User, isActive: boolean, success: string): void {
    this.busyId.set(user.id);
    this.blocked.set(null);
    this.api
      .updateUser(user.id, { is_active: isActive })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (updated) => {
          this.busyId.set(null);
          this.users.update((rows) => rows.map((row) => (row.id === updated.id ? updated : row)));
          this.snack.open(success, 'Tutup', { duration: 4000 });
        },
        error: (err: unknown) => {
          this.busyId.set(null);
          const message = detailOf(err, 'Gagal mengemas kini pengguna / Could not update the user');
          if (err instanceof HttpErrorResponse && err.status === 409) {
            this.blocked.set(`${user.username}: ${message}`);
          }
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
