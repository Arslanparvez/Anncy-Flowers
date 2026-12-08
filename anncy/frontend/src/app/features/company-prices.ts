import { ChangeDetectorRef, Component, computed, inject, signal } from '@angular/core';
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
interface PriceDraft extends Product {
  price: number | null; nameEn: string; nameAr: string; isNew?: boolean; removed?: boolean; editingName?: boolean;
}
interface PriceBody {
  products: { product_id: string; expected_price_fils: number; sale_price_fils: number;
    names?: { expected_name_en: string; expected_name_ar: string; name_en: string; name_ar: string } }[];
  additions?: { name_en: string; name_ar: string; barcode: string; sale_price_fils: number }[];
  deletions?: { product_id: string; expected_name_en: string; expected_name_ar: string; expected_price_fils: number }[];
}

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
  private readonly changeDetector = inject(ChangeDetectorRef);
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
  readonly removedCount = computed(() => this.drafts().filter(product => product.removed).length);
  readonly productLimit = 100;
  readonly retainedCount = computed(() => this.drafts().length - this.removedCount());
  readonly valid = computed(() => this.drafts().every(product => product.removed || (!this.invalid(product) && !!product.nameEn.trim())));

  constructor() { void this.load(); }

  private priceFils(price: number | null): number | null {
    if (price === null) return null;
    try { return scaled(price); } catch { return null; }
  }

  private namesChanged(product: PriceDraft): boolean {
    return product.nameEn.trim() !== product.name_en.trim() || product.nameAr.trim() !== (product.name_ar || '').trim();
  }

  changed(product: PriceDraft): boolean {
    return !!(product.isNew || product.removed) || product.price !== product.sale_price_fils / 1000 || this.namesChanged(product);
  }
  invalid(product: PriceDraft): boolean { return this.priceFils(product.price) === null; }

  editPrice(id: string, price: number | null): void {
    this.updateDraft(id, { price });
  }

  editName(id: string, field: 'nameEn' | 'nameAr', value: string): void {
    this.updateDraft(id, { [field]: value });
  }

  toggleNameEditor(product: PriceDraft, container: HTMLElement): void {
    if (this.locked() || this.loading() || this.stale() || product.removed || product.isNew) return;
    if (product.editingName) {
      this.updateDraft(product.id, { editingName: false, nameEn: product.name_en, nameAr: product.name_ar || '' });
      return;
    }
    this.updateDraft(product.id, { editingName: true });
    this.changeDetector.detectChanges();
    container.querySelector<HTMLInputElement>(this.i.lang() === 'ar' ? '.price-name-ar' : '.price-name-en')?.focus();
  }

  editBarcode(id: string, barcode: string): void {
    this.updateDraft(id, { barcode });
  }

  private updateDraft(id: string, changes: Partial<PriceDraft>): void {
    if (this.locked() || this.loading()) return;
    this.message.set('');
    this.drafts.update(products => products.map(product => product.id === id ? { ...product, ...changes } : product));
  }

  addProduct(): void {
    if (this.locked() || this.loading() || this.stale() || !this.selected() || this.retainedCount() >= this.productLimit) return;
    this.message.set('');
    this.drafts.update(products => [{ id: crypto.randomUUID(), isNew: true, name_en: '', nameEn: '', nameAr: '',
      barcode: '', price: null, sale_price_fils: 0 }, ...products]);
  }

  toggleRemoval(product: PriceDraft): void {
    if (this.locked() || this.loading() || this.stale()) return;
    if (product.isNew) {
      this.drafts.update(products => products.filter(row => row.id !== product.id));
    } else {
      if (product.removed && this.retainedCount() >= this.productLimit) return;
      this.updateDraft(product.id, { removed: !product.removed });
    }
  }

  private resetDrafts(products: Product[]): void {
    this.drafts.set(products.map(product => ({ ...product, price: product.sale_price_fils / 1000,
      nameEn: product.name_en, nameAr: product.name_ar || '' })));
  }

  selectCompany(id: string): void {
    if (this.locked() || this.loading() || this.changedCount()) return;
    this.selectedId.set(id);
    this.message.set('');
    this.discard();
  }

  discard(): void {
    if (this.locked() || this.loading()) return;
    this.resetDrafts(this.selected()?.products || []);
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
      this.resetDrafts(this.selected()?.products || []);
      this.stale.set(false);
    } catch (error) {
      this.error.set(apiError(error, this.i.text('Could not load the company catalogue. Please retry.', 'تعذر تحميل قائمة منتجات الشركة. أعد المحاولة.')));
    } finally { this.loading.set(false); }
  }

  async save(): Promise<void> {
    if (this.saving() || this.loading() || this.stale() || (!this.pending() && !this.changedCount())) return;
    this.error.set('');
    this.message.set('');
    try {
      if (!this.pending()) {
        if (!this.selected() || !this.valid()) {
          throw new Error(this.i.text('Enter an English product name and a valid price for each item.', 'أدخل اسم المنتج بالإنجليزية وسعراً صالحاً لكل صنف.'));
        }
        const drafts = this.drafts();
        const additions = drafts.filter(product => product.isNew).map(product => ({ name_en: product.nameEn.trim(),
          name_ar: product.nameAr.trim(), barcode: (product.barcode || '').trim(), sale_price_fils: this.priceFils(product.price)! }));
        const deletions = drafts.filter(product => product.removed).map(product => ({ product_id: product.id,
          expected_name_en: product.name_en, expected_name_ar: product.name_ar || '', expected_price_fils: product.sale_price_fils }));
        const body: PriceBody = {
          products: drafts.filter(product => !product.isNew && !product.removed && this.changed(product)).map(product => ({
            product_id: product.id,
            expected_price_fils: product.sale_price_fils,
            sale_price_fils: this.priceFils(product.price)!,
            ...(this.namesChanged(product) ? { names: {
              expected_name_en: product.name_en,
              expected_name_ar: product.name_ar || '',
              name_en: product.nameEn.trim(),
              name_ar: product.nameAr.trim(),
            } } : {}),
          })),
          ...(additions.length ? { additions } : {}),
          ...(deletions.length ? { deletions } : {}),
        };
        this.pending.set({ companyId: this.selectedId(), key: crypto.randomUUID(), body });
      }
      this.saving.set(true);
      const original = this.pending()!;
      const company = await firstValueFrom(this.api.post<Company>(
        `pos/companies/${encodeURIComponent(original.companyId)}/prices`, original.body, original.key,
      ).pipe(timeout(20000)));
      this.companies.update(companies => companies.map(row => row.id === company.id ? company : row));
      this.resetDrafts(company.products);
      this.pending.set(null);
      this.message.set(this.i.text(`Product changes saved for ${this.i.name(company)}.`, `تم حفظ تغييرات منتجات ${this.i.name(company)}.`));
    } catch (error: any) {
      const definitive = error.status > 0 && error.status < 500 && error.status !== 408 && error.status !== 429;
      if (definitive) this.pending.set(null);
      if (error.status === 409) this.stale.set(true);
      this.error.set(apiError(error, this.i.text('Could not confirm the update. Try saving again.', 'تعذر تأكيد التحديث. أعد محاولة الحفظ.')));
    } finally { this.saving.set(false); }
  }
}
