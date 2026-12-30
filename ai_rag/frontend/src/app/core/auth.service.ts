import { Injectable, computed, inject, signal } from '@angular/core';
import { Router } from '@angular/router';
import { tap } from 'rxjs';

import { ApiService } from './api.service';
import { Role, User } from './models';

const TOKEN_KEY = 'rag_token';
const USER_KEY = 'rag_user';

const RANK: Record<Role, number> = { viewer: 0, editor: 1, admin: 2 };

@Injectable({ providedIn: 'root' })
export class AuthService {
  private readonly api = inject(ApiService);
  private readonly router = inject(Router);

  private readonly _user = signal<User | null>(readStoredUser());
  readonly user = this._user.asReadonly();
  readonly isAuthenticated = computed(() => this._user() !== null && this.token() !== null);
  readonly role = computed<Role | null>(() => this._user()?.role ?? null);
  readonly isEditor = computed(() => this.hasRole('editor'));
  readonly isAdmin = computed(() => this.hasRole('admin'));

  token(): string | null {
    return localStorage.getItem(TOKEN_KEY);
  }

  hasRole(minimum: Role): boolean {
    const role = this.role();
    return role !== null && RANK[role] >= RANK[minimum];
  }

  login(username: string, password: string) {
    return this.api.login(username, password).pipe(
      tap((res) => {
        localStorage.setItem(TOKEN_KEY, res.access_token);
        localStorage.setItem(USER_KEY, JSON.stringify(res.user));
        this._user.set(res.user);
      }),
    );
  }

  /** Re-reads the profile so department membership and role changes take effect. */
  refresh() {
    return this.api.me().pipe(
      tap((user) => {
        localStorage.setItem(USER_KEY, JSON.stringify(user));
        this._user.set(user);
      }),
    );
  }

  logout(redirect = true): void {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
    this._user.set(null);
    if (redirect) void this.router.navigate(['/login']);
  }
}

function readStoredUser(): User | null {
  const raw = localStorage.getItem(USER_KEY);
  if (!raw || !localStorage.getItem(TOKEN_KEY)) return null;
  try {
    return JSON.parse(raw) as User;
  } catch {
    return null;
  }
}
