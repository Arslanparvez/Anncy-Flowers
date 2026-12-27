import { Component, inject, signal, computed } from '@angular/core';
import { NgTemplateOutlet } from '@angular/common';
import { RouterLink } from '@angular/router';
import { FormsModule } from '@angular/forms';
import { MatAutocompleteModule } from '@angular/material/autocomplete';
import { firstValueFrom, timeout } from 'rxjs';
import { I18n } from '../../core/i18n.service';
import { Api } from '../../core/api.service';
import { Connection } from '../../core/connection.service';
import { businessDate, isWholeSaleQuantity, scaled, ratio } from '../../core/money';
import { apiError } from '../../core/api-error';
import { CashSellReportPhoto } from './cash-sell-report-photo';

interface Product { id: string; name_en: string; name_ar: string; barcode: string; sale_price_fils: number; }
interface Customer { id: string; name_en: string; name_ar: string; prefix: string; discount_bps: number; products: Product[]; }
interface Branch { id: string; customer_id: string; name_en: string; name_ar: string; }
interface CartLine { p: Product; qty: number | null; quantityTouched: boolean; }
interface CashLine { id: number; description: string; amount: number | null; }
interface IssuedInvoice { id: string; number: string; }
interface PendingSale { path: string; body: object; paymentMethod: string; key: string; }
interface CashMonthReport {
  total_fils: number;
  invoices: { id: string; has_photo: boolean; items: { description: string; amount_fils: number }[] }[];
}

