import { DatePipe, DecimalPipe } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, DestroyRef, computed, inject, input, output, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { provideNativeDateAdapter } from '@angular/material/core';
import { MatDatepickerModule } from '@angular/material/datepicker';
import { MatDialog } from '@angular/material/dialog';
import { MatExpansionModule } from '@angular/material/expansion';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatPaginatorModule, PageEvent } from '@angular/material/paginator';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';
import { MatSlideToggle, MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatSnackBar } from '@angular/material/snack-bar';
import { MatTableModule } from '@angular/material/table';
import { MatTabsModule } from '@angular/material/tabs';
import { MatTooltipModule } from '@angular/material/tooltip';
import { Subject, debounceTime } from 'rxjs';

import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import {
  Curated,
  Department,
  ImportReport,
  MatchedBy,
  QueryLog,
  Rating,
  User,
} from '../../core/models';
import { ConfirmData, ConfirmDialog, ConfirmResult } from '../../shared/confirm.dialog';
import { saveBlob } from '../../shared/download';
import { MarkdownComponent } from '../../shared/markdown.component';
import { RatingComponent } from '../../shared/rating.component';
import { CurateDialog, CurateDialogData } from './curate.dialog';
import { QaImportDialog, QaImportDialogData } from './qa-import.dialog';
import { StatsStripComponent } from './stats-strip.component';

const RATING_PILL: Record<Rating, { label: string; modifier: string }> = {
  correct: { label: 'Betul', modifier: 'is-ok' },
  partial: { label: 'Separa', modifier: 'is-warn' },
  wrong: { label: 'Salah', modifier: 'is-bad' },
};

const MATCHED_BY: Record<MatchedBy, string> = {
  vector: 'Vektor',
  keyword: 'Kata kunci',
  both: 'Kedua-dua',
};

const SOURCE_LABEL: Record<Curated['source'], string> = {
  manual: 'Manual',
  import: 'Import',
};

interface CuratedRow extends Curated {
  sourceLabel: string;
}

