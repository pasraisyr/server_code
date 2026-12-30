import { DatePipe } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, DestroyRef, WritableSignal, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatIconModule } from '@angular/material/icon';
import { MatMenuModule } from '@angular/material/menu';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatSnackBar } from '@angular/material/snack-bar';
import { MatTableModule } from '@angular/material/table';
import { MatTooltipModule } from '@angular/material/tooltip';
import { Router } from '@angular/router';
import { EMPTY, Subject, forkJoin, interval, of } from 'rxjs';
import { catchError, filter, map, switchMap, tap } from 'rxjs/operators';

import { ApiService } from '../../core/api.service';
import {
  CrawlMode,
  Department,
  RunStatus,
  Schedule,
  WebSource,
  WebSourceRun,
} from '../../core/models';
import { ConfirmData, ConfirmDialog, ConfirmResult } from '../../shared/confirm.dialog';
import { WebSourceDialog, WebSourceDialogData } from './web-source.dialog';

const POLL_MS = 5_000;

/** Stop chasing a queued run after this long: the worker is down, not slow. */
const QUEUE_GIVE_UP_MS = 10 * 60_000;

const MODE_LABEL: Record<CrawlMode, string> = {
  page: 'Satu halaman',
  site: 'Laman penuh',
  menu: 'Menu navigasi',
  sitemap: 'Peta laman',
};

const SCHEDULE_LABEL: Record<Schedule, string> = {
  manual: 'Manual',
  daily: 'Harian',
  weekly: 'Mingguan',
};

/**
 * A table row context is untyped (`any`) in the CDK, so the two label lookups are resolved
 * here, once per fetch, instead of being repeated per change-detection pass.
 */
interface SourceRow extends WebSource {
  modeText: string;
  scheduleText: string;
}

function toRow(source: WebSource): SourceRow {
  return {
    ...source,
    modeText: MODE_LABEL[source.mode],
    scheduleText: SCHEDULE_LABEL[source.schedule],
  };
}

/**
 * Registered crawl targets. Everything a scraped page becomes — documents, chunks,
 * citations — is ordinary library content, so this page only manages the source itself:
 * its schedule, its enabled switch, an immediate run, and the run history that explains
 * what the last crawl actually did.
 */
