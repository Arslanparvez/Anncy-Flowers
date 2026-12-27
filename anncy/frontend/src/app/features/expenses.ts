import { ChangeDetectorRef, Component, computed, inject, signal } from '@angular/core';
import { HttpErrorResponse } from '@angular/common/http';
import { FormsModule } from '@angular/forms';
import { firstValueFrom, timeout } from 'rxjs';
import { Api } from '../core/api.service';
import { I18n } from '../core/i18n.service';
import { businessDate, scaled } from '../core/money';
import { apiError } from '../core/api-error';
import { openReceipt } from '../core/open-receipt';

interface Vendor { id: string; name: string; }
interface ExpenseFilters { start: string; end: string; vendor_id: string; category: string; }
interface ExpenseSummary { total_fils: number; count: number; category_count: number; }
interface ExpenseBody {
  date: string;
  category: string;
  vendor_id: string | null;
  bill_id: string;
  description: string;
  amount_fils: number;
  payment_method: string;
  receipt_file_id: string | null;
  expected_revision?: number;
}
interface ExpenseRecord extends ExpenseBody {
  id: string;
  vendor_name?: string;
  revision?: number;
}

@Component({selector:'app-expenses',imports:[FormsModule],styleUrls:['./expenses.css','./invoice-confirmation.css'],templateUrl:'./expenses.html'})
export class Expenses {
  readonly api=inject(Api);
  readonly i=inject(I18n);
  private readonly changeDetector=inject(ChangeDetectorRef);
  readonly categories=[['salaries','Salaries','الرواتب'],['rent','Rent','الإيجار'],['transportation','Transportation','النقل'],['internet','Internet','الإنترنت'],['maintenance','Maintenance','الصيانة'],['packaging','Packaging','التغليف'],['flower_purchases','Flower purchases','مشتريات الزهور'],['other','Other','أخرى']];
  readonly rows=signal<ExpenseRecord[]>([]);
  readonly editing=signal<ExpenseRecord|null>(null);
  readonly deleteTarget=signal<{row:ExpenseRecord;key:string}|null>(null);
  readonly vendorDeleteTarget=signal<{vendor:Vendor;key:string}|null>(null);
  readonly deleting=signal(false);
  readonly deleteError=signal('');
  readonly cursor=signal<string|null>(null);
  readonly summary=signal<ExpenseSummary|null>(null);
  readonly loading=signal(false);
  readonly hasLoaded=signal(false);
  readonly listError=signal('');
  readonly exporting=signal(false);
  readonly exportError=signal('');
  readonly openingReceipt=signal<string|null>(null);
  readonly receiptOpenError=signal<{id:string;message:string}|null>(null);
  readonly error=signal('');
  readonly message=signal('');
  readonly busy=signal(false);
  readonly uploading=signal(false);
  readonly uncertain=signal(false);
  readonly vendors=signal<Vendor[]>([]);
  readonly vendorsLoading=signal(false);
  readonly vendorError=signal('');
  readonly addingVendor=signal(false);
  readonly savingVendor=signal(false);
  readonly newVendorError=signal('');
  readonly locked=computed(()=>this.busy()||this.uploading()||this.uncertain()||this.savingVendor()||this.deleting());
  readonly total=computed(()=>this.summary()?.total_fils??0);
  readonly recordCount=computed(()=>this.summary()?.count??0);
  readonly categoryCount=computed(()=>this.summary()?.category_count??0);
  month=businessDate().slice(0,7);
  start=this.month+'-01';
  end=businessDate();
  filterVendor='';
  filterCategory='';
  newVendorName='';
  form=this.blankForm();
  private applied:ExpenseFilters|null=null;
  private pending:{body:ExpenseBody;key:string}|null=null;
  private loadRequest=0;
  private editNeedsRefresh=false;