/** Local date, not UTC: `toISOString()` would shift a Malaysian midnight to the day before. */
function isoDate(value: Date): string {
  const month = `${value.getMonth() + 1}`.padStart(2, '0');
  const day = `${value.getDate()}`.padStart(2, '0');
  return `${value.getFullYear()}-${month}-${day}`;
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

/**
 * One logged answer: collapsed it is a scannable line, expanded it is the whole record —
 * question, stored answer, stored citations, the shared rating control and the route into
 * curation. Used by both the history tab and the needs-review queue so a reviewer never
 * has to learn two layouts.
 */
@Component({
  selector: 'app-query-card',
  imports: [
    DatePipe,
    DecimalPipe,
    MarkdownComponent,
    RatingComponent,
    MatButtonModule,
    MatExpansionModule,
    MatIconModule,
    MatTooltipModule,
  ],
  styles: `
    :host {
      display: block;
    }
    mat-expansion-panel {
      background: var(--rag-paper-raised);
      border: 1px solid var(--rag-line);
      border-radius: var(--rag-radius) !important;
      box-shadow: none !important;
      margin-bottom: 0.5rem;
    }
    .head {
      display: flex;
      flex-direction: column;
      min-width: 0;
      gap: 0.15rem;
    }
    .stamp {
      font-family: var(--rag-mono-font);
      font-size: 0.72rem;
      color: var(--rag-ink-soft);
    }
    .q-line {
      font-family: var(--rag-display-font);
      font-size: 1rem;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      max-width: 100%;
    }
    mat-panel-description {
      flex-grow: 0;
      align-items: center;
      gap: 0.5rem;
      flex-wrap: wrap;
      justify-content: flex-end;
      color: var(--rag-ink-soft);
      font-size: 0.76rem;
    }
    .meta {
      font-family: var(--rag-mono-font);
      font-size: 0.72rem;
      white-space: nowrap;
    }
    .question-full {
      font-family: var(--rag-display-font);
      font-size: 1.08rem;
      line-height: 1.4;
      margin: 0 0 1rem;
      padding-left: 0.75rem;
      border-left: 3px solid var(--rag-accent);
    }
    .answer {
      border-top: 1px solid var(--rag-line);
      padding-top: 0.9rem;
    }
    .no-answer {
      color: var(--rag-ink-soft);
      font-size: 0.88rem;
    }
    .cites {
      list-style: none;
      margin: 0.5rem 0 0;
      padding: 0;
      border-top: 1px solid var(--rag-line);
    }
    .cites li {
      padding: 0.55rem 0;
      border-bottom: 1px solid var(--rag-line);
    }
    .cites li:last-child {
      border-bottom: 0;
    }
    .cite-head {
      display: flex;
      gap: 0.5rem;
      align-items: baseline;
      flex-wrap: wrap;
    }
    .cite-n {
      color: var(--rag-accent);
      font-size: 0.78rem;
    }
    .cite-title {
      font-weight: 500;
    }
    .cite-meta {
      color: var(--rag-ink-soft);
      font-size: 0.72rem;
    }
    .cite-snippet {
      color: var(--rag-ink-soft);
      font-size: 0.82rem;
      margin: 0.2rem 0 0;
      display: -webkit-box;
      -webkit-line-clamp: 3;
      -webkit-box-orient: vertical;
      overflow: hidden;
    }
    .footer {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 1rem;
      flex-wrap: wrap;
      margin-top: 1rem;
      padding-top: 0.75rem;
      border-top: 1px solid var(--rag-line);
    }
    .err {
      color: var(--rag-bad);
      font-size: 0.82rem;
      margin: 0.5rem 0 0;
    }
  `,
  template: `
    <mat-expansion-panel collapsedHeight="4.75rem" expandedHeight="4.75rem">
      <mat-expansion-panel-header>
        <mat-panel-title>
          <span class="head">
            <span class="stamp">
              {{ row().asked_at | date: 'dd MMM yyyy, HH:mm' }} · {{ row().username ?? 'pengguna #' + row().user_id }}
            </span>
            <span class="q-line">{{ row().question }}</span>
          </span>
        </mat-panel-title>
        <mat-panel-description>
          <span class="meta">{{ row().model }}</span>
          @if (row().latency_ms) {
            <span class="meta">{{ row().latency_ms }} ms</span>
          }
          @if (latest(); as rating) {
            <span class="rag-pill {{ ratingPill[rating].modifier }}">
              {{ ratingPill[rating].label }}
            </span>
          } @else {
            <span class="rag-pill">Belum dinilai</span>
          }
          @if (curated()) {
            <span class="rag-pill is-ok" matTooltip="Ada jawapan disahkan">Disahkan</span>
          }
        </mat-panel-description>
      </mat-expansion-panel-header>

      <ng-template matExpansionPanelContent>
        <p class="question-full">{{ row().question }}</p>

        <div class="answer">
          @if (row().answer_md) {
            <app-markdown [markdown]="row().answer_md ?? ''" [showSources]="false" />
          } @else if (row().error) {
            <p class="err">{{ row().error }}</p>
          } @else {
            <p class="no-answer">Tiada jawapan disimpan / No stored answer.</p>
          }
        </div>

        @if (citations().length) {
          <p class="rag-eyebrow">Sumber ({{ citations().length }})</p>
          <ol class="cites">
            @for (cite of citations(); track cite.chunk_id) {
              <li>
                <div class="cite-head">
                  <span class="cite-n rag-mono">[{{ cite.n }}]</span>
                  <span class="cite-title">{{ cite.title }}</span>
                  <span class="cite-meta rag-mono">
                    @if (cite.page_no) {
                      hlm. {{ cite.page_no }} ·
                    }
                    {{ matchedBy[cite.matched_by] }} · {{ cite.score | number: '1.3-3' }}
                  </span>
                </div>
                <p class="cite-snippet">{{ cite.snippet }}</p>
              </li>
            }
          </ol>
        }

        <div class="footer">
          <app-rating
            [queryId]="row().id"
            [current]="mine()"
            [busy]="rating()"
            (rated)="rate($event)"
          />
          <button mat-stroked-button (click)="curate()">
            <mat-icon>fact_check</mat-icon>
            Perbaiki jawapan / Curate
          </button>
        </div>
        @if (error(); as message) {
          <p class="err">{{ message }}</p>
        }
      </ng-template>
    </mat-expansion-panel>
  `,
})
export class QueryCardComponent {
  private readonly api = inject(ApiService);
  private readonly dialog = inject(MatDialog);
  private readonly snack = inject(MatSnackBar);
  private readonly destroyRef = inject(DestroyRef);

  readonly row = input.required<QueryLog>();
  readonly departments = input<Department[]>([]);
  /** Emitted after a rating or a curation so the owning list can refresh its counters. */
  readonly changed = output<void>();

  readonly ratingPill = RATING_PILL;
  readonly matchedBy = MATCHED_BY;

  readonly rating = signal(false);
  readonly error = signal<string | null>(null);
  private readonly ownRating = signal<Rating | null>(null);
  private readonly justCurated = signal(false);

  readonly citations = computed(() => this.row().citations ?? []);
  readonly mine = computed(() => this.ownRating() ?? this.row().my_rating ?? null);
  readonly latest = computed(() => this.ownRating() ?? this.row().latest_rating ?? null);
  readonly curated = computed(() => this.justCurated() || this.row().has_curated);

  rate(event: { queryId: number; rating: Rating; comment?: string }): void {
    this.rating.set(true);
    this.error.set(null);
    this.api
      .rateAnswer({ query_id: event.queryId, rating: event.rating, comment: event.comment })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => {
          this.rating.set(false);
          this.ownRating.set(event.rating);
          this.snack.open('Penilaian disimpan / Rating saved', 'Tutup', { duration: 3000 });
          this.changed.emit();
        },
        error: (err: unknown) => {
          this.rating.set(false);
          const message = detailOf(err, 'Gagal menyimpan penilaian / Could not save the rating');
          this.error.set(message);
          this.snack.open(message, 'Tutup', { duration: 6000 });
        },
      });
  }

  curate(): void {
    const data: CurateDialogData = {
      curated: null,
      query: this.row(),
      departments: this.departments(),
    };
    this.dialog
      .open<CurateDialog, CurateDialogData, Curated>(CurateDialog, { data })
      .afterClosed()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((saved) => {
        if (!saved) return;
        this.justCurated.set(true);
        this.snack.open('Jawapan disahkan disimpan / Verified answer saved', 'Tutup', {
          duration: 4000,
        });
        this.changed.emit();
      });
  }
}

