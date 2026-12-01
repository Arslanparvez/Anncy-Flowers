import { Component, inject, signal, computed } from '@angular/core';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { FormsModule } from '@angular/forms';
import { firstValueFrom, forkJoin, timeout } from 'rxjs';
import { I18n } from '../../core/i18n.service';
import { Api } from '../../core/api.service';
import { Connection } from '../../core/connection.service';
import { isWholeSaleQuantity, formatQuantity, scaled, ratio } from '../../core/money';
import { apiError } from '../../core/api-error';

interface CartLine { p: any; qty: number | null; quantityTouched: boolean; }

@Component({ selector: 'app-pos', imports: [FormsModule, RouterLink], styles: [`.quantity-error { grid-column: 1 / -1; color: #a43630; font-size: 0.75rem; }.payment-help{font-size:.73rem;line-height:1.55}.payment-summary{margin-block:.85rem;padding:.65rem .8rem;border:1px solid #dce5f1;border-radius:8px;background:#f5f8fd;font-size:.78rem}.receipt-result h3{margin:0 0 .65rem;font-size:1.05rem;line-height:1.5}.receipt-result a{display:block;margin-block:.45rem}`], template: `
<header class="page-heading"><div><p class="eyebrow">ANNCY FLOWERS / {{ i.text('REGISTER', 'نقطة البيع') }}</p>
<h1>{{ i.text('A little beauty, every day.', 'جمال صغير، كل يوم.') }}</h1><p class="muted">{{ i.text('Choose a channel and start a new sale.', 'اختر قناة وابدأ عملية بيع جديدة.') }}</p></div>
<span class="badge" [class.warning]="!connection.online()">{{ connection.online() ? i.text('Online', 'متصل') : i.text('Offline · connection required', 'غير متصل · يلزم الاتصال') }}</span></header>
@if (error()) { <div class="report-error" role="alert">{{ error() }}</div> }
@if (notice()) { <div class="success-message" role="status">{{ notice() }}</div> }
<div class="scope-bar">
<label>{{ i.text('Sales channel', 'قناة البيع') }}<select [disabled]="locked()" [ngModel]="channel" (ngModelChange)="changeChannel($event)"><option value="">—</option>@for(c of channels(); track c.id){<option [value]="c.id">{{ i.name(c) }}</option>}</select></label>
<label>{{ i.text('Branch', 'الفرع') }}<select [disabled]="locked()" [ngModel]="branch" (ngModelChange)="changeBranch($event)"><option value="">—</option>@for(b of branches(); track b.id){<option [value]="b.id">{{ i.name(b) }}</option>}</select></label>
<label>{{ i.text('Customer / company', 'العميل / الشركة') }}<select [disabled]="locked()" [ngModel]="customer" (ngModelChange)="changeCustomer($event)"><option value="">{{ i.text('Walk-in customer', 'عميل نقدي') }}</option>@for(c of customers(); track c.id){<option [value]="c.id">{{ i.name(c) }}</option>}</select></label>
</div>
<div class="scope-bar"><p class="muted">{{i.text('Stock warehouse: ','مستودع المخزون: ')}}{{warehouseName()||i.text('Not assigned','غير محدد')}} · {{i.text('The API verifies stock and saves the sale at checkout.','يتحقق الخادم من المخزون ويحفظ البيع عند إتمامه.')}}</p><a routerLink="/operations/inventory" [queryParams]="{warehouse_id:warehouseId()}">{{i.text('Record stock','تسجيل المخزون')}}</a><button class="ghost" [disabled]="!connection.online()||stockLoading()" (click)="refreshStock()">{{i.text('Refresh stock','تحديث المخزون')}}</button></div>
@if(stockError()){<p class="muted" role="status">{{stockError()}}</p>}
@if(customer){<p class="number-preview">{{ i.text('Company sequence', 'تسلسل الشركة') }}: <bdi>{{ customerPrefix() }}#…</bdi> · {{ i.text('Official number assigned when the server completes the sale.', 'يُخصص الرقم الرسمي عند إتمام البيع على الخادم.') }}</p>}
<div class="pos"><section>
<label class="search-field">{{ i.text('Find a flower or scan a barcode', 'ابحث عن زهرة أو امسح الباركود') }}<input autofocus [ngModel]="query()" (ngModelChange)="query.set($event)" (keydown.enter)="scan()" [placeholder]="i.text('Name or barcode…', 'الاسم أو الباركود…')"></label>
@if(loading()){<p role="status">{{ i.text('Loading catalogue…', 'جار تحميل المنتجات…') }}</p>}
<div class="tiles">@for(p of shown(); track p.id){<button class="tile" [disabled]="locked()||(connection.online()&&stock()!==null&&(stock()?.[p.id]||0)<1000)" (click)="add(p)">
@if(p.image_url){<img [src]="p.image_url" [alt]="i.name(p)">} @else {<div class="flower-placeholder" aria-hidden="true">✿</div>}
<div><b>{{ i.name(p) }}</b><small class="block"><bdi>{{ p.barcode }}</bdi></small><strong><bdi>{{ i.amount(p.sale_price_fils) }}</bdi></strong>@if(connection.online()&&stock()!==null){<small class="block">{{i.text('Available: ','المتاح: ')}}<bdi>{{formatQuantity(stock()?.[p.id]||0)}}</bdi>@if(!stock()?.[p.id]){ · {{i.text('Receive stock first','سجّل استلام المخزون أولاً')}}}</small>}</div></button>}
@empty{<p class="empty-report">{{ i.text('No products here yet. Add products and receive or produce stock to get started.', 'لا توجد منتجات. أضف المنتجات واستلم المخزون أو سجّل الإنتاج للبدء.') }}</p>}</div>
@if(connection.online()&&stock()!==null){@for(p of shown();track p.id){@if(stock()?.[p.id]===undefined){<p class="muted">{{i.name(p)}} · {{i.text('No stock received in ','لم يُسجل مخزون في ')}}{{warehouseName()}}. <a routerLink="/operations/inventory" [queryParams]="{warehouse_id:warehouseId(),product_id:p.id}">{{i.text('Receive stock','استلام المخزون')}}</a></p>}}}
</section><aside class="cart"><div class="section-heading"><h2>{{ i.text('Current sale', 'البيع الحالي') }}</h2><span class="badge">{{ cart().length }}</span></div>
@for(line of cart(); track line.p.id){<div class="cart-line"><div><b>{{ i.name(line.p) }}</b><small class="block"><bdi>{{ i.amount(line.p.sale_price_fils) }}</bdi></small></div>
<label><span class="sr-only">{{ i.text('Quantity', 'الكمية') }}</span><input type="number" min="1" max="1000" step="1" inputmode="numeric" required [disabled]="locked()" [ngModel]="line.qty" (ngModelChange)="quantity(line.p.id,$event)" (blur)="touchQuantity(line.p.id)" [attr.aria-invalid]="!validQuantity(line.qty)" [attr.aria-describedby]="line.quantityTouched&&!validQuantity(line.qty)?'quantity-error-'+line.p.id:null"></label>
<button class="ghost icon-button" [disabled]="locked()" (click)="remove(line.p.id)" [attr.aria-label]="i.text('Remove product', 'حذف المنتج')">×</button>
@if(line.quantityTouched&&!validQuantity(line.qty)){<small class="quantity-error" [id]="'quantity-error-'+line.p.id" role="alert">{{i.text('Enter a whole-number quantity from 1 to 1,000.','أدخل كمية صحيحة من ١ إلى ١٬٠٠٠.')}}</small>}</div>}
@empty{<div class="empty-report">{{ i.text('Your next arrangement starts here.', 'تبدأ باقتك التالية هنا.') }}</div>}
<div class="row"><span>{{ i.text('Subtotal', 'المجموع الفرعي') }}</span><bdi>{{ i.amount(subtotal()) }}</bdi></div>
<div class="discount-control"><label>{{ i.text('Discount', 'الخصم') }}<select [disabled]="locked()" [(ngModel)]="discountType"><option value="none">{{ i.text('No discount', 'بدون خصم') }}</option><option value="percent">%</option><option value="fixed">KWD</option></select></label><label>{{ i.text('Value', 'القيمة') }}<input type="number" min="0" step="0.001" [disabled]="locked()" [(ngModel)]="discountValue"></label></div>
<label>{{ i.text('Payment status / method', 'حالة الدفع / الطريقة') }}<select name="payment-method" [disabled]="locked()" [(ngModel)]="payment" required><option value="">{{i.text('Select payment status / method','اختر حالة الدفع / الطريقة')}}</option><option value="cash">{{ i.text('Cash · paid in full', 'نقداً · مدفوع بالكامل') }}</option><option value="bank_transfer">{{ i.text('Bank transfer · paid in full', 'تحويل بنكي · مدفوع بالكامل') }}</option><option value="cheque">{{ i.text('Cheque · paid in full', 'شيك · مدفوع بالكامل') }}</option><option value="on_account">{{i.text('On account · unpaid / pay later','على الحساب · غير مدفوع / الدفع لاحقاً')}}</option></select></label>
<p class="muted payment-help">{{i.text('Cash, bank transfer and cheque record full payment at checkout. Choose On account when the customer will pay later.','تُسجل الطرق نقداً وتحويل بنكي وشيك الدفع الكامل عند البيع. اختر على الحساب عندما سيدفع العميل لاحقاً.')}}</p>
@if(payment==='on_account'){<p class="muted">{{i.text('Select a customer/company. This sale is added to their statement as outstanding until a payment is recorded.','اختر عميلاً أو شركة. يُضاف هذا البيع إلى كشف الحساب كمبلغ مستحق حتى تسجيل الدفعة.')}}</p>}
<label>{{i.text('P.O. number (optional)','رقم أمر الشراء (اختياري)')}}<input name="po-number" [disabled]="locked()" [(ngModel)]="poNumber" maxlength="100"></label>
<label>{{ i.text('External order reference (optional)', 'مرجع الطلب الخارجي (اختياري)') }}<input [disabled]="locked()" [(ngModel)]="externalRef" maxlength="120"></label>
<div class="row total"><span>{{ i.text('Total', 'الإجمالي') }}</span><bdi>{{ i.amount(total()) }}</bdi></div>
@if(validPayment()&&cart().length){<div class="payment-summary" role="status"><div class="row"><span>{{i.text('Paid now','المدفوع الآن')}}</span><bdi>{{i.amount(payment==='on_account'?0:total())}}</bdi></div><div class="row"><span>{{i.text('Outstanding','المبلغ المستحق')}}</span><bdi>{{i.amount(payment==='on_account'?total():0)}}</bdi></div></div>}
<button class="primary full" [disabled]="saving() || loading() || !cart().length || invalidQuantity() || !branch || !validPayment() || ((wholesale()||payment==='on_account') && !customer)" (click)="complete()">{{ saving() ? i.text('Saving…', 'جار الحفظ…') : uncertain()?i.text('Retry original sale','إعادة محاولة البيع الأصلي'):i.text('Complete sale', 'إتمام البيع') }}</button>
<button class="ghost" [disabled]="locked()" (click)="clear()">{{ i.text('Clear cart', 'تفريغ السلة') }}</button>
@if(uncertain()){<p class="muted" role="status">{{i.text('The API result is unconfirmed. Keep this page open and retry the original sale to confirm it without creating a duplicate.','لم تُؤكَّد نتيجة الطلب. أبقِ هذه الصفحة مفتوحة وأعد محاولة البيع الأصلي لتأكيده دون إنشاء بيع مكرر.')}}</p>}
@if(receipt()){<div class="receipt-result" role="status"><h3>{{i.text('Invoice','الفاتورة')}} <bdi>{{receipt().number}}</bdi> {{i.text('issued','صادرة')}}</h3><p>{{receipt().payment_method==='on_account'?i.text('On account · amount due','على الحساب · المبلغ مستحق'):i.text('Paid in full','مدفوع بالكامل')}}</p><a [routerLink]="['/invoices',receipt().id]">{{i.text('View & print invoice','عرض وطباعة الفاتورة')}}</a>@if(receipt().customer_id){<a routerLink="/statements" [queryParams]="{customer_id:receipt().customer_id}">{{i.text('View customer statement','عرض كشف حساب العميل')}}</a>}</div>}
</aside></div>` })
export class Pos {
  i = inject(I18n); api = inject(Api); connection = inject(Connection); route = inject(ActivatedRoute);
  channels = signal<any[]>([]); branches = signal<any[]>([]); customers = signal<any[]>([]); products = signal<any[]>([]);
  cart = signal<CartLine[]>([]); query = signal(''); error = signal(''); notice = signal(''); loading = signal(false); saving = signal(false); receipt = signal<any>(null);
  validQuantity = isWholeSaleQuantity;
  formatQuantity = formatQuantity;
  warehouses = signal<any[]>([]);
  stock = signal<Record<string,number>|null>(null);
  stockLoading = signal(false);
  stockError = signal('');
  warehouseId = () => this.branches().find(b=>b.id===this.branch)?.warehouse_id||'';
  warehouseName = () => this.i.name(this.warehouses().find(w=>w.id===this.warehouseId()));
  invalidQuantity = computed(() => this.cart().some(line => !this.validQuantity(line.qty)));
  channel = ''; branch = ''; customer = ''; discountType = 'none'; discountValue: string | number = '0'; payment = ''; externalRef = ''; poNumber = '';
  private pending: {body:any;key:string}|null = null;
  readonly uncertain = signal(false);
  readonly locked = computed(() => this.saving() || this.uncertain());
  validPayment(value: unknown = this.pending?.body.payment_method ?? this.payment) { return ['cash','bank_transfer','cheque','on_account'].includes(value as string); }
  wholesale = () => this.channels().find(c => c.id === this.channel)?.group === 'wholesale';
  customerPrefix = () => this.customers().find(c => c.id === this.customer)?.prefix || '…';
  shown = computed(() => this.products().filter(p => `${p.name_en} ${p.name_ar} ${p.barcode}`.toLowerCase().includes(this.query().toLowerCase())));
  subtotal = computed(() => this.cart().reduce((sum,line) => sum + (this.validQuantity(line.qty)?line.p.sale_price_fils*line.qty:0),0));
  total = () => { try { const discount = this.discountType === 'percent' ? ratio(this.subtotal(),10000,scaled(this.discountValue,2)) : this.discountType === 'fixed' ? scaled(this.discountValue) : 0; return Math.max(0,this.subtotal()-discount); } catch { return this.subtotal(); } };
  constructor(){ void this.initialize(); }
  async initialize(){
    try {
      const config = await firstValueFrom(forkJoin({channels:this.api.channels(), customers:this.api.get<any[]>('customers'),warehouses:this.api.get<any[]>('warehouses')}));
      this.channels.set(config.channels.filter(c=>c.active)); this.customers.set(config.customers.filter(c=>c.active));
      this.warehouses.set(config.warehouses);
    } catch (error:any) {
      this.error.set(apiError(error,this.i.text('Could not load the register. Check the API connection and reload.','تعذر تحميل نقطة البيع. تحقق من اتصال الخادم وأعد تحميل الصفحة.')));return;
    }
    await this.changeChannel(this.route.snapshot.paramMap.get('id') || this.channels().find(c=>c.group==='direct')?.id || this.channels()[0]?.id || '');
  }
  async changeChannel(id:string){if(this.locked())return;this.channel=id;this.cart.set([]);this.customer='';this.error.set('');
    try {const rows = await firstValueFrom(this.api.branches(id));this.branches.set(rows.filter(b=>b.active));}
    catch(error:any){this.branches.set([]);this.branch='';this.products.set([]);this.stock.set(null);this.error.set(apiError(error,this.i.text('Could not load branches.','تعذر تحميل الفروع.')));return;}
    await this.changeBranch(this.branches()[0]?.id||'');
  }
  async changeBranch(id:string){if(this.locked())return;this.branch=id;this.cart.set([]);await this.loadProducts();}
  async changeCustomer(id:string){if(this.locked())return;this.customer=id;this.cart.set([]);await this.loadProducts();}
  async loadProducts(){this.stock.set(null);this.stockError.set('');if(!this.branch){this.products.set([]);return;}this.loading.set(true);this.error.set('');void this.refreshStock();
    try {
      const {products,prices}=await firstValueFrom(forkJoin({products:this.api.products(this.channel,this.branch),prices:this.api.get<any[]>('price-lists')}));
      const rows=products.filter(p=>p.kind!=='raw' && Number.isInteger(p.price_fils)).map(p=>{
        const customer=prices.find(x=>x.active && x.scope==='customer' && x.scope_id===this.customer && x.product_id===p.id);
        const channel=prices.find(x=>x.active && x.scope==='channel' && x.scope_id===this.channel && x.product_id===p.id);
        return {id:p.id,name_en:p.name_en,name_ar:p.name_ar,barcode:p.barcode,price_fils:p.price_fils, sale_price_fils:customer?.price_fils??channel?.price_fils??p.price_fils,image_file_id:p.image_file_id};});
      this.products.set(rows);
      for(const p of rows.filter(x=>x.image_file_id)){this.api.productImage(p.id,this.branch).subscribe({next:r=>this.products.update(all=>all.map(x=>x.id===p.id?{...x,image_url:r.download_url}:x))});}
    } catch(error:any){this.products.set([]);this.error.set(apiError(error,this.i.text('Catalogue unavailable. Check the API connection.','المنتجات غير متاحة. تحقق من اتصال الخادم.')));}
    finally{this.loading.set(false);}
  }
  async refreshStock(){const warehouse=this.warehouseId();if(!warehouse||!this.connection.online()){this.stock.set(null);return;}this.stockLoading.set(true);this.stockError.set('');try{const rows=await firstValueFrom(this.api.get<any[]>(`inventory/balances?warehouse_id=${encodeURIComponent(warehouse)}`));if(this.warehouseId()===warehouse)this.stock.set(Object.fromEntries(rows.map(row=>[row.product_id,row.qty_milli])));}catch{if(this.warehouseId()===warehouse){this.stock.set(null);this.stockError.set(this.i.text('Stock availability could not be loaded. The server will check it at checkout.','تعذر تحميل المخزون المتاح. سيُراجعه الخادم عند إتمام البيع.'));}}finally{if(this.warehouseId()===warehouse)this.stockLoading.set(false);}}
  add(p:any){if(this.locked())return;if(this.connection.online()&&this.stock()!==null&&(this.stock()?.[p.id]||0)<1000){this.stockError.set(this.i.text('No whole units are recorded in this branch’s warehouse. Use Record stock first.','لا توجد وحدات كاملة في مستودع هذا الفرع. سجّل المخزون أولاً.'));return;}this.receipt.set(null);this.notice.set('');this.cart.update(rows=>rows.some(x=>x.p.id===p.id)?rows.map(x=>x.p.id===p.id?{...x,qty:this.validQuantity(x.qty)?x.qty+1:1,quantityTouched:true}:x):[...rows,{p,qty:1,quantityTouched:false}]);}
  quantity(id:string,value:number|null){if(this.locked())return;const qty=typeof value==='number'&&Number.isFinite(value)?value:null;this.cart.update(rows=>rows.map(x=>x.p.id===id?{...x,qty,quantityTouched:x.quantityTouched||qty!==null}:x));}
  touchQuantity(id:string){this.cart.update(rows=>rows.map(x=>x.p.id===id?{...x,quantityTouched:true}:x));}
  remove(id:string){if(!this.locked())this.cart.update(rows=>rows.filter(x=>x.p.id!==id));}
  scan(){const p=this.products().find(p=>p.barcode===this.query());if(p){this.add(p);this.query.set('');}}
  clear(){if(this.locked())return;if(!this.cart().length || confirm(this.i.text('Clear this uncompleted cart?', 'تفريغ هذه السلة غير المكتملة؟'))){this.cart.set([]);this.error.set('');}}
  async complete(){if(this.saving()||!this.cart().length)return;if(this.invalidQuantity()){this.cart.update(rows=>rows.map(line=>({...line,quantityTouched:true})));return;}this.error.set('');this.notice.set('');this.receipt.set(null);this.saving.set(true);
    try {
      if(!this.validPayment())throw new Error(this.i.text('Select the payment status / method before completing this sale.','اختر حالة الدفع / الطريقة قبل إتمام هذا البيع.'));
      if(!this.pending){
        if(this.payment==='on_account'&&!this.customer)throw new Error(this.i.text('Select a customer/company for an on-account sale.','اختر عميلاً أو شركة للبيع على الحساب.'));
        const discountBps=this.discountType==='percent'?scaled(this.discountValue,2):0;
        const discountFils=this.discountType==='fixed'?scaled(this.discountValue):0;
        if(discountBps>10000||discountFils>this.subtotal())throw new Error(this.i.text('Discount exceeds the sale value.', 'الخصم يتجاوز قيمة البيع.'));
        const body={channel_id:this.channel,branch_id:this.branch,customer_id:this.customer||null,payment_method:this.payment,
          items:this.cart().map(line=>({product_id:line.p.id,qty_milli:line.qty!*1000,expected_price_fils:line.p.sale_price_fils})),
          discount_type:this.discountType,discount_bps:discountBps,discount_fils:discountFils,expected_total_fils:this.total(),...(this.poNumber?{po_number:this.poNumber}:{}),external_ref:this.externalRef||null};
        this.pending={body,key:crypto.randomUUID()};
      }
      const original=this.pending;
      const receipt=await firstValueFrom(this.api.invoice(original.body,original.key).pipe(timeout(20000)));
      this.pending=null;this.uncertain.set(false);this.receipt.set({...receipt,customer_id:original.body.customer_id,payment_method:original.body.payment_method});this.cart.set([]);this.externalRef='';this.poNumber='';this.payment='';
      this.notice.set(this.i.text('Sale saved.','تم حفظ البيع.'));await this.refreshStock();
    }catch(error:any){
      const definitive=error.status>0&&error.status<500&&error.status!==408&&error.status!==429;
      if(definitive||!this.pending){this.pending=null;this.uncertain.set(false);}else this.uncertain.set(true);
      this.error.set(apiError(error,this.i.text('The API could not confirm the sale. Retry the original sale.','تعذر تأكيد البيع من الخادم. أعد محاولة البيع الأصلي.')));
    }finally{this.saving.set(false);}
  }
}
