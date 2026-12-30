import { HttpErrorResponse } from '@angular/common/http';
import { Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { ActivatedRoute, Router } from '@angular/router';

import { AuthService } from '../../core/auth.service';

/**
 * Sign-in screen. The shell hides its own chrome on this route, so the page owns the whole
 * viewport: a typographic panel on the left, the credential card on the right.
 */
@Component({
  selector: 'app-login',
  imports: [
    ReactiveFormsModule,
    MatButtonModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
    MatProgressSpinnerModule,
  ],
  styles: `
    :host {
      display: block;
      min-height: 100vh;
    }

    .sheet {
      display: grid;
      grid-template-columns: minmax(0, 1.05fr) minmax(0, 0.95fr);
      align-items: center;
      gap: 3.5rem;
      max-width: 1180px;
      min-height: 100vh;
      margin: 0 auto;
      padding: 3rem 1.5rem;
    }

    .panel {
      max-width: 34rem;
      opacity: 0;
      animation: rag-reveal 620ms cubic-bezier(0.16, 1, 0.3, 1) 60ms forwards;
    }

    .eyebrow {
      display: block;
      margin-bottom: 1.1rem;
      font-size: 0.7rem;
      font-weight: 600;
      letter-spacing: 0.2em;
      text-transform: uppercase;
      color: var(--rag-ink-soft);
    }

    .lockup {
      display: flex;
      align-items: baseline;
      gap: 0.55rem;
      margin: 0 0 1.4rem;
      font-family: var(--rag-display-font);
      font-size: clamp(2.4rem, 5vw, 3.5rem);
      font-weight: 600;
      letter-spacing: 0.02em;
      line-height: 1;
      color: var(--rag-accent);
    }

    .lockup-ai {
      padding-left: 0.55rem;
      border-left: 1px solid color-mix(in srgb, var(--rag-accent) 35%, transparent);
      color: var(--rag-warm);
    }

    .lede {
      max-width: 30rem;
      margin: 0 0 1.6rem;
      font-size: 1.06rem;
      line-height: 1.66;
      color: var(--rag-ink);
    }

    .lede-en {
      display: block;
      margin-top: 0.4rem;
      color: var(--rag-ink-soft);
      font-size: 0.95rem;
    }

    .boundary {
      max-width: 28rem;
      margin: 0;
      padding: 0.9rem 0 0.9rem 1rem;
      border-left: 2px solid var(--rag-line);
      color: var(--rag-ink-soft);
      font-size: 0.9rem;
      line-height: 1.6;
    }

    .card {
      align-self: center;
      justify-self: stretch;
      max-width: 27rem;
      padding: 1.9rem 1.75rem;
      background: var(--rag-paper-raised);
      border: 1px solid var(--rag-line);
      border-radius: var(--rag-radius);
      opacity: 0;
      animation: rag-reveal 620ms cubic-bezier(0.16, 1, 0.3, 1) 220ms forwards;
    }

    .card h2 {
      margin-bottom: 0.3rem;
    }

    .card-hint {
      margin: 0 0 1.4rem;
      color: var(--rag-ink-soft);
      font-size: 0.9rem;
    }

    form {
      display: flex;
      flex-direction: column;
    }

    .failure {
      display: flex;
      align-items: flex-start;
      gap: 0.5rem;
      margin: 0 0 1rem;
      padding: 0.65rem 0.8rem;
      border-left: 3px solid var(--rag-bad);
      background: color-mix(in srgb, var(--rag-bad) 7%, transparent);
      color: var(--rag-bad);
      font-size: 0.88rem;
    }

    .failure mat-icon {
      font-size: 18px;
      width: 18px;
      height: 18px;
    }

    .submit {
      align-self: flex-start;
      min-width: 11rem;
      margin-top: 0.4rem;
      height: 44px;
    }

    .submit mat-spinner {
      display: inline-flex;
      margin-right: 0.5rem;
    }

    .foot {
      margin: 1.4rem 0 0;
      padding-top: 1rem;
      border-top: 1px solid var(--rag-line);
      color: var(--rag-ink-soft);
      font-size: 0.8rem;
    }

    @keyframes rag-reveal {
      from {
        opacity: 0;
        transform: translateY(12px);
      }
      to {
        opacity: 1;
        transform: none;
      }
    }

    @media (max-width: 800px) {
      .sheet {
        grid-template-columns: minmax(0, 1fr);
        gap: 2.25rem;
        min-height: 0;
        padding: 2.25rem 1.25rem 3rem;
      }

      .card {
        max-width: none;
      }
    }

    @media (prefers-reduced-motion: reduce) {
      .panel,
      .card {
        animation-duration: 1ms;
        animation-delay: 0ms;
      }
    }
  `,
  template: `
    <div class="sheet">
      <section class="panel">
        <span class="eyebrow">Pangkalan Pengetahuan Dalaman</span>
        <h1 class="lockup">PTPTN<span class="lockup-ai">AI</span></h1>
        <p class="lede">
          Jawapan berpandukan dokumen rasmi PTPTN, lengkap dengan rujukan sumber pada setiap
          perenggan.
          <span class="lede-en">
            Answers grounded in official PTPTN documents, with a source citation on every paragraph.
          </span>
        </p>
        <p class="boundary">
          Setiap carian terhad kepada jabatan yang diberikan kepada akaun anda — dokumen jabatan
          lain tidak akan muncul dalam jawapan atau rujukan.
        </p>
      </section>

      <section class="card">
        <h2>Masuk / Sign in</h2>
        <p class="card-hint">Gunakan akaun yang diberikan oleh pentadbir sistem.</p>

        @if (failure(); as message) {
          <p class="failure" role="alert">
            <mat-icon>error_outline</mat-icon>
            <span>{{ message }}</span>
          </p>
        }

        <form [formGroup]="form" (ngSubmit)="submit()">
          <mat-form-field appearance="outline">
            <mat-label>Nama pengguna / Username</mat-label>
            <input
              matInput
              formControlName="username"
              autocomplete="username"
              autocapitalize="off"
              spellcheck="false"
              autofocus
            />
            @if (form.controls.username.touched && form.controls.username.invalid) {
              <mat-error>Wajib diisi / Required</mat-error>
            }
          </mat-form-field>

          <mat-form-field appearance="outline">
            <mat-label>Kata laluan / Password</mat-label>
            <input
              matInput
              type="password"
              formControlName="password"
              autocomplete="current-password"
            />
            @if (form.controls.password.touched && form.controls.password.invalid) {
              <mat-error>Wajib diisi / Required</mat-error>
            }
          </mat-form-field>

          <button matButton="filled" class="submit" type="submit" [disabled]="!canSubmit()">
            @if (busy()) {
              <mat-spinner diameter="18" />
            }
            {{ busy() ? 'Memasuki…' : 'Masuk / Sign in' }}
          </button>
        </form>

        <p class="foot">Lupa kata laluan? Hubungi pentadbir sistem PTPTN AI.</p>
      </section>
    </div>
  `,
})
export class LoginComponent {
  private readonly auth = inject(AuthService);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  private readonly destroyRef = inject(DestroyRef);

  readonly form = inject(FormBuilder).nonNullable.group({
    username: ['', [Validators.required]],
    password: ['', [Validators.required]],
  });

  readonly busy = signal(false);
  readonly failure = signal<string | null>(null);

  private readonly value = toSignal(this.form.valueChanges, {
    initialValue: this.form.getRawValue(),
  });

  readonly canSubmit = computed(() => {
    const value = this.value();
    return (
      !this.busy() && (value.username ?? '').trim().length > 0 && (value.password ?? '') !== ''
    );
  });

  constructor() {
    if (this.auth.isAuthenticated()) void this.router.navigate(['/ask']);
  }

  submit(): void {
    if (this.busy()) return;
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      return;
    }
    const { username, password } = this.form.getRawValue();
    this.busy.set(true);
    this.failure.set(null);
    this.auth
      .login(username.trim(), password)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => {
          this.busy.set(false);
          const returnUrl = this.route.snapshot.queryParamMap.get('returnUrl');
          void this.router.navigateByUrl(
            returnUrl && returnUrl.startsWith('/') && !returnUrl.startsWith('/login')
              ? returnUrl
              : '/ask',
          );
        },
        error: (error: unknown) => {
          this.busy.set(false);
          if (error instanceof HttpErrorResponse && error.status === 401) {
            this.failure.set('Nama pengguna atau kata laluan salah / Wrong username or password');
          } else if (error instanceof HttpErrorResponse && error.status === 0) {
            this.failure.set('Pelayan tidak dapat dihubungi / Cannot reach the server');
          } else {
            this.failure.set('Ralat pelayan, cuba lagi / Server error, please try again');
          }
        },
      });
  }
}