/**
 * Tab 1 — the searchable history of everything that was asked, newest first.
 */
@Component({
  selector: 'app-review-history',
  providers: [provideNativeDateAdapter()],
  imports: [
    FormsModule,
    QueryCardComponent,
    MatButtonModule,
    MatDatepickerModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
    MatPaginatorModule,
    MatProgressBarModule,
    MatSelectModule,
  ],
  styles: `
    .filters {
      display: flex;
      flex-wrap: wrap;
      gap: 0.75rem;
      align-items: flex-start;
      padding: 0.9rem 1rem;
      border: 1px solid var(--rag-line);
      border-radius: var(--rag-radius);
      background: var(--rag-paper-raised);
      margin-bottom: 1rem;
    }
    .filters mat-form-field {
      min-width: 10rem;
    }
    .filters .wide {
      flex: 1;
      min-width: 16rem;
    }
    .hint {
      color: var(--rag-warn);
      font-size: 0.78rem;
      margin: 0.25rem 0 0;
      flex-basis: 100%;
    }
    .count {
      color: var(--rag-ink-soft);
      font-family: var(--rag-mono-font);
      font-size: 0.76rem;
      margin: 0 0 0.5rem;
    }
    .err {
      color: var(--rag-bad);
      margin: 0;
    }
  `,
  template: `
    <div class="filters">
      <mat-form-field appearance="outline" subscriptSizing="dynamic">
        <mat-label>Dari / From</mat-label>
        <input matInput [matDatepicker]="fromPicker" name="from" [(ngModel)]="from" (dateChange)="apply()" />
        <mat-datepicker-toggle matIconSuffix [for]="fromPicker" />
        <mat-datepicker #fromPicker />
      </mat-form-field>

      <mat-form-field appearance="outline" subscriptSizing="dynamic">
        <mat-label>Hingga / To</mat-label>
        <input matInput [matDatepicker]="toPicker" name="to" [(ngModel)]="to" (dateChange)="apply()" />
        <mat-datepicker-toggle matIconSuffix [for]="toPicker" />
        <mat-datepicker #toPicker />
      </mat-form-field>

      <mat-form-field appearance="outline" subscriptSizing="dynamic">
        <mat-label>Pengguna (ID / nama)</mat-label>
        <input matInput name="who" [(ngModel)]="who" (ngModelChange)="apply()" autocomplete="off" />
      </mat-form-field>

      <mat-form-field appearance="outline" subscriptSizing="dynamic">
        <mat-label>Jabatan</mat-label>
        <mat-select name="deptId" [(ngModel)]="deptId" (ngModelChange)="apply()">
          <mat-option [value]="null">Semua</mat-option>
          @for (dept of departments(); track dept.id) {
            <mat-option [value]="dept.id">{{ dept.code }}</mat-option>
          }
        </mat-select>
      </mat-form-field>

      <mat-form-field appearance="outline" subscriptSizing="dynamic">
        <mat-label>Penilaian</mat-label>
        <mat-select name="rating" [(ngModel)]="rating" (ngModelChange)="apply()">
          <mat-option value="any">Semua</mat-option>
          <mat-option value="up">Betul</mat-option>
          <mat-option value="partial">Separa</mat-option>
          <mat-option value="down">Salah</mat-option>
          <mat-option value="unrated">Belum dinilai</mat-option>
        </mat-select>
      </mat-form-field>

      <mat-form-field appearance="outline" subscriptSizing="dynamic">
        <mat-label>Jawapan disahkan</mat-label>
        <mat-select name="curated" [(ngModel)]="curated" (ngModelChange)="apply()">
          <mat-option value="any">Semua</mat-option>
          <mat-option value="yes">Ada</mat-option>
          <mat-option value="no">Tiada</mat-option>
        </mat-select>
      </mat-form-field>

      <mat-form-field appearance="outline" subscriptSizing="dynamic" class="wide">
        <mat-label>Cari teks soalan / Search</mat-label>
        <input matInput name="q" [(ngModel)]="q" (ngModelChange)="apply()" autocomplete="off" />
        <mat-icon matSuffix>search</mat-icon>
      </mat-form-field>

      <button mat-button (click)="reset()">
        <mat-icon>filter_alt_off</mat-icon>
        Kosongkan / Clear
      </button>

      @if (unknownUser()) {
        <p class="hint">
          Nama pengguna tidak dikenali — penapis pengguna diabaikan / Unknown username, that
          filter was ignored.
        </p>
      }
    </div>

    @if (loading()) {
      <mat-progress-bar mode="indeterminate" />
    }
    @if (error(); as message) {
      <div class="rag-empty">
        <p class="err">{{ message }}</p>
        <button mat-stroked-button (click)="load()">Cuba lagi / Retry</button>
      </div>
    } @else if (!loading() && rows().length === 0) {
      <div class="rag-empty">
        <p>Tiada soalan sepadan / No questions match these filters.</p>
      </div>
    } @else {
      <p class="count">{{ total() }} soalan</p>
      @for (row of rows(); track row.id) {
        <app-query-card [row]="row" [departments]="departments()" (changed)="load()" />
      }
      <mat-paginator
        [length]="total()"
        [pageSize]="pageSize()"
        [pageIndex]="page() - 1"
        [pageSizeOptions]="[10, 20, 50]"
        (page)="onPage($event)"
      />
    }
  `,
})
export class ReviewHistoryComponent {
  private readonly api = inject(ApiService);
  private readonly auth = inject(AuthService);
  private readonly destroyRef = inject(DestroyRef);