// The inventory-enabled register remains in pos.ts while suspended.
@Component({ selector: 'app-pos', imports: [FormsModule, MatAutocompleteModule, RouterLink, NgTemplateOutlet, CashSellReportPhoto], templateUrl: './simple-pos.html', styleUrls: ['./simple-pos.css', './simple-pos-cash.css'] })
export class Pos {
  readonly i=inject(I18n);readonly api=inject(Api);readonly connection=inject(Connection);
  readonly customers=signal<Customer[]>([]);readonly availableBranches=signal<Branch[]>([]);readonly products=signal<Product[]>([]);
  readonly branchesLoading=signal(false);readonly branchesLoaded=signal(false);readonly branchError=signal('');
  readonly branchQuery=signal('');
  readonly matchingBranches=computed(()=>{
    const query=this.branchQuery().trim().toLowerCase();
    return this.availableBranches().filter(branch=>[branch.name_en,branch.name_ar,branch.id].some(value=>value.toLowerCase().includes(query)));
  });
  readonly branchDisplay=(id:string)=>{
    if(id===this.manualBranchOption)return this.i.text('Add branch manually','إضافة فرع يدوياً');
    const branch=this.availableBranches().find(branch=>branch.id===id);
    return branch?`${this.i.name(branch)} · ${branch.id}`:'';
  };
  readonly manualBranchOption='@manual';
  readonly addingBranch=signal(false);
  readonly savingBranch=signal(false);
  readonly branchSaveError=signal('');
  readonly pendingBranch=signal<{customerId:string;key:string;name_en:string}|null>(null);
  manualBranchName='';
  readonly cart=signal<CartLine[]>([]);readonly query=signal('');readonly selectedProduct=signal('');
  readonly error=signal('');readonly catalogueError=signal('');readonly notice=signal('');readonly loading=signal(false);readonly saving=signal(false);
  readonly receipt=signal<(IssuedInvoice&{payment_method:string})|null>(null);
  readonly cashMode=signal(false);
  readonly cashPhoto=signal<File|null>(null);
  readonly cashPhotoError=signal('');
  readonly uploadingCashPhoto=signal(false);
  readonly cashMonthReport=signal<CashMonthReport|null>(null);
  readonly cashMonthLoading=signal(false);
  readonly cashMonthError=signal('');
  readonly maxCashLines=40;
  readonly maxCashTotal=1_000_000_000;
  readonly cashContactPattern=/^\+?[\p{Nd} ().-]*\p{Nd}[\p{Nd} ().-]*$/u;
  cashCustomerName='';
  cashContactNumber='';
  cashCustomerAddress='';
  cashMonth=businessDate().slice(0,7);
  private cashMonthRequest=0;
  private nextCashLineId=0;
  cashLines=[this.emptyCashLine()];
  private uploadedCashPhotoId:string|null=null;
  readonly validQuantity=isWholeSaleQuantity;
  readonly invalidQuantity=computed(()=>this.cart().some(line=>!this.validQuantity(line.qty)));
  readonly uncertain=signal(false);readonly locked=computed(()=>this.saving()||this.uncertain()||!!this.pendingBranch());
  readonly shown=computed(()=>this.products().filter(p=>`${p.name_en} ${p.name_ar} ${p.barcode}`.toLowerCase().includes(this.query().trim().toLowerCase())));
  readonly selected=computed(()=>this.products().find(p=>p.id===this.selectedProduct()));
  readonly subtotal=computed(()=>this.cart().reduce((sum,line)=>sum+(this.validQuantity(line.qty)?line.p.sale_price_fils*line.qty!:0),0));
  customer='';branchId='';discountType='none';discountValue:string|number='0';payment='on_account';paymentStatus='unpaid';externalRef='';poNumber='';
  private pending:PendingSale|null=null;
  private branchRequest=0;
  constructor(){void this.initialize();}
  currentCustomer(){return this.customers().find(c=>c.id===this.customer);}
  validPayment(){const method=this.pending?.paymentMethod??this.payment;return this.pending?['cash','bank_transfer','cheque','on_account'].includes(method):this.paymentStatus==='unpaid'?method==='on_account':this.paymentStatus==='received'&&['cash','bank_transfer','cheque'].includes(method);}
  changePaymentStatus(status:string){if(this.locked())return;this.paymentStatus=status;this.payment=status==='unpaid'?'on_account':'';}
  automaticDiscountBps(){return this.currentCustomer()?.discount_bps??0;}
  private saleDiscount(){
    const automatic=this.automaticDiscountBps();
    const type=automatic?'percent':this.discountType;
    const bps=automatic||(type==='percent'?scaled(this.discountValue,2):0);
    const fils=type==='fixed'?scaled(this.discountValue):0;
    return {type,bps,fils};
  }
  discountAmount(){
    try{
      const {type,bps,fils}=this.saleDiscount();
      return type==='percent'?ratio(this.subtotal(),10000,bps):fils;
    }catch{return 0;}
  }
  total(){return Math.max(0,this.subtotal()-this.discountAmount());}
  async initialize(){
    if(this.loading())return;this.loading.set(true);this.catalogueError.set('');
    try{const config=await firstValueFrom(this.api.get<{customers:Customer[]}>('pos/configuration').pipe(timeout(20000)));this.customers.set(config.customers);}
    catch(error){this.catalogueError.set(apiError(error,this.i.text('Could not load customers and products. Check the connection and retry.','تعذر تحميل العملاء والمنتجات. تحقق من الاتصال وأعد المحاولة.')));}
    finally{this.loading.set(false);}
  }
  changeCustomer(id:string){
    if(this.locked())return;this.customer=id;this.branchId='';this.cart.set([]);this.query.set('');this.selectedProduct.set('');this.receipt.set(null);this.error.set('');this.notice.set('');this.externalRef='';this.poNumber='';this.payment='on_account';this.paymentStatus='unpaid';
    const customer=this.currentCustomer();this.products.set(customer?.products??[]);this.discountType='none';this.discountValue=0;
    void this.loadBranches();
  }
  async loadBranches(previousBranchId=''){
    if(this.locked())return;
    const customerId=this.customer,request=++this.branchRequest;
    this.cancelManualBranch();
    this.branchQuery.set('');this.branchId='';this.availableBranches.set([]);this.branchesLoaded.set(false);this.branchError.set('');this.branchesLoading.set(!!customerId);
    if(!customerId)return;
    try{
      const branches=await firstValueFrom(this.api.get<Branch[]>(this.branchesPath(customerId)).pipe(timeout(20000)));
      if(request!==this.branchRequest)return;
      this.availableBranches.set(branches);this.branchesLoaded.set(true);
      if(branches.some(branch=>branch.id===previousBranchId))this.branchId=previousBranchId;
    }catch(error){
      if(request!==this.branchRequest)return;
      this.branchError.set(apiError(error,this.i.text('Could not load branches. Check the connection and retry.','تعذر تحميل الفروع. تحقق من الاتصال وأعد المحاولة.')));
    }finally{if(request===this.branchRequest)this.branchesLoading.set(false);}
  }
  private branchesPath(customerId:string){return `pos/companies/${encodeURIComponent(customerId)}/branches`;}

