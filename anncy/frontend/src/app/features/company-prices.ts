import { Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { firstValueFrom, timeout } from 'rxjs';
import { Api } from '../core/api.service';
import { apiError } from '../core/api-error';
import { I18n } from '../core/i18n.service';
import { scaled } from '../core/money';

interface Product {
  id: string;
  name_en: string;
  name_ar?: string;
  barcode?: string;
  sale_price_fils: number;
}
interface Company { id: string; name_en: string; name_ar?: string; prefix: string; products: Product[]; }
interface PriceDraft extends Product { price: number | null; }
interface PriceBody { products: { product_id: string; expected_price_fils: number; sale_price_fils: number }[]; }

@Component({
  selector: 'app-company-prices',
  imports: [FormsModule, RouterLink],
  templateUrl: './company-prices.html',
  styleUrl: './company-prices.css',
})
export class CompanyPrices {
  readonly i = inject(I18n);
  private readonly api = inject(Api);
  private readonly route = inject(ActivatedRoute);
  readonly companies = signal<Company[]>([]);
  readonly selectedId = signal('');
  readonly drafts = signal<PriceDraft[]>([]);
  readonly loading = signal(false);
  readonly saving = signal(false);
  readonly error = signal('');
  readonly message = signal('');
  readonly stale = signal(false);
  readonly pending = signal<{ companyId: string; key: string; body: PriceBody } | null>(null);
  readonly locked = computed(() => this.saving() || !!this.pending());
  readonly selected = computed(() => this.companies().find(company => company.id === this.selectedId()));
  readonly changedCount = computed(() => this.drafts().filter(product => this.changed(product)).length);
  readonly valid = computed(() => this.drafts().every(product => this.priceFils(product.price) !== null));

  constructor() { void this.load(); }

  private priceFils(price: number | null): number | null {
    if (price === null) return null;
    try { return scaled(price); } catch { return null; }
  }

  changed(product: PriceDraft): boolean { return product.price !== product.sale_price_fils / 1000; }
  invalid(product: PriceDraft): boolean { return this.priceFils(product.price) === null; }

  editPrice(id: string, price: number | null): void {
    if (this.locked() || this.loading()) return;
    this.message.set('');
    this.drafts.update(products => products.map(product => product.id === id ? { ...product, price } : product));
  }

  selectCompany(id: string): void {
    if (this.locked() || this.loading() || this.changedCount()) return;
    this.selectedId.set(id);
    this.message.set('');
    this.discard();
  }

  discard(): void {
    if (this.locked() || this.loading()) return;
    this.drafts.set((this.selected()?.products || []).map(product => ({ ...product, price: product.sale_price_fils / 1000 })));
    this.error.set('');
  }

  async load(): Promise<void> {
    if (this.loading() || this.locked()) return;
    this.loading.set(true);
    this.error.set('');
    this.message.set('');
    try {
      const result = await firstValueFrom(this.api.get<{ customers: Company[] }>('pos/configuration').pipe(timeout(20000)));
      this.companies.set(result.customers);
      const requested = this.selectedId() || this.route.snapshot.queryParamMap.get('company') || '';
      this.selectedId.set(result.customers.some(company => company.id === requested) ? requested : '');
      this.drafts.set((this.selected()?.products || []).map(product => ({ ...product, price: product.sale_price_fils / 1000 })));
      this.stale.set(false);
    } catch (error) {
      this.error.set(apiError(error, this.i.text('Could not load company prices. Please retry.', 'تعذر تحميل أسعار الشركات. أعد المحاولة.')));
    } finally { this.loading.set(false); }
  }

  async save(): Promise<void> {
    if (this.saving() || this.loading() || this.stale() || (!this.pending() && !this.changedCount())) return;
    this.error.set('');
    this.message.set('');
    try {
      if (!this.pending()) {
        if (!this.selected() || !this.valid()) {
          throw new Error(this.i.text('Enter prices from 0 to 1,000,000 KWD with up to three decimal places.', 'أدخل أسعاراً من 0 إلى 1,000,000 د.ك وبحد أقصى ثلاث منازل عشرية.'));
        }
        const body: PriceBody = { products: this.drafts().filter(product => this.changed(product)).map(product => ({
          product_id: product.id,
          expected_price_fils: product.sale_price_fils,
          sale_price_fils: this.priceFils(product.price)!,
        })) };
        this.pending.set({ companyId: this.selectedId(), key: crypto.randomUUID(), body });
      }
      this.saving.set(true);
      const original = this.pending()!;
      const company = await firstValueFrom(this.api.post<Company>(
        `pos/companies/${encodeURIComponent(original.companyId)}/prices`, original.body, original.key,
      ).pipe(timeout(20000)));
      this.companies.update(companies => companies.map(row => row.id === company.id ? company : row));
      this.drafts.set(company.products.map(product => ({ ...product, price: product.sale_price_fils / 1000 })));
      this.pending.set(null);
      this.message.set(this.i.text(`Prices saved for ${this.i.name(company)}.`, `تم حفظ أسعار ${this.i.name(company)}.`));
    } catch (error: any) {
      const definitive = error.status > 0 && error.status < 500 && error.status !== 408 && error.status !== 429;
      if (definitive) this.pending.set(null);
      if (error.status === 409) this.stale.set(true);
      this.error.set(apiError(error, this.i.text('Could not confirm the price update. Retry the original prices.', 'تعذر تأكيد تحديث الأسعار. أعد محاولة حفظ الأسعار الأصلية.')));
    } finally { this.saving.set(false); }
  }
}
