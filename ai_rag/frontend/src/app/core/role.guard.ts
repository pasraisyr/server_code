import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';

import { AuthService } from './auth.service';
import { Role } from './models';

/** Authenticated-only guard. */
export const authGuard: CanActivateFn = (_route, state) => {
  const auth = inject(AuthService);
  const router = inject(Router);
  if (auth.isAuthenticated()) return true;
  void router.navigate(['/login'], { queryParams: { returnUrl: state.url } });
  return false;
};

/**
 * Role guard. Put the required roles on the route:
 * `{ path: 'admin/users', canActivate: [authGuard, roleGuard], data: { roles: ['admin'] } }`
 */
export const roleGuard: CanActivateFn = (route, state) => {
  const auth = inject(AuthService);
  const router = inject(Router);
  if (!auth.isAuthenticated()) {
    void router.navigate(['/login'], { queryParams: { returnUrl: state.url } });
    return false;
  }
  const roles = (route.data?.['roles'] as Role[] | undefined) ?? [];
  if (roles.length === 0 || roles.some((r) => auth.hasRole(r))) return true;
  void router.navigate(['/ask']);
  return false;
};