@Component({
  selector: 'app-web-sources',
  imports: [
    DatePipe,
    MatButtonModule,
    MatIconModule,
    MatMenuModule,
    MatProgressBarModule,
    MatSlideToggleModule,
    MatTableModule,
    MatTooltipModule,
  ],
  styles: `
    :host {
      display: block;
    }
    header.head {
      display: flex;
      flex-wrap: wrap;
      align-items: flex-end;
      justify-content: space-between;
      gap: 1rem;
      border-bottom: 1px solid var(--rag-line);
      padding-bottom: 0.9rem;
      margin-bottom: 1.25rem;
    }
    header.head h1 {
      font-family: var(--rag-display-font);
      font-size: 1.55rem;
      font-weight: 600;
      line-height: 1.15;
      margin: 0.15rem 0 0;
    }
    .count {
      font-family: var(--rag-mono-font);
      font-size: 0.78rem;
      color: var(--rag-ink-soft);
      margin: 0.3rem 0 0;
    }
    .table-wrap {
      overflow-x: auto;
    }
    table {
      width: 100%;
      background: transparent;
    }
    th.mat-mdc-header-cell {
      font-family: var(--rag-body-font);
      font-size: 0.7rem;
      font-weight: 600;
      letter-spacing: 0.1em;
      text-transform: uppercase;
      color: var(--rag-ink-soft);
      background: transparent;
      border-bottom-color: var(--rag-line);
      white-space: nowrap;
    }
    td.mat-mdc-cell {
      border-bottom-color: var(--rag-line);
      color: var(--rag-ink);
      vertical-align: top;
      padding-top: 0.6rem;
      padding-bottom: 0.6rem;
    }
    .src-title {
      display: block;
      font-weight: 600;
      font-size: 0.95rem;
      line-height: 1.3;
      max-width: 18rem;
    }
    .src-desc {
      display: block;
      font-size: 0.76rem;
      color: var(--rag-ink-soft);
      max-width: 18rem;
    }
    a.url {
      display: inline-block;
      max-width: 20rem;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      vertical-align: bottom;
      font-family: var(--rag-mono-font);
      font-size: 0.78rem;
      color: var(--rag-accent);
      text-decoration: none;
      border-bottom: 1px solid var(--rag-accent-soft);
    }
    a.url:hover,
    a.url:focus-visible {
      border-bottom-color: var(--rag-accent);
    }
    .num,
    .when {
      font-family: var(--rag-mono-font);
      font-size: 0.8rem;
      white-space: nowrap;
    }
    .num {
      text-align: right;
    }
    .last-run {
      display: flex;
      flex-direction: column;
      gap: 0.15rem;
      align-items: flex-start;
    }
    .last-run .when {
      font-size: 0.72rem;
      color: var(--rag-ink-soft);
    }
    .actions {
      display: flex;
      align-items: center;
      gap: 0.15rem;
      justify-content: flex-end;
    }
    tr.detail-row {
      height: 0;
    }
    tr.detail-row td {
      padding: 0;
      border-bottom-width: 0;
    }
    .runs {
      padding: 0.4rem 0.9rem 1rem;
    }
    .runs table.grid {
      width: 100%;
      border-collapse: collapse;
      font-size: 0.78rem;
    }
    .runs table.grid th {
      font-family: var(--rag-body-font);
      font-size: 0.66rem;
      font-weight: 600;
      letter-spacing: 0.08em;
      text-transform: uppercase;
      color: var(--rag-ink-soft);
      text-align: left;
      padding: 0.3rem 0.5rem 0.3rem 0;
      border-bottom: 1px solid var(--rag-line);
      white-space: nowrap;
    }
    .runs table.grid td {
      padding: 0.35rem 0.5rem 0.35rem 0;
      border-bottom: 1px solid var(--rag-line);
      vertical-align: top;
      font-family: var(--rag-mono-font);
    }
    .runs td.error {
      color: var(--rag-bad);
      font-family: var(--rag-mono-font);
      overflow-wrap: anywhere;
      max-width: 24rem;
      white-space: normal;
    }
    .state {
      padding: 2.5rem 1rem;
      text-align: center;
    }
    .state .err,
    .inline-err {
      color: var(--rag-bad);
      margin: 0 0 0.75rem;
    }
    .inline-err {
      font-size: 0.8rem;
      padding: 0.4rem 0;
    }
  `,
  template: `
    <div class="rag-page">
      <header class="head">
        <div>
          <p class="rag-eyebrow">Pengumpulan kandungan</p>
          <h1>Sumber Web / Web sources</h1>
          <p class="count">{{ sources().length }} sumber berdaftar</p>
        </div>
        <div class="rag-toolbar-row">
          <button mat-flat-button type="button" (click)="openDialog(null)">
            <mat-icon>add_link</mat-icon>
            Tambah URL
          </button>
        </div>
      </header>

      <section class="rag-card">
        @if (loading()) {
          <mat-progress-bar mode="indeterminate" />
        }

        @if (error(); as message) {
          <div class="state">
            <p class="err">{{ message }}</p>
            <button mat-stroked-button type="button" (click)="reload()">Cuba lagi / Retry</button>
          </div>
        } @else if (!loading() && sources().length === 0) {
          <p class="rag-empty state">
            Belum ada sumber web / No web sources yet. Tambah URL portal atau halaman polisi supaya
            kandungannya boleh dicari.
          </p>
        } @else {
          <div class="table-wrap">
            <table mat-table [dataSource]="sources()" multiTemplateDataRows>
              <ng-container matColumnDef="title">
                <th mat-header-cell *matHeaderCellDef>Tajuk</th>
                <td mat-cell *matCellDef="let source">
                  <span class="src-title">{{ source.title }}</span>
                  @if (source.description) {
                    <span class="src-desc">{{ source.description }}</span>
                  }
                </td>
              </ng-container>

              <ng-container matColumnDef="url">
                <th mat-header-cell *matHeaderCellDef>URL</th>
                <td mat-cell *matCellDef="let source">
                  <a
                    class="url"
                    [href]="source.url"
                    target="_blank"
                    rel="noopener"
                    [matTooltip]="source.url"
                    >{{ source.url }}</a
                  >
                </td>
              </ng-container>

              <ng-container matColumnDef="dept">
                <th mat-header-cell *matHeaderCellDef>Jabatan</th>
                <td mat-cell *matCellDef="let source" class="num">
                  {{ source.dept_code ?? '—' }}
                </td>
              </ng-container>

              <ng-container matColumnDef="mode">
                <th mat-header-cell *matHeaderCellDef>Mod</th>
                <td mat-cell *matCellDef="let source">
                  {{ source.modeText }}
                  @if (source.mode === 'site') {
                    <span class="when"> · d{{ source.max_depth }}/{{ source.max_pages }}p</span>
                  }
                </td>
              </ng-container>

              <ng-container matColumnDef="schedule">
                <th mat-header-cell *matHeaderCellDef>Jadual</th>
                <td mat-cell *matCellDef="let source">{{ source.scheduleText }}</td>
              </ng-container>

              <ng-container matColumnDef="enabled">
                <th mat-header-cell *matHeaderCellDef>Aktif</th>
                <td mat-cell *matCellDef="let source">
                  <mat-slide-toggle
                    [checked]="source.is_enabled"
                    [disabled]="toggling().has(source.id)"
                    [aria-label]="'Aktifkan ' + source.title"
                    (change)="toggleEnabled(source, $event.checked)"
                  />
                </td>
              </ng-container>

              <ng-container matColumnDef="last_run">
                <th mat-header-cell *matHeaderCellDef>Larian terakhir</th>
                <td mat-cell *matCellDef="let source">
                  <div class="last-run">
                    @if (latestRun(source); as run) {
                      <span class="rag-pill {{ runClass[run.status] }}">
                        {{ runLabel[run.status] }}
                      </span>
                      <span class="when">
                        {{ run.finished_at ?? run.started_at | date: 'dd MMM yyyy, HH:mm' }}
                      </span>
                    } @else {
                      <span class="when">Belum pernah</span>
                    }
                  </div>
                </td>
              </ng-container>

              <ng-container matColumnDef="docs">
                <th mat-header-cell *matHeaderCellDef>Dokumen</th>
                <td mat-cell *matCellDef="let source" class="num">{{ source.document_count }}</td>
              </ng-container>

              <ng-container matColumnDef="actions">
                <th mat-header-cell *matHeaderCellDef aria-label="Tindakan"></th>
                <td mat-cell *matCellDef="let source">
                  <div class="actions">
                    <button
                      mat-icon-button
                      type="button"
                      matTooltip="Sejarah larian / Run history"
                      [attr.aria-expanded]="expanded().has(source.id)"
                      (click)="toggleRuns(source)"
                    >
                      <mat-icon>
                        {{ expanded().has(source.id) ? 'expand_less' : 'history' }}
                      </mat-icon>
                    </button>
                    <button
                      mat-icon-button
                      type="button"
                      matTooltip="Jalankan sekarang / Run now"
                      aria-label="Jalankan sekarang / Run now"
                      [disabled]="runBlocked(source)"
                      (click)="runNow(source)"
                    >
                      <mat-icon>play_arrow</mat-icon>
                    </button>
                    <button
                      mat-icon-button
                      type="button"
                      [matMenuTriggerFor]="menu"
                      matTooltip="Tindakan / Actions"
                      aria-label="Tindakan / Actions"
                    >
                      <mat-icon>more_vert</mat-icon>
                    </button>
                    <mat-menu #menu>
                      <button mat-menu-item type="button" (click)="openDialog(source)">
                        <mat-icon>edit</mat-icon>
                        <span>Sunting / Edit</span>
                      </button>
                      <button mat-menu-item type="button" (click)="viewDocuments(source)">
                        <mat-icon>library_books</mat-icon>
                        <span>Lihat dokumen / View documents</span>
                      </button>
                      <button mat-menu-item type="button" (click)="confirmDelete(source)">
                        <mat-icon>delete_outline</mat-icon>
                        <span>Padam / Delete</span>
                      </button>
                    </mat-menu>
                  </div>
                </td>
              </ng-container>

              <ng-container matColumnDef="detail">
                <td mat-cell *matCellDef="let source" [attr.colspan]="columns.length">
                  @if (expanded().has(source.id)) {
                    <div class="runs">
                      <p class="rag-eyebrow">Sejarah larian / Run history</p>
                      @if (runsError().get(source.id); as message) {
                        <p class="inline-err">{{ message }}</p>
                        <button mat-stroked-button type="button" (click)="loadRuns(source.id)">
                          Cuba lagi / Retry
                        </button>
                      } @else if (!runs().has(source.id)) {
                        <mat-progress-bar mode="indeterminate" />
                      } @else if (runList(source.id).length === 0) {
                        <p class="rag-empty">
                          Belum ada larian / No runs yet. Gunakan “Jalankan sekarang”.
                        </p>
                      } @else {
                        <table class="grid">
                          <thead>
                            <tr>
                              <th>Mula</th>
                              <th>Tamat</th>
                              <th>Status</th>
                              <th>Halaman (ambil/ubah/gagal)</th>
                              <th>Dokumen (baru/kemas/padam)</th>
                              <th>Ralat</th>
                            </tr>
                          </thead>
                          <tbody>
                            @for (run of runList(source.id); track run.id) {
                              <tr>
                                <td>{{ run.started_at | date: 'dd MMM, HH:mm:ss' }}</td>
                                <td>
                                  {{
                                    run.finished_at
                                      ? (run.finished_at | date: 'dd MMM, HH:mm:ss')
                                      : '—'
                                  }}
                                </td>
                                <td>
                                  <span class="rag-pill {{ runClass[run.status] }}">
                                    {{ runLabel[run.status] }}
                                  </span>
                                </td>
                                <td>
                                  {{ run.pages_fetched }} / {{ run.pages_changed }} /
                                  {{ run.pages_failed }}
                                </td>
                                <td>
                                  {{ run.documents_created }} / {{ run.documents_updated }} /
                                  {{ run.documents_deleted }}
                                </td>
                                <td class="error">{{ run.error ?? '—' }}</td>
                              </tr>
                            }
                          </tbody>
                        </table>
                      }
                    </div>
                  }
                </td>
              </ng-container>

              <tr mat-header-row *matHeaderRowDef="columns"></tr>
              <tr mat-row *matRowDef="let source; columns: columns"></tr>
              <tr mat-row class="detail-row" *matRowDef="let source; columns: detailColumns"></tr>
            </table>
          </div>
        }
      </section>
    </div>
  `,
})
export class WebSourcesComponent {
  private readonly api = inject(ApiService);
  private readonly dialog = inject(MatDialog);
  private readonly snack = inject(MatSnackBar);
  private readonly router = inject(Router);
  private readonly destroyRef = inject(DestroyRef);

