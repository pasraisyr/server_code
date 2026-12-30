import { DatePipe } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import {
  Component,
  DestroyRef,
  ElementRef,
  computed,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatMenuModule } from '@angular/material/menu';
import { MatPaginatorModule, PageEvent } from '@angular/material/paginator';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';
import { MatSidenavModule } from '@angular/material/sidenav';
import { MatSnackBar } from '@angular/material/snack-bar';
import { MatTableModule } from '@angular/material/table';
import { MatTooltipModule } from '@angular/material/tooltip';
import { ActivatedRoute, Router } from '@angular/router';
import { EMPTY, Subject, forkJoin, interval, merge, of } from 'rxjs';
import {
  catchError,
  debounceTime,
  distinctUntilChanged,
  filter,
  map,
  switchMap,
  tap,
} from 'rxjs/operators';

import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { Department, DocStatus, DocumentRow } from '../../core/models';
import { ConfirmData, ConfirmDialog, ConfirmResult } from '../../shared/confirm.dialog';
import { saveBlob } from '../../shared/download';
import { DocumentEditDialog, DocumentEditDialogData } from './document-edit.dialog';
import { TestRetrievalComponent } from './test-retrieval.component';
import { UploadDialog, UploadDialogData } from './upload.dialog';

const POLL_MS = 3_000;

const STATUS_LABEL: Record<DocStatus, string> = {
  pending: 'Menunggu',
  processing: 'Diproses',
  ready: 'Sedia',
  failed: 'Gagal',
  deleted: 'Dipadam',
};

const STATUS_CLASS: Record<DocStatus, string> = {
  pending: 'is-busy',
  processing: 'is-busy',
  ready: 'is-ok',
  failed: 'is-bad',
  deleted: 'is-warn',
};

/**
 * A table row context is untyped (`any`) in the CDK, so everything the template needs is
 * resolved here, once per fetch, instead of being looked up per change-detection pass.
 */
interface LibraryRow extends DocumentRow {
  statusLabel: string;
  statusClass: string;
  sizeLabel: string;
}

function toRow(doc: DocumentRow): LibraryRow {
  const bytes = doc.size_bytes;
  return {
    ...doc,
    statusLabel: STATUS_LABEL[doc.status],
    statusClass: STATUS_CLASS[doc.status],
    sizeLabel:
      bytes >= 1_048_576
        ? `${(bytes / 1_048_576).toFixed(1)} MB`
        : `${Math.max(1, Math.round(bytes / 1024))} KB`,
  };
}

/**
 * Document library. Paging, filtering and the row actions all run server-side; the only
 * client-side state is the filter form, the expanded-error set and the poll loop that
 * follows `pending`/`processing` rows to their terminal status.
 */