  readonly departments = input<Department[]>([]);

  readonly rows = signal<QueryLog[]>([]);
  readonly total = signal(0);
  readonly page = signal(1);
  readonly pageSize = signal(20);
  readonly loading = signal(true);
  readonly error = signal<string | null>(null);
  readonly unknownUser = signal(false);

  private readonly users = signal<User[]>([]);
  private readonly apply$ = new Subject<void>();

  from: Date | null = null;
  to: Date | null = null;
  who = '';
  deptId: number | null = null;
  rating = 'any';
  curated = 'any';
  q = '';

  constructor() {
    this.apply$.pipe(debounceTime(300), takeUntilDestroyed(this.destroyRef)).subscribe(() => {
      this.page.set(1);
      this.load();
    });
    // Usernames can only be resolved to ids by an admin; editors filter by id.
    if (this.auth.isAdmin()) {
      this.api
        .users()
        .pipe(takeUntilDestroyed(this.destroyRef))
        .subscribe({ next: (users) => this.users.set(users), error: () => this.users.set([]) });
    }
    this.load();
  }

  apply(): void {
    this.apply$.next();
  }

  reset(): void {
    this.from = null;
    this.to = null;
    this.who = '';
    this.deptId = null;
    this.rating = 'any';
    this.curated = 'any';
    this.q = '';
    this.page.set(1);
    this.load();
  }

  onPage(event: PageEvent): void {
    this.page.set(event.pageIndex + 1);
    this.pageSize.set(event.pageSize);
    this.load();
  }

  load(): void {
    this.loading.set(true);
    this.error.set(null);
    this.api
      .queries({
        from: this.from ? isoDate(this.from) : undefined,
        to: this.to ? isoDate(this.to) : undefined,
        user_id: this.resolveUser(),
        dept_id: this.deptId ?? undefined,
        rating: this.rating === 'any' ? undefined : this.rating,
        curated: this.curated === 'any' ? undefined : this.curated,
        q: this.q.trim() === '' ? undefined : this.q.trim(),
        page: this.page(),
        page_size: this.pageSize(),
      })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (page) => {
          this.rows.set(page.items);
          this.total.set(page.total);
          this.loading.set(false);
        },
        error: (err: unknown) => {
          this.loading.set(false);
          this.error.set(detailOf(err, 'Gagal memuatkan sejarah / Could not load the history'));
        },
      });
  }

  /** Accepts a raw id or a username; unresolvable names drop the filter and warn. */
  private resolveUser(): number | undefined {
    const term = this.who.trim();
    this.unknownUser.set(false);
    if (term === '') return undefined;
    if (/^\d+$/.test(term)) return Number(term);
    const needle = term.toLowerCase();
    const match = this.users().find(
      (user) =>
        user.username.toLowerCase() === needle || user.full_name.toLowerCase().includes(needle),
    );
    if (match) return match.id;
    this.unknownUser.set(true);
    return undefined;
  }
}

/**
 * Tab 2 — the queue: answers rated wrong or partly correct that nobody has curated yet,
 * oldest first so nothing rots at the bottom.
 */
