import { Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { Api } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { I18n } from '../../core/i18n.service';

@Component({
  selector: 'app-branch-management',
  imports: [FormsModule, RouterLink],
  template: `
    <section class="management-page">
      <header class="page-heading">
        <div><p class="eyebrow">ANNCY FLOWERS · {{ i.t('operations') }}</p><h1>{{ i.t('branches') }}</h1>
          <p class="muted">{{ i.t('branchManagementHint') }}</p></div>
      </header>

      @if (error()) { <div class="report-error" role="alert">{{ error() }}</div> }
      @if (message()) { <div class="success-message" role="status">{{ message() }}</div> }

      @if (isAdmin()) {
        <section class="management-form">
          <div class="form-heading"><div><p class="eyebrow">{{ editingId() ? i.t('editBranch') : i.t('newBranch') }}</p>
            <h2>{{ editingId() ? i.t('editBranch') : i.t('addBranch') }}</h2></div>
            @if (editingId()) { <button class="ghost" type="button" (click)="reset()">{{ i.t('cancel') }}</button> }
          </div>
          <div class="form-grid">
            <label>{{ i.t('salesChannel') }}
              <select [(ngModel)]="form.channel_id" name="branch-channel" [disabled]="!!editingId()">
                <option value="">{{ i.t('selectChannel') }}</option>
                @for (channel of channels(); track channel.id) { <option [value]="channel.id">{{ i.name(channel) }}</option> }
              </select>
            </label>
            <label>{{ i.t('nameEn') }}<input [(ngModel)]="form.name_en" name="branch-en" maxlength="120" /></label>
            <label>{{ i.t('nameAr') }}<input [(ngModel)]="form.name_ar" name="branch-ar" maxlength="120" dir="auto" /></label>
          </div>
          <label class="check-row"><input type="checkbox" [(ngModel)]="form.active" name="branch-active" /> {{ i.t('active') }}</label>
          <button type="button" [disabled]="saving()" (click)="save()">{{ saving() ? i.t('saving') : (editingId() ? i.t('saveChanges') : i.t('addBranch')) }}</button>
        </section>
      }

      <section class="branch-list-panel">
        <div class="section-heading"><div><p class="eyebrow">{{ i.t('locationDirectory') }}</p><h2>{{ i.t('branches') }}</h2></div>
          <label class="filter-label">{{ i.t('salesChannel') }}
            <select [ngModel]="channelFilter()" (ngModelChange)="setChannel($event)" name="branch-filter">
              <option value="">{{ i.t('allChannels') }}</option>
              @for (channel of channels(); track channel.id) { <option [value]="channel.id">{{ i.name(channel) }}</option> }
            </select>
          </label>
        </div>
        <div class="branch-cards">
          @for (branch of branches(); track branch.id) {
            <article class="branch-card">
              <div class="branch-main"><span class="channel-dot" [class.dot-inactive]="branch.active === false"></span>
                <div><h3>{{ i.name(branch) }}</h3><small>{{ channelName(branch.channel_id) }} · {{ branch.active === false ? i.t('inactive') : i.t('active') }}</small></div>
              </div>
              <div class="branch-actions">
                <a class="small-link" [routerLink]="['/reports/branches', branch.id]">{{ i.t('performanceReport') }} ↗</a>
                @if (isAdmin()) {
                  <button class="ghost small-button" type="button" (click)="edit(branch)">{{ i.t('edit') }}</button>
                  <button class="ghost small-button" type="button" (click)="setActive(branch, branch.active === false)" [disabled]="saving()">
                    {{ branch.active === false ? i.t('activate') : i.t('deactivate') }}
                  </button>
                }
              </div>
            </article>
          } @empty {
            <div class="empty-report">{{ i.t('noBranches') }}</div>
          }
        </div>
      </section>
    </section>
  `,
})
export class BranchManagement {
  readonly i = inject(I18n);
  private readonly api = inject(Api);
  private readonly auth = inject(AuthService);
  readonly isAdmin = computed(() => ['owner', 'accountant'].includes(this.auth.profile()?.role ?? ''));
  readonly channels = signal<any[]>([]);
  readonly branches = signal<any[]>([]);
  readonly channelFilter = signal('');
  readonly editingId = signal('');
  readonly error = signal('');
  readonly message = signal('');
  readonly saving = signal(false);
  form = { channel_id: '', name_en: '', name_ar: '', active: true };

  constructor() {
    this.api.channels().subscribe({ next: values => { this.channels.set(values); this.refresh(); }, error: () => this.error.set(this.i.t('loadError')) });
  }

  channelName(id: string) { return this.i.name(this.channels().find(channel => channel.id === id)); }
  setChannel(id: string) { this.channelFilter.set(id); this.refresh(); }
  edit(branch: any) {
    this.editingId.set(branch.id);
    this.form = { channel_id: branch.channel_id, name_en: branch.name_en ?? '', name_ar: branch.name_ar ?? '', active: branch.active !== false };
    this.message.set('');
    this.error.set('');
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }
  reset() {
    this.editingId.set('');
    this.form = { channel_id: this.channelFilter(), name_en: '', name_ar: '', active: true };
  }
  save() {
    if (!this.form.channel_id || !this.form.name_en.trim() || !this.form.name_ar.trim()) {
      this.error.set(this.i.t('requiredBranchFields'));
      return;
    }
    this.saving.set(true);
    this.error.set('');
    const changes = { name_en: this.form.name_en, name_ar: this.form.name_ar, active: this.form.active };
    const request = this.editingId()
      ? this.api.editBranch(this.editingId(), changes)
      : this.api.addBranch(this.form);
    request.subscribe({
      next: () => { this.saving.set(false); this.message.set(this.i.t('saved')); this.reset(); this.refresh(); },
      error: () => { this.saving.set(false); this.error.set(this.i.t('saveError')); },
    });
  }
  setActive(branch: any, active: boolean) {
    this.saving.set(true);
    this.error.set('');
    this.api.editBranch(branch.id, { active }).subscribe({
      next: () => { this.saving.set(false); this.message.set(this.i.t(active ? 'branchActivated' : 'branchDeactivated')); this.refresh(); },
      error: () => { this.saving.set(false); this.error.set(this.i.t('saveError')); },
    });
  }
  private refresh() {
    const filter = this.channelFilter();
    this.api.branches(filter || undefined).subscribe({
      next: values => this.branches.set(values),
      error: () => this.error.set(this.i.t('loadError')),
    });
  }
}