  constructor(){void this.loadVendors();void this.load();}
  blankForm(){return {date:businessDate(),category:'other',vendor_id:'',bill_id:'',description:'',amount:'' as string|number,payment_method:'cash',receipt_file_id:''};}
  category(value:string){const c=this.categories.find(c=>c[0]===value);return c?this.i.text(c[1],c[2]):value;}
  payment(value:string){return value==='cash'?this.i.text('Cash','نقداً'):value==='cheque'?this.i.text('Cheque','شيك'):this.i.text('Bank transfer','تحويل بنكي');}
  hasVendor(id:string){return this.vendors().some(vendor=>vendor.id===id);}
  private selectedFilters():ExpenseFilters {return {start:this.start,end:this.end,vendor_id:this.filterVendor,category:this.filterCategory};}
  rangeChanged(){const selected=this.selectedFilters();return !!this.applied&&Object.keys(selected).some(key=>selected[key as keyof ExpenseFilters]!==this.applied![key as keyof ExpenseFilters]);}

  private filterParams(range:ExpenseFilters){
    const params=new URLSearchParams({start:range.start,end:range.end});
    if(range.vendor_id)params.set('vendor_id',range.vendor_id);
    if(range.category)params.set('category',range.category);
    return params;
  }

  selectMonth(value:string){
    this.month=value;
    if(!/^\d{4}-\d{2}$/.test(value))return;
    const [year,month]=value.split('-').map(Number);
    this.start=value+'-01';
    this.end=value+'-'+new Date(year,month,0).getDate().toString().padStart(2,'0');
  }

  async loadVendors(){
    if(this.vendorsLoading())return;
    this.vendorsLoading.set(true);this.vendorError.set('');
    try{this.vendors.set(await firstValueFrom(this.api.get<Vendor[]>('expense-vendors').pipe(timeout(20000))));}
    catch(error){this.vendorError.set(apiError(error,this.i.text('Could not load vendors. Try again.','تعذر تحميل الموردين. أعد المحاولة.')));}
    finally{this.vendorsLoading.set(false);}
  }

  selectVendor(value:string){
    if(value==='__add_vendor__'){this.addingVendor.set(true);this.newVendorError.set('');return;}
    this.form.vendor_id=value;this.addingVendor.set(false);
  }


  openVendorDelete(dialog:HTMLDialogElement){
    const vendor=this.vendors().find(row=>row.id===this.form.vendor_id);
    if(!vendor||this.locked())return;
    this.vendorDeleteTarget.set({vendor,key:crypto.randomUUID()});
    this.deleteError.set('');
    this.changeDetector.detectChanges();
    dialog.showModal();
  }
  async confirmVendorDelete(dialog:HTMLDialogElement){
    const target=this.vendorDeleteTarget();
    if(!target||this.locked())return;
    this.deleting.set(true);this.deleteError.set('');
    try{
      await firstValueFrom(this.api.post('expense-vendors/'+encodeURIComponent(target.vendor.id)+'/delete',{},target.key).pipe(timeout(20000)));
      this.vendors.update(rows=>rows.filter(row=>row.id!==target.vendor.id));
      if(!this.editing()&&this.form.vendor_id===target.vendor.id)this.form.vendor_id='';
      if(this.filterVendor===target.vendor.id)this.filterVendor='';
      dialog.close();
      this.message.set(this.i.text('Vendor deleted.','?? ??? ??????.'));
    }catch(error){this.deleteError.set(apiError(error,this.i.text('Could not delete vendor. Try again.','???? ??? ??????. ??? ????????.')));}
    finally{this.deleting.set(false);}
  }

  async addVendor(){
    if(this.locked()||!this.newVendorName.trim())return;
    this.savingVendor.set(true);this.newVendorError.set('');
    try{
      const vendor=await firstValueFrom(this.api.post<Vendor>('expense-vendors',{name:this.newVendorName.trim()},crypto.randomUUID()).pipe(timeout(20000)));
      this.vendors.update(rows=>[...rows.filter(row=>row.id!==vendor.id),vendor].sort((a,b)=>a.name.localeCompare(b.name)));
      this.form.vendor_id=vendor.id;this.newVendorName='';this.addingVendor.set(false);
    }catch(error){this.newVendorError.set(apiError(error,this.i.text('Could not save vendor. Try again.','تعذر حفظ المورد. أعد المحاولة.')));}
    finally{this.savingVendor.set(false);}
  }