  selectBranch(value:string){
    if(this.locked()||!this.branchesLoaded())return;
    if(value===this.manualBranchOption){
      this.addingBranch.set(true);
      return;
    }
    this.cancelManualBranch();
    this.branchId=value;
  }

  cancelManualBranch(){
    const needsRefresh=!!this.pendingBranch();
    this.pendingBranch.set(null);
    this.addingBranch.set(false);
    this.manualBranchName='';
    this.branchSaveError.set('');
    if(needsRefresh)void this.loadBranches(this.branchId);
  }

  async saveManualBranch(){
    if(!this.addingBranch()||!this.customer||this.savingBranch())return;
    const name=this.manualBranchName.trim();
    if(!name)return;
    const request=this.pendingBranch()??{customerId:this.customer,name_en:name,key:crypto.randomUUID()};
    this.pendingBranch.set(request);
    this.savingBranch.set(true);
    this.branchSaveError.set('');
    try{
      const saved=await firstValueFrom(this.api.post<Branch>(this.branchesPath(request.customerId),
        {name_en:request.name_en},request.key).pipe(timeout(20000)));
      this.availableBranches.update(branches=>[...branches.filter(branch=>branch.id!==saved.id),saved]);
      this.branchId=saved.id;
      this.pendingBranch.set(null);
      this.cancelManualBranch();
    }catch(error){
      const {status=0}=error as {status?:number};
      if(status>0&&status<500&&status!==408&&status!==429)this.pendingBranch.set(null);
      this.branchSaveError.set(this.pendingBranch()
        ? this.i.text('Could not confirm the new branch. Retry saving the same name.','تعذر تأكيد الفرع الجديد. أعد محاولة حفظ الاسم نفسه.')
        : apiError(error,this.i.text('Could not save the branch.','تعذر حفظ الفرع.')));
    }finally{this.savingBranch.set(false);}
  }

  validBranch(){
    return !!this.pending||(!this.addingBranch()&&this.branchesLoaded()&&!this.branchesLoading()&&!this.branchError()
      &&(!this.availableBranches().length||this.availableBranches().some(branch=>branch.id===this.branchId)));
  }
  add(p:Product){if(this.locked()||!this.customer||!this.products().some(row=>row.id===p.id))return;this.receipt.set(null);this.notice.set('');this.cart.update(rows=>rows.some(x=>x.p.id===p.id)?rows.map(x=>x.p.id===p.id?{...x,qty:this.validQuantity(x.qty)?x.qty!+1:1,quantityTouched:true}:x):[...rows,{p,qty:1,quantityTouched:false}]);}
  readonly unitCount=computed(()=>this.cart().reduce((sum,line)=>sum+(this.validQuantity(line.qty)?line.qty!:0),0));
  lineTotal(line:CartLine){return this.validQuantity(line.qty)?line.p.sale_price_fils*line.qty!:0;}
  adjustQuantity(id:string,change:number){const line=this.cart().find(row=>row.p.id===id);if(line&&this.validQuantity(line.qty)){const next=line.qty!+change;if(this.validQuantity(next))this.quantity(id,next);}}
  quantity(id:string,value:number|null){if(this.locked())return;const qty=typeof value==='number'&&Number.isFinite(value)?value:null;this.cart.update(rows=>rows.map(x=>x.p.id===id?{...x,qty,quantityTouched:x.quantityTouched||qty!==null}:x));}
  touchQuantity(id:string){this.cart.update(rows=>rows.map(x=>x.p.id===id?{...x,quantityTouched:true}:x));}
  remove(id:string){if(!this.locked())this.cart.update(rows=>rows.filter(x=>x.p.id!==id));}
  search(value:string){if(!this.locked()){this.query.set(value);this.selectedProduct.set('');}}
  scan(){const p=this.products().find(p=>p.barcode===this.query().trim());if(p){this.selectedProduct.set(p.id);this.add(p);this.query.set('');}}
  clear(){if(!this.locked()){this.cart.set([]);this.error.set('');}}

