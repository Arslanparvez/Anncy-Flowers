import { Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { firstValueFrom, timeout } from 'rxjs';
import { Api } from '../core/api.service';
import { I18n } from '../core/i18n.service';
import { apiError } from '../core/api-error';
import { businessDate, formatQuantity, isWholeSaleQuantity, ratio } from '../core/money';

@Component({selector:'app-goods-returns',imports:[FormsModule,RouterLink],templateUrl:'./goods-returns.html',styleUrl:'./goods-returns.css'})
export class GoodsReturns {
  readonly api=inject(Api);readonly i=inject(I18n);private readonly route=inject(ActivatedRoute);
  readonly customers=signal<any[]>([]);readonly initializing=signal(true);readonly products=signal<any[]>([]);readonly productsLoading=signal(false);
  readonly history=signal<any[]>([]);readonly historyCursor=signal<string|null>(null);readonly historyLoading=signal(false);readonly historyLoaded=signal(false);
  readonly error=signal('');readonly historyError=signal('');readonly message=signal('');readonly result=signal<any>(null);readonly saving=signal(false);
  readonly pending=signal<{body:any;key:string}|null>(null);readonly locked=computed(()=>this.saving()||!!this.pending());
  readonly selectedLine=computed(()=>this.products().find(line=>line.product_id===this.productId()));
  readonly today=businessDate();readonly qtyText=formatQuantity;readonly productId=signal('');
  customerId='';quantity:number|null=1;condition='good';returnDate=businessDate();invoiceReference='';reason='';
  historyStart=businessDate().slice(0,7)+'-01';historyEnd=businessDate();
  private appliedHistoryRange:{customer:string;start:string;end:string}|null=null;
  private productQuery:{customer:string;date:string}|null=null;
  private productRequest=0;private historyRequest=0;
  readonly returnLines=signal<Array<{productId:string;quantity:number|null;condition:'good'|'damaged'}>>([]);

  constructor(){void this.initialize();}
  customer(){return this.customers().find(c=>c.id===this.customerId);}
  invoiceDay(invoice:any){const date=new Date(invoice.created_at);return Number.isNaN(date.getTime())?'':new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Kuwait',year:'numeric',month:'2-digit',day:'2-digit'}).format(date);}
  private validRange(start:string,end:string){return /^\d{4}-\d{2}-\d{2}$/.test(start)&&/^\d{4}-\d{2}-\d{2}$/.test(end)&&end>=start&&Date.parse(end)-Date.parse(start)<=366*86400000;}
  historyFiltersChanged(){const range=this.appliedHistoryRange;return !!range&&(range.customer!==this.customerId||range.start!==this.historyStart||range.end!==this.historyEnd);}
  validQuantity(){return isWholeSaleQuantity(this.quantity)&&!!this.selectedLine()&&this.quantity*1000<=this.selectedLine().remaining_milli;}
  quantityLimit(){return Math.min(1000,(this.selectedLine()?.remaining_milli??1000000)/1000);}
  previewReady(){return !!this.productQuery&&this.productQuery.customer===this.customerId&&this.productQuery.date===this.returnDate&&!this.productsLoading();}
  credit(){if(!this.validQuantity())return 0;let quantity=this.quantity!*1000,total=0;for(const line of this.selectedLine().allocations){const take=Math.min(quantity,line.remaining_milli);if(take){total+=ratio(line.total_fils,line.qty_milli,line.returned_qty_milli+take)-line.returned_refund_fils;quantity-=take;}if(!quantity)break;}return total;}

  async initialize(){
    this.initializing.set(true);this.error.set('');
    try{
      const config=await firstValueFrom(this.api.get<any>('pos/configuration').pipe(timeout(20000)));this.customers.set(config.customers);
      const requested=this.route.snapshot.queryParamMap.get('customer_id');
      if(requested){if(!config.customers.some((c:any)=>c.id===requested))throw new Error(this.i.text('Select an available company.','اختر شركة متاحة.'));await this.changeCustomer(requested);}
    }catch(error){this.error.set(apiError(error,this.i.text('Could not prepare goods returns. Retry loading this page.','تعذر تحميل مرتجعات البضائع. أعد تحميل الصفحة.')));}
    finally{this.initializing.set(false);}
  }
  async changeCustomer(id:string){
    if(this.locked())return;this.customerId=id;this.productId.set('');this.returnLines.set([{productId:'',quantity:1,condition:'good'}]);this.quantity=1;this.reason='';this.invoiceReference='';this.returnDate=this.today;this.condition='good';this.result.set(null);this.message.set('');this.error.set('');
    this.productRequest++;this.historyRequest++;this.products.set([]);this.productsLoading.set(false);this.productQuery=null;this.history.set([]);this.historyCursor.set(null);this.historyLoading.set(false);this.historyLoaded.set(false);this.appliedHistoryRange=null;
    if(id)await Promise.all([this.loadProducts(),this.loadHistory()]);
  }
  async changeDate(date:string){if(this.locked())return;this.returnDate=date;await this.loadProducts();}
  async loadProducts(){
    if(this.locked()||!this.customerId)return;
    this.error.set('');const request=++this.productRequest;this.productQuery=null;this.products.set([]);
    if(!/^\d{4}-\d{2}-\d{2}$/.test(this.returnDate)||this.returnDate>this.today){this.productsLoading.set(false);return;}
    const query={customer:this.customerId,date:this.returnDate};this.productsLoading.set(true);
    try{const params=new URLSearchParams({customer_id:query.customer,date:query.date});const data=await firstValueFrom(this.api.get<any>(`company-returnable-products?${params}`).pipe(timeout(20000)));
      if(request!==this.productRequest)return;
      const catalogue=this.customer()?.products??[];
      const availability=new Map<string,any>(data.items.map((row:any)=>[row.product_id,row]));
      const catalogueIds=new Set(catalogue.map((product:any)=>product.id));
      const items=[...catalogue.map((product:any)=>({...product,product_id:product.id,qty_milli:0,remaining_milli:0,allocations:[],...availability.get(product.id)})),
        ...data.items.filter((row:any)=>!catalogueIds.has(row.product_id))];
      this.products.set(items);this.productQuery=query;
      if(!items.some((row:any)=>row.product_id===this.productId()))this.productId.set('');
    }catch(error){if(request===this.productRequest)this.error.set(apiError(error,this.i.text('Could not load returnable products. Retry.','تعذر تحميل المنتجات المتاحة للإرجاع. أعد المحاولة.')));}
    finally{if(request===this.productRequest)this.productsLoading.set(false);}
  }
  selectProduct(id:string){if(!this.locked()){this.productId.set(id);this.quantity=1;}}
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
        if(!this.invoiceReference.trim())throw new Error(this.i.text('Enter an Invoice / Bill No. for this return.','أدخل رقم الفاتورة لهذا المرتجع.'));
        if(!this.previewReady()||!this.returnLines().length||this.returnLines().some(line=>!this.lineQuantityValid(line)))throw new Error(this.i.text('Enter a product and whole quantity within the available sold quantity for every line.','أدخل منتجاً وكمية صحيحة لا تتجاوز الكمية المباعة المتاحة لكل بند.'));
        if(this.reason.trim().length<3)throw new Error(this.i.text('Enter a reason for this return.','أدخل سبب المرتجع.'));
        if(!this.returnDate||this.returnDate>this.today)throw new Error(this.i.text('Select the actual return date, no later than today.','اختر تاريخ المرتجع الفعلي حتى اليوم.'));
        const items=this.returnLines().map(line=>({product_id:line.productId,qty_milli:line.quantity!*1000,condition:line.condition}));
        const expectedRefundFils=items.reduce((sum,item)=>{
          const product=this.lineProduct(item.product_id);
          if(!product)return sum;
          let quantity=item.qty_milli,total=0;
          for(const allocation of product.allocations){const take=Math.min(quantity,allocation.remaining_milli);if(take){total+=ratio(allocation.total_fils,allocation.qty_milli,allocation.returned_qty_milli+take)-allocation.returned_refund_fils;quantity-=take;}if(!quantity)break;}
          return sum+total;
        },0);
        this.pending.set({key:crypto.randomUUID(),body:{customer_id:this.customerId,invoice_reference:this.invoiceReference.trim(),items,date:this.returnDate,reason:this.reason.trim(),expected_refund_fils:expectedRefundFils}});
      }
      this.saving.set(true);const original=this.pending()!;const response=await firstValueFrom(this.api.post<any>('company-returns',original.body,original.key).pipe(timeout(20000)));
      this.pending.set(null);this.result.set({...response,customer_id:original.body.customer_id});this.message.set(this.i.text('Goods return recorded.','تم تسجيل مرتجع البضاعة.'));this.reason='';this.invoiceReference='';this.quantity=1;
      if(original.body.date<this.historyStart||original.body.date>this.historyEnd){this.historyStart=original.body.date.slice(0,7)+'-01';this.historyEnd=original.body.date;}
      // Refresh availability and history independently of the committed return.
      this.saving.set(false);await Promise.all([this.loadProducts(),this.loadHistory()]);
    }catch(error:any){
      const definitive=error.status>0&&error.status<500&&error.status!==408&&error.status!==429;
      if(definitive||!this.pending())this.pending.set(null);
      const message=apiError(error,this.i.text('The return could not be confirmed. Retry the original return.','تعذر تأكيد المرتجع. أعد محاولة المرتجع الأصلي.'));
      if(error.status===409&&!this.pending()){const quantity=this.quantity;this.saving.set(false);await this.loadProducts();this.quantity=quantity;}
      this.error.set(message);
    }
    finally{this.saving.set(false);}
  }
  addReturnLine(){if(this.locked())return;this.returnLines.update(lines=>[...lines,{productId:'',quantity:1,condition:'good'}]);}
  updateReturnLine(index:number,changes:Partial<{productId:string;quantity:number|null;condition:'good'|'damaged'}>){if(this.locked())return;this.returnLines.update(lines=>lines.map((line,i)=>i===index?{...line,...changes}:line));}
  removeReturnLine(index:number){if(!this.locked())this.returnLines.update(lines=>lines.filter((_,i)=>i!==index));}
  lineProduct(productId:string){return this.products().find(line=>line.product_id===productId);}
  lineQuantityValid(line:{productId:string;quantity:number|null}){const product=this.lineProduct(line.productId);return isWholeSaleQuantity(line.quantity)&&!!product&&line.quantity!*1000<=product.remaining_milli;}
  creditAll(){let total=0;for(const line of this.returnLines()){if(!this.lineQuantityValid(line))continue;const product=this.lineProduct(line.productId)!;let quantity=line.quantity!*1000;for(const allocation of product.allocations){const take=Math.min(quantity,allocation.remaining_milli);if(take){total+=ratio(allocation.total_fils,allocation.qty_milli,allocation.returned_qty_milli+take)-allocation.returned_refund_fils;quantity-=take;}if(!quantity)break;}}return total;}
}