@Component({
  selector: 'app-review-queue',
  imports: [
    QueryCardComponent,
    MatButtonModule,
    MatIconModule,
    MatPaginatorModule,
    MatProgressBarModule,
  ],
  styles: `
    .lede {
      display: flex;
      gap: 0.6rem;
      align-items: flex-start;
      color: var(--rag-ink-soft);
      font-size: 0.86rem;
      margin: 0 0 1rem;
      max-width: 78ch;
    }
    .count {
      color: var(--rag-ink-soft);
      font-family: var(--rag-mono-font);
      font-size: 0.76rem;
      margin: 0 0 0.5rem;
    }
    .err {
      color: var(--rag-bad);
      margin: 0;
    }
    .head-row {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 1rem;
    }
  `,
  template: `
    <div class="head-row">
      <p class="lede">
        <mat-icon>rule</mat-icon>
        Jawapan yang dinilai <strong>salah</strong> atau <strong>separa betul</strong> dan belum
        mempunyai jawapan disahkan. Yang paling lama didahulukan. / Answers rated wrong or partly
        correct with no verified answer yet, oldest first.
      </p>
      <button mat-stroked-button (click)="load()">
        <mat-icon>refresh</mat-icon>
        Muat semula
      </button>
    </div>

    @if (loading()) {
      <mat-progress-bar mode="indeterminate" />
    }
    @if (error(); as message) {
      <div class="rag-empty">
        <p class="err">{{ message }}</p>
        <button mat-stroked-button (click)="load()">Cuba lagi / Retry</button>
      </div>
    } @else if (!loading() && rows().length === 0) {
      <div class="rag-empty">
        <p>Tiada yang perlu disemak / Nothing waiting for review.</p>
      </div>
    } @else {
      <p class="count">{{ total() }} dalam baris gilir</p>
      @for (row of rows(); track row.id) {
        <app-query-card [row]="row" [departments]="departments()" (changed)="load()" />
      }
      <mat-paginator
        [length]="total()"
        [pageSize]="pageSize()"
        [pageIndex]="page() - 1"
        [pageSizeOptions]="[10, 20, 50]"
        (page)="onPage($event)"
      />
    }
  `,
})
export class ReviewQueueComponent {
  private readonly api = inject(ApiService);
  private readonly destroyRef = inject(DestroyRef);

  readonly departments = input<Department[]>([]);

  readonly rows = signal<QueryLog[]>([]);
  readonly total = signal(0);
  readonly page = signal(1);
  readonly pageSize = signal(20);
  readonly loading = signal(true);
  readonly error = signal<string | null>(null);

  constructor() {
    this.load();
  }

  onPage(event: PageEvent): void {
    this.page.set(event.pageIndex + 1);
    this.pageSize.set(event.pageSize);
    this.load();
  }

  load(): void {
    this.loading.set(true);
    this.error.set(null);
    this.api
      .reviewQueue({ page: this.page(), page_size: this.pageSize() })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (page) => {
          this.rows.set(page.items);
          this.total.set(page.total);
          this.loading.set(false);
        },
        error: (err: unknown) => {
          this.loading.set(false);
          this.error.set(detailOf(err, 'Gagal memuatkan baris gilir / Could not load the queue'));
        },
      });
  }
}

/**
 * Tab 3 — the verified question-and-answer library: what the system answers from before it
 * consults documents. Rows arrive either from curation (`manual`) or from an XLSX import.
 */
