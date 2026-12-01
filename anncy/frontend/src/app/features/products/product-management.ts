import { Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { I18n } from '../../core/i18n.service';

@Component({
  selector: 'app-product-management',
  imports: [FormsModule],
  template: `
    <section class="management-page">
      <header class="page-heading">
        <div><p class="eyebrow">ANNCY FLOWERS · {{ i.t('catalogue') }}</p><h1>{{ i.t('products') }}</h1>
          <p class="muted">{{ i.t('productManagementHint') }}</p></div>
      </header>

      @if (error()) { <div class="report-error" role="alert">{{ error() }}</div> }
      @if (message()) { <div class="success-message" role="status">{{ message() }}</div> }

      @if (isAdmin()) {
        <section class="management-form">
          <div class="form-heading"><div><p class="eyebrow">{{ editingId() ? i.t('editProduct') : i.t('newProduct') }}</p>
            <h2>{{ editingId() ? i.t('editProduct') : i.t('addProduct') }}</h2></div>
            @if (editingId()) { <button class="ghost" type="button" (click)="reset()">{{ i.t('cancel') }}</button> }
          </div>
          <div class="form-grid product-form-grid">
            <label>{{ i.t('salesChannel') }}
              <select [(ngModel)]="form.channel_id" (ngModelChange)="channelChanged($event)" name="product-channel">
                <option value="">{{ i.t('selectChannel') }}</option>
                @for (channel of channels(); track channel.id) { <option [value]="channel.id">{{ i.name(channel) }}</option> }
              </select>
            </label>
            <label>{{ i.t('nameEn') }}<input [(ngModel)]="form.name_en" name="product-en" maxlength="120" /></label>
            <label>{{ i.t('nameAr') }}<input [(ngModel)]="form.name_ar" name="product-ar" maxlength="120" dir="auto" /></label>
            <label>{{ i.t('barcode') }}<input [(ngModel)]="form.barcode" name="product-barcode" inputmode="numeric" pattern="[0-9]+" maxlength="64" /></label>
            <label>{{ i.t('sellingPrice') }}<input type="number" min="0" step="0.001" [(ngModel)]="form.price" name="product-price" /></label>
            <label>{{ i.t('costPrice') }}<input type="number" min="0" step="0.001" [(ngModel)]="form.cost" name="product-cost" /></label>
            <label>{{ i.t('category') }}<input [(ngModel)]="form.category" name="product-category" maxlength="100" /></label>
            <label>{{ i.t('unit') }}<input [(ngModel)]="form.unit" name="product-unit" maxlength="40" /></label>
          </div>

          <div class="branch-assignments">
            <div><h3>{{ i.t('branchAvailability') }}</h3><p>{{ i.t('branchAssignmentHint') }}</p></div>
            <label class="check-row"><input type="checkbox" [checked]="allBranches()" (change)="toggleAllBranches($any($event.target).checked)" /> {{ i.t('allChannelBranches') }}</label>
            @if (!allBranches()) {
              <div class="branch-checkboxes">
                @for (branch of branches(); track branch.id) {
                  <label class="check-row"><input type="checkbox" [checked]="form.branch_ids.includes(branch.id)" (change)="toggleBranch(branch.id, $any($event.target).checked)" /> {{ i.name(branch) }}</label>
                } @empty { <span class="muted">{{ i.t('noActiveBranches') }}</span> }
              </div>
            }
          </div>

          <div class="upload-control">
            <div><h3>{{ i.t('productImage') }}</h3><p>{{ i.t('productImageHint') }}</p></div>
            <div class="upload-actions">
              @if (previewUrl()) { <img class="product-preview" [src]="previewUrl()" [alt]="i.t('productImage')" /> }
              <input type="file" accept="image/jpeg,image/png,image/webp" (change)="uploadImage($event)" />
              @if (uploading()) { <span class="muted">{{ i.t('uploading') }}</span> }
              @if (form.image_file_id) { <span class="upload-ready">{{ i.t('imageReady') }}</span> }
            </div>
          </div>
          <label class="check-row"><input type="checkbox" [(ngModel)]="form.active" name="product-active" /> {{ i.t('active') }}</label>
          <div class="form-actions">
            <button type="button" [disabled]="saving() || uploading()" (click)="save()">{{ saving() ? i.t('saving') : (editingId() ? i.t('saveChanges') : i.t('addProduct')) }}</button>
            @if (editingId()) {
              <button class="ghost" type="button" [disabled]="saving()" (click)="setActive(!form.active)">{{ form.active ? i.t('deactivate') : i.t('activate') }}</button>
            }
          </div>
        </section>
      } @else {
        <div class="report-error">{{ i.t('productAdminOnly') }}</div>
      }

      <section class="branch-list-panel">
        <div class="section-heading"><div><p class="eyebrow">{{ i.t('catalogue') }}</p><h2>{{ i.t('products') }}</h2></div>
          <label class="filter-label">{{ i.t('salesChannel') }}
            <select [ngModel]="channelFilter()" (ngModelChange)="setChannel($event)" name="product-filter">
              <option value="">{{ i.t('allChannels') }}</option>
              @for (channel of channels(); track channel.id) { <option [value]="channel.id">{{ i.name(channel) }}</option> }
            </select>
          </label>
        </div>
        <div class="product-list">
          @for (product of products(); track product.id) {
            <article class="product-row">
              <div class="product-identity">
                @if (product.image_url) { <img [src]="product.image_url" [alt]="i.name(product)" /> }
                @else { <span class="product-image-placeholder" aria-hidden="true">✿</span> }
                <div><b>{{ i.name(product) }}</b><small>{{ product.barcode }} · {{ channelName(product.channel_id) }}</small></div>
              </div>
              <div class="product-facts"><span>{{ i.t('sellingPrice') }} <b>{{ i.money(product.price) }}</b></span>
                <span>{{ i.t('unit') }} <b>{{ product.unit }}</b></span>
                <span class="status-pill" [class.inactive-pill]="product.active === false">{{ product.active === false ? i.t('inactive') : i.t('active') }}</span></div>
              @if (isAdmin()) { <button class="ghost small-button" type="button" (click)="edit(product)">{{ i.t('edit') }}</button> }
            </article>
          } @empty { <div class="empty-report">{{ i.t('noProducts') }}</div> }
        </div>
      </section>
    </section>
  `,
})
export class ProductManagement {
  readonly i = inject(I18n);
  private readonly api = inject(Api);
  private readonly auth = inject(AuthService);
  readonly isAdmin = computed(() => ['owner', 'accountant'].includes(this.auth.profile()?.role ?? ''));
  readonly channels = signal<any[]>([]);
  readonly branches = signal<any[]>([]);
  readonly products = signal<any[]>([]);
  readonly channelFilter = signal('');
  readonly editingId = signal('');
  readonly allBranches = signal(true);
  readonly previewUrl = signal('');
  readonly error = signal('');
  readonly message = signal('');
  readonly saving = signal(false);
  readonly uploading = signal(false);
  form = this.emptyForm();

  constructor() {
    this.api.channels().subscribe({
      next: values => { this.channels.set(values); this.refresh(); },
      error: () => this.error.set(this.i.t('loadError')),
    });
  }

  private emptyForm() {
    return { name_en: '', name_ar: '', barcode: '', channel_id: '', branch_ids: [] as string[], price: 0, cost: 0,
      category: '', unit: 'pcs', active: true, image_file_id: null as string | null, image_url: null as string | null };
  }
  channelName(id: string) { return this.i.name(this.channels().find(channel => channel.id === id)); }
  setChannel(id: string) { this.channelFilter.set(id); this.refresh(); }
  channelChanged(id: string) {
    this.form.channel_id = id;
    this.form.branch_ids = [];
    this.allBranches.set(true);
    this.loadBranches(id);
  }
  toggleAllBranches(all: boolean) {
    this.allBranches.set(all);
    if (all) this.form.branch_ids = [];
  }
  toggleBranch(id: string, checked: boolean) {
    this.form.branch_ids = checked ? [...new Set([...this.form.branch_ids, id])] : this.form.branch_ids.filter(branchId => branchId !== id);
  }
  edit(product: any) {
    this.editingId.set(product.id);
    this.form = { ...this.emptyForm(), ...product, branch_ids: product.branch_ids ?? [],
      image_file_id: product.image_file_id ?? null, image_url: product.image_file_id ? null : (product.image_url ?? null) };
    this.allBranches.set(!this.form.branch_ids.length);
    this.previewUrl.set(product.image_url || '');
    this.loadBranches(product.channel_id);
    this.message.set('');
    this.error.set('');
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }
  reset() {
    this.editingId.set('');
    this.form = this.emptyForm();
    this.allBranches.set(true);
    this.previewUrl.set('');
  }
  uploadImage(event: Event) {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    if (!file) return;
    this.error.set('');
    this.uploading.set(true);
    this.previewUrl.set(URL.createObjectURL(file));
    this.api.upload(file, 'product_image').subscribe({
      next: fileId => { this.form.image_file_id = fileId; this.form.image_url = null; this.uploading.set(false); },
      error: () => { this.uploading.set(false); this.error.set(this.i.t('imageUploadError')); },
    });
  }
  save() {
    if (!this.form.channel_id || !this.form.name_en.trim() || !this.form.name_ar.trim() || !/^\d{1,64}$/.test(this.form.barcode)
        || (!this.form.image_file_id && !this.form.image_url)
        || (!this.allBranches() && this.form.branch_ids.length === 0)) {
      this.error.set(this.i.t('requiredProductFields'));
      return;
    }
    this.saving.set(true);
    this.error.set('');
    const payload = { ...this.form, branch_ids: this.allBranches() ? [] : this.form.branch_ids };
    const request = this.editingId() ? this.api.editProduct(this.editingId(), payload) : this.api.addProduct(payload);
    request.subscribe({
      next: () => { this.saving.set(false); this.message.set(this.i.t('saved')); this.reset(); this.refresh(); },
      error: () => { this.saving.set(false); this.error.set(this.i.t('saveError')); },
    });
  }
  setActive(active: boolean) { this.form.active = active; this.save(); }
  private loadBranches(channelId: string) {
    if (!channelId) { this.branches.set([]); return; }
    this.api.branches(channelId).subscribe({
      next: values => this.branches.set(values.filter(branch => branch.active !== false)),
      error: () => this.error.set(this.i.t('loadError')),
    });
  }
  private refresh() {
    const channelId = this.channelFilter();
    this.api.products(channelId || undefined, undefined, true).subscribe({
      next: values => {
        const products = values.map(product => ({ ...product, image_url: product.image_url || '' }));
        this.products.set(products);
        for (const product of products) {
          if (product.image_file_id) {
            this.api.productImage(product.id).subscribe({
              next: image => this.products.update(current => current.map(item => item.id === product.id ? { ...item, image_url: image.download_url } : item)),
            });
          }
        }
      },
      error: () => this.error.set(this.i.t('loadError')),
    });
  }
}
