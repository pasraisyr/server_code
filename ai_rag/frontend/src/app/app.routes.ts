import { Routes } from '@angular/router';

import { authGuard, roleGuard } from './core/role.guard';

export const routes: Routes = [
  {
    path: 'login',
    title: 'Masuk / Sign in — PTPTN AI',
    loadComponent: () => import('./features/login/login.component').then((m) => m.LoginComponent),
  },
  {
    path: 'ask',
    title: 'Tanya / Ask — PTPTN AI',
    canActivate: [authGuard],
    loadComponent: () => import('./features/ask/ask.component').then((m) => m.AskComponent),
  },
  {
    path: 'library',
    title: 'Perpustakaan / Library — PTPTN AI',
    canActivate: [authGuard],
    loadComponent: () =>
      import('./features/library/library.component').then((m) => m.LibraryComponent),
  },
  {
    path: 'web-sources',
    title: 'Sumber Web / Web sources — PTPTN AI',
    canActivate: [roleGuard],
    data: { roles: ['editor'] },
    loadComponent: () =>
      import('./features/web-sources/web-sources.component').then((m) => m.WebSourcesComponent),
  },
  {
    path: 'admin/review',
    title: 'Semakan / Review — PTPTN AI',
    canActivate: [roleGuard],
    data: { roles: ['editor'] },
    loadComponent: () =>
      import('./features/admin/review.component').then((m) => m.ReviewComponent),
  },
  {
    path: 'admin/users',
    title: 'Pengguna / Users — PTPTN AI',
    canActivate: [roleGuard],
    data: { roles: ['admin'] },
    loadComponent: () => import('./features/admin/users.component').then((m) => m.UsersComponent),
  },
  {
    path: 'admin/departments',
    title: 'Jabatan / Departments — PTPTN AI',
    canActivate: [roleGuard],
    data: { roles: ['admin'] },
    loadComponent: () =>
      import('./features/admin/departments.component').then((m) => m.DepartmentsComponent),
  },
  { path: '', pathMatch: 'full', redirectTo: 'ask' },
  { path: '**', redirectTo: 'ask' },
];
