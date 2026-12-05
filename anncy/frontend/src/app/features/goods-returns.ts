import { Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { firstValueFrom, timeout } from 'rxjs';
import { Api } from '../core/api.service';
import { I18n } from '../core/i18n.service';
import { apiError } from '../core/api-error';
import { businessDate, formatQuantity, isWholeSaleQuantity } from '../core/money';

interface ReturnProduct { id: string; name_en: string; name_ar?: string; sale_price_fils: number }
interface ReturnCompany { id: string; name_en: string; name_ar?: string; products: ReturnProduct[] }
interface ReturnLine { productId: string; quantity: number | null; condition: 'good' | 'damaged' }
interface ReturnBody {
  customer_id: string;
  invoice_reference: string | null;
  date: string;
  reason: string;
  expected_refund_fils: number;
  items: { product_id: string; qty_milli: number; condition: ReturnLine['condition'] }[];
}

@Component({selector:'app-goods-returns',imports:[FormsModule,RouterLink],templateUrl:'./goods-returns.html',styleUrl:'./goods-returns.css'})
export class GoodsReturns {
  readonly api=inject(Api);readonly i=inject(I18n);private readonly route=inject(ActivatedRoute);
  readonly customers=signal<ReturnCompany[]>([]);readonly initializing=signal(true);readonly productsLoading=signal(false);
  readonly history=signal<any[]>([]);readonly historyCursor=signal<string|null>(null);readonly historyLoading=signal(false);readonly historyLoaded=signal(false);
  readonly error=signal('');readonly historyError=signal('');readonly message=signal('');readonly result=signal<any>(null);readonly saving=signal(false);
  readonly pending=signal<{body:ReturnBody;key:string}|null>(null);readonly locked=computed(()=>this.saving()||!!this.pending());
  readonly today=businessDate();readonly qtyText=formatQuantity;
  customerId=''; returnDate=this.today; invoiceReference=''; reason='';
  historyStart=businessDate().slice(0,7)+'-01';historyEnd=businessDate();
  private appliedHistoryRange:{customer:string;start:string;end:string}|null=null;
  private historyRequest=0;
  readonly returnLines=signal<ReturnLine[]>([]);

  constructor(){void this.initialize();}
  customer(){return this.customers().find(c=>c.id===this.customerId);}
  products(){return this.customer()?.products ?? [];}
  invoiceDay(invoice:any){const date=new Date(invoice.created_at);return Number.isNaN(date.getTime())?'':new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Kuwait',year:'numeric',month:'2-digit',day:'2-digit'}).format(date);}
  private validRange(start:string,end:string){return /^\d{4}-\d{2}-\d{2}$/.test(start)&&/^\d{4}-\d{2}-\d{2}$/.test(end)&&end>=start&&Date.parse(end)-Date.parse(start)<=366*86400000;}
  historyFiltersChanged(){const range=this.appliedHistoryRange;return !!range&&(range.customer!==this.customerId||range.start!==this.historyStart||range.end!==this.historyEnd);}
  private async loadCatalogue() {
    const configuration = await firstValueFrom(this.api.get<{customers: ReturnCompany[]}>('pos/configuration').pipe(timeout(20000)));
    this.customers.set(configuration.customers);
  }

  async initialize(){
    this.initializing.set(true);this.error.set('');
    try{
      await this.loadCatalogue();
      const requested=this.route.snapshot.queryParamMap.get('customer_id');
      if(requested){if(!this.customers().some(c=>c.id===requested))throw new Error(this.i.text('Select an available company.','اختر شركة متاحة.'));await this.changeCustomer(requested);}
    }catch(error){this.error.set(apiError(error,this.i.text('Could not prepare goods returns. Retry loading this page.','تعذر تحميل مرتجعات البضائع. أعد تحميل الصفحة.')));}
    finally{this.initializing.set(false);}
  }
  async changeCustomer(id:string){
    if(this.locked())return;this.customerId=id;this.returnLines.set([{productId:'',quantity:1,condition:'good'}]);this.reason='';this.invoiceReference='';this.returnDate=this.today;this.result.set(null);this.message.set('');this.error.set('');
    this.historyRequest++;this.history.set([]);this.historyCursor.set(null);this.historyLoading.set(false);this.historyLoaded.set(false);this.appliedHistoryRange=null;
    if(id)await this.loadHistory();
  }
  async loadHistory(more=false){
    if(!this.customerId)return;const range=more?this.appliedHistoryRange:{customer:this.customerId,start:this.historyStart,end:this.historyEnd};if(!range||more&&!this.historyCursor())return;
    if(!this.validRange(range.start,range.end)){this.historyError.set(this.i.text('Choose a return date range of at most 366 days.','اختر فترة للمرتجعات لا تتجاوز ٣٦٦ يوماً.'));return;}
    const request=++this.historyRequest;this.historyLoading.set(true);this.historyError.set('');if(!more){this.history.set([]);this.historyCursor.set(null);this.historyLoaded.set(false);}
    try{const params=new URLSearchParams({customer_id:range.customer,start:range.start,end:range.end,limit:'100'});if(more&&this.historyCursor())params.set('after',this.historyCursor()!);const response=await firstValueFrom(this.api.get<any>(`company-returns?${params}`).pipe(timeout(20000)));if(request!==this.historyRequest)return;this.history.set(more?[...this.history(),...response.items]:response.items);this.historyCursor.set(response.next_cursor);this.historyLoaded.set(true);this.appliedHistoryRange={...range};}
    catch(error){if(request===this.historyRequest)this.historyError.set(apiError(error,this.i.text('Could not load return records.','تعذر تحميل سجل المرتجعات.')));}
    finally{if(request===this.historyRequest)this.historyLoading.set(false);}
  }
  async submit(){
    if(this.saving())return;this.error.set('');this.message.set('');
    try{
      if(!this.pending()){
        if(!this.returnLines().length||this.returnLines().some(line=>!this.lineQuantityValid(line)))throw new Error(this.i.text('Select a product and enter a whole quantity for each row.','اختر منتجاً وأدخل كمية صحيحة لكل صف.'));
        if(this.reason.trim().length<3)throw new Error(this.i.text('Enter a reason for this return.','أدخل سبب المرتجع.'));
        if(!this.returnDate||this.returnDate>this.today)throw new Error(this.i.text('Select the actual return date, no later than today.','اختر تاريخ المرتجع الفعلي حتى اليوم.'));
        const items=this.returnLines().map(line=>({product_id:line.productId,qty_milli:line.quantity!*1000,condition:line.condition}));
        const credit = this.creditAll();
        if (credit > 1_000_000_000) throw new Error(this.i.text('Return credit exceeds the supported amount.','يتجاوز رصيد المرتجع المبلغ المدعوم.'));
        this.pending.set({key:crypto.randomUUID(),body:{customer_id:this.customerId,invoice_reference:this.invoiceReference.trim()||null,items,date:this.returnDate,reason:this.reason.trim(),expected_refund_fils:credit}});
      }
      this.saving.set(true);const original=this.pending()!;const response=await firstValueFrom(this.api.post<any>('company-returns/standalone',original.body,original.key).pipe(timeout(20000)));
      this.pending.set(null);this.result.set({...response,customer_id:original.body.customer_id});this.message.set(this.i.text('Goods return recorded.','تم تسجيل مرتجع البضاعة.'));this.reason='';this.invoiceReference='';
      this.returnLines.set([{productId:'',quantity:1,condition:'good'}]);
      if(original.body.date<this.historyStart||original.body.date>this.historyEnd){this.historyStart=original.body.date.slice(0,7)+'-01';this.historyEnd=original.body.date;}
      this.saving.set(false);await this.loadHistory();
    }catch(error:any){
      const definitive=error.status>0&&error.status<500&&error.status!==408&&error.status!==429;
      if(definitive||!this.pending())this.pending.set(null);
      const message=apiError(error,this.i.text('The return could not be confirmed. Retry the original return.','تعذر تأكيد المرتجع. أعد محاولة المرتجع الأصلي.'));
      if(error.status===409&&!this.pending()){
        this.productsLoading.set(true);
        try { await this.loadCatalogue(); }
        catch (refreshError) {
          this.error.set(apiError(refreshError, this.i.text('Reload the page to get the current company prices.','أعد تحميل الصفحة للحصول على أسعار الشركة الحالية.')));
          return;
        } finally { this.productsLoading.set(false); }
      }
      this.error.set(message);
    }
    finally{this.saving.set(false);}
  }
  addReturnLine(){if(this.locked()||this.returnLines().length>=40)return;this.returnLines.update(lines=>[...lines,{productId:'',quantity:1,condition:'good'}]);}
  updateReturnLine(index:number,changes:Partial<ReturnLine>){if(this.locked())return;this.returnLines.update(lines=>lines.map((line,i)=>i===index?{...line,...changes}:line));}
  removeReturnLine(index:number){if(!this.locked())this.returnLines.update(lines=>lines.filter((_,i)=>i!==index));}
  lineProduct(productId:string){return this.products().find(product=>product.id===productId);}
  lineQuantityValid(line: ReturnLine) {
    return isWholeSaleQuantity(line.quantity) && !!this.lineProduct(line.productId);
  }
  creditAll() {
    return this.returnLines().reduce((total, line) => {
      const product = this.lineProduct(line.productId);
      return product && isWholeSaleQuantity(line.quantity) ? total + product.sale_price_fils * line.quantity : total;
    }, 0);
  }
}
