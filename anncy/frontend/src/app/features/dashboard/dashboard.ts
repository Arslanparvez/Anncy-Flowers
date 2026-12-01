import { Component, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { I18n } from '../../core/i18n.service';
import { Api } from '../../core/api.service';

type Period = 'day' | 'week' | 'month';

@Component({
  selector: 'app-dashboard',
  imports: [RouterLink],
  template: `
    <section class="dashboard-page">
      <header class="page-heading">
        <div>
          <p class="eyebrow">ANNCY FLOWERS · {{ i.t('overview') }}</p>
          <h1>{{ i.t('dashboard') }}</h1>
          <p class="muted">{{ rangeLabel() }}</p>
        </div>
        <label class="date-control">
          <span>{{ i.t('reportDate') }}</span>
          <input type="date" [value]="day()" (change)="setDay($event)" />
        </label>
      </header>

      <nav class="period-tabs" [attr.aria-label]="i.t('reportPeriod')">
        @for (p of periods; track p) {
          <button type="button" [class.selected]="period() === p" (click)="setPeriod(p)">{{ i.t(p) }}</button>
        }
      </nav>

      @if (error()) {
        <div class="report-error" role="alert">{{ error() }}</div>
      }
      @if (!d() && !error()) {
        <div class="report-loading" aria-live="polite">{{ i.t('loading') }}</div>
      }
      @if (d(); as s) {
        <section class="dashboard-hero">
          <div>
            <p>{{ i.t('salesInPeriod') }}</p>
            <h2>{{ i.money(s.sales) }}</h2>
            <span>{{ i.t('netAfterReturns') }} · {{ i.money(s.net) }}</span>
          </div>
          <div class="hero-side">
            <span class="hero-icon" aria-hidden="true">✿</span>
            <div><small>{{ i.t('todaySales') }}</small><b>{{ i.money(s.today_sales) }}</b></div>
          </div>
        </section>

        <section class="stats" [attr.aria-label]="i.t('salesSummary')">
          @for (k of kpis; track k) {
            @if (s[k] !== null) {
              <article class="stat-card" [class]="'stat-card accent-' + k">
                <span class="stat-mark" aria-hidden="true">{{ statMark[k] }}</span>
                <span class="stat-label">{{ i.t(k) }}</span>
                <b>{{ k === 'invoices' ? s[k] : i.money(s[k]) }}</b>
              </article>
            }
          }
        </section>

        <section class="report-panel comparison-panel">
          <div class="section-heading">
            <div><p class="eyebrow">{{ i.t('performance') }}</p><h2>{{ i.t('salesComparison') }}</h2></div>
            <div class="chart-tabs" [attr.aria-label]="i.t('comparisonPeriod')">
              @for (p of periods; track p) {
                <button type="button" [class.selected]="chartPeriod() === p" (click)="chartPeriod.set(p)">{{ i.t(p) }}</button>
              }
            </div>
          </div>
          <div class="chart" role="img" [attr.aria-label]="i.t('salesComparison') + ' — ' + i.t(chartPeriod())">
            @for (point of chartData(); track point.date) {
              <div class="chart-column" [title]="point.label + ': ' + i.money(point.sales)">
                <span class="chart-value">{{ compact(point.sales) }}</span>
                <div class="chart-track"><div class="chart-bar" [style.height.%]="barHeight(point.sales)"></div></div>
                <span class="chart-label">{{ point.label }}</span>
              </div>
            }
          </div>
          <div class="chart-caption"><span class="legend-dot"></span>{{ i.t('sales') }}</div>
        </section>

        @for (g of groups; track g.id) {
          <section class="channel-section">
            <div class="section-heading channel-heading">
              <div><p class="eyebrow">{{ g.number }}</p><h2>{{ i.t(g.key) }}</h2></div>
              <span class="section-total">{{ i.money(groupTotal(g.id, s.by_channel)) }}</span>
            </div>
            <div class="channel-grid">
              @for (c of byGroup(g.id); track c.id) {
                <a class="channel-card" [routerLink]="['/reports/channels', c.id]">
                  <div class="channel-card-top"><span class="channel-dot" [class]="'dot-' + g.id"></span><span class="arrow" aria-hidden="true">↗</span></div>
                  <h3>{{ i.name(c) }}</h3>
                  <b>{{ i.money(s.by_channel[c.id] || 0) }}</b>
                  <span class="channel-link">{{ i.t('viewTransactions') }} <span aria-hidden="true">→</span></span>
                </a>
              }
              @if (!byGroup(g.id).length) {
                <div class="empty-channels">{{ i.t('noChannels') }}</div>
              }
            </div>
          </section>
        }
      }
    </section>
  `,
})
export class Dashboard {
  readonly i = inject(I18n);
  private readonly api = inject(Api);
  readonly d = signal<any>(null);
  readonly chans = signal<any[]>([]);
  readonly error = signal('');
  readonly period = signal<Period>('day');
  readonly chartPeriod = signal<Period>('day');
  readonly day = signal(new Date().toISOString().slice(0, 10));
  readonly periods: Period[] = ['day', 'week', 'month'];
  readonly kpis = ['invoices', 'returns', 'damaged', 'discounts', 'net', 'expenses'];
  readonly statMark: Record<string, string> = {
    invoices: '↗', returns: '↩', damaged: '✕', discounts: '%', net: '✿', expenses: '−',
  };
  readonly groups = [
    { id: 'wholesale', key: 'wholesale', number: '01' },
    { id: 'direct', key: 'direct', number: '02' },
    { id: 'online', key: 'online', number: '03' },
  ];

  constructor() {
    this.api.channels().subscribe({ next: this.chans.set, error: () => this.chans.set([]) });
    this.load();
  }

  byGroup = (group: string) => this.chans().filter(channel => channel.group === group && channel.active !== false);
  groupTotal(group: string, totals: Record<string, number>) {
    return this.byGroup(group).reduce((sum, channel) => sum + (totals?.[channel.id] ?? 0), 0);
  }
  chartData() { return this.d()?.comparison?.[this.chartPeriod()] ?? []; }
  barHeight(value: number) {
    const max = Math.max(0, ...this.chartData().map((point: any) => Number(point.sales) || 0));
    return max === 0 ? 2 : Math.max(3, (Number(value) / max) * 100);
  }
  compact(value: number) {
    return new Intl.NumberFormat(this.i.lang(), { notation: 'compact', maximumFractionDigits: 1 }).format(Number(value) || 0);
  }
  rangeLabel() {
    const labels: Record<string, string> = {
      day: this.day(),
      week: this.d()?.start_date && this.d()?.end_date ? `${this.d().start_date} — ${this.d().end_date}` : '',
      month: this.d()?.start_date && this.d()?.end_date ? `${this.d().start_date} — ${this.d().end_date}` : '',
    };
    return labels[this.period()] || this.day();
  }
  setPeriod(period: Period) { this.period.set(period); this.load(); }
  setDay(event: Event) {
    const value = (event.target as HTMLInputElement).value;
    if (value) { this.day.set(value); this.load(); }
  }
  private load() {
    this.d.set(null);
    this.error.set('');
    this.api.dashboard(this.period(), this.day()).subscribe({
      next: this.d.set,
      error: () => this.error.set(this.i.t('reportLoadError')),
    });
  }
}
