import { HttpErrorResponse } from '@angular/common/http';
import { DatePipe } from '@angular/common';
import { Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatTooltipModule } from '@angular/material/tooltip';

import { ApiService } from '../../core/api.service';
import { AdminStats, RatingDay } from '../../core/models';

interface Column {
  day: string;
  correctPct: number;
  partialPct: number;
  wrongPct: number;
  unratedPct: number;
  tip: string;
}

/**
 * The measurement header of `/admin/review`: counters, a 30-day rating histogram and the
 * two lists that tell an editor what to fix next — chunks the crowd voted down (better
 * source needed) and documents no answer has ever cited (wrong scope, or unread).
 * Drawn with plain CSS so no chart dependency enters the bundle.
 */
@Component({
  selector: 'app-stats-strip',
  imports: [DatePipe, MatButtonModule, MatIconModule, MatProgressBarModule, MatTooltipModule],
  styles: `
    :host {
      display: block;
      margin-bottom: 1.75rem;
    }
    .counters {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(9rem, 1fr));
      border: 1px solid var(--rag-line);
      border-radius: var(--rag-radius);
      background: var(--rag-paper-raised);
      overflow: hidden;
    }
    .counter {
      padding: 0.85rem 1rem;
      border-right: 1px solid var(--rag-line);
    }
    .counter:last-child {
      border-right: 0;
    }
    .counter .n {
      display: block;
      font-family: var(--rag-mono-font);
      font-size: 1.5rem;
      line-height: 1.15;
    }
    .counter .n.warn {
      color: var(--rag-warn);
    }
    .counter .n.bad {
      color: var(--rag-bad);
    }
    .counter .sub {
      color: var(--rag-ink-soft);
      font-size: 0.74rem;
    }
    .panels {
      display: grid;
      grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr) minmax(0, 1fr);
      gap: 1rem;
      margin-top: 1rem;
    }
    @media (max-width: 1024px) {
      .panels {
        grid-template-columns: minmax(0, 1fr);
      }
    }
    .panel {
      border: 1px solid var(--rag-line);
      border-radius: var(--rag-radius);
      background: var(--rag-paper-raised);
      padding: 0.9rem 1rem 1rem;
      min-width: 0;
    }
    .panel header {
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      gap: 0.5rem;
      margin-bottom: 0.75rem;
    }
    .chart {
      display: flex;
      align-items: flex-end;
      gap: 2px;
      height: 7.5rem;
      border-bottom: 1px solid var(--rag-line);
      padding-bottom: 2px;
    }
    .col {
      flex: 1;
      min-width: 3px;
      display: flex;
      flex-direction: column;
      justify-content: flex-end;
      height: 100%;
      cursor: default;
    }
    .seg {
      width: 100%;
    }
    .seg.correct {
      background: var(--rag-ok);
    }
    .seg.partial {
      background: var(--rag-warn);
    }
    .seg.wrong {
      background: var(--rag-bad);
    }
    .seg.unrated {
      background: var(--rag-line);
    }
    .axis {
      display: flex;
      justify-content: space-between;
      color: var(--rag-ink-soft);
      font-family: var(--rag-mono-font);
      font-size: 0.7rem;
      margin-top: 0.3rem;
    }
    .legend {
      display: flex;
      flex-wrap: wrap;
      gap: 0.85rem;
      margin-top: 0.6rem;
      font-size: 0.74rem;
      color: var(--rag-ink-soft);
    }
    .legend span {
      display: inline-flex;
      align-items: center;
      gap: 0.3rem;
    }
    .swatch {
      width: 0.7rem;
      height: 0.7rem;
      display: inline-block;
    }
    ul {
      list-style: none;
      margin: 0;
      padding: 0;
      max-height: 12rem;
      overflow: auto;
    }
    li {
      padding: 0.5rem 0;
      border-bottom: 1px solid var(--rag-line);
    }
    li:last-child {
      border-bottom: 0;
    }
    .item-title {
      font-family: var(--rag-display-font);
      font-size: 0.94rem;
    }
    .item-meta {
      color: var(--rag-ink-soft);
      font-size: 0.74rem;
      font-family: var(--rag-mono-font);
    }
    .snippet {
      color: var(--rag-ink-soft);
      font-size: 0.8rem;
      margin: 0.2rem 0 0;
      display: -webkit-box;
      -webkit-line-clamp: 2;
      -webkit-box-orient: vertical;
      overflow: hidden;
    }
    .votes {
      font-family: var(--rag-mono-font);
      font-size: 0.78rem;
    }
    .votes .pos {
      color: var(--rag-ok);
    }
    .votes .neg {
      color: var(--rag-bad);
    }
    .error {
      display: flex;
      align-items: center;
      gap: 0.75rem;
      border: 1px solid var(--rag-bad);
      border-left-width: 3px;
      border-radius: var(--rag-radius);
      padding: 0.75rem 0.9rem;
      color: var(--rag-bad);
    }
    .error p {
      margin: 0;
      flex: 1;
    }
  `,
  template: `
    @if (loading()) {
      <mat-progress-bar mode="indeterminate" />
    }
    @if (error(); as message) {
      <div class="error">
        <mat-icon>report</mat-icon>
        <p>{{ message }}</p>
        <button mat-stroked-button (click)="reload()">Cuba lagi / Retry</button>
      </div>
    } @else if (stats(); as data) {
      <div class="counters">
        <div class="counter">
          <span class="rag-eyebrow">Dokumen sedia</span>
          <span class="n">{{ data.documents_ready }}</span>
          <span class="sub">daripada {{ data.documents_total }} keseluruhan</span>
        </div>
        <div class="counter">
          <span class="rag-eyebrow">Dokumen gagal</span>
          <span class="n" [class.bad]="data.documents_failed > 0">{{ data.documents_failed }}</span>
          <span class="sub">perlu diproses semula</span>
        </div>
        <div class="counter">
          <span class="rag-eyebrow">Serpihan</span>
          <span class="n">{{ data.chunks_total }}</span>
          <span class="sub">chunks diindeks</span>
        </div>
        <div class="counter">
          <span class="rag-eyebrow">Jawapan disahkan</span>
          <span class="n">{{ data.curated_total }}</span>
          <span class="sub">curated answers</span>
        </div>
        <div class="counter">
          <span class="rag-eyebrow">Soalan</span>
          <span class="n">{{ data.queries_total }}</span>
          <span class="sub">sepanjang masa</span>
        </div>
        <div class="counter">
          <span class="rag-eyebrow">Belum disemak</span>
          <span class="n" [class.warn]="data.unreviewed_queries > 0">
            {{ data.unreviewed_queries }}
          </span>
          <span class="sub">tiada penilaian</span>
        </div>
      </div>

      <div class="panels">
        <section class="panel">
          <header>
            <p class="rag-eyebrow">Penilaian 30 hari</p>
            <span class="item-meta">{{ ratedTotal() }} penilaian</span>
          </header>
          @if (columns().length) {
            <div class="chart">
              @for (col of columns(); track col.day) {
                <div class="col" [matTooltip]="col.tip">
                  <span class="seg unrated" [style.height.%]="col.unratedPct"></span>
                  <span class="seg wrong" [style.height.%]="col.wrongPct"></span>
                  <span class="seg partial" [style.height.%]="col.partialPct"></span>
                  <span class="seg correct" [style.height.%]="col.correctPct"></span>
                </div>
              }
            </div>
            <div class="axis">
              <span>{{ columns()[0].day | date: 'd MMM' }}</span>
              <span>{{ columns()[columns().length - 1].day | date: 'd MMM' }}</span>
            </div>
            <div class="legend">
              <span><i class="swatch seg correct"></i>Betul</span>
              <span><i class="swatch seg partial"></i>Separa</span>
              <span><i class="swatch seg wrong"></i>Salah</span>
              <span><i class="swatch seg unrated"></i>Belum dinilai</span>
            </div>
          } @else {
            <div class="rag-empty">
              <p>Tiada soalan dalam 30 hari / No questions in the last 30 days.</p>
            </div>
          }
        </section>

        <section class="panel">
          <header>
            <p class="rag-eyebrow">Serpihan paling ditolak</p>
            <span class="item-meta">10 teratas</span>
          </header>
          @if (data.most_downvoted_chunks.length) {
            <ul>
              @for (chunk of data.most_downvoted_chunks; track chunk.chunk_id) {
                <li>
                  <div class="item-title">{{ chunk.title }}</div>
                  <div class="item-meta">
                    @if (chunk.page_no) {
                      hlm. {{ chunk.page_no }} ·
                    }
                    <span class="votes">
                      <span class="pos">+{{ chunk.pos_votes }}</span>
                      /
                      <span class="neg">−{{ chunk.neg_votes }}</span>
                    </span>
                  </div>
                  <p class="snippet">{{ chunk.snippet }}</p>
                </li>
              }
            </ul>
          } @else {
            <div class="rag-empty">
              <p>Belum ada undian negatif / No down-votes yet.</p>
            </div>
          }
        </section>

        <section class="panel">
          <header>
            <p class="rag-eyebrow">Dokumen tanpa sitasi</p>
            <span class="item-meta">{{ uncited().length }} dipaparkan</span>
          </header>
          @if (uncited().length) {
            <ul>
              @for (doc of uncited(); track doc.id) {
                <li>
                  <div class="item-title">{{ doc.title }}</div>
                  <div class="item-meta">
                    {{ doc.upload_datetime | date: 'd MMM yyyy' }} · {{ doc.chunk_count }} serpihan
                  </div>
                </li>
              }
            </ul>
          } @else {
            <div class="rag-empty">
              <p>Setiap dokumen pernah disitasi / Every document has been cited.</p>
            </div>
          }
        </section>
      </div>
    }
  `,
})
export class StatsStripComponent {
  private readonly api = inject(ApiService);
  private readonly destroyRef = inject(DestroyRef);