@Component({
  selector: 'app-qa-library',
  imports: [
    DatePipe,
    FormsModule,
    MatButtonModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
    MatPaginatorModule,
    MatProgressBarModule,
    MatSelectModule,
    MatSlideToggleModule,
    MatTableModule,
    MatTooltipModule,
  ],
  styles: `
    .bar {
      display: flex;
      flex-wrap: wrap;
      gap: 0.75rem;
      align-items: center;
      padding: 0.9rem 1rem;
      border: 1px solid var(--rag-line);
      border-radius: var(--rag-radius);
      background: var(--rag-paper-raised);
      margin-bottom: 1rem;
    }
    .bar mat-form-field {
      min-width: 9.5rem;
    }
    .bar .wide {
      flex: 1;
      min-width: 15rem;
    }
    .spacer {
      flex: 1;
    }
    .table-wrap {
      overflow-x: auto;
      border: 1px solid var(--rag-line);
      border-radius: var(--rag-radius);
      background: var(--rag-paper-raised);
    }
    table {
      width: 100%;
      background: transparent;
    }
    .question {
      font-family: var(--rag-display-font);
      font-size: 0.98rem;
      display: -webkit-box;
      -webkit-line-clamp: 2;
      -webkit-box-orient: vertical;
      overflow: hidden;
      max-width: 42rem;
    }
    .badge {
      font-family: var(--rag-mono-font);
      font-size: 0.7rem;
      letter-spacing: 0.05em;
      padding: 0.12rem 0.45rem;
      border: 1px solid var(--rag-line);
      border-radius: var(--rag-radius);
    }
    .badge.manual {
      background: var(--rag-accent-soft);
      color: var(--rag-accent);
    }
    .badge.import {
      background: color-mix(in srgb, var(--rag-warm) 12%, transparent);
      color: var(--rag-warm);
    }
    .code {
      font-family: var(--rag-mono-font);
      font-size: 0.8rem;
    }
    .stamp {
      font-family: var(--rag-mono-font);
      font-size: 0.76rem;
      color: var(--rag-ink-soft);
      white-space: nowrap;
    }
    .none {
      color: var(--rag-ink-soft);
    }
    .col-actions {
      width: 4.5rem;
      text-align: right;
    }
    .err {
      color: var(--rag-bad);
      margin: 0;
    }
    .inactive td {
      opacity: 0.6;
    }
  `,
  template: `
    <div class="bar">
      <mat-form-field appearance="outline" subscriptSizing="dynamic">
        <mat-label>Jabatan</mat-label>
        <mat-select name="deptId" [(ngModel)]="deptId" (ngModelChange)="apply()">
          <mat-option [value]="null">Semua</mat-option>
          @for (dept of departments(); track dept.id) {
            <mat-option [value]="dept.id">{{ dept.code }}</mat-option>
          }
        </mat-select>
      </mat-form-field>

      <mat-form-field appearance="outline" subscriptSizing="dynamic">
        <mat-label>Sumber</mat-label>
        <mat-select name="source" [(ngModel)]="source" (ngModelChange)="apply()">
          <mat-option value="any">Semua</mat-option>
          <mat-option value="manual">Manual</mat-option>
          <mat-option value="import">Import</mat-option>
        </mat-select>
      </mat-form-field>

      <mat-form-field appearance="outline" subscriptSizing="dynamic">
        <mat-label>Status</mat-label>
        <mat-select name="active" [(ngModel)]="active" (ngModelChange)="apply()">
          <mat-option value="any">Semua</mat-option>
          <mat-option value="active">Aktif</mat-option>
          <mat-option value="inactive">Nyahaktif</mat-option>
        </mat-select>
      </mat-form-field>

      <mat-form-field appearance="outline" subscriptSizing="dynamic" class="wide">
        <mat-label>Cari soalan / Search</mat-label>
        <input matInput name="q" [(ngModel)]="q" (ngModelChange)="apply()" autocomplete="off" />
        <mat-icon matSuffix>search</mat-icon>
      </mat-form-field>

      <span class="spacer"></span>

      <button mat-button [disabled]="downloading()" (click)="template()">
        <mat-icon>download</mat-icon>
        Muat turun templat / Download template
      </button>
      <button mat-flat-button (click)="importXlsx()">
        <mat-icon>upload_file</mat-icon>
        Import XLSX
      </button>
    </div>

    @if (loading()) {
      <mat-progress-bar mode="indeterminate" />
    }
    @if (error(); as message) {
      <div class="rag-empty">
        <p class="err">{{ message }}</p>
        <button mat-stroked-button (click)="load()">Cuba lagi / Retry</button>
      </div>
    } @else if (!loading() && rows().length === 0) {
      <div class="rag-empty">
        <p>Tiada jawapan disahkan / No verified answers yet.</p>
        <button mat-flat-button (click)="importXlsx()">Import XLSX</button>
      </div>
    } @else {
      <div class="table-wrap">
        <table mat-table [dataSource]="viewRows()">
          <ng-container matColumnDef="question">
            <th mat-header-cell *matHeaderCellDef>Soalan</th>
            <td mat-cell *matCellDef="let row">
              <div class="question">{{ row.question }}</div>
            </td>
          </ng-container>

          <ng-container matColumnDef="dept">
            <th mat-header-cell *matHeaderCellDef>Jabatan</th>
            <td mat-cell *matCellDef="let row">
              <span class="code">{{ row.dept_code ?? '#' + row.dept_id }}</span>
            </td>
          </ng-container>

          <ng-container matColumnDef="source">
            <th mat-header-cell *matHeaderCellDef>Sumber</th>
            <td mat-cell *matCellDef="let row">
              <span class="badge {{ row.source }}">{{ row.sourceLabel }}</span>
            </td>
          </ng-container>

          <ng-container matColumnDef="in_eval">
            <th mat-header-cell *matHeaderCellDef>Eval</th>
            <td mat-cell *matCellDef="let row">
              @if (row.in_eval) {
                <span class="rag-pill is-ok" matTooltip="Dalam set penilaian">Eval</span>
              } @else {
                <span class="none">—</span>
              }
            </td>
          </ng-container>

          <ng-container matColumnDef="updated_at">
            <th mat-header-cell *matHeaderCellDef>Dikemas kini</th>
            <td mat-cell *matCellDef="let row">
              <span class="stamp">{{ row.updated_at | date: 'dd MMM yyyy, HH:mm' }}</span>
            </td>
          </ng-container>

          <ng-container matColumnDef="is_active">
            <th mat-header-cell *matHeaderCellDef>Aktif</th>
            <td mat-cell *matCellDef="let row">
              <mat-slide-toggle
                #toggle="matSlideToggle"
                [checked]="row.is_active"
                [disabled]="busyId() === row.id"
                (change)="toggleActive(row, toggle)"
              />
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
            </td>
          </ng-container>

          <tr mat-header-row *matHeaderRowDef="columns"></tr>
          <tr
            mat-row
            *matRowDef="let row; columns: columns"
            [class.inactive]="!row.is_active"
          ></tr>
        </table>
      </div>
      <mat-paginator
        [length]="total()"
        [pageSize]="pageSize()"
        [pageIndex]="page() - 1"
        [pageSizeOptions]="[10, 20, 50]"
        (page)="onPage($event)"
      />
    }
  `,
})
export class QaLibraryComponent {
  private readonly api = inject(ApiService);
  private readonly dialog = inject(MatDialog);
  private readonly snack = inject(MatSnackBar);
  private readonly destroyRef = inject(DestroyRef);

