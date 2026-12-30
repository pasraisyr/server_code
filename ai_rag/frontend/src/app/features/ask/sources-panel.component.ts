import {
  Component,
  DestroyRef,
  ElementRef,
  inject,
  input,
  output,
  signal,
  viewChildren,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatExpansionModule } from '@angular/material/expansion';
import { MatIconModule } from '@angular/material/icon';
import { MatSnackBar } from '@angular/material/snack-bar';
import { MatTooltipModule } from '@angular/material/tooltip';

import { ApiService } from '../../core/api.service';
import { Citation, MatchedBy, Verdict } from '../../core/models';
import { saveBlob } from '../../shared/download';

export interface ChunkRated {
  chunkId: number;
  verdict: Verdict;
}

const FLASH_MS = 1200;

const MATCHED_LABEL: Record<MatchedBy, string> = {
  vector: 'Vektor',
  keyword: 'Kata kunci',
  both: 'Kedua-dua',
};

/**
 * "Sumber / Sources" — the where-did-this-come-from panel. One expandable card per citation,
 * each carrying the `[n]` marker the answer text refers to, the document it came from, why it
 * matched, and the two feedback buttons that feed `chunk_stats` (Step 9.1).
 *
 * `focusSource(n)` is the hook the answer surface calls when a citation chip is clicked: the
 * panel owns its own DOM, so it expands, scrolls and flashes card *n* itself instead of letting
 * the parent reach inside.
 */