  readonly stats = signal<AdminStats | null>(null);
  readonly loading = signal(true);
  readonly error = signal<string | null>(null);

  /** Only the first 20 are shown: the list is a nudge, not an inventory. */
  readonly uncited = computed(() => (this.stats()?.uncited_documents ?? []).slice(0, 20));

  readonly ratedTotal = computed(() => {
    let total = 0;
    for (const day of this.stats()?.ratings_by_day ?? []) {
      total += day.correct + day.partial + day.wrong;
    }
    return total;
  });

  readonly columns = computed<Column[]>(() => {
    const days = this.stats()?.ratings_by_day ?? [];
    let peak = 1;
    for (const day of days) {
      const total = day.correct + day.partial + day.wrong + day.unrated;
      if (total > peak) peak = total;
    }
    return days.map((day) => toColumn(day, peak));
  });

  constructor() {
    this.reload();
  }

  reload(): void {
    this.loading.set(true);
    this.error.set(null);
    this.api
      .stats()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (data) => {
          this.stats.set(data);
          this.loading.set(false);
        },
        error: (err: unknown) => {
          this.loading.set(false);
          this.error.set(detailOf(err, 'Gagal memuatkan statistik / Could not load the stats'));
        },
      });
  }
}

/** Scales one day to a percentage of the tallest column so the bars stay comparable. */
function toColumn(day: RatingDay, peak: number): Column {
  const scale = 100 / peak;
  return {
    day: day.day,
    correctPct: day.correct * scale,
    partialPct: day.partial * scale,
    wrongPct: day.wrong * scale,
    unratedPct: day.unrated * scale,
    tip:
      `${day.day} — betul ${day.correct}, separa ${day.partial}, ` +
      `salah ${day.wrong}, belum dinilai ${day.unrated}`,
  };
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
