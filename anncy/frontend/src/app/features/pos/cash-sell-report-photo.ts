import { Component, DestroyRef, inject, input, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { timeout } from 'rxjs';
import { Api } from '../../core/api.service';
import { I18n } from '../../core/i18n.service';

@Component({
  selector: 'app-cash-sell-report-photo',
  template: `
    @if (url(); as image) {
      <a [href]="image" target="_blank" rel="noopener" [attr.aria-label]="i.text('View product photo', 'عرض صورة المنتج')">
        <img [src]="image" [alt]="i.text('Product photo', 'صورة المنتج')" width="48" height="48" (error)="imageFailed()">
      </a>
    } @else if (failed()) {
      <button type="button" class="ghost" (click)="load()">{{ i.text('Retry photo', 'إعادة تحميل الصورة') }}</button>
    } @else {
      <small class="muted" role="status">{{ i.text('Loading photo…', 'جار تحميل الصورة…') }}</small>
    }
  `,
  styles: [`
    a { display: inline-block; }
    img { display: block; border-radius: 6px; object-fit: cover; }
    button { min-height: 44px; padding-inline: 6px; }
  `],
})
export class CashSellReportPhoto implements OnInit {
  readonly invoiceId = input.required<string>();
  readonly i = inject(I18n);
  readonly url = signal('');
  readonly failed = signal(false);
  private readonly api = inject(Api);
  private readonly destroyRef = inject(DestroyRef);

  ngOnInit() { this.load(); }

  load() {
    this.failed.set(false);
    this.api.get<{ download_url: string }>(`invoices/${encodeURIComponent(this.invoiceId())}/cash-sell-photo/download-url`)
      .pipe(timeout(20000), takeUntilDestroyed(this.destroyRef))
      .subscribe({ next: result => this.url.set(result.download_url), error: () => this.imageFailed() });
  }

  imageFailed() {
    this.url.set('');
    this.failed.set(true);
  }
}