  readonly departments = input<Department[]>([]);

  readonly columns = [
    'question',
    'dept',
    'source',
    'in_eval',
    'updated_at',
    'is_active',
    'actions',
  ];

  readonly rows = signal<Curated[]>([]);
  /** Rows with their source badge resolved, so the template does no lookups. */
  readonly viewRows = computed<CuratedRow[]>(() =>
    this.rows().map((row) => ({ ...row, sourceLabel: SOURCE_LABEL[row.source] })),
  );
  readonly total = signal(0);
  readonly page = signal(1);
  readonly pageSize = signal(20);
  readonly loading = signal(true);
  readonly error = signal<string | null>(null);
  readonly busyId = signal<number | null>(null);
  readonly downloading = signal(false);

  private readonly apply$ = new Subject<void>();

  deptId: number | null = null;
  source = 'any';
  active = 'active';
  q = '';

  constructor() {
    this.apply$.pipe(debounceTime(300), takeUntilDestroyed(this.destroyRef)).subscribe(() => {
      this.page.set(1);
      this.load();
    });
    this.load();
  }

  apply(): void {
    this.apply$.next();
  }

  onPage(event: PageEvent): void {
    this.page.set(event.pageIndex + 1);
    this.pageSize.set(event.pageSize);
    this.load();
  }

  load(): void {
    this.loading.set(true);
    this.error.set(null);
    this.api
      .curatedList({
        dept_id: this.deptId ?? undefined,
        source: this.source === 'any' ? undefined : this.source,
        q: this.q.trim() === '' ? undefined : this.q.trim(),
        is_active: this.active === 'any' ? undefined : this.active === 'active',
        page: this.page(),
        page_size: this.pageSize(),
      })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (page) => {
          this.rows.set(page.items);
          this.total.set(page.total);
          this.loading.set(false);
        },
        error: (err: unknown) => {
          this.loading.set(false);
          this.error.set(
            detailOf(err, 'Gagal memuatkan perpustakaan / Could not load the library'),
          );
        },
      });
  }

  edit(row: Curated): void {
    const data: CurateDialogData = { curated: row, query: null, departments: this.departments() };
    this.dialog
      .open<CurateDialog, CurateDialogData, Curated>(CurateDialog, { data })
      .afterClosed()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((saved) => {
        if (!saved) return;
        this.rows.update((rows) => rows.map((item) => (item.id === saved.id ? saved : item)));
        this.snack.open('Jawapan dikemas kini / Answer updated', 'Tutup', { duration: 4000 });
      });
  }

  importXlsx(): void {
    const data: QaImportDialogData = { departments: this.departments() };
    this.dialog
      .open<QaImportDialog, QaImportDialogData, ImportReport>(QaImportDialog, { data })
      .afterClosed()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((report) => {
        if (!report) return;
        if (report.created + report.updated > 0) this.load();
        this.snack.open(
          `Import: ${report.created} dicipta, ${report.updated} dikemas kini, ` +
            `${report.skipped} dilangkau, ${report.errors} ralat`,
          'Tutup',
          { duration: 6000 },
        );
      });
  }

  template(): void {
    this.downloading.set(true);
    this.api
      .curatedTemplate()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (blob) => {
          this.downloading.set(false);
          saveBlob(blob, 'templat-soalan-jawapan.xlsx');
        },
        error: (err: unknown) => {
          this.downloading.set(false);
          this.snack.open(
            detailOf(err, 'Gagal memuat turun templat / Could not fetch the template'),
            'Tutup',
            { duration: 6000 },
          );
        },
      });
  }

  toggleActive(row: Curated, toggle: MatSlideToggle): void {
    if (!row.is_active) {
      this.patch(row, { is_active: true }, 'Jawapan diaktifkan / Answer reactivated', toggle);
      return;
    }
    const data: ConfirmData = {
      title: 'Nyahaktif jawapan / Deactivate answer',
      message:
        'Jawapan ini tidak akan digunakan untuk soalan baharu. Ia kekal dalam senarai dan ' +
        'boleh diaktifkan semula. / It stops being used for new questions but stays listed ' +
        'and can be turned back on.',
      confirmLabel: 'Nyahaktif / Deactivate',
      destructive: true,
    };
    this.dialog
      .open<ConfirmDialog, ConfirmData, ConfirmResult>(ConfirmDialog, { data })
      .afterClosed()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((result) => {
        if (!result?.confirmed) {
          toggle.checked = row.is_active;
          return;
        }
        this.busyId.set(row.id);
        this.api
          .deleteCurated(row.id)
          .pipe(takeUntilDestroyed(this.destroyRef))
          .subscribe({
            next: () => {
              this.busyId.set(null);
              this.rows.update((rows) =>
                rows.map((item) => (item.id === row.id ? { ...item, is_active: false } : item)),
              );
              this.snack.open('Jawapan dinyahaktifkan / Answer deactivated', 'Tutup', {
                duration: 4000,
              });
              if (this.active === 'active') this.load();
            },
            error: (err: unknown) => {
              this.busyId.set(null);
              toggle.checked = row.is_active;
              this.snack.open(
                detailOf(err, 'Gagal menyahaktifkan jawapan / Could not deactivate the answer'),
                'Tutup',
                { duration: 6000 },
              );
            },
          });
      });
  }

  private patch(
    row: Curated,
    body: Partial<Curated>,
    success: string,
    toggle: MatSlideToggle,
  ): void {
    this.busyId.set(row.id);
    this.api
      .updateCurated(row.id, body)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (updated) => {
          this.busyId.set(null);
          this.rows.update((rows) => rows.map((item) => (item.id === updated.id ? updated : item)));
          this.snack.open(success, 'Tutup', { duration: 4000 });
        },
        error: (err: unknown) => {
          this.busyId.set(null);
          toggle.checked = row.is_active;
          this.snack.open(
            detailOf(err, 'Gagal mengemas kini jawapan / Could not update the answer'),
            'Tutup',
            { duration: 6000 },
          );
        },
      });
  }
}