@Component({
  selector: 'app-library',
  imports: [
    DatePipe,
    ReactiveFormsModule,
    MatButtonModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
    MatMenuModule,
    MatPaginatorModule,
    MatProgressBarModule,
    MatSelectModule,
    MatSidenavModule,
    MatTableModule,
    MatTooltipModule,
    TestRetrievalComponent,
  ],
  styles: `
    :host {
      display: block;
    }
    .shell {
      min-height: calc(100vh - 4rem);
      background: transparent;
    }
    mat-drawer {
      border-left: 1px solid var(--rag-line);
      background: var(--rag-paper-raised);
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
    .filters {
      margin-bottom: 1rem;
    }
    .filters mat-form-field {
      width: 12rem;
    }
    .filters mat-form-field.wide {
      width: 18rem;
    }
    .scope {
      display: inline-flex;
      align-items: center;
      gap: 0.35rem;
      border: 1px solid var(--rag-accent);
      border-radius: var(--rag-radius);
      padding: 0.15rem 0.35rem 0.15rem 0.7rem;
      background: var(--rag-accent-soft);
      color: var(--rag-accent);
      font-size: 0.78rem;
    }
    .scope button {
      width: 1.5rem;
      height: 1.5rem;
      line-height: 1.5rem;
      padding: 0;
    }
    .scope mat-icon {
      font-size: 1rem;
      width: 1rem;
      height: 1rem;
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
    .doc-title {
      display: block;
      font-weight: 600;
      font-size: 0.95rem;
      line-height: 1.3;
      max-width: 26rem;
    }
    .doc-file {
      display: block;
      font-family: var(--rag-mono-font);
      font-size: 0.72rem;
      color: var(--rag-ink-soft);
      max-width: 26rem;
      overflow-wrap: anywhere;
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
    .detail {
      display: flex;
      align-items: flex-start;
      gap: 0.5rem;
      padding: 0.6rem 0.9rem 0.9rem;
      color: var(--rag-bad);
      font-family: var(--rag-mono-font);
      font-size: 0.78rem;
      line-height: 1.5;
      overflow-wrap: anywhere;
    }
    .state {
      padding: 2.5rem 1rem;
      text-align: center;
    }
    .state .err {
      color: var(--rag-bad);
      margin: 0 0 0.75rem;
    }
    input[type='file'] {
      display: none;
    }
  `,
  template: `
    <mat-drawer-container class="shell" [hasBackdrop]="false">
      <mat-drawer
        mode="side"
        position="end"
        [opened]="drawerOpen()"
        (openedChange)="drawerOpen.set($event)"
      >
        @if (drawerOpen()) {
          <app-test-retrieval [departments]="departments()" (closed)="drawerOpen.set(false)" />
        }
      </mat-drawer>

      <mat-drawer-content>
        <div class="rag-page">
          <header class="head">
            <div>
              <p class="rag-eyebrow">Pangkalan pengetahuan</p>
              <h1>Perpustakaan / Library</h1>
              <p class="count">
                {{ total() }} dokumen
                @if (webSourceId(); as sourceId) {
                  · sumber web #{{ sourceId }}
                }
              </p>
            </div>
            <div class="rag-toolbar-row">
              @if (isEditor()) {
                <button mat-stroked-button type="button" (click)="drawerOpen.set(!drawerOpen())">
                  <mat-icon>travel_explore</mat-icon>
                  Uji perolehan / Test retrieval
                </button>
                <button mat-flat-button type="button" (click)="openUpload()">
                  <mat-icon>upload</mat-icon>
                  Muat naik / Upload
                </button>
              }
            </div>
          </header>

          <div class="rag-toolbar-row filters" [formGroup]="filters">
            <mat-form-field appearance="outline">
              <mat-label>Jabatan</mat-label>
              <mat-select formControlName="dept">
                <mat-option [value]="null">Semua jabatan</mat-option>
                @for (d of departments(); track d.id) {
                  <mat-option [value]="d.id">{{ d.code }}</mat-option>
                }
              </mat-select>
            </mat-form-field>

            <mat-form-field appearance="outline">
              <mat-label>Status</mat-label>
              <mat-select formControlName="status">
                <mat-option [value]="null">Semua status</mat-option>
                @for (s of statusOptions(); track s) {
                  <mat-option [value]="s">{{ statusLabel[s] }}</mat-option>
                }
              </mat-select>
            </mat-form-field>

            <mat-form-field appearance="outline">
              <mat-label>Sumber / Origin</mat-label>
              <mat-select formControlName="origin">
                <mat-option [value]="null">Semua</mat-option>
                <mat-option value="upload">Muat naik</mat-option>
                <mat-option value="web">Web</mat-option>
              </mat-select>
            </mat-form-field>

            <mat-form-field class="wide" appearance="outline">
              <mat-label>Cari tajuk atau nama fail</mat-label>
              <input matInput formControlName="q" />
              <mat-icon matSuffix>search</mat-icon>
            </mat-form-field>

            @if (webSourceId(); as sourceId) {
              <span class="scope">
                Sumber web #{{ sourceId }}
                <button
                  mat-icon-button
                  type="button"
                  aria-label="Buang penapis / Clear filter"
                  (click)="clearWebSourceFilter()"
                >
                  <mat-icon>close</mat-icon>
                </button>
              </span>
            }
          </div>

          <section class="rag-card">
            @if (loading()) {
              <mat-progress-bar mode="indeterminate" />
            }

            @if (error(); as message) {
              <div class="state">
                <p class="err">{{ message }}</p>
                <button mat-stroked-button type="button" (click)="reload()">
                  Cuba lagi / Retry
                </button>
              </div>
            } @else if (!loading() && rows().length === 0) {
              <p class="rag-empty state">
                Tiada dokumen dijumpai / No documents found.
                @if (isEditor()) {
                  Mulakan dengan “Muat naik / Upload”.
                }
              </p>
            } @else {
              <div class="table-wrap">
                <table mat-table [dataSource]="rows()" multiTemplateDataRows>
                  <ng-container matColumnDef="title">
                    <th mat-header-cell *matHeaderCellDef>Tajuk</th>
                    <td mat-cell *matCellDef="let row">
                      <span class="doc-title">{{ row.title }}</span>
                      <span class="doc-file">{{ row.original_filename }}</span>
                    </td>
                  </ng-container>

                  <ng-container matColumnDef="dept">
                    <th mat-header-cell *matHeaderCellDef>Jabatan</th>
                    <td mat-cell *matCellDef="let row" class="num">{{ row.dept_code ?? '—' }}</td>
                  </ng-container>

                  <ng-container matColumnDef="uploader">
                    <th mat-header-cell *matHeaderCellDef>Dimuat oleh</th>
                    <td mat-cell *matCellDef="let row">{{ row.uploader_name ?? '—' }}</td>
                  </ng-container>

                  <ng-container matColumnDef="uploaded">
                    <th mat-header-cell *matHeaderCellDef>Tarikh</th>
                    <td mat-cell *matCellDef="let row" class="when">
                      {{ row.upload_datetime | date: 'dd MMM yyyy, HH:mm' }}
                    </td>
                  </ng-container>

                  <ng-container matColumnDef="size">
                    <th mat-header-cell *matHeaderCellDef>Saiz</th>
                    <td mat-cell *matCellDef="let row" class="num">{{ row.sizeLabel }}</td>
                  </ng-container>

                  <ng-container matColumnDef="status">
                    <th mat-header-cell *matHeaderCellDef>Status</th>
                    <td mat-cell *matCellDef="let row">
                      <span class="rag-pill {{ row.statusClass }}">
                        {{ row.statusLabel }}
                      </span>
                    </td>
                  </ng-container>

                  <ng-container matColumnDef="chunks">
                    <th mat-header-cell *matHeaderCellDef>Cebisan</th>
                    <td mat-cell *matCellDef="let row" class="num">{{ row.chunk_count }}</td>
                  </ng-container>

                  <ng-container matColumnDef="actions">
                    <th mat-header-cell *matHeaderCellDef aria-label="Tindakan"></th>
                    <td mat-cell *matCellDef="let row">
                      <div class="actions">
                        @if (row.status === 'failed') {
                          <button
                            mat-icon-button
                            type="button"
                            matTooltip="Lihat ralat / Show error"
                            [attr.aria-expanded]="expanded().has(row.id)"
                            (click)="toggleDetail(row.id)"
                          >
                            <mat-icon>
                              {{ expanded().has(row.id) ? 'expand_less' : 'error_outline' }}
                            </mat-icon>
                          </button>
                        }

                        @if (row.origin === 'web' && row.source_url) {
                          <a
                            mat-icon-button
                            [href]="row.source_url"
                            target="_blank"
                            rel="noopener"
                            matTooltip="Buka URL sumber / Open source URL"
                            aria-label="Buka URL sumber / Open source URL"
                          >
                            <mat-icon>link</mat-icon>
                          </a>
                        } @else {
                          <button
                            mat-icon-button
                            type="button"
                            matTooltip="Muat turun / Download"
                            aria-label="Muat turun / Download"
                            (click)="download(row)"
                          >
                            <mat-icon>download</mat-icon>
                          </button>
                        }

                        @if (isEditor()) {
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
                            <button mat-menu-item type="button" (click)="openEdit(row)">
                              <mat-icon>edit</mat-icon>
                              <span>Sunting / Edit</span>
                            </button>
                            <button mat-menu-item type="button" (click)="askReplace(row)">
                              <mat-icon>swap_horiz</mat-icon>
                              <span>Ganti fail / Replace file</span>
                            </button>
                            <button mat-menu-item type="button" (click)="reindex(row)">
                              <mat-icon>refresh</mat-icon>
                              <span>Indeks semula / Reindex</span>
                            </button>
                            <button mat-menu-item type="button" (click)="confirmDelete(row)">
                              <mat-icon>delete_outline</mat-icon>
                              <span>Padam / Delete</span>
                            </button>
                          </mat-menu>
                        }
                      </div>
                    </td>
                  </ng-container>

                  <ng-container matColumnDef="detail">
                    <td mat-cell *matCellDef="let row" [attr.colspan]="columns.length">
                      @if (expanded().has(row.id)) {
                        <div class="detail">
                          <mat-icon aria-hidden="true">report</mat-icon>
                          <span>{{
                            row.error_message ?? 'Tiada butiran ralat / No error detail.'
                          }}</span>
                        </div>
                      }
                    </td>
                  </ng-container>

                  <tr mat-header-row *matHeaderRowDef="columns"></tr>
                  <tr mat-row *matRowDef="let row; columns: columns"></tr>
                  <tr
                    mat-row
                    class="detail-row"
                    *matRowDef="let row; columns: detailColumns; when: isFailed"
                  ></tr>
                </table>
              </div>

              <mat-paginator
                [length]="total()"
                [pageSize]="pageSize()"
                [pageIndex]="pageIndex()"
                [pageSizeOptions]="[25, 50, 100]"
                (page)="onPage($event)"
              />
            }
          </section>
        </div>
      </mat-drawer-content>
    </mat-drawer-container>

    <input #replaceInput type="file" (change)="onReplacePicked($event)" />
  `,
})
export class LibraryComponent {
  private readonly api = inject(ApiService);
  private readonly auth = inject(AuthService);
  private readonly dialog = inject(MatDialog);
  private readonly snack = inject(MatSnackBar);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly destroyRef = inject(DestroyRef);

