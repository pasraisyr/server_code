import { BreakpointObserver } from '@angular/cdk/layout';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, DestroyRef, computed, effect, inject, signal } from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatMenuModule } from '@angular/material/menu';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSidenavModule } from '@angular/material/sidenav';
import { MatSnackBar } from '@angular/material/snack-bar';
import { MatToolbarModule } from '@angular/material/toolbar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { NavigationEnd, Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { filter, map } from 'rxjs';

import { ApiService } from './core/api.service';
import { AuthService } from './core/auth.service';
import { Role } from './core/models';

interface NavItem {
  readonly path: string;
  readonly label: string;
  readonly icon: string;
  /** Minimum role required; `null` means every signed-in user. */
  readonly minimum: Role | null;
}

interface HealthDot {
  readonly key: string;
  readonly state: string;
}

const NAV: readonly NavItem[] = [
  { path: '/ask', label: 'Tanya / Ask', icon: 'forum', minimum: null },
  { path: '/library', label: 'Perpustakaan / Library', icon: 'menu_book', minimum: null },
  {
    path: '/web-sources',
    label: 'Sumber Web / Web sources',
    icon: 'travel_explore',
    minimum: 'editor',
  },
  { path: '/admin/review', label: 'Semakan / Review', icon: 'fact_check', minimum: 'editor' },
  { path: '/admin/users', label: 'Pengguna / Users', icon: 'group', minimum: 'admin' },
  {
    path: '/admin/departments',
    label: 'Jabatan / Departments',
    icon: 'account_tree',
    minimum: 'admin',
  },
];

const ROLE_LABEL: Record<Role, string> = {
  viewer: 'Pembaca',
  editor: 'Penyunting',
  admin: 'Pentadbir',
};

const RAIL_BREAKPOINT = '(max-width: 899.98px)';

/** Tukar kata laluan / Change password. */
@Component({
  selector: 'app-change-password-dialog',
  imports: [
    ReactiveFormsModule,
    MatButtonModule,
    MatDialogModule,
    MatFormFieldModule,
    MatInputModule,
    MatProgressSpinnerModule,
  ],
  styles: `
    .hint {
      margin: 0 0 1rem;
      color: var(--rag-ink-soft);
      font-size: 0.86rem;
    }
    .fields {
      display: flex;
      flex-direction: column;
      min-width: min(24rem, 70vw);
    }
    .failure {
      margin: 0.2rem 0 0.6rem;
      padding: 0.5rem 0.7rem;
      border-left: 3px solid var(--rag-bad);
      background: color-mix(in srgb, var(--rag-bad) 7%, transparent);
      color: var(--rag-bad);
      font-size: 0.86rem;
    }
    .spin {
      display: inline-flex;
      margin-right: 0.45rem;
    }
  `,
  template: `
    <h2 mat-dialog-title>Tukar kata laluan / Change password</h2>
    <mat-dialog-content>
      <p class="hint">Kata laluan baharu perlu sekurang-kurangnya 8 aksara.</p>
      @if (failure(); as message) {
        <p class="failure">{{ message }}</p>
      }
      <form class="fields" [formGroup]="form" (ngSubmit)="submit()">
        <mat-form-field appearance="outline">
          <mat-label>Kata laluan semasa / Current password</mat-label>
          <input
            matInput
            type="password"
            formControlName="current"
            autocomplete="current-password"
          />
        </mat-form-field>
        <mat-form-field appearance="outline">
          <mat-label>Kata laluan baharu / New password</mat-label>
          <input matInput type="password" formControlName="next" autocomplete="new-password" />
          @if (form.controls.next.touched && form.controls.next.hasError('minlength')) {
            <mat-error>Sekurang-kurangnya 8 aksara / At least 8 characters</mat-error>
          }
        </mat-form-field>
        <mat-form-field appearance="outline">
          <mat-label>Ulang kata laluan baharu / Repeat new password</mat-label>
          <input matInput type="password" formControlName="confirm" autocomplete="new-password" />
          @if (mismatch()) {
            <mat-error>Kata laluan tidak sama / Passwords do not match</mat-error>
          }
        </mat-form-field>
        <button type="submit" hidden></button>
      </form>
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      <button matButton (click)="cancel()" [disabled]="busy()">Batal / Cancel</button>
      <button
        matButton="filled"
        (click)="submit()"
        [disabled]="busy() || form.invalid || mismatch()"
      >
        @if (busy()) {
          <span class="spin"><mat-spinner diameter="16" /></span>
        }
        Simpan / Save
      </button>
    </mat-dialog-actions>
  `,
})
export class ChangePasswordDialog {
  private readonly api = inject(ApiService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly ref = inject<MatDialogRef<ChangePasswordDialog, boolean>>(MatDialogRef);

  readonly form = inject(FormBuilder).nonNullable.group({
    current: ['', [Validators.required]],
    next: ['', [Validators.required, Validators.minLength(8)]],
    confirm: ['', [Validators.required]],
  });

  readonly busy = signal(false);
  readonly failure = signal<string | null>(null);

  private readonly value = toSignal(this.form.valueChanges, {
    initialValue: this.form.getRawValue(),
  });

  readonly mismatch = computed(() => {
    const value = this.value();
    const next = value.next ?? '';
    const confirm = value.confirm ?? '';
    return next.length > 0 && confirm.length > 0 && next !== confirm;
  });

  submit(): void {
    if (this.busy() || this.mismatch()) return;
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      return;
    }
    const { current, next } = this.form.getRawValue();
    this.busy.set(true);
    this.failure.set(null);
    this.api
      .changePassword(current, next)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => {
          this.busy.set(false);
          this.ref.close(true);
        },
        error: (error: unknown) => {
          this.busy.set(false);
          this.failure.set(describePasswordFailure(error));
        },
      });
  }

  cancel(): void {
    if (this.busy()) return;
    this.ref.close(false);
  }
}

