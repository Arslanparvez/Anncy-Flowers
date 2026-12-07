import { ChangeDetectorRef, Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { firstValueFrom, timeout } from 'rxjs';
import { Api } from '../core/api.service';
import { I18n } from '../core/i18n.service';
import { apiError } from '../core/api-error';
import { businessDate, formatQuantity, isWholeSaleQuantity } from '../core/money';

interface ReturnProduct { id: string; name_en: string; name_ar?: string; sale_price_fils: number }
interface ReturnCompany { id: string; name_en: string; name_ar?: string; products: ReturnProduct[] }
interface ReturnBranch { id: string; name_en: string; name_ar?: string }
interface ReturnLine { productId: string; quantity: number | null; condition: 'good' | 'damaged' }
interface ReturnRecord {
  id: string;
  number: string;
  date: string;
  created_at: string;
  refund_fils: number;
  editable?: boolean;
  revision?: number;
  branch_id?: string | null;
  branch_name_en?: string;
  branch_name_ar?: string;
  receipt_filename?: string;
  invoice_reference?: string | null;
  reason?: string;
  items: { id: string; product_id: string; name_en: string; name_ar?: string; qty_milli: number; condition: ReturnLine['condition'];
    unit_price_fils: number | null; refund_fils: number }[];
}
type SavedReturn = Omit<ReturnRecord, 'items' | 'date' | 'created_at'> & {
  customer_id: string;
  created_at?: string;
  items: Omit<ReturnRecord['items'][number], 'id'>[];
};
interface HistoryRange { customer: string; start: string; end: string }
interface ReturnBody {
  customer_id: string;
  branch_id: string | null;
  receipt_file_id: string | null;
  invoice_reference: string | null;
  date: string;
  reason: string;
  expected_refund_fils: number;
  items: { product_id: string; qty_milli: number; condition: ReturnLine['condition'] }[];
  expected_revision?: number;
  remove_receipt?: boolean;
}

@Component({selector:'app-goods-returns',imports:[FormsModule,RouterLink],templateUrl:'./goods-returns.html',styleUrls:['./goods-returns.css','./invoice-confirmation.css']})
export class GoodsReturns {
  readonly api=inject(Api);readonly i=inject(I18n);private readonly route=inject(ActivatedRoute);
  private readonly changeDetector=inject(ChangeDetectorRef);
  readonly customers=signal<ReturnCompany[]>([]);readonly initializing=signal(true);readonly productsLoading=signal(false);
  readonly branches=signal<ReturnBranch[]>([]);readonly branchesLoading=signal(false);readonly branchError=signal('');
  readonly history=signal<ReturnRecord[]>([]);readonly historyCursor=signal<string|null>(null);readonly historyLoading=signal(false);readonly historyLoaded=signal(false);
  readonly error=signal('');readonly historyError=signal('');readonly message=signal('');readonly result=signal<(SavedReturn & {edited:boolean})|null>(null);readonly saving=signal(false);
  readonly pending=signal<{body:ReturnBody;key:string}|null>(null);readonly locked=computed(()=>this.saving()||!!this.pending()||this.deleting());
  readonly receipt=signal<File|null>(null);readonly uploading=signal(false);readonly receiptError=signal('');
  readonly details=signal<ReturnRecord|null>(null);
  readonly openingReceipt=signal<string|null>(null);
  readonly downloadError=signal<{id:string;message:string}|null>(null);
  readonly deleteTarget=signal<{row:ReturnRecord;key:string}|null>(null);
  readonly deleting=signal(false);
  readonly deleteError=signal('');
  readonly editing=signal<ReturnRecord|null>(null);
  readonly removeSavedReceipt=signal(false);
  readonly today=businessDate();readonly qtyText=formatQuantity;
  customerId=''; branchId=''; returnDate=this.today; invoiceReference=''; reason='';
  historyStart=businessDate().slice(0,7)+'-01';historyEnd=businessDate();
  private appliedHistoryRange:HistoryRange|null=null;
  private historyRequest=0;private branchRequest=0;private uploadedReceiptId:string|null=null;
  private editNeedsRefresh=false;
  readonly returnLines=signal<ReturnLine[]>([]);

  constructor(){void this.initialize();}
  customer(){return this.customers().find(c=>c.id===this.customerId);}
  products(){
    const catalogue = this.customer()?.products ?? [];
    const savedItems = this.editing()?.items;
    if (!savedItems) return catalogue;
    const products = new Map(catalogue.map(product => [product.id, product]));
    for (const item of savedItems) {
      if (item.unit_price_fils == null) continue;
      products.set(item.product_id, {id:item.product_id, name_en:item.name_en, name_ar:item.name_ar, sale_price_fils:item.unit_price_fils});
    }
    return [...products.values()];
  }
  branchName(record:ReturnRecord){
    return this.i.name({name_en:record.branch_name_en,name_ar:record.branch_name_ar});
  }
  hasBranch(id:string){return this.branches().some(branch=>branch.id===id);}
  conditionLabel(condition:string){return condition==='damaged'?this.i.text('Damaged','تالف'):this.i.text('Good','جيد');}
  private validRange(start:string,end:string){return /^\d{4}-\d{2}-\d{2}$/.test(start)&&/^\d{4}-\d{2}-\d{2}$/.test(end)&&end>=start&&Date.parse(end)-Date.parse(start)<=366*86400000;}
  private selectedHistoryRange():HistoryRange { return {customer:this.customerId,start:this.historyStart,end:this.historyEnd}; }
  historyFiltersChanged(selected=this.selectedHistoryRange()){
    const range=this.appliedHistoryRange;
    return !!range&&(range.customer!==selected.customer||range.start!==selected.start||range.end!==selected.end);
  }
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
    if(this.locked()||this.editing())return;this.customerId=id;this.returnLines.set([{productId:'',quantity:1,condition:'good'}]);this.reason='';this.invoiceReference='';this.returnDate=this.today;this.result.set(null);this.message.set('');this.error.set('');
    this.branchId='';this.clearReceipt();
    this.historyRequest++;this.history.set([]);this.historyCursor.set(null);this.historyLoading.set(false);this.historyLoaded.set(false);this.appliedHistoryRange=null;
    await Promise.all([this.loadBranches(),this.loadHistory()]);
  }

  async loadBranches() {
    const customerId = this.customerId;
    const request = ++this.branchRequest;
    this.branches.set([]);
    this.branchError.set('');
    this.branchesLoading.set(!!customerId);
    if (!customerId) return;
    try {
      const branches = await firstValueFrom(this.api.get<ReturnBranch[]>(
        `pos/companies/${encodeURIComponent(customerId)}/branches`,
      ).pipe(timeout(20000)));
      if (request !== this.branchRequest) return;
      this.branches.set(branches);
      if (!this.editing() && !branches.some(branch => branch.id === this.branchId)) this.branchId = '';
    } catch (error) {
      if (request === this.branchRequest) this.branchError.set(apiError(error, this.i.text('Could not load company branches.','تعذر تحميل فروع الشركة.')));
    } finally {
      if (request === this.branchRequest) this.branchesLoading.set(false);
    }
  }

  chooseReceipt(event: Event) {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    input.value = '';
    if (this.locked() || !file) return;
    const allowed = ['application/pdf','image/jpeg','image/png','image/webp'];
    if (!allowed.includes(file.type) || !file.size || file.size > 10 * 1024 * 1024) {
      this.receiptError.set(this.i.text('Choose a PDF, JPG, PNG or WebP file up to 10 MB.','اختر ملف PDF أو JPG أو PNG أو WebP بحجم حتى 10 ميغابايت.'));
      return;
    }
    this.clearReceipt();
    this.receipt.set(file);
  }

  clearReceipt() {
    this.receipt.set(null);
    this.receiptError.set('');
    this.uploadedReceiptId = null;
  }

  toggleEdit(record: ReturnRecord, heading: HTMLElement) {
    if (this.locked()) return;
    if (this.editing()?.id === record.id) {
      this.cancelEdit();
      return;
    }
    if (this.editing() || !record.editable) return;
    this.error.set('');
    this.message.set('');
    this.result.set(null);
    this.clearReceipt();
    this.removeSavedReceipt.set(false);
    this.branchId = record.branch_id || '';
    this.returnDate = record.date;
    this.invoiceReference = record.invoice_reference || '';
    this.reason = record.reason || '';
    this.returnLines.set(record.items.map(item => ({productId:item.product_id, quantity:item.qty_milli / 1000, condition:item.condition})));
    this.editing.set(record);
    this.changeDetector.detectChanges();
    heading.focus();
  }

  private cancelEdit() {
    this.editing.set(null);
    this.removeSavedReceipt.set(false);
    this.clearReceipt();
    this.branchId = '';
    this.returnDate = this.today;
    this.invoiceReference = '';
    this.reason = '';
    this.returnLines.set([{productId:'',quantity:1,condition:'good'}]);
    this.error.set('');
    if (this.editNeedsRefresh) {
      this.editNeedsRefresh=false;
      void this.loadHistory();
    }
  }

  openDetails(dialog: HTMLDialogElement, record: ReturnRecord) {
    this.details.set(record);
    this.changeDetector.detectChanges();
    dialog.showModal();
  }

  async viewReceipt(record: ReturnRecord) {
    if (this.openingReceipt() || !record.receipt_filename) return;
    this.downloadError.set(null);
    const tab = window.open('', '_blank');
    if (!tab) {
      this.downloadError.set({id:record.id,message:this.i.text('Allow pop-ups for this site and try opening the receipt again.','اسمح بالنوافذ المنبثقة لهذا الموقع ثم حاول فتح الإيصال مرة أخرى.')});
      return;
    }
    tab.opener = null;
    tab.document.title = record.receipt_filename;
    tab.document.body?.append(this.i.text('Opening return receipt…','جار فتح إيصال المرتجع…'));
    this.openingReceipt.set(record.id);
    try {
      const result = await firstValueFrom(this.api.get<{download_url:string}>(
        `company-returns/${encodeURIComponent(record.id)}/receipt/download-url`,
      ).pipe(timeout(20000)));
      if (!tab.closed) tab.location.replace(result.download_url);
    } catch (error) {
      tab.close();
      this.downloadError.set({id:record.id,message:apiError(error,this.i.text('Could not open the return receipt.','تعذر فتح إيصال المرتجع.'))});
    } finally {
      this.openingReceipt.set(null);
    }
  }
  openDelete(dialog:HTMLDialogElement,row:ReturnRecord){
    if(!row.editable||this.locked()||this.editing()||this.historyLoading())return;
    this.deleteError.set('');
    this.deleteTarget.set({row,key:crypto.randomUUID()});
    this.changeDetector.detectChanges();
    dialog.showModal();
  }

  async confirmDelete(dialog:HTMLDialogElement){
    const target=this.deleteTarget();
    if(!target||this.locked())return;
    this.deleting.set(true);
    this.deleteError.set('');
    this.message.set('');
    this.result.set(null);
    try{
      await firstValueFrom(this.api.post(`company-returns/${encodeURIComponent(target.row.id)}/delete`,
        {expected_revision:target.row.revision??0},target.key).pipe(timeout(20000)));
    }catch(error){
      if((error as {status?:number}).status!==404){
        this.deleteError.set(apiError(error,this.i.text('Could not delete the goods return. Try again.','تعذر حذف مرتجع البضاعة. أعد المحاولة.')));
        return;
      }
    }finally{this.deleting.set(false);}
    this.history.update(rows=>rows.filter(row=>row.id!==target.row.id));
    if(this.historyCursor()===target.row.id){
      this.historyCursor.set(null);
      void this.loadHistory(false,undefined,this.appliedHistoryRange??undefined);
    }
    dialog.close();
    this.message.set(this.i.text('Goods return deleted.','تم حذف مرتجع البضاعة.'));
  }

  async loadHistory(more=false, saved?:ReturnRecord, filters?:HistoryRange){
    if(!this.customerId||this.editing())return;
    const range=more?this.appliedHistoryRange:filters??this.selectedHistoryRange();
    const cursor=more?this.historyCursor():null;
    if(!range||(more&&!cursor))return;
    if(!this.validRange(range.start,range.end)){
      this.historyError.set(this.i.text('Choose a return date range of at most 366 days.','اختر فترة للمرتجعات لا تتجاوز ٣٦٦ يوماً.'));
      return;
    }
    const request=++this.historyRequest;
    this.historyLoading.set(true);
    this.historyError.set('');
    if(!more&&(!this.appliedHistoryRange||this.historyFiltersChanged(range))){
      if(!saved)this.history.set([]);
      this.historyCursor.set(null);
      this.historyLoaded.set(false);
    }
    try{
      const params=new URLSearchParams({customer_id:range.customer,start:range.start,end:range.end,limit:'100'});
      if(cursor)params.set('after',cursor);
      const response=await firstValueFrom(this.api.get<{items:ReturnRecord[];next_cursor:string|null}>(`company-returns/journal?${params}`).pipe(timeout(20000)));
      if(request!==this.historyRequest)return;
      const retained=more?this.history():saved&&response.next_cursor?[saved]:[];
      this.history.set(this.mergeHistory(retained,response.items));
      this.historyCursor.set(response.next_cursor);
      this.historyLoaded.set(true);
      this.appliedHistoryRange=range;
    }catch(error){if(request===this.historyRequest)this.historyError.set(apiError(error,this.i.text('Could not load return records.','تعذر تحميل سجل المرتجعات.')));}
    finally{if(request===this.historyRequest)this.historyLoading.set(false);}
  }

  private mergeHistory(existing:ReturnRecord[], updated:ReturnRecord[]){
    const records=new Map(existing.map(row=>[row.id,row]));
    for(const row of updated)records.set(row.id,row);
    return [...records.values()].sort((a,b)=>Date.parse(b.created_at)-Date.parse(a.created_at) || b.id.localeCompare(a.id));
  }

  private showSavedReturn(response:SavedReturn, body:ReturnBody, editing:ReturnRecord|null){
    const row:ReturnRecord={...response,date:body.date,reason:body.reason,editable:true,
      created_at:response.created_at??editing?.created_at??new Date().toISOString(),
      items:response.items.map((item,index)=>({...item,id:`${response.id}-${String(index).padStart(2,'0')}`}))};
    if(!this.validRange(this.historyStart,this.historyEnd)||row.date<this.historyStart||row.date>this.historyEnd){
      this.historyStart=row.date.slice(0,7)+'-01';
      this.historyEnd=row.date;
    }
    const range=this.selectedHistoryRange();
    const reload=!response.created_at||!this.historyLoaded()||this.historyLoading()||this.historyFiltersChanged()
      || (this.historyCursor()===row.id&&editing?.date!==row.date);
    this.history.update(rows=>this.mergeHistory(rows.filter(item=>item.date>=range.start&&item.date<=range.end),[row]));
    if(reload)void this.loadHistory(false,row);
  }
  async submit(){
    if(this.saving())return;this.error.set('');this.message.set('');this.receiptError.set('');
    const editing = this.editing();
    try{
      if(!this.pending()){
        if(!this.returnLines().length||this.returnLines().some(line=>!this.lineQuantityValid(line)))throw new Error(this.i.text('Select a product and enter a whole quantity for each row.','اختر منتجاً وأدخل كمية صحيحة لكل صف.'));
        if(this.reason.trim().length<3)throw new Error(this.i.text('Enter a reason for this return.','أدخل سبب المرتجع.'));
        if(!this.returnDate||this.returnDate>this.today)throw new Error(this.i.text('Select the actual return date, no later than today.','اختر تاريخ المرتجع الفعلي حتى اليوم.'));
        const items=this.returnLines().map(line=>({product_id:line.productId,qty_milli:line.quantity!*1000,condition:line.condition}));
        const credit = this.creditAll();
        if (credit > 1_000_000_000) throw new Error(this.i.text('Return credit exceeds the supported amount.','يتجاوز رصيد المرتجع المبلغ المدعوم.'));
        const file = this.receipt();
        if (file && !this.uploadedReceiptId) {
          this.saving.set(true);
          this.uploading.set(true);
          try {
            this.uploadedReceiptId = await firstValueFrom(this.api.upload(file,'goods_return_receipt').pipe(timeout(60000)));
          } catch (error) {
            const detail = (error as {error?: {detail?: unknown}})?.error?.detail;
            this.receiptError.set(typeof detail === 'string' ? detail : this.i.text('Could not upload the return receipt. Retry or remove the file.','تعذر رفع إيصال المرتجع. أعد المحاولة أو أزل الملف.'));
            return;
          } finally {
            this.uploading.set(false);
          }
        }
        this.pending.set({key:crypto.randomUUID(),body:{customer_id:this.customerId,branch_id:this.branchId||null,
          receipt_file_id:this.uploadedReceiptId,invoice_reference:this.invoiceReference.trim()||null,items,
          date:this.returnDate,reason:this.reason.trim(),expected_refund_fils:credit,
          ...(editing ? {expected_revision:editing.revision ?? 0,remove_receipt:!this.uploadedReceiptId && this.removeSavedReceipt()} : {})}});
      }
      this.saving.set(true);
      const original=this.pending()!;
      const path=editing ? `company-returns/${encodeURIComponent(editing.id)}/edit` : 'company-returns/standalone';
      const response=await firstValueFrom(this.api.post<SavedReturn>(path,original.body,original.key).pipe(timeout(20000)));
      this.pending.set(null);
      this.editing.set(null);
      this.editNeedsRefresh=false;
      this.removeSavedReceipt.set(false);
      this.result.set({...response,customer_id:original.body.customer_id,edited:!!editing});
      this.message.set(editing ? this.i.text('Goods return updated.','تم تحديث مرتجع البضاعة.') : this.i.text('Goods return recorded.','تم تسجيل مرتجع البضاعة.'));
      this.reason='';this.invoiceReference='';
      if (editing) { this.branchId=''; this.returnDate=this.today; }
      this.clearReceipt();
      this.returnLines.set([{productId:'',quantity:1,condition:'good'}]);
      this.showSavedReturn(response,original.body,editing);
    }catch(error:any){
      const definitive=error.status>0&&error.status<500&&error.status!==408&&error.status!==429;
      if(definitive||!this.pending())this.pending.set(null);
      const message=apiError(error,this.i.text('The return could not be confirmed. Retry the original return.','تعذر تأكيد المرتجع. أعد محاولة المرتجع الأصلي.'));
      if(error.status===409&&!this.pending()){
        if (editing) this.editNeedsRefresh=true;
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