@Component({
  selector: 'app-sources-panel',
  imports: [MatButtonModule, MatExpansionModule, MatIconModule, MatTooltipModule],
  styles: `
    :host {
      display: block;
    }
    .head {
      margin-bottom: 0.6rem;
    }
    .head .rag-eyebrow {
      margin: 0;
    }
    .count {
      font-family: var(--rag-mono-font, monospace);
      font-size: 0.78rem;
      color: var(--rag-ink-soft, #4a5754);
    }
    .src-card {
      background: var(--rag-paper-raised, #fffdf8);
      border: 1px solid var(--rag-line, #d8d2c4);
      border-radius: var(--rag-radius, 4px);
      margin-bottom: 0.5rem;
      transition: background 320ms cubic-bezier(0.22, 1, 0.36, 1);
      scroll-margin-top: 5rem;
    }
    .src-card.is-flash {
      background: var(--rag-accent-soft, #d7e5e4);
      border-color: var(--rag-accent, #0f5d63);
    }
    .src-card ::ng-deep .mat-expansion-panel {
      background: transparent;
      border-radius: 0;
      box-shadow: none;
    }
    .src-card ::ng-deep .mat-expansion-panel-header {
      height: auto;
      min-height: 3.25rem;
      padding: 0.5rem 0.9rem;
    }
    .src-card ::ng-deep .mat-expansion-panel-body {
      padding: 0 0.9rem 0.9rem;
    }
    .marker {
      font-family: var(--rag-mono-font, monospace);
      font-weight: 600;
      color: var(--rag-accent, #0f5d63);
      margin-right: 0.5rem;
    }
    .title {
      font-family: var(--rag-display-font, serif);
      font-size: 1rem;
      line-height: 1.3;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    mat-panel-description {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: flex-end;
      gap: 0.4rem;
      font: var(--mat-sys-label-medium);
      color: var(--rag-ink-soft, #4a5754);
    }
    .dept,
    .score {
      font-family: var(--rag-mono-font, monospace);
      letter-spacing: 0.03em;
    }
    .matched {
      border: 1px solid currentColor;
      border-radius: 999px;
      padding: 0.1rem 0.55rem;
      font-size: 0.72rem;
      letter-spacing: 0.06em;
      text-transform: uppercase;
      white-space: nowrap;
    }
    .matched.is-vector {
      color: var(--rag-accent, #0f5d63);
      background: var(--rag-accent-soft, #d7e5e4);
    }
    .matched.is-keyword {
      color: var(--rag-warm, #a2560f);
      background: color-mix(in srgb, var(--rag-warm, #a2560f) 12%, transparent);
    }
    .matched.is-both {
      color: var(--rag-ink, #16211f);
      background: color-mix(in srgb, var(--rag-ink, #16211f) 8%, transparent);
    }
    .crumbs {
      margin: 0 0 0.5rem;
      font-size: 0.82rem;
      letter-spacing: 0.02em;
      color: var(--rag-ink-soft, #4a5754);
    }
    .snippet {
      margin: 0 0 0.85rem;
      padding-left: 0.85rem;
      border-left: 2px solid var(--rag-line, #d8d2c4);
      font-family: var(--rag-display-font, serif);
      font-size: 0.98rem;
      line-height: 1.62;
      color: var(--rag-ink, #16211f);
      white-space: pre-wrap;
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.5rem;
      padding-top: 0.6rem;
      border-top: 1px solid var(--rag-line, #d8d2c4);
    }
    .spacer {
      flex: 1 1 1rem;
    }
    .fb-label,
    .wait {
      font: var(--mat-sys-label-medium);
      color: var(--rag-ink-soft, #4a5754);
    }
    .wait {
      font-family: var(--rag-mono-font, monospace);
      font-size: 0.72rem;
    }
    button.is-chosen {
      color: var(--rag-accent, #0f5d63);
      background: var(--rag-accent-soft, #d7e5e4);
    }
    button.is-chosen.is-negative {
      color: var(--rag-bad, #94331f);
      background: color-mix(in srgb, var(--rag-bad, #94331f) 12%, transparent);
    }
  `,
  template: `
    <section class="sources">
      <div class="head rag-toolbar-row">
        <p class="rag-eyebrow">Sumber / Sources</p>
        <span class="count rag-mono">{{ citations().length }}</span>
      </div>

      @if (citations().length === 0) {
        <p class="rag-empty">
          Tiada sumber dipetik untuk jawapan ini / No sources cited for this answer
        </p>
      } @else {
        @for (c of citations(); track c.chunk_id) {
          <div #card class="src-card" [class.is-flash]="flash() === c.n">
            <mat-expansion-panel
              [expanded]="open().has(c.n)"
              (opened)="setOpen(c.n, true)"
              (closed)="setOpen(c.n, false)"
            >
              <mat-expansion-panel-header>
                <mat-panel-title>
                  <span class="marker rag-mono">[{{ c.n }}]</span>
                  <span class="title">{{ c.title }}</span>
                </mat-panel-title>
                <mat-panel-description>
                  @if (c.dept_code; as code) {
                    <span class="dept rag-mono">{{ code }}</span>
                  }
                  @if (c.page_no; as page) {
                    <span>hlm. {{ page }}</span>
                  }
                  <span
                    class="matched rag-pill"
                    [class.is-vector]="c.matched_by === 'vector'"
                    [class.is-keyword]="c.matched_by === 'keyword'"
                    [class.is-both]="c.matched_by === 'both'"
                    >{{ matchedLabel[c.matched_by] }}</span
                  >
                  <span class="score rag-mono">{{ c.score.toFixed(3) }}</span>
                </mat-panel-description>
              </mat-expansion-panel-header>

              @if (c.heading_path; as path) {
                <p class="crumbs">{{ path }}</p>
              }
              <blockquote class="snippet">{{ c.snippet }}</blockquote>

              <div class="actions">
                @if (webUrl(c); as url) {
                  <a mat-stroked-button [href]="url" target="_blank" rel="noopener noreferrer">
                    <mat-icon>open_in_new</mat-icon>
                    Buka pautan / Open link
                  </a>
                } @else {
                  <button
                    mat-stroked-button
                    type="button"
                    [disabled]="downloading() === c.document_id"
                    (click)="download(c)"
                  >
                    <mat-icon>description</mat-icon>
                    @if (downloading() === c.document_id) {
                      Menyedia / Preparing
                    } @else {
                      Buka dokumen / Open document
                    }
                  </button>
                }

                <span class="spacer"></span>

                @if (queryId() === null) {
                  <span class="wait rag-mono">tunggu jawapan selesai / awaiting answer</span>
                } @else {
                  <span class="fb-label">Sumber ini berguna? / Was this useful?</span>
                }
                <button
                  mat-icon-button
                  type="button"
                  matTooltip="Berkaitan / Relevant"
                  aria-label="Berkaitan / Relevant"
                  [class.is-chosen]="verdictOf(c.chunk_id) === 'relevant'"
                  [disabled]="queryId() === null || pending() === c.chunk_id"
                  (click)="rate(c, 'relevant')"
                >
                  <mat-icon>{{
                    verdictOf(c.chunk_id) === 'relevant' ? 'check_circle' : 'check_circle_outline'
                  }}</mat-icon>
                </button>
                <button
                  mat-icon-button
                  type="button"
                  class="is-negative"
                  matTooltip="Tidak berkaitan / Not relevant"
                  aria-label="Tidak berkaitan / Not relevant"
                  [class.is-chosen]="verdictOf(c.chunk_id) === 'irrelevant'"
                  [disabled]="queryId() === null || pending() === c.chunk_id"
                  (click)="rate(c, 'irrelevant')"
                >
                  <mat-icon>{{
                    verdictOf(c.chunk_id) === 'irrelevant' ? 'cancel' : 'highlight_off'
                  }}</mat-icon>
                </button>
              </div>
            </mat-expansion-panel>
          </div>
        }
      }
    </section>
  `,
})
export class SourcesPanelComponent {
  private readonly api = inject(ApiService);
  private readonly snack = inject(MatSnackBar);
  private readonly destroyRef = inject(DestroyRef);