function describePasswordFailure(error: unknown): string {
  if (!(error instanceof HttpErrorResponse)) {
    return 'Tukar kata laluan gagal / Could not change password';
  }
  if (error.status === 0) {
    return 'Pelayan tidak dapat dihubungi / Cannot reach the server';
  }
  if (error.status === 400) {
    const detail = (error.error as { detail?: unknown } | null)?.detail;
    if (typeof detail === 'string' && detail.length > 0) {
      return `Kata laluan tidak diterima / ${detail}`;
    }
    return 'Kata laluan semasa salah / Current password is wrong';
  }
  return 'Tukar kata laluan gagal / Could not change password';
}

@Component({
  selector: 'app-root',
  imports: [
    RouterOutlet,
    RouterLink,
    RouterLinkActive,
    MatButtonModule,
    MatDialogModule,
    MatIconModule,
    MatMenuModule,
    MatSidenavModule,
    MatToolbarModule,
    MatTooltipModule,
  ],
  styleUrl: './app.scss',
  templateUrl: './app.html',
})
export class App {
  private readonly api = inject(ApiService);
  private readonly auth = inject(AuthService);
  private readonly router = inject(Router);
  private readonly dialog = inject(MatDialog);
  private readonly snack = inject(MatSnackBar);
  private readonly destroyRef = inject(DestroyRef);

  readonly user = this.auth.user;

  private readonly url = toSignal(
    this.router.events.pipe(
      filter((event): event is NavigationEnd => event instanceof NavigationEnd),
      map((event) => event.urlAfterRedirects),
    ),
    { initialValue: this.router.url },
  );

  /** The sign-in screen carries its own composition, so the shell steps aside. */
  readonly chromeless = computed(() => this.url().split(/[?#]/)[0] === '/login');

  private readonly startsNarrow = window.matchMedia(RAIL_BREAKPOINT).matches;

  readonly narrow = toSignal(
    inject(BreakpointObserver)
      .observe(RAIL_BREAKPOINT)
      .pipe(map((state) => state.matches)),
    { initialValue: this.startsNarrow },
  );

  readonly railOpen = signal(!this.startsNarrow);

  readonly navItems = computed(() =>
    NAV.filter((item) => item.minimum === null || this.auth.hasRole(item.minimum)),
  );

  readonly rolePill = computed(() => {
    const role = this.auth.role();
    if (role === null) return { label: '—', cls: '' };
    return {
      label: ROLE_LABEL[role],
      cls: role === 'viewer' ? '' : 'is-elevated',
    };
  });

  private readonly health = signal<{ db: string; embed: string; llm: string } | null>(null);
  private readonly healthBusy = signal(false);
  private readonly healthFailed = signal(false);

  readonly healthDots = computed<HealthDot[]>(() => {
    const health = this.health();
    const busy = this.healthBusy();
    const failed = this.healthFailed();
    const probes: readonly [string, string | undefined][] = [
      ['db', health?.db],
      ['embed', health?.embed],
      ['llm', health?.llm],
    ];
    return probes.map(([key, raw]) => ({
      key,
      state: busy
        ? 'is-busy'
        : failed
          ? 'is-bad'
          : raw === undefined
            ? 'is-unknown'
            : raw === 'ok'
              ? 'is-ok'
              : 'is-bad',
    }));
  });

  readonly healthTooltip = computed(() => {
    if (this.healthBusy()) return 'Memeriksa status / Checking status';
    if (this.healthFailed()) return 'Status tidak dapat dibaca / Health check unreachable';
    const health = this.health();
    if (health === null) return 'Status belum dibaca / Status not read yet';
    return `db: ${health.db} · embed: ${health.embed} · llm: ${health.llm}`;
  });

  /** Guards the one automatic health probe; clicking the indicator always refetches. */
  private healthRequested = false;

  constructor() {
    // The rail is permanent on wide screens and an overlay drawer below 900px.
    effect(() => {
      const narrow = this.narrow();
      this.railOpen.set(!narrow);
    });
    // The sign-in screen has no indicator, so nothing is probed until the shell shows.
    effect(() => {
      if (this.chromeless() || this.healthRequested) return;
      this.healthRequested = true;
      this.loadHealth();
    });
  }

  loadHealth(): void {
    if (this.healthBusy()) return;
    this.healthBusy.set(true);
    this.api
      .health()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (health) => {
          this.health.set(health);
          this.healthFailed.set(false);
          this.healthBusy.set(false);
        },
        error: () => {
          this.health.set(null);
          this.healthFailed.set(true);
          this.healthBusy.set(false);
        },
      });
  }

  toggleRail(): void {
    this.railOpen.update((open) => !open);
  }

  onRailOpenedChange(open: boolean): void {
    this.railOpen.set(open);
  }

  onNavigate(): void {
    if (this.narrow()) this.railOpen.set(false);
  }

  changePassword(): void {
    this.dialog
      .open(ChangePasswordDialog, { autoFocus: 'first-tabbable', width: '30rem' })
      .afterClosed()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((changed) => {
        if (changed === true) {
          this.snack.open('Kata laluan dikemas kini / Password updated', 'Tutup', {
            duration: 4000,
          });
        }
      });
  }

  signOut(): void {
    this.auth.logout();
    this.snack.open('Anda telah keluar / Signed out', 'Tutup', { duration: 3000 });
  }
}
