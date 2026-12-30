import { TextFieldModule } from '@angular/cdk/text-field';
import {
  Component,
  DestroyRef,
  ElementRef,
  Injector,
  WritableSignal,
  afterNextRender,
  computed,
  inject,
  signal,
  viewChildren,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatMenuModule } from '@angular/material/menu';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatSnackBar } from '@angular/material/snack-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { Subscription } from 'rxjs';

import { ApiService } from '../../core/api.service';
import { ChatService } from '../../core/chat.service';
import {
  ChatEvent,
  Citation,
  CuratedHit,
  Department,
  ExportFormat,
  Rating,
} from '../../core/models';
import { saveBlob } from '../../shared/download';
import { MarkdownComponent } from '../../shared/markdown.component';
import { RatingComponent } from '../../shared/rating.component';
import { ChunkRated, SourcesPanelComponent } from './sources-panel.component';
import { VerifiedCardComponent } from './verified-card.component';

const SHOW_SOURCES_KEY = 'rag_show_sources';
const MODELS: readonly string[] = ['hauhau-35b', 'hauhau-27b'];

interface ExportOption {
  format: ExportFormat;
  label: string;
}

const EXPORT_OPTIONS: readonly ExportOption[] = [
  { format: 'pdf', label: 'PDF' },
  { format: 'docx', label: 'DOCX — Word' },
  { format: 'txt', label: 'TXT' },
  { format: 'md', label: 'MD — Markdown' },
  { format: 'xlsx', label: 'XLSX — Excel' },
  { format: 'pptx', label: 'PPTX — PowerPoint' },
];

/**
 * One question and everything that came back for it. Each field is its own signal so a token
 * frame touches only the answer of the exchange being streamed — the surrounding stack of
 * earlier exchanges is never re-created.
 */
interface Exchange {
  readonly id: number;
  readonly question: string;
  readonly model: string;
  readonly deptIds: number[];
  readonly answer: WritableSignal<string>;
  readonly citations: WritableSignal<Citation[]>;
  readonly curated: WritableSignal<CuratedHit | null>;
  readonly queryId: WritableSignal<number | null>;
  readonly latencyMs: WritableSignal<number | null>;
  readonly error: WritableSignal<string | null>;
  readonly streaming: WritableSignal<boolean>;
  readonly stopped: WritableSignal<boolean>;
  readonly rating: WritableSignal<Rating | null>;
  readonly ratingBusy: WritableSignal<boolean>;
  readonly exporting: WritableSignal<boolean>;
}

/**
 * The answer surface (plan Step 8.3). A session is a stack of exchanges, newest at the bottom,
 * with the composer pinned below it; every exchange keeps its own answer, sources, rating and
 * export menu so a user can scroll back and act on an older answer.
 *
 * The `Tunjuk sumber / Show sources` toggle is the customer-visible control: it hides the
 * sources panel, neutralises the inline `[n]` chips (passed down to `app-markdown`) and travels
 * to the export endpoint as `include_sources`. It is persisted under `rag_show_sources`.
 */