  readonly citations = input<Citation[]>([]);
  readonly queryId = input<number | null>(null);
  /** Identifies which exchange this panel belongs to, so the answer surface finds it. */
  readonly scope = input.required<number>();
  readonly chunkRated = output<ChunkRated>();

  private readonly cards = viewChildren<ElementRef<HTMLElement>>('card');

  readonly open = signal<ReadonlySet<number>>(new Set<number>());
  readonly flash = signal<number | null>(null);
  readonly pending = signal<number | null>(null);
  readonly downloading = signal<number | null>(null);
  /** Exposed for the template: `matched_by` → the Malay badge text. */
  readonly matchedLabel = MATCHED_LABEL;
  private readonly verdicts = signal<Record<number, Verdict>>({});
  private flashTimer = 0;

  constructor() {
    this.destroyRef.onDestroy(() => window.clearTimeout(this.flashTimer));
  }

  /** Expand, scroll to and briefly highlight source *n*. Called when an inline chip is clicked. */
  focusSource(n: number): void {
    const index = this.citations().findIndex((c) => c.n === n);
    if (index < 0) return;

    this.open.update((set) => new Set(set).add(n));
    this.cards()[index]?.nativeElement.scrollIntoView({ behavior: 'smooth', block: 'center' });

    this.flash.set(n);
    window.clearTimeout(this.flashTimer);
    this.flashTimer = window.setTimeout(() => {
      this.flash.set(null);
      this.flashTimer = 0;
    }, FLASH_MS);
  }

  setOpen(n: number, expanded: boolean): void {
    this.open.update((set) => {
      const next = new Set(set);
      if (expanded) next.add(n);
      else next.delete(n);
      return next;
    });
  }

  /** Scraped pages have no file to download — they get a live link instead. */
  webUrl(c: Citation): string | null {
    return c.origin === 'web' && c.source_url ? c.source_url : null;
  }

  verdictOf(chunkId: number): Verdict | null {
    return this.verdicts()[chunkId] ?? null;
  }

  download(c: Citation): void {
    this.downloading.set(c.document_id);
    this.api
      .downloadDocument(c.document_id)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (blob) => {
          this.downloading.set(null);
          saveBlob(blob, c.original_filename ?? `dokumen-${c.document_id}`);
        },
        error: () => {
          this.downloading.set(null);
          this.snack.open('Gagal memuat turun dokumen / Could not download document', 'Tutup', {
            duration: 5000,
          });
        },
      });
  }

  /**
   * The panel owns the call so the chosen verdict can stay selected here; the parent hears
   * `chunkRated` and confirms it, and only failures are reported from inside.
   */
  rate(c: Citation, verdict: Verdict): void {
    const queryId = this.queryId();
    if (queryId === null) return;

    this.pending.set(c.chunk_id);
    this.api
      .rateChunk({ query_id: queryId, chunk_id: c.chunk_id, verdict })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => {
          this.pending.set(null);
          this.verdicts.update((map) => ({ ...map, [c.chunk_id]: verdict }));
          this.chunkRated.emit({ chunkId: c.chunk_id, verdict });
        },
        error: () => {
          this.pending.set(null);
          this.snack.open(
            'Gagal menghantar maklum balas sumber / Could not send source feedback',
            'Tutup',
            { duration: 5000 },
          );
        },
      });
  }
}