  private readonly replaceInput = viewChild.required<ElementRef<HTMLInputElement>>('replaceInput');

  readonly isEditor = this.auth.isEditor;
  readonly columns = [
    'title',
    'dept',
    'uploader',
    'uploaded',
    'size',
    'status',
    'chunks',
    'actions',
  ];
  readonly detailColumns = ['detail'];

  readonly statusLabel = STATUS_LABEL;

  readonly rows = signal<LibraryRow[]>([]);
  readonly total = signal(0);
  readonly pageIndex = signal(0);
  readonly pageSize = signal(25);
  readonly loading = signal(false);
  readonly error = signal<string | null>(null);
  readonly departments = signal<Department[]>([]);
  readonly expanded = signal<ReadonlySet<number>>(new Set<number>());
  readonly webSourceId = signal<number | null>(null);
  readonly drawerOpen = signal(false);

  /** Only an administrator may list soft-deleted documents (the API answers 403). */
  readonly statusOptions = computed<DocStatus[]>(() =>
    this.auth.isAdmin()
      ? ['pending', 'processing', 'ready', 'failed', 'deleted']
      : ['pending', 'processing', 'ready', 'failed'],
  );

  readonly filters = new FormGroup({
    dept: new FormControl<number | null>(null),
    status: new FormControl<DocStatus | null>(null),
    origin: new FormControl<'upload' | 'web' | null>(null),
    q: new FormControl('', { nonNullable: true }),
  });