/**
 * `/admin/review` — the feedback loop in one page: measure at the top, then read history,
 * work the queue, and keep the verified library.
 */
@Component({
  selector: 'app-review',
  imports: [
    StatsStripComponent,
    ReviewHistoryComponent,
    ReviewQueueComponent,
    QaLibraryComponent,
    MatButtonModule,
    MatProgressBarModule,
    MatTabsModule,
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
      max-width: 62ch;
      font-size: 0.88rem;
    }
    .tab-body {
      padding-top: 1.25rem;
    }
    .err {
      color: var(--rag-bad);
      margin: 0;
    }
  `,
  template: `
    <section class="rag-page">
      <div class="head-row">
        <div>
          <p class="rag-eyebrow">Kualiti jawapan</p>
          <h1>Semakan / Review</h1>
          <p class="lede">
            Nilai jawapan, perbaiki yang salah, dan simpan jawapan yang disahkan. Jawapan
            disahkan berkuat kuasa pada soalan berikutnya — tiada pengindeksan semula.
          </p>
        </div>
      </div>

      <app-stats-strip />

      @if (deptError(); as message) {
        <div class="rag-empty">
          <p class="err">{{ message }}</p>
          <button mat-stroked-button (click)="loadDepartments()">Cuba lagi / Retry</button>
        </div>
      } @else {
        @if (deptLoading()) {
          <mat-progress-bar mode="indeterminate" />
        }
        <mat-tab-group animationDuration="0ms" preserveContent>
          <mat-tab label="Sejarah / History">
            <ng-template matTabContent>
              <div class="tab-body">
                <app-review-history [departments]="departments()" />
              </div>
            </ng-template>
          </mat-tab>
          <mat-tab label="Perlu Semakan / Needs review">
            <ng-template matTabContent>
              <div class="tab-body">
                <app-review-queue [departments]="departments()" />
              </div>
            </ng-template>
          </mat-tab>
          <mat-tab label="Perpustakaan Soalan / Q&A Library">
            <ng-template matTabContent>
              <div class="tab-body">
                <app-qa-library [departments]="departments()" />
              </div>
            </ng-template>
          </mat-tab>
        </mat-tab-group>
      }
    </section>
  `,
})
export class ReviewComponent {
  private readonly api = inject(ApiService);
  private readonly destroyRef = inject(DestroyRef);

  readonly departments = signal<Department[]>([]);
  readonly deptLoading = signal(true);
  readonly deptError = signal<string | null>(null);

  constructor() {
    this.loadDepartments();
  }

  loadDepartments(): void {
    this.deptLoading.set(true);
    this.deptError.set(null);
    this.api
      .departments()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (rows) => {
          this.departments.set(rows.filter((dept) => dept.is_active));
          this.deptLoading.set(false);
        },
        error: (err: unknown) => {
          this.deptLoading.set(false);
          this.deptError.set(detailOf(err, 'Gagal memuatkan jabatan / Could not load departments'));
        },
      });
  }
}