  changeSaleMode(cash:boolean){
    if(this.locked()||this.cashMode()===cash)return;
    this.cashMode.set(cash);
    this.error.set('');
    this.notice.set('');
    this.receipt.set(null);
    if(cash)void this.loadCashMonth();
  }

  async loadCashMonth(month=this.cashMonth){
    if(month!==this.cashMonth)this.cashMonthReport.set(null);
    this.cashMonth=month;
    const request=++this.cashMonthRequest;
    this.cashMonthError.set('');
    const valid=/^\d{4}-(0[1-9]|1[0-2])$/.test(month);
    this.cashMonthLoading.set(valid);
    if(!valid)return;
    try{
      const params=new URLSearchParams({month,include_items:'true'});
      const result=await firstValueFrom(this.api.get<CashMonthReport>(`invoices/cash-sell/monthly-total?${params}`).pipe(timeout(20000)));
      if(request===this.cashMonthRequest)this.cashMonthReport.set(result);
    }catch(error){
      if(request===this.cashMonthRequest)this.cashMonthError.set(apiError(error,this.i.text('Could not load monthly Cash Sell records.','تعذر تحميل سجلات البيع النقدي الشهرية.')));
    }finally{
      if(request===this.cashMonthRequest)this.cashMonthLoading.set(false);
    }
  }

  private emptyCashLine():CashLine{
    return {id:this.nextCashLineId++,description:'',amount:null};
  }

  addCashLine(){
    if(!this.locked()&&this.cashLines.length<this.maxCashLines)this.cashLines.push(this.emptyCashLine());
  }

  removeCashLine(id:number){
    if(!this.locked()&&this.cashLines.length>1)this.cashLines=this.cashLines.filter(line=>line.id!==id);
  }

  cashAmountFils(amount:number|null){
    if(amount===null)return 0;
    try{return scaled(amount);}catch{return 0;}
  }

  cashInvoiceTotal(){
    return this.cashLines.reduce((sum,line)=>sum+this.cashAmountFils(line.amount),0);
  }

  cashLinesValid(){
    return this.cashLines.every(line=>line.description.trim()&&this.cashAmountFils(line.amount)>0);
  }

  chooseCashPhoto(event:Event){
    const input=event.target as HTMLInputElement;
    const file=input.files?.[0];
    input.value='';
    if(this.locked()||!file)return;
    this.clearCashPhoto();
    if(!['image/jpeg','image/png','image/webp'].includes(file.type)||!file.size||file.size>10*1024*1024){
      this.cashPhotoError.set(this.i.text('Choose a JPG, PNG or WebP photo up to 10 MB.','اختر صورة JPG أو PNG أو WebP بحجم لا يتجاوز 10 ميجابايت.'));
      return;
    }
    this.cashPhoto.set(file);
  }

  clearCashPhoto(){
    this.cashPhoto.set(null);
    this.uploadedCashPhotoId=null;
    this.cashPhotoError.set('');
  }