  private readonly replaceTarget = signal<number | null>(null);
  private readonly reloadRequests = new Subject<void>();

  /** `when` predicate for the error detail row; identity must stay stable for the table. */
  readonly isFailed = (_index: number, row: DocumentRow): boolean => row.status === 'failed';

  constructor() {
    this.api
      .departments()
      .pipe(takeUntilDestroyed())
      .subscribe({
        next: (list) => this.departments.set(list),
        error: () => this.notify('Senarai jabatan gagal dimuat / Failed to load departments.'),
      });

    this.filters.controls.q.valueChanges
      .pipe(debounceTime(300), distinctUntilChanged(), takeUntilDestroyed())
      .subscribe(() => {
        this.pageIndex.set(0);
        this.reload();
      });

    merge(
      this.filters.controls.dept.valueChanges,
      this.filters.controls.status.valueChanges,
      this.filters.controls.origin.valueChanges,
    )
      .pipe(takeUntilDestroyed())
      .subscribe(() => {
        this.pageIndex.set(0);
        this.reload();
      });

    // Every filter change and every mutation pushes here; switchMap drops the response of a
    // request the user has already superseded.
    this.reloadRequests
      .pipe(
        tap(() => {
          this.loading.set(true);
          this.error.set(null);
        }),
        switchMap(() =>
          this.api
            .documents({
              dept_id: this.filters.controls.dept.value ?? undefined,
              status: this.filters.controls.status.value ?? undefined,
              origin: this.filters.controls.origin.value ?? undefined,
              web_source_id: this.webSourceId() ?? undefined,
              q: this.filters.controls.q.value.trim() || undefined,
              page: this.pageIndex() + 1,
              page_size: this.pageSize(),
            })
            .pipe(
              catchError((err: HttpErrorResponse) => {
                this.loading.set(false);
                this.error.set(apiDetail(err, 'Senarai gagal dimuat / Failed to load the list'));
                return EMPTY;
              }),
            ),
        ),
        takeUntilDestroyed(),
      )
      .subscribe((page) => {
        this.rows.set(page.items.map(toRow));
        this.total.set(page.total);
        this.loading.set(false);
      });

    // The web-sources page links here with `?web_source_id=`; react to it as navigation so
    // arriving on an already-mounted view still refilters.
    this.route.queryParamMap.pipe(takeUntilDestroyed()).subscribe((params) => {
      const raw = params.get('web_source_id');
      const parsed = raw === null ? null : Number.parseInt(raw, 10);
      const next = parsed !== null && Number.isFinite(parsed) ? parsed : null;
      if (next !== this.webSourceId()) {
        this.webSourceId.set(next);
        this.pageIndex.set(0);
      }
      this.reload();
    });

    // Ingestion progress: follow every non-terminal row until it settles. The interval is
    // torn down with the component, so nothing keeps polling after navigation.
    interval(POLL_MS)
      .pipe(
        map(() =>
          this.rows()
            .filter((row) => row.status === 'pending' || row.status === 'processing')
            .map((row) => row.id),
        ),
        filter((ids) => ids.length > 0),
        switchMap((ids) =>
          forkJoin(ids.map((id) => this.api.document(id).pipe(catchError(() => of(null))))),
        ),
        takeUntilDestroyed(),
      )
      .subscribe((updates) => {
        const fresh = new Map<number, DocumentRow>();
        for (const row of updates) if (row) fresh.set(row.id, row);
        if (fresh.size === 0) return;
        this.rows.update((rows) =>
          rows.map((row) => {
            const next = fresh.get(row.id);
            return next ? toRow(next) : row;
          }),
        );
      });
  }

