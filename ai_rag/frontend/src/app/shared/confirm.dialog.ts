import { Component, inject } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from '@angular/material/dialog';

export interface ConfirmData {
  title: string;
  message: string;
  confirmLabel?: string;
  cancelLabel?: string;
  destructive?: boolean;
  /** When set, the dialog shows a checkbox and resolves to `{ confirmed, checked }`. */
  checkboxLabel?: string;
  checkboxDefault?: boolean;
}

export interface ConfirmResult {
  confirmed: boolean;
  checked: boolean;
}

@Component({
  selector: 'app-confirm-dialog',
  imports: [FormsModule, MatButtonModule, MatCheckboxModule, MatDialogModule],
  template: `
    <h2 mat-dialog-title>{{ data.title }}</h2>
    <mat-dialog-content>
      <p>{{ data.message }}</p>
      @if (data.checkboxLabel) {
        <mat-checkbox [(ngModel)]="checked">{{ data.checkboxLabel }}</mat-checkbox>
      }
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      <button mat-button (click)="cancel()">{{ data.cancelLabel ?? 'Batal / Cancel' }}</button>
      <button
        mat-flat-button
        [color]="data.destructive ? 'warn' : 'primary'"
        (click)="confirm()"
      >
        {{ data.confirmLabel ?? 'Teruskan / Continue' }}
      </button>
    </mat-dialog-actions>
  `,
})
export class ConfirmDialog {
  readonly data = inject<ConfirmData>(MAT_DIALOG_DATA);
  private readonly ref = inject<MatDialogRef<ConfirmDialog, ConfirmResult>>(MatDialogRef);
  checked = this.data.checkboxDefault ?? true;

  confirm(): void {
    this.ref.close({ confirmed: true, checked: this.checked });
  }

  cancel(): void {
    this.ref.close({ confirmed: false, checked: this.checked });
  }
}
