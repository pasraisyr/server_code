import { DatePipe } from '@angular/common';
import { Component, computed, input } from '@angular/core';

import { CuratedHit } from '../../core/models';
import { MarkdownComponent } from '../../shared/markdown.component';

/**
 * "Jawapan Disahkan / Verified answer" — a curated answer whose cosine cleared
 * `CURATED_EXACT_THRESHOLD`, so it is shown verbatim above the generated answer. Deliberately
 * a different object from the answer card: accent rule down the left edge, curator
 * attribution, and the cosine as a quiet monospace confidence figure.
 *
 * Curated answers carry no citation list, so markdown renders with `showSources` off and any
 * `[n]` marker stays plain text rather than becoming a chip that leads nowhere.
 */
@Component({
  selector: 'app-verified-card',
  imports: [DatePipe, MarkdownComponent],
  styles: `
    :host {
      display: block;
    }
    .verified {
      background: var(--rag-paper-raised, #fffdf8);
      border: 1px solid var(--rag-line, #d8d2c4);
      border-left: 3px solid var(--rag-accent, #0f5d63);
      border-radius: var(--rag-radius, 4px);
      padding: 1.1rem 1.25rem 0.9rem;
    }
    header {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: 0.35rem 0.75rem;
      margin-bottom: 0.75rem;
    }
    .rag-eyebrow {
      margin: 0;
      color: var(--rag-accent, #0f5d63);
    }
    .meta {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: 0.4rem;
      font: var(--mat-sys-label-medium);
      color: var(--rag-ink-soft, #4a5754);
    }
    .dot {
      opacity: 0.5;
    }
    .code {
      font-family: var(--rag-mono-font, monospace);
      letter-spacing: 0.04em;
    }
    app-markdown {
      color: var(--rag-ink, #16211f);
    }
    footer {
      margin-top: 0.85rem;
      padding-top: 0.6rem;
      border-top: 1px solid var(--rag-line, #d8d2c4);
      font-family: var(--rag-mono-font, monospace);
      font-size: 0.78rem;
      letter-spacing: 0.03em;
      color: var(--rag-ink-soft, #4a5754);
    }
  `,
  template: `
    <article class="verified">
      <header>
        <p class="rag-eyebrow">Jawapan Disahkan / Verified answer</p>
        <div class="meta">
          <span>Dikurasi oleh {{ curator() }}</span>
          @if (curated().updated_at; as ts) {
            <span class="dot" aria-hidden="true">·</span>
            <span>{{ ts | date: 'd MMM y, HH:mm' }}</span>
          }
          @if (curated().dept_code; as code) {
            <span class="dot" aria-hidden="true">·</span>
            <span class="code rag-mono">{{ code }}</span>
          }
        </div>
      </header>

      <app-markdown [markdown]="curated().answer_md" [showSources]="false" />

      <footer class="rag-mono">keyakinan / confidence {{ confidence() }}</footer>
    </article>
  `,
})
export class VerifiedCardComponent {
  readonly curated = input.required<CuratedHit>();

  readonly curator = computed(() => this.curated().curated_by?.trim() || 'Tidak dinyatakan');
  readonly confidence = computed(() => this.curated().cosine.toFixed(3));
}