@Component({
  selector: 'app-ask',
  imports: [
    FormsModule,
    TextFieldModule,
    MatButtonModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
    MatMenuModule,
    MatProgressBarModule,
    MatSelectModule,
    MatSlideToggleModule,
    MatTooltipModule,
    MarkdownComponent,
    RatingComponent,
    SourcesPanelComponent,
    VerifiedCardComponent,
  ],
  styles: `
    :host {
      display: block;
      color: var(--rag-ink, #16211f);
    }
    .head {
      margin-bottom: 1.75rem;
    }
    .head h1 {
      font-family: var(--rag-display-font, serif);
      font-size: 1.85rem;
      font-weight: 600;
      line-height: 1.15;
      margin: 0.35rem 0 0.4rem;
    }
    .head .lede {
      margin: 0;
      max-width: 46rem;
      color: var(--rag-ink-soft, #4a5754);
      line-height: 1.6;
    }
    .rag-eyebrow {
      margin: 0;
    }

    .stack {
      display: flex;
      flex-direction: column;
      gap: 2.5rem;
    }
    .exchange {
      display: flex;
      flex-direction: column;
      gap: 0.9rem;
      scroll-margin-top: 4.5rem;
    }
    .exchange + .exchange {
      padding-top: 2.5rem;
      border-top: 1px solid var(--rag-line, #d8d2c4);
    }
    .question {
      font-family: var(--rag-display-font, serif);
      font-size: 1.4rem;
      font-weight: 600;
      line-height: 1.3;
      margin: 0.2rem 0 0;
      max-width: 44rem;
    }

    .answer-bar {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.75rem;
      padding-bottom: 0.5rem;
      border-bottom: 1px solid var(--rag-line, #d8d2c4);
    }
    .answer-bar mat-slide-toggle {
      font: var(--mat-sys-label-large);
    }
    .spacer {
      flex: 1 1 1.5rem;
    }
    .meta {
      font-family: var(--rag-mono-font, monospace);
      font-size: 0.74rem;
      letter-spacing: 0.04em;
      color: var(--rag-ink-soft, #4a5754);
      white-space: nowrap;
    }
    .split {
      display: flex;
      align-items: stretch;
    }
    .split button:first-child {
      border-top-right-radius: 0;
      border-bottom-right-radius: 0;
    }
    .split button:last-child {
      min-width: 2.5rem;
      padding: 0 0.35rem;
      margin-left: -1px;
      border-top-left-radius: 0;
      border-bottom-left-radius: 0;
    }

    .answer {
      background: var(--rag-paper-raised, #fffdf8);
      border: 1px solid var(--rag-line, #d8d2c4);
      border-radius: var(--rag-radius, 4px);
      padding: 1.25rem 1.4rem;
    }
    .answer .stream {
      margin: -0.35rem 0 1rem;
    }
    .waiting {
      margin: 0;
      font-family: var(--rag-mono-font, monospace);
      font-size: 0.8rem;
      letter-spacing: 0.03em;
      color: var(--rag-ink-soft, #4a5754);
    }
    .quiet {
      margin: 0;
      color: var(--rag-ink-soft, #4a5754);
    }
    .err {
      margin-top: 1rem;
      padding: 0.85rem 1rem;
      border: 1px solid var(--rag-bad, #94331f);
      border-left-width: 3px;
      border-radius: var(--rag-radius, 4px);
      background: color-mix(in srgb, var(--rag-bad, #94331f) 6%, transparent);
    }
    .err p {
      margin: 0 0 0.6rem;
    }
    .err .rag-eyebrow {
      color: var(--rag-bad, #94331f);
      margin-bottom: 0.3rem;
    }
    .feedback {
      display: flex;
      flex-wrap: wrap;
      align-items: flex-start;
      gap: 0.75rem 1.25rem;
    }
    .feedback .label {
      font: var(--mat-sys-label-medium);
      color: var(--rag-ink-soft, #4a5754);
      padding-top: 0.6rem;
    }

    .composer {
      position: sticky;
      bottom: 0;
      z-index: 2;
      margin-top: 2.5rem;
      padding: 1rem 0 1.25rem;
      background: var(--rag-paper, #f6f3ec);
      border-top: 1px solid var(--rag-line, #d8d2c4);
    }
    .composer-inner {
      background: var(--rag-paper-raised, #fffdf8);
      border: 1px solid var(--rag-line, #d8d2c4);
      border-radius: var(--rag-radius, 4px);
      padding: 1rem 1.15rem 0.35rem;
    }
    .q-field {
      width: 100%;
    }
    .controls {
      display: flex;
      flex-wrap: wrap;
      align-items: flex-start;
      gap: 0.75rem;
    }
    .dept-field {
      flex: 1 1 20rem;
      min-width: 14rem;
    }
    .model-field {
      flex: 0 1 17rem;
      min-width: 12rem;
    }
    .ask-btn {
      margin-top: 0.4rem;
      min-width: 9rem;
      height: 3rem;
      border-radius: var(--rag-radius, 4px);
    }
    .kbd {
      font-family: var(--rag-mono-font, monospace);
      font-size: 0.72rem;
      letter-spacing: 0.04em;
      color: var(--rag-ink-soft, #4a5754);
      padding-top: 1.35rem;
    }
    .hint-msg {
      margin: 0 0 0.6rem;
      color: var(--rag-warm, #a2560f);
      font: var(--mat-sys-label-large);
    }
    .depts-error {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.75rem;
      margin: 0 0 0.75rem;
      color: var(--rag-bad, #94331f);
    }
    .code {
      font-family: var(--rag-mono-font, monospace);
      letter-spacing: 0.04em;
    }
  `,
  template: `
    <div class="rag-page">
      <header class="head">
        <p class="rag-eyebrow">Pangkalan pengetahuan PTPTN</p>
        <h1>Tanya / Ask</h1>
        <p class="lede">
          Setiap jawapan memetik dokumen sumbernya. Tanya dalam Bahasa Melayu atau English.
        </p>
      </header>

      <section class="stack">
        @if (exchanges().length === 0) {
          <div class="rag-empty">
            <p class="rag-eyebrow">Mula di sini / Start here</p>
            <p>
              Tanya tentang dasar, pekeliling atau prosedur PTPTN — contohnya syarat kelayakan
              pinjaman atau kadar bayaran balik.
            </p>
          </div>
        }

        @for (ex of exchanges(); track ex.id) {
          <article class="exchange" #exchangeAnchor>
            <p class="rag-eyebrow">Soalan / Question</p>
            <h2 class="question">{{ ex.question }}</h2>

            @if (ex.curated(); as curated) {
              <app-verified-card [curated]="curated" />
            }

            <div class="answer-bar">
              <mat-slide-toggle [checked]="showSources()" (change)="setShowSources($event.checked)">
                Tunjuk sumber / Show sources
              </mat-slide-toggle>

              <span class="spacer"></span>

              <span class="meta rag-mono">
                {{ ex.model }}
                @if (ex.latencyMs(); as ms) {
                  · {{ ms }} ms
                }
                @if (ex.queryId(); as qid) {
                  · #{{ qid }}
                }
              </span>

              @if (ex.queryId() !== null) {
                <div class="split">
                  <button
                    mat-stroked-button
                    type="button"
                    [disabled]="ex.exporting()"
                    (click)="exportAnswer(ex, 'pdf')"
                  >
                    <mat-icon>download</mat-icon>
                    @if (ex.exporting()) {
                      Menyedia / Preparing
                    } @else {
                      Eksport PDF
                    }
                  </button>
                  <button
                    mat-stroked-button
                    type="button"
                    [matMenuTriggerFor]="formats"
                    [disabled]="ex.exporting()"
                    matTooltip="Format lain / Other formats"
                    aria-label="Format lain / Other formats"
                  >
                    <mat-icon>expand_more</mat-icon>
                  </button>
                  <mat-menu #formats="matMenu">
                    @for (option of exportOptions; track option.format) {
                      <button mat-menu-item type="button" (click)="exportAnswer(ex, option.format)">
                        {{ option.label }}
                      </button>
                    }
                  </mat-menu>
                </div>
              }
            </div>

            <div class="answer">
              @if (ex.streaming()) {
                <mat-progress-bar class="stream" mode="indeterminate"></mat-progress-bar>
              }

              @if (ex.answer().length > 0) {
                <app-markdown
                  [markdown]="ex.answer()"
                  [showSources]="showSources()"
                  (citationClick)="scrollToSource(ex, $event)"
                />
              } @else if (ex.streaming()) {
                <p class="waiting rag-mono">Mencari sumber dan menjana jawapan…</p>
              } @else if (ex.error() === null && ex.curated() === null) {
                <p class="quiet">
                  @if (ex.stopped()) {
                    Dihentikan sebelum jawapan tiba / Stopped before an answer arrived
                  } @else {
                    Tiada jawapan diterima / No answer received
                  }
                </p>
              }

              @if (ex.error(); as message) {
                <div class="err">
                  <p class="rag-eyebrow">Ralat / Error</p>
                  <p>{{ message }}</p>
                  <button mat-stroked-button type="button" (click)="retry(ex)">
                    Cuba lagi / Retry
                  </button>
                </div>
              }
            </div>

            @if (ex.queryId(); as qid) {
              <div class="feedback">
                <span class="label">Jawapan ini betul? / Was this answer correct?</span>
                <app-rating
                  [queryId]="qid"
                  [current]="ex.rating()"
                  [busy]="ex.ratingBusy()"
                  (rated)="onRated(ex, $event)"
                />
              </div>
            }

            @if (showSources() && (ex.citations().length > 0 || !ex.streaming())) {
              <app-sources-panel
                [scope]="ex.id"
                [citations]="ex.citations()"
                [queryId]="ex.queryId()"
                (chunkRated)="onChunkRated($event)"
              />
            }
          </article>
        }
      </section>

      <div class="composer">
        <div class="composer-inner">
          @if (deptsLoading()) {
            <mat-progress-bar mode="indeterminate"></mat-progress-bar>
          }
          @if (deptsError(); as message) {
            <p class="depts-error">
              <span>{{ message }}</span>
              <button mat-stroked-button type="button" (click)="loadDepartments()">
                Cuba lagi / Retry
              </button>
            </p>
          }

          <mat-form-field class="q-field" appearance="outline">
            <mat-label>Soalan anda / Your question</mat-label>
            <textarea
              matInput
              cdkTextareaAutosize
              cdkAutosizeMinRows="3"
              cdkAutosizeMaxRows="14"
              placeholder="Contoh: Apakah syarat kelayakan pinjaman PTPTN bagi pelajar diploma?"
              [ngModel]="question()"
              (ngModelChange)="question.set($event)"
              (keydown.control.enter)="submitFromKeyboard($event)"
              (keydown.meta.enter)="submitFromKeyboard($event)"
            ></textarea>
          </mat-form-field>

          @if (composerHint(); as hint) {
            <p class="hint-msg">{{ hint }}</p>
          }

          <div class="controls">
            <mat-form-field class="dept-field" appearance="outline">
              <mat-label>Jabatan / Departments</mat-label>
              <mat-select
                multiple
                [ngModel]="deptIds()"
                (ngModelChange)="deptIds.set($event)"
                [disabled]="deptsLoading() || departments().length === 0"
              >
                @for (dept of departments(); track dept.id) {
                  <mat-option [value]="dept.id">
                    <span class="code rag-mono">{{ dept.code }}</span> — {{ dept.name }}
                  </mat-option>
                }
              </mat-select>
              <mat-hint>{{ deptHint() }}</mat-hint>
            </mat-form-field>

            <mat-form-field class="model-field" appearance="outline">
              <mat-label>Model</mat-label>
              <mat-select [ngModel]="model()" (ngModelChange)="model.set($event)">
                @for (name of models; track name) {
                  <mat-option [value]="name">
                    <span class="code rag-mono">{{ name }}</span>
                  </mat-option>
                }
              </mat-select>
              <mat-hint>hauhau-35b: MoE, lebih pantas / faster MoE model</mat-hint>
            </mat-form-field>

            <span class="spacer"></span>

            <button mat-flat-button class="ask-btn" type="button" (click)="onPrimary()">
              <mat-icon>{{ streaming() ? 'stop' : 'send' }}</mat-icon>
              {{ streaming() ? 'Henti / Stop' : 'Tanya / Ask' }}
            </button>
            <span class="kbd rag-mono">Ctrl/Cmd + Enter</span>
          </div>
        </div>
      </div>
    </div>
  `,
})
export class AskComponent {
  private readonly api = inject(ApiService);
  private readonly chat = inject(ChatService);
  private readonly snack = inject(MatSnackBar);
  private readonly destroyRef = inject(DestroyRef);
  private readonly injector = inject(Injector);