  reload(): void {
    this.reloadRequests.next();
  }

  onPage(event: PageEvent): void {
    this.pageIndex.set(event.pageIndex);
    this.pageSize.set(event.pageSize);
    this.reload();
  }

  clearWebSourceFilter(): void {
    void this.router.navigate([], {
      relativeTo: this.route,
      queryParams: { web_source_id: null },
      queryParamsHandling: 'merge',
    });
  }

  toggleDetail(id: number): void {
    const next = new Set(this.expanded());
    if (!next.delete(id)) next.add(id);
    this.expanded.set(next);
  }

  download(row: DocumentRow): void {
    this.api
      .downloadDocument(row.id)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (blob) => saveBlob(blob, row.original_filename),
        error: (err: HttpErrorResponse) =>
          this.notify(apiDetail(err, 'Muat turun gagal / Download failed')),
      });
  }

  openUpload(): void {
    this.dialog
      .open<UploadDialog, UploadDialogData, number>(UploadDialog, {
        data: {
          departments: this.departments(),
          defaultDeptId: this.filters.controls.dept.value,
        },
        autoFocus: 'dialog',
      })
      .afterClosed()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((createdId) => {
        if (createdId === undefined) return;
        this.notify(`Dokumen #${createdId} dimuat naik / uploaded. Pengindeksan bermula.`);
        this.pageIndex.set(0);
        this.reload();
      });
  }

  openEdit(row: DocumentRow): void {
    this.dialog
      .open<DocumentEditDialog, DocumentEditDialogData, DocumentRow>(DocumentEditDialog, {
        data: { doc: row, departments: this.departments() },
      })
      .afterClosed()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((updated) => {
        if (!updated) return;
        this.rows.update((rows) =>
          rows.map((row) => (row.id === updated.id ? toRow(updated) : row)),
        );
        this.notify('Dokumen dikemas kini / Document updated.');
      });
  }

  askReplace(row: DocumentRow): void {
    this.replaceTarget.set(row.id);
    this.replaceInput().nativeElement.click();
  }

  onReplacePicked(event: Event): void {
    const input = event.target;
    if (!(input instanceof HTMLInputElement)) return;
    const picked = input.files?.item(0);
    const targetId = this.replaceTarget();
    input.value = '';
    if (!picked || targetId === null) return;

    const body = new FormData();
    body.append('file', picked, picked.name);
    this.api
      .replaceDocumentFile(targetId, body)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => {
          this.notify('Fail diganti / File replaced. Pengindeksan semula bermula.');
          this.reload();
        },
        error: (err: HttpErrorResponse) =>
          this.notify(apiDetail(err, 'Gantian fail gagal / Replace failed')),
      });
  }

  reindex(row: DocumentRow): void {
    this.api
      .reindexDocument(row.id)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => {
          this.notify(`“${row.title}” dibaris gilir untuk indeks semula / queued for reindex.`);
          this.reload();
        },
        error: (err: HttpErrorResponse) =>
          this.notify(apiDetail(err, 'Indeks semula gagal / Reindex failed')),
      });
  }

  confirmDelete(row: DocumentRow): void {
    this.dialog
      .open<ConfirmDialog, ConfirmData, ConfirmResult>(ConfirmDialog, {
        data: {
          title: 'Padam dokumen / Delete document',
          message:
            `“${row.title}” akan dipadam bersama ${row.chunk_count} cebisannya. ` +
            'Fail dipindahkan ke storan sampah dan boleh dipulihkan oleh pentadbir sistem.',
          confirmLabel: 'Padam / Delete',
          destructive: true,
        },
      })
      .afterClosed()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((result) => {
        if (!result?.confirmed) return;
        this.api
          .deleteDocument(row.id)
          .pipe(takeUntilDestroyed(this.destroyRef))
          .subscribe({
            next: () => {
              this.notify('Dokumen dipadam / Document deleted.');
              this.reload();
            },
            error: (err: HttpErrorResponse) =>
              this.notify(apiDetail(err, 'Padam gagal / Delete failed')),
          });
      });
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
