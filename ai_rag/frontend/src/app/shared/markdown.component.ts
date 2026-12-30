import { Component, SecurityContext, computed, inject, input, output } from '@angular/core';
import { DomSanitizer, SafeHtml } from '@angular/platform-browser';
import { marked } from 'marked';

/**
 * Renders answer markdown and turns inline `[n]` citation markers into chips that scroll
 * to source *n*. With `showSources` off the markers render as plain text — the citation
 * data is still received and still stored server-side, only the affordance disappears.
 */
@Component({
  selector: 'app-markdown',
  styles: `
    :host {
      display: block;
      font: var(--mat-sys-body-large);
      line-height: 1.62;
    }
    :host ::ng-deep h1,
    :host ::ng-deep h2,
    :host ::ng-deep h3 {
      font-family: var(--rag-display-font, serif);
      font-weight: 600;
      line-height: 1.2;
      margin: 1.4em 0 0.5em;
    }
    :host ::ng-deep h1 { font-size: 1.6rem; }
    :host ::ng-deep h2 { font-size: 1.32rem; }
    :host ::ng-deep h3 { font-size: 1.12rem; }
    :host ::ng-deep p { margin: 0 0 0.9em; }
    :host ::ng-deep ul,
    :host ::ng-deep ol { margin: 0 0 0.9em 1.25em; }
    :host ::ng-deep li { margin: 0.2em 0; }
    :host ::ng-deep code {
      font-family: var(--rag-mono-font, monospace);
      font-size: 0.92em;
      background: color-mix(in srgb, currentColor 8%, transparent);
      padding: 0.1em 0.3em;
      border-radius: 3px;
    }
    :host ::ng-deep pre {
      overflow-x: auto;
      padding: 0.9rem 1rem;
      border-radius: 6px;
      background: color-mix(in srgb, currentColor 6%, transparent);
    }
    :host ::ng-deep table {
      border-collapse: collapse;
      margin: 0 0 1em;
      width: 100%;
    }
    :host ::ng-deep th,
    :host ::ng-deep td {
      border: 1px solid color-mix(in srgb, currentColor 18%, transparent);
      padding: 0.4rem 0.6rem;
      text-align: left;
      vertical-align: top;
    }
    :host ::ng-deep blockquote {
      margin: 0 0 1em;
      padding-left: 0.9rem;
      border-left: 3px solid var(--rag-accent, #0f5d63);
      color: color-mix(in srgb, currentColor 78%, transparent);
    }
    :host ::ng-deep .cite-chip {
      font-family: var(--rag-mono-font, monospace);
      font-size: 0.78em;
      font-weight: 600;
      line-height: 1;
      vertical-align: 0.18em;
      margin: 0 0.12em;
      padding: 0.18em 0.42em;
      border: 1px solid var(--rag-accent, #0f5d63);
      border-radius: 999px;
      background: color-mix(in srgb, var(--rag-accent, #0f5d63) 10%, transparent);
      color: var(--rag-accent, #0f5d63);
      cursor: pointer;
    }
    :host ::ng-deep .cite-chip:hover {
      background: var(--rag-accent, #0f5d63);
      color: #fff;
    }
  `,
  template: `<div [innerHTML]="html()" (click)="onClick($event)"></div>`,
})
export class MarkdownComponent {
  private readonly sanitizer = inject(DomSanitizer);

  readonly markdown = input('');
  readonly showSources = input(true);
  readonly citationClick = output<number>();

  readonly html = computed<SafeHtml>(() => {
    const source = this.markdown() ?? '';
    let rendered = marked.parse(source, { async: false, gfm: true, breaks: true }) as string;
    if (this.showSources()) {
      // Angular's HTML sanitizer keeps only an allow-listed subset: <button> elements and
      // data-* attributes are dropped, so the chip must be a <span> carrying nothing but a
      // class, and the source number is read back from its text content.
      rendered = rendered.replace(
        /\[(\d{1,3})\]/g,
        (_all, n: string) =>
          `<span class="cite-chip" role="button" tabindex="0" title="Sumber ${n}">${n}</span>`,
      );
    }
    const safe = this.sanitizer.sanitize(SecurityContext.HTML, rendered) ?? '';
    return this.sanitizer.bypassSecurityTrustHtml(safe);
  });

  onClick(event: Event): void {
    const target = event.target as HTMLElement | null;
    const chip = target?.closest?.('.cite-chip') as HTMLElement | null;
    if (!chip) return;
    event.preventDefault();
    const n = Number(chip.textContent?.trim());
    if (Number.isFinite(n) && n > 0) this.citationClick.emit(n);
  }
}