  async load(more=false,refresh=false,filters?:ExpenseFilters){
    if(this.editing()||(this.loading()&&!refresh))return;
    const range=more?this.applied:filters??this.selectedFilters();
    if(!range||(more&&!this.cursor()))return;
    if(!/^\d{4}-\d{2}-\d{2}$/.test(range.start)||!/^\d{4}-\d{2}-\d{2}$/.test(range.end)||range.end<range.start||Date.parse(range.end)-Date.parse(range.start)>366*86400000){this.listError.set(this.i.text('Choose a valid date range of at most 366 days.','اختر فترة زمنية صحيحة لا تتجاوز ٣٦٦ يوماً.'));return;}
    const request=++this.loadRequest;
    this.loading.set(true);this.listError.set('');
    if(!more){this.rows.set([]);this.cursor.set(null);this.summary.set(null);this.hasLoaded.set(false);this.exportError.set('');}
    try{
      const params=this.filterParams(range);
      params.set('limit','100');
      if(more&&this.cursor())params.set('after',this.cursor()!);
      const result=await firstValueFrom(this.api.get<{items:ExpenseRecord[];next_cursor:string|null;summary:ExpenseSummary}>(`records/expenses?${params}`).pipe(timeout(20000)));
      if(request!==this.loadRequest)return;
      this.rows.set(more?[...this.rows(),...result.items]:result.items);
      this.cursor.set(result.next_cursor);this.summary.set(result.summary);this.applied={...range};this.hasLoaded.set(true);
    }catch(error){if(request===this.loadRequest)this.listError.set(apiError(error,this.i.text('Could not load expenses. Try again.','تعذر تحميل المصروفات. أعد المحاولة.')));}
    finally{if(request===this.loadRequest)this.loading.set(false);}
  }

  async downloadExcel(){
    const range=this.applied;
    if(!range||!this.hasLoaded()||this.loading()||this.exporting()||this.rangeChanged())return;
    this.exporting.set(true);
    this.exportError.set('');
    try{
      const blob=await firstValueFrom(this.api.expenseExcel(this.filterParams(range)).pipe(timeout(30000)));
      if(!blob?.size)throw new Error(this.i.text('The Excel file was empty. Try downloading it again.','ملف Excel فارغ. حاول تنزيله مرة أخرى.'));
      const url=URL.createObjectURL(blob);
      const link=document.createElement('a');
      link.href=url;
      link.download=`anncy-expenses-${range.start}-${range.end}.xlsx`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(()=>URL.revokeObjectURL(url),60000);
    }catch(error){
      const fallback=this.i.text('Could not download expenses. Try again.','تعذر تنزيل المصروفات. أعد المحاولة.');
      const response=error instanceof HttpErrorResponse&&error.error instanceof Blob
        ? await error.error.text().then(text=>({error:JSON.parse(text)})).catch(()=>null)
        : error;
      this.exportError.set(apiError(response,fallback));
    }finally{this.exporting.set(false);}
  }

  async viewReceipt(row:ExpenseRecord){
    if(this.openingReceipt()||!row.receipt_file_id)return;
    this.openingReceipt.set(row.id);
    this.receiptOpenError.set(null);
    try{
      await openReceipt(this.i, () => firstValueFrom(this.api.get<{download_url:string}>(
        `expenses/${encodeURIComponent(row.id)}/receipt/download-url`,
      ).pipe(timeout(20000))));
    }catch(error){
      this.receiptOpenError.set({id:row.id,message:apiError(error,this.i.text('Could not open the expense receipt.','تعذر فتح إيصال المصروف.'))});
    }finally{this.openingReceipt.set(null);}
  }