  readonly models = MODELS;
  readonly exportOptions = EXPORT_OPTIONS;

  readonly question = signal('');
  readonly model = signal(MODELS[0]);
  readonly deptIds = signal<number[]>([]);
  readonly departments = signal<Department[]>([]);
  readonly deptsLoading = signal(false);
  readonly deptsError = signal<string | null>(null);
  readonly composerHint = signal<string | null>(null);

  /** Persisted, default on: hides the sources panel, the inline chips and the export section. */
  readonly showSources = signal(localStorage.getItem(SHOW_SOURCES_KEY) !== 'false');

  readonly exchanges = signal<readonly Exchange[]>([]);
  readonly streaming = signal(false);

  readonly deptHint = computed(() => {
    const chosen = this.deptIds().length;
    const total = this.departments().length;
    // No selection means the backend falls back to every department the caller may read.
    if (chosen === 0 || chosen === total) return 'Semua jabatan anda / All your departments';
    return `${chosen} daripada ${total} dipilih / selected`;
  });

  private readonly panels = viewChildren(SourcesPanelComponent);
  private readonly anchors = viewChildren<ElementRef<HTMLElement>>('exchangeAnchor');

  private stream: Subscription | null = null;
  private sequence = 0;

  constructor() {
    this.loadDepartments();
  }