  readonly columns = [
    'title',
    'url',
    'dept',
    'mode',
    'schedule',
    'enabled',
    'last_run',
    'docs',
    'actions',
  ];
  readonly detailColumns = ['detail'];

  readonly runLabel: Record<RunStatus, string> = {
    running: 'Berjalan',
    success: 'Berjaya',
    partial: 'Sebahagian',
    failed: 'Gagal',
  };
  readonly runClass: Record<RunStatus, string> = {
    running: 'is-busy',
    success: 'is-ok',
    partial: 'is-warn',
    failed: 'is-bad',
  };

  readonly sources = signal<SourceRow[]>([]);
  readonly loading = signal(false);
  readonly error = signal<string | null>(null);
  readonly departments = signal<Department[]>([]);
  readonly expanded = signal<ReadonlySet<number>>(new Set<number>());
  readonly toggling = signal<ReadonlySet<number>>(new Set<number>());
  readonly running = signal<ReadonlySet<number>>(new Set<number>());
  /** Sources whose immediate run has been accepted but whose run row has not appeared yet. */
  readonly queued = signal<ReadonlyMap<number, number>>(new Map<number, number>());
  readonly runs = signal<ReadonlyMap<number, WebSourceRun[]>>(new Map<number, WebSourceRun[]>());
  readonly runsError = signal<ReadonlyMap<number, string>>(new Map<number, string>());