  openDelete(dialog:HTMLDialogElement,row:ExpenseRecord){
    if(this.locked()||this.editing())return;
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
    try{
      await firstValueFrom(this.api.post(`expenses/${encodeURIComponent(target.row.id)}/delete`,
        {expected_revision:target.row.revision??0},target.key).pipe(timeout(20000)));
      dialog.close();
      this.message.set(this.i.text('Expense deleted.','تم حذف المصروف.'));
      await this.load(false,true,this.applied??undefined);
    }catch(error){
      this.deleteError.set(apiError(error,this.i.text('Could not delete the expense. Try again.','تعذر حذف المصروف. أعد المحاولة.')));
    }finally{this.deleting.set(false);}
  }

  toggleEdit(row:ExpenseRecord, heading:HTMLElement){
    if(this.locked())return;
    if(this.editing()?.id===row.id){
      this.cancelEdit();
      return;
    }
    if(this.editing())return;
    this.error.set('');
    this.message.set('');
    this.addingVendor.set(false);
    this.newVendorName='';
    this.editing.set(row);
    this.form={date:row.date,category:row.category,vendor_id:row.vendor_id||'',bill_id:row.bill_id||'',
      description:row.description||'',amount:row.amount_fils/1000,payment_method:row.payment_method||'cash',
      receipt_file_id:row.receipt_file_id||''};
    heading.focus();
  }

  private cancelEdit(){
    this.editing.set(null);
    this.error.set('');
    this.form=this.blankForm();
    this.addingVendor.set(false);
    this.newVendorName='';
    if(this.editNeedsRefresh){
      this.editNeedsRefresh=false;
      void this.load(false,true);
    }
  }

  async uploadReceipt(event:Event){
    if(this.locked())return;
    const input=event.target as HTMLInputElement;const file=input.files?.[0];if(!file)return;
    input.value='';
    this.uploading.set(true);this.error.set('');
    try{this.form.receipt_file_id=await firstValueFrom(this.api.upload(file,'expense_receipt').pipe(timeout(30000)));}
    catch(error){this.error.set(apiError(error,this.i.text('Could not upload the receipt.','تعذر رفع الإيصال.')));}
    finally{this.uploading.set(false);}
  }

  async submit(){
    if(this.busy()||this.uploading()||this.savingVendor()||this.addingVendor())return;
    this.busy.set(true);this.error.set('');this.message.set('');
    const editing=this.editing();
    try{
      if(!this.pending){
        const amount=scaled(this.form.amount);
        if(!amount)throw new Error(this.i.text('Enter an amount greater than zero.','أدخل مبلغاً أكبر من الصفر.'));
        this.pending={key:crypto.randomUUID(),body:{date:this.form.date,category:this.form.category,vendor_id:this.form.vendor_id||null,bill_id:this.form.bill_id.trim(),description:this.form.description.trim(),amount_fils:amount,payment_method:this.form.payment_method,receipt_file_id:this.form.receipt_file_id||null,
          ...(editing ? {expected_revision:editing.revision ?? 0} : {})}};
      }
      const path=editing ? `expenses/${encodeURIComponent(editing.id)}/edit` : 'expenses';
      await firstValueFrom(this.api.post(path,this.pending.body,this.pending.key).pipe(timeout(20000)));
      const saved=this.pending.body;this.pending=null;this.uncertain.set(false);
      this.editing.set(null);
      this.editNeedsRefresh=false;
      this.form={...this.blankForm(),vendor_id:saved.vendor_id||''};
      if(saved.date<this.start||saved.date>this.end){this.start=saved.date.slice(0,7)+'-01';this.end=saved.date;this.month='';}
      this.message.set(editing?this.i.text('Expense updated.','تم تحديث المصروف.'):this.i.text('Expense saved.','تم حفظ المصروف.'));
      await this.load(false,true);
    }catch(error:any){
      const definitive=error.status>0&&error.status<500&&error.status!==408&&error.status!==429;
      if(definitive||!this.pending){this.pending=null;this.uncertain.set(false);}else this.uncertain.set(true);
      this.error.set(apiError(error,this.i.text('The expense could not be confirmed. Retry the original expense.','تعذر تأكيد المصروف. أعد محاولة المصروف الأصلي.')));
      if(editing&&error.status===409)this.editNeedsRefresh=true;
    }finally{this.busy.set(false);}
  }
}
