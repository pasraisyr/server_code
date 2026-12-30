import { Component, input, output, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatTooltipModule } from '@angular/material/tooltip';

import { Rating } from '../core/models';

/**
 * Thumb-up / thumb-down / "Separa betul" control. Reused verbatim under a streamed
 * answer, on every history row and inside the curation dialog, so rating behaviour is
 * identical everywhere. Clicking the active rating again is a no-op; thumb-down reveals an
 * optional comment field.
 */
@Component({
  selector: 'app-rating',
  imports: [
    FormsModule,
    MatButtonModule,
    MatIconModule,
    MatTooltipModule,
    MatFormFieldModule,
    MatInputModule,
  ],
  styles: `
    :host {
      display: flex;
      flex-direction: column;
      gap: 0.5rem;
    }
    .row {
      display: flex;
      align-items: center;
      gap: 0.25rem;
    }
    .active {
      color: var(--rag-accent, #0f5d63);
      background: color-mix(in srgb, var(--rag-accent, #0f5d63) 12%, transparent);
    }
    .partial {
      font: var(--mat-sys-label-medium);
      letter-spacing: 0.02em;
    }
    .comment {
      max-width: 32rem;
    }
  `,
  template: `
    <div class="row">
      <button
        mat-icon-button
        type="button"
        aria-label="Betul / Correct"
        matTooltip="Betul / Correct"
        [class.active]="value() === 'correct'"
        (click)="choose('correct')"
      >
        <mat-icon>{{ value() === 'correct' ? 'thumb_up' : 'thumb_up_off_alt' }}</mat-icon>
      </button>
      <button
        mat-icon-button
        type="button"
        aria-label="Salah / Wrong"
        matTooltip="Salah / Wrong"
        [class.active]="value() === 'wrong'"
        (click)="choose('wrong')"
      >
        <mat-icon>{{ value() === 'wrong' ? 'thumb_down' : 'thumb_down_off_alt' }}</mat-icon>
      </button>
      <button
        mat-stroked-button
        type="button"
        class="partial"
        [class.active]="value() === 'partial'"
        (click)="choose('partial')"
      >
        Separa betul
      </button>
      @if (busy()) {
        <mat-icon aria-hidden="true">hourglass_top</mat-icon>
      }
    </div>

    @if (commentOpen()) {
      <mat-form-field class="comment" appearance="outline">
        <mat-label>Apa yang salah? / What was wrong?</mat-label>
        <textarea matInput rows="2" [(ngModel)]="comment"></textarea>
      </mat-form-field>
      <div class="row">
        <button mat-flat-button type="button" (click)="submitComment()">Hantar / Send</button>
        <button mat-button type="button" (click)="commentOpen.set(false)">Tutup / Close</button>
      </div>
    }
  `,
})
export class RatingComponent {
  readonly queryId = input.required<number>();
  readonly current = input<Rating | null>(null);
  readonly busy = input(false);
  readonly rated = output<{ queryId: number; rating: Rating; comment?: string }>();

  readonly value = signal<Rating | null>(null);
  readonly commentOpen = signal(false);
  comment = '';

  constructor() {
    // `current` is an input signal; mirror it into local state on first read so an
    // optimistic click does not fight the server round-trip.
    queueMicrotask(() => this.value.set(this.current()));
  }

  choose(rating: Rating): void {
    if (this.value() === rating) return;
    this.value.set(rating);
    this.commentOpen.set(rating === 'wrong');
    this.rated.emit({ queryId: this.queryId(), rating });
  }

  submitComment(): void {
    const rating = this.value();
    if (!rating) return;
    this.rated.emit({
      queryId: this.queryId(),
      rating,
      comment: this.comment.trim() || undefined,
    });
    this.commentOpen.set(false);
  }
}
