import { Component, inject, signal } from '@angular/core';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { Api } from '../../core/api.service';
import { I18n } from '../../core/i18n.service';

type Period = 'day' | 'week' | 'month';

@Component({
  selector: 'app-branch-report',
  imports: [RouterLink],
  template: `
    <section class="report-page">
      <a class="report-back" routerLink="/branches">← {{ i.t('branches') }}</a>
      <header class="page-heading">
        <div><p class="eyebrow">{{ i.t('performanceReport') }} · ANNCY FLOWERS</p>
          @if (data(); as report) {
            <h1>{{ i.name(report.branch) }}</h1>
            <p class="muted">{{ report.start_date }} — {{ report.end_date }}</p>
          } @else { <h1>{{ i.t('branchReport') }}</h1> }
        </div>
        <label class="date-control"><span>{{ i.t('reportDate') }}</span>
          <input type="date" [value]="day()" (change)="setDay($event)" />
        </label>
      </header>

      <nav class="period-tabs" [attr.aria-label]="i.t('reportPeriod')">
        @for (p of periods; track p) {
          <button type="button" [class.selected]="period() === p" (click)="setPeriod(p)">{{ i.t(p) }}</button>
        }
      </nav>
      @if (error()) { <div class="report-error" role="alert">{{ error() }}</div> }
      @if (loading()) { <div class="report-loading" aria-live="polite">{{ i.t('loading') }}</div> }
      @if (data(); as report) {
        <section class="report-summary" [attr.aria-label]="i.t('branchPerformance')">
          @for (key of summaryKeys; track key) {
            <article><span>{{ i.t(key) }}</span><b>{{ key === 'invoices' ? report[key] : i.money(report[key]) }}</b></article>
          }
        </section>
        <section class="transactions">
          <header class="transactions-head"><h2>{{ i.t('transactions') }} · {{ report.transactions.length }}</h2></header>
          @for (transaction of report.transactions; track transaction.id) {
            <article class="transaction">
              <div class="transaction-main"><b>{{ transaction.kind === 'sale' ? i.t('invoice') : i.t('return') }} {{ transaction.number }}</b>
                <small>{{ formatDate(transaction.at) }}</small></div>
              <span class="transaction-kind" [class.return]="transaction.kind === 'return'">{{ transaction.kind === 'sale' ? i.t('sale') : i.t('return') }}</span>
              <span class="transaction-main"><small>{{ i.t('status') }}</small><b>{{ transaction.status }}</b></span>
              <b class="transaction-total">{{ transaction.total < 0 ? '−' : '' }}{{ i.money(abs(transaction.total)) }}</b>
              @if (transaction.kind === 'sale' && transaction.lines?.length) {
                <details><summary>{{ i.t('saleDetails') }}</summary><div class="transaction-lines">
                  @for (line of transaction.lines; track line.product_id) { <span>{{ i.name(line) }} × {{ line.qty }} · {{ i.money(line.total) }}</span> }
                </div></details>
              } @else if (transaction.kind === 'return') {
                <details><summary>{{ i.t('details') }}</summary><div class="transaction-lines">
                  @if (transaction.product) { <span>{{ i.t('product') }}: {{ transaction.product }}</span> }
                  @if (transaction.condition) { <span>{{ i.t('condition') }}: {{ transaction.condition }}</span> }
                  @if (transaction.reason) { <span>{{ i.t('reason') }}: {{ transaction.reason }}</span> }
                </div></details>
              }
            </article>
          } @empty { <div class="empty-report">{{ i.t('noTransactions') }}</div> }
        </section>
      }
    </section>
  `,
})
export class BranchReport {
  readonly i = inject(I18n);
  private readonly api = inject(Api);
  private readonly branchId = inject(ActivatedRoute).snapshot.paramMap.get('id') ?? '';
  readonly data = signal<any>(null);
  readonly loading = signal(true);
  readonly error = signal('');
  readonly period = signal<Period>('day');
  readonly day = signal(new Date().toISOString().slice(0, 10));
  readonly periods: Period[] = ['day', 'week', 'month'];
  readonly summaryKeys = ['sales', 'invoices', 'returns', 'damaged', 'discounts', 'net'];

  constructor() { this.load(); }
  abs(value: number) { return Math.abs(Number(value) || 0); }
  formatDate(value: string | null) {
    if (!value) return '—';
    return new Intl.DateTimeFormat(this.i.lang(), { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value));
  }
  setPeriod(period: Period) { this.period.set(period); this.load(); }
  setDay(event: Event) {
    const value = (event.target as HTMLInputElement).value;
    if (value) { this.day.set(value); this.load(); }
  }
  private load() {
    this.loading.set(true);
    this.error.set('');
    this.api.branchReport(this.branchId, this.period(), this.day()).subscribe({
      next: response => { this.data.set(response); this.loading.set(false); },
      error: () => { this.data.set(null); this.error.set(this.i.t('reportLoadError')); this.loading.set(false); },
    });
  }
}