  private async cashSellBody(){
    if(!this.cashLinesValid()||this.cashInvoiceTotal()>this.maxCashTotal)return null;
    const items=this.cashLines.map(line=>({description:line.description.trim(),amount_fils:this.cashAmountFils(line.amount)}));
    const customer_name=this.cashCustomerName.trim(), customer_contact_number=this.cashContactNumber.trim();
    const customer_address=this.cashCustomerAddress.trim();
    const file=this.cashPhoto();
    if(file&&!this.uploadedCashPhotoId){
      this.uploadingCashPhoto.set(true);
      this.cashPhotoError.set('');
      try{
        this.uploadedCashPhotoId=await firstValueFrom(this.api.upload(file,'cash_sell_photo').pipe(timeout(60000)));
      }catch(error){
        const detail=(error as {error?:{detail?:unknown}})?.error?.detail;
        this.cashPhotoError.set(typeof detail==='string'?detail:this.i.text('Could not upload the product photo. Retry or remove it.','تعذر رفع صورة المنتج. أعد المحاولة أو أزلها.'));
        return null;
      }finally{this.uploadingCashPhoto.set(false);}
    }
    return {items,...(customer_name?{customer_name}:{}),...(customer_contact_number?{customer_contact_number}:{}),
      ...(customer_address?{customer_address}:{}),
      ...(this.uploadedCashPhotoId?{photo_file_id:this.uploadedCashPhotoId}:{})};
  }

  private companySaleBody(){
    if(!this.customer)throw new Error(this.i.text('Select a customer.','اختر العميل.'));
    if(!this.validBranch())throw new Error(this.branchError()||this.i.text('Wait for branches to load and select a branch.','انتظر تحميل الفروع ثم اختر فرعاً.'));
    if(!this.validPayment())throw new Error(this.i.text('Select the payment status and, if received, its method.','اختر حالة الدفع وطريقته إذا استُلم.'));
    const {type,bps,fils}=this.saleDiscount();
    if(bps>10000||fils>this.subtotal())throw new Error(this.i.text('Discount exceeds the sale value.','الخصم يتجاوز قيمة البيع.'));
    return {customer_id:this.customer,branch_id:this.branchId||null,payment_method:this.payment,
      items:this.cart().map(line=>({product_id:line.p.id,qty_milli:line.qty!*1000,expected_price_fils:line.p.sale_price_fils})),
      discount_type:type,discount_bps:bps,discount_fils:fils,expected_total_fils:this.total(),
      ...(this.poNumber.trim()?{po_number:this.poNumber.trim()}:{}),external_ref:this.externalRef.trim()||null};
  }

  async complete(){
    const cash=this.cashMode();
    if(this.saving()||(!cash&&(!this.cart().length||this.addingBranch())))return;
    if(!cash&&this.invalidQuantity()){this.cart.update(rows=>rows.map(line=>({...line,quantityTouched:true})));return;}
    this.error.set('');this.notice.set('');this.receipt.set(null);this.saving.set(true);
    try{
      if(!this.pending){
        const body=cash?await this.cashSellBody():this.companySaleBody();
        if(!body)return;
        this.pending={path:cash?'invoices/cash-sell':'invoices',body,
          paymentMethod:cash?'cash':this.payment,key:crypto.randomUUID()};
      }
      const original=this.pending;
      const receipt=await firstValueFrom(this.api.post<IssuedInvoice>(original.path,original.body,original.key).pipe(timeout(20000)));
      this.pending=null;this.uncertain.set(false);this.receipt.set({...receipt,payment_method:original.paymentMethod});
      if(cash){
        this.cashLines=[this.emptyCashLine()];
        this.cashCustomerName='';this.cashContactNumber='';this.cashCustomerAddress='';
        this.clearCashPhoto();void this.loadCashMonth();
      }
      else{this.cart.set([]);this.externalRef='';this.poNumber='';this.payment='on_account';this.paymentStatus='unpaid';}
      this.notice.set(this.i.text('Sale saved.','تم حفظ البيع.'));
    }catch(error:any){
      const definitive=error.status>0&&error.status<500&&error.status!==408&&error.status!==429;
      if(definitive||!this.pending){this.pending=null;this.uncertain.set(false);}else this.uncertain.set(true);
      this.error.set(apiError(error,this.i.text('The sale could not be confirmed. Retry the original sale.','تعذر تأكيد البيع. أعد محاولة البيع الأصلي.')));
    }finally{this.saving.set(false);}
  }
}