  private readonly reloadRequests = new Subject<void>();

  constructor() {
    this.reloadRequests
      .pipe(
        tap(() => {
          this.loading.set(true);
          this.error.set(null);
        }),
        switchMap(() =>
          this.api.webSources({}).pipe(
            catchError((err: HttpErrorResponse) => {
              this.loading.set(false);
              this.error.set(apiDetail(err, 'Senarai gagal dimuat / Failed to load the list'));
              return EMPTY;
            }),
          ),
        ),
        takeUntilDestroyed(),
      )
      .subscribe((list) => {
        this.sources.set(list.map(toRow));
        this.loading.set(false);
      });

    this.api
      .departments()
      .pipe(takeUntilDestroyed())
      .subscribe({
        next: (list) => this.departments.set(list),
        error: () => this.notify('Senarai jabatan gagal dimuat / Failed to load departments.'),
      });

    // A crawl is long-running, and "Jalankan sekarang" only sets `next_run_at` — the worker
    // inserts the run row a moment later. So poll two kinds of source: one whose newest run
    // is still `running`, and one just queued whose run has not appeared yet. Refresh the
    // list whenever a run settles, so the document count catches up.
    interval(POLL_MS)
      .pipe(
        map(() => {
          const ids = new Set(this.queued().keys());
          for (const source of this.sources()) {
            if (this.latestRun(source)?.status === 'running') ids.add(source.id);
          }
          return [...ids];
        }),
        filter((ids) => ids.length > 0),
        switchMap((ids) =>
          forkJoin(
            ids.map((id) =>
              this.api.webSourceRuns(id).pipe(
                map((list) => ({ id, list })),
                catchError(() => of(null)),
              ),
            ),
          ),
        ),
        takeUntilDestroyed(),
      )
      .subscribe((results) => {
        let settled = false;
        for (const result of results) {
          if (!result) continue;
          this.putRuns(result.id, result.list);
          const newest = result.list[0] ?? null;
          const queuedAt = this.queued().get(result.id);
          // A run counts as "the one we asked for" when it started no earlier than the
          // request (2 s of clock slack); anything older is the previous crawl.
          const isOurs =
            queuedAt === undefined ||
            (newest !== null && Date.parse(newest.started_at) >= queuedAt - 2_000);
          if (queuedAt !== undefined && (isOurs || Date.now() - queuedAt > QUEUE_GIVE_UP_MS)) {
            this.dequeue(result.id);
          }
          if (isOurs && newest !== null && newest.status !== 'running') settled = true;
        }
        if (settled) this.reload();
      });

    this.reload();
  }