  loadDepartments(): void {
    this.deptsLoading.set(true);
    this.deptsError.set(null);
    this.api
      .departments()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (rows) => {
          const visible = rows.filter((d) => d.is_active);
          this.departments.set(visible);
          // `GET /api/departments` already returns exactly what the caller may read — the
          // caller's own departments, or every active one for an admin. Preselect all of
          // them: an admin's `user_departments` rows are not the admin's real scope.
          this.deptIds.set(visible.map((d) => d.id));
          this.deptsLoading.set(false);
        },
        error: () => {
          this.deptsLoading.set(false);
          this.deptsError.set('Gagal memuatkan jabatan / Could not load departments');
        },
      });
  }

  setShowSources(next: boolean): void {
    this.showSources.set(next);
    localStorage.setItem(SHOW_SOURCES_KEY, String(next));
  }

  onPrimary(): void {
    if (this.streaming()) this.stop();
    else this.submit();
  }

  submitFromKeyboard(event: Event): void {
    event.preventDefault();
    this.submit();
  }

  submit(): void {
    if (this.streaming()) return;

    const question = this.question().trim();
    if (question.length === 0) {
      this.composerHint.set('Tulis soalan dahulu / Enter a question first');
      return;
    }
    this.composerHint.set(null);

    const deptIds = [...this.deptIds()];
    const exchange: Exchange = {
      id: ++this.sequence,
      question,
      model: this.model(),
      deptIds,
      answer: signal(''),
      citations: signal<Citation[]>([]),
      curated: signal<CuratedHit | null>(null),
      queryId: signal<number | null>(null),
      latencyMs: signal<number | null>(null),
      error: signal<string | null>(null),
      streaming: signal(true),
      stopped: signal(false),
      rating: signal<Rating | null>(null),
      ratingBusy: signal(false),
      exporting: signal(false),
    };

    this.exchanges.update((list) => [...list, exchange]);
    this.question.set('');
    this.streaming.set(true);

    this.stream = this.chat
      .ask({
        question,
        dept_ids: deptIds.length > 0 ? deptIds : undefined,
        model: exchange.model,
      })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (event) => this.consume(exchange, event),
        error: (error: unknown) => {
          exchange.error.set(`Sambungan terputus / Connection failed: ${String(error)}`);
          this.finish(exchange);
        },
        complete: () => this.finish(exchange),
      });

    afterNextRender(
      () =>
        this.anchors().at(-1)?.nativeElement.scrollIntoView({ behavior: 'smooth', block: 'start' }),
      { injector: this.injector },
    );
  }

  /** Every SSE frame the backend can send (`ChatEvent`) lands here. */
  private consume(exchange: Exchange, event: ChatEvent): void {
    switch (event.kind) {
      case 'verified':
        exchange.curated.set(event.curated);
        break;
      case 'citations':
        exchange.citations.set(event.citations ?? []);
        break;
      case 'token':
        exchange.answer.update((text) => text + event.text);
        break;
      case 'done':
        exchange.queryId.set(event.queryId);
        exchange.latencyMs.set(event.latencyMs);
        this.finish(exchange);
        break;
      case 'error':
        // Whatever text already arrived stays on screen; the error sits under it.
        exchange.error.set(event.message);
        this.finish(exchange);
        break;
    }
  }

  private finish(exchange: Exchange): void {
    exchange.streaming.set(false);
    this.streaming.set(false);
    this.stream = null;
  }

  stop(): void {
    // Unsubscribing aborts the underlying fetch, so no `complete` arrives — clear state here.
    this.stream?.unsubscribe();
    this.stream = null;
    const current = this.exchanges().at(-1);
    if (current) {
      current.stopped.set(true);
      current.streaming.set(false);
    }
    this.streaming.set(false);
    this.toast('Penstriman dihentikan / Streaming stopped');
  }

  retry(exchange: Exchange): void {
    this.question.set(exchange.question);
    this.submit();
  }

  /** A citation chip was clicked: hand the number to that exchange's own sources panel. */
  scrollToSource(exchange: Exchange, n: number): void {
    this.panels()
      .find((panel) => panel.scope() === exchange.id)
      ?.focusSource(n);
  }

  exportAnswer(exchange: Exchange, format: ExportFormat): void {
    const queryId = exchange.queryId();
    if (queryId === null) return;

    exchange.exporting.set(true);
    this.api
      .exportAnswer(queryId, format, this.showSources())
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (blob) => {
          exchange.exporting.set(false);
          saveBlob(blob, `jawapan-${queryId}.${format}`);
          this.toast(`Muat turun ${format.toUpperCase()} bermula / Download started`);
        },
        error: () => {
          exchange.exporting.set(false);
          this.toast('Gagal mengeksport jawapan / Could not export answer');
        },
      });
  }

  onRated(exchange: Exchange, event: { queryId: number; rating: Rating; comment?: string }): void {
    exchange.ratingBusy.set(true);
    this.api
      .rateAnswer({ query_id: event.queryId, rating: event.rating, comment: event.comment })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => {
          exchange.ratingBusy.set(false);
          exchange.rating.set(event.rating);
          this.toast('Terima kasih, penilaian disimpan / Thanks, rating saved');
        },
        error: () => {
          exchange.ratingBusy.set(false);
          this.toast('Gagal menyimpan penilaian / Could not save rating');
        },
      });
  }

  onChunkRated(event: ChunkRated): void {
    this.toast(
      event.verdict === 'relevant'
        ? 'Sumber ditanda berkaitan / Source marked relevant'
        : 'Sumber ditanda tidak berkaitan / Source marked not relevant',
    );
  }

  private toast(message: string): void {
    this.snack.open(message, 'Tutup', { duration: 4000 });
  }
}
