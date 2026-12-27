import { Component, inject, input, OnInit, output, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { firstValueFrom, timeout } from 'rxjs';
import { Api } from '../core/api.service';
import { apiError } from '../core/api-error';
import { I18n } from '../core/i18n.service';
import { businessDate, fils, isWholeSaleQuantity, ratio, scaled } from '../core/money';

interface Named { id: string; name_en: string; name_ar?: string }
interface Product extends Named { sale_price_fils: number }
interface InvoiceLine {
  product_id: string;
  name_en: string;
  name_ar?: string;
  qty_milli: number;
  unit_price_fils: number;
}
interface Invoice {
  id: string;
  number: string;
  created_at: string;
  customer_id: string;
  branch_id?: string | null;
  branch_name_en?: string;
  branch_name_ar?: string;
  po_number?: string;
  external_ref?: string;
  lines: InvoiceLine[];
  discount_type?: 'none' | 'percent' | 'fixed';
  discount_bps?: number;
  discount_fils: number;
  total_fils: number;
  revision?: number;
  pricing_editable: boolean;
  cash_sell?: boolean;
  customer_name_en?: string;
  customer_contact_number?: string;
  customer_address?: string;
}
interface DraftLine { product: Product; quantity: number | null }
interface Pricing {
  items: { product_id: string; qty_milli: number; expected_price_fils: number }[];
  discount_type: 'none' | 'percent' | 'fixed';
  discount_bps: number;
  discount_fils: number;
  expected_total_fils: number;
}
interface EditBody {
  expected_revision: number;
  invoice_date?: string;
  branch_id: string | null;
  po_number: string | null;
  external_ref: string | null;
  pricing: Pricing | null;
  cash_details?: {items:{description:string;amount_fils:number}[];customer_name:string|null;customer_contact_number:string|null;customer_address:string|null};
  reason: string;
}

@Component({
  selector: 'app-invoice-editor',
  imports: [FormsModule],
  templateUrl: './invoice-editor.html',
  styleUrl: './invoice-editor.css',
})
export class InvoiceEditor implements OnInit {
  readonly i = inject(I18n);
  private readonly api = inject(Api);
  readonly invoice = input.required<Invoice>();
  readonly saved = output<string>();
  readonly closed = output<void>();
  readonly saving = signal(false);
  readonly loading = signal(false);
  readonly optionsError = signal(false);
  readonly error = signal('');
  readonly products = signal<Product[]>([]);
  readonly branches = signal<Named[]>([]);
  readonly today = businessDate();
  pending: { key: string; body: EditBody } | null = null;
  lines: DraftLine[] = [];
  cashLines: {description:string;amount:string}[] = [];
  cashName=''; cashContact=''; cashAddress='';
  productId = '';
  invoiceDate = '';
  private initialDate = '';
  branchId = '';
  poNumber = '';
  externalRef = '';
  reason = '';
  discountType: Pricing['discount_type'] = 'none';
  discountValue = '0';

  ngOnInit() {
    const invoice = this.invoice();
    this.initialDate = businessDate(new Date(invoice.created_at));
    this.invoiceDate = this.initialDate;
    this.branchId = invoice.branch_id ?? '';
    this.poNumber = invoice.po_number ?? '';
    this.externalRef = invoice.external_ref ?? '';
    this.discountType = invoice.discount_type ?? 'none';
    this.discountValue = this.discountType === 'fixed' ? fils(invoice.discount_fils)
      : String((invoice.discount_bps ?? 0) / 100);
    this.lines = invoice.lines.map(line => ({
      product: { id: line.product_id, name_en: line.name_en, name_ar: line.name_ar, sale_price_fils: line.unit_price_fils },
      quantity: line.qty_milli / 1000,
    }));
    if(invoice.cash_sell){
      this.cashLines=invoice.lines.map(line=>({description:line.name_en,amount:fils(line.unit_price_fils)}));
      this.cashName=invoice.customer_name_en??'';
      this.cashContact=invoice.customer_contact_number??'';
      this.cashAddress=invoice.customer_address??'';
    }else void this.loadOptions();
  }

  async loadOptions() {
    if (this.loading()) return;
    const invoice = this.invoice();
    this.loading.set(true);
    this.optionsError.set(false);
    try {
      const branches = firstValueFrom(this.api.get<Named[]>(
        `pos/companies/${encodeURIComponent(invoice.customer_id)}/branches`,
      ).pipe(timeout(20000))).then(result => this.branches.set(result));
      const catalogue = invoice.pricing_editable ? firstValueFrom(this.api.get<{
        customers: { id: string; products: Product[] }[];
      }>('pos/configuration').pipe(timeout(20000))).then(result => {
        this.products.set(result.customers.find(customer => customer.id === invoice.customer_id)?.products ?? []);
      }) : Promise.resolve();
      this.optionsError.set((await Promise.allSettled([branches, catalogue])).some(result => result.status === 'rejected'));
    } finally {
      this.loading.set(false);
    }
  }

  availableProducts() {
    return this.products().filter(product => !this.lines.some(line => line.product.id === product.id));
  }

  addProduct() {
    const product = this.availableProducts().find(row => row.id === this.productId);
    if (!product || this.lines.length >= 40) return;
    const original = this.invoice().lines.find(line => line.product_id === product.id);
    const snapshot = original ? { ...product, name_en: original.name_en, name_ar: original.name_ar,
      sale_price_fils: original.unit_price_fils } : product;
    this.lines.push({ product: snapshot, quantity: 1 });
    this.productId = '';
  }

  pricing(): Pricing | null {
    if (!this.lines.length) return null;
    let subtotal = 0;
    const items = [];
    for (const { product, quantity } of this.lines) {
      if (!isWholeSaleQuantity(quantity)) return null;
      subtotal += product.sale_price_fils * quantity;
      items.push({ product_id: product.id, qty_milli: quantity * 1000, expected_price_fils: product.sale_price_fils });
    }
    try {
      const bps = this.discountType === 'percent' ? scaled(this.discountValue, 2) : 0;
      const fixed = this.discountType === 'fixed' ? scaled(this.discountValue) : 0;
      const discount = this.discountType === 'percent' ? ratio(subtotal, 10000, bps) : fixed;
      if (bps > 10000 || discount > subtotal || subtotal - discount > 1_000_000_000) return null;
      return { items, discount_type: this.discountType, discount_bps: bps, discount_fils: fixed,
        expected_total_fils: subtotal - discount };
    } catch {
      return null;
    }
  }

  pricingChanged(pricing: Pricing) {
    const invoice = this.invoice();
    return pricing.discount_type !== (invoice.discount_type ?? 'none')
      || pricing.discount_bps !== (invoice.discount_bps ?? 0)
      || (pricing.discount_type === 'fixed' && pricing.discount_fils !== invoice.discount_fils)
      || pricing.items.length !== invoice.lines.length
      || pricing.items.some((item, index) => item.product_id !== invoice.lines[index].product_id
        || item.qty_milli !== invoice.lines[index].qty_milli);
  }

  cashDetails(){
    try{
      const items=this.cashLines.map(line=>({description:line.description.trim(),amount_fils:scaled(line.amount)}));
      if(!items.length||items.length>40||items.some(line=>!line.description||line.amount_fils<=0)||items.reduce((sum,line)=>sum+line.amount_fils,0)>1_000_000_000)return null;
      return {items,customer_name:this.cashName.trim()||null,customer_contact_number:this.cashContact.trim()||null,customer_address:this.cashAddress.trim()||null};
    }catch{return null;}
  }
  cashTotal(){return this.cashDetails()?.items.reduce((sum,line)=>sum+line.amount_fils,0)??0;}
  hasChanges(pricing: Pricing | null) {
    const invoice = this.invoice();
    return (invoice.cash_sell && !!this.cashDetails()) || this.branchId !== (invoice.branch_id ?? '') || this.poNumber.trim() !== (invoice.po_number ?? '')
      || this.externalRef.trim() !== (invoice.external_ref ?? '') || this.invoiceDate !== this.initialDate
      || !!(pricing && this.pricingChanged(pricing));
  }

  async save() {
    if (this.saving()) return;
    const invoice = this.invoice();
    const pricing = invoice.pricing_editable ? this.pricing() : null;
    if (!this.pending) {
      if ((invoice.cash_sell&&!this.cashDetails()) || !this.invoiceDate || (invoice.pricing_editable && !pricing) || !this.hasChanges(pricing) || this.reason.trim().length < 3) return;
      this.pending = { key: crypto.randomUUID(), body: {
        expected_revision: invoice.revision ?? 0, branch_id: this.branchId || null,
        invoice_date: this.invoiceDate === this.initialDate ? undefined : this.invoiceDate,
        po_number: this.poNumber.trim() || null, external_ref: this.externalRef.trim() || null,
        ...(invoice.cash_sell?{cash_details:this.cashDetails()!}:{}),
        pricing: pricing && this.pricingChanged(pricing) ? pricing : null, reason: this.reason.trim(),
      } };
    }
    this.saving.set(true);
    this.error.set('');
    try {
      const result = await firstValueFrom(this.api.post<{ number: string }>(
        `invoices/${encodeURIComponent(invoice.id)}/edit`, this.pending.body, this.pending.key,
      ).pipe(timeout(20000)));
      this.pending = null;
      this.saved.emit(result.number);
    } catch (error) {
      const { status = 0 } = error as { status?: number };
      if (status > 0 && status < 500 && status !== 408 && status !== 429) this.pending = null;
      this.error.set(this.pending
        ? this.i.text('The edit could not be confirmed. Retry the same changes.', 'تعذر تأكيد التعديل. أعد محاولة حفظ التغييرات نفسها.')
        : apiError(error, this.i.text('Could not save the invoice changes.', 'تعذر حفظ تغييرات الفاتورة.')));
    } finally {
      this.saving.set(false);
    }
  }
}