  reload(): void {
    this.reloadRequests.next();
  }

  /** Freshest run known for a source: the polled history first, then the list summary. */
  latestRun(source: WebSource): WebSourceRun | null {
    return this.runs().get(source.id)?.[0] ?? source.last_run ?? null;
  }

  runList(id: number): WebSourceRun[] {
    return this.runs().get(id) ?? [];
  }

  toggleRuns(source: WebSource): void {
    const next = new Set(this.expanded());
    if (next.delete(source.id)) {
      this.expanded.set(next);
      return;
    }
    next.add(source.id);
    this.expanded.set(next);
    if (!this.runs().has(source.id)) this.loadRuns(source.id);
  }

  loadRuns(id: number): void {
    const errors = new Map(this.runsError());
    errors.delete(id);
    this.runsError.set(errors);
    this.api
      .webSourceRuns(id)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (list) => this.putRuns(id, list),
        error: (err: HttpErrorResponse) => {
          const next = new Map(this.runsError());
          next.set(id, apiDetail(err, 'Sejarah gagal dimuat / Failed to load the history'));
          this.runsError.set(next);
        },
      });
  }

  toggleEnabled(source: WebSource, enabled: boolean): void {
    this.patchRow(source.id, { is_enabled: enabled });
    this.markBusy(this.toggling, source.id, true);
    this.api
      .updateWebSource(source.id, { is_enabled: enabled })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (saved) => {
          this.markBusy(this.toggling, source.id, false);
          this.patchRow(saved.id, saved);
          this.notify(
            enabled
              ? `“${saved.title}” diaktifkan / enabled.`
              : `“${saved.title}” dinyahaktifkan / disabled.`,
          );
        },
        error: (err: HttpErrorResponse) => {
          this.markBusy(this.toggling, source.id, false);
          this.patchRow(source.id, { is_enabled: !enabled });
          this.notify(apiDetail(err, 'Kemas kini gagal / Update failed'));
        },
      });
  }

  /** Disabled while the request is in flight, while queued, and while a crawl is running. */
  runBlocked(source: WebSource): boolean {
    return (
      this.running().has(source.id) ||
      this.queued().has(source.id) ||
      this.latestRun(source)?.status === 'running'
    );
  }

  runNow(source: WebSource): void {
    this.markBusy(this.running, source.id, true);
    this.api
      .runWebSource(source.id)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => {
          this.markBusy(this.running, source.id, false);
          const queued = new Map(this.queued());
          queued.set(source.id, Date.now());
          this.queued.set(queued);
          this.notify(`“${source.title}” dibaris gilir / queued for an immediate run.`);
          this.loadRuns(source.id);
          this.reload();
        },
        error: (err: HttpErrorResponse) => {
          this.markBusy(this.running, source.id, false);
          // 409 carries either "disabled" or "already running" — both are worth reading.
          this.notify(apiDetail(err, 'Larian gagal dimulakan / Could not start the run'));
        },
      });
  }

  openDialog(source: WebSource | null): void {
    this.dialog
      .open<WebSourceDialog, WebSourceDialogData, WebSource>(WebSourceDialog, {
        data: { source, departments: this.departments() },
      })
      .afterClosed()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((saved) => {
        if (!saved) return;
        this.notify(
          source === null
            ? `“${saved.title}” didaftarkan / registered.`
            : `“${saved.title}” dikemas kini / updated.`,
        );
        this.reload();
      });
  }

  viewDocuments(source: WebSource): void {
    void this.router.navigate(['/library'], { queryParams: { web_source_id: source.id } });
  }

  confirmDelete(source: WebSource): void {
    this.dialog
      .open<ConfirmDialog, ConfirmData, ConfirmResult>(ConfirmDialog, {
        data: {
          title: 'Padam sumber web / Delete web source',
          message: `“${source.title}” akan dipadam. Ia kini memiliki ${source.document_count} dokumen.`,
          confirmLabel: 'Padam / Delete',
          destructive: true,
          checkboxLabel: 'Padam juga dokumen yang dihasilkan / Also remove its documents',
          checkboxDefault: true,
        },
      })
      .afterClosed()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((result) => {
        if (!result?.confirmed) return;
        this.api
          .deleteWebSource(source.id, result.checked)
          .pipe(takeUntilDestroyed(this.destroyRef))
          .subscribe({
            next: () => {
              this.notify(
                result.checked
                  ? 'Sumber dan dokumennya dipadam / Source and its documents deleted.'
                  : 'Sumber dipadam; dokumennya dikekalkan / Source deleted, documents kept.',
              );
              this.reload();
            },
            error: (err: HttpErrorResponse) =>
              this.notify(apiDetail(err, 'Padam gagal / Delete failed')),
          });
      });
  }

  private putRuns(id: number, list: WebSourceRun[]): void {
    const next = new Map(this.runs());
    next.set(id, list);
    this.runs.set(next);
  }

  private dequeue(id: number): void {
    const next = new Map(this.queued());
    if (!next.delete(id)) return;
    this.queued.set(next);
  }

  private patchRow(id: number, patch: Partial<WebSource>): void {
    this.sources.update((list) =>
      list.map((source) => (source.id === id ? toRow({ ...source, ...patch }) : source)),
    );
  }

  private markBusy(set: WritableSignal<ReadonlySet<number>>, id: number, busy: boolean): void {
    const next = new Set(set());
    if (busy) next.add(id);
    else next.delete(id);
    set.set(next);
  }

  private notify(message: string): void {
    this.snack.open(message, 'Tutup', { duration: 6_000 });
  }
}

/** Unwraps FastAPI's `{detail: ...}` error body, which is what every 4xx here carries. */
function apiDetail(err: HttpErrorResponse, fallback: string): string {
  const body: unknown = err.error;
  if (typeof body === 'string' && body.trim()) return body;
  if (body && typeof body === 'object' && 'detail' in body) {
    const detail: unknown = body.detail;
    if (typeof detail === 'string' && detail.trim()) return detail;
  }
  if (err.status === 0) return 'Tiada sambungan ke pelayan / Cannot reach the server.';
  return `${fallback} (${err.status}).`;
}
