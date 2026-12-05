import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { firstValueFrom, timeout } from 'rxjs';
import { Api } from '../core/api.service';
import { I18n } from '../core/i18n.service';
import { apiError } from '../core/api-error';
import { businessDate, scaled } from '../core/money';

interface Company { id: string; name_en: string; name_ar?: string; prefix?: string; }
interface StatementQuery { customer_id: string; start: string; end: string; }
interface StatementRow {
  id: string; kind: string; date: string; po_number: string; invoice_number: string;
  invoice_id?: string; return_number: string; payment_number: string; description?: string;
  invoice_deleted?: boolean;
  debit_fils: number; credit_fils: number; balance_fils: number; payment_method?: string; payment_reversed?: boolean; receipt_file_id?: string;
  receipt_proof?: { file_id: string; filename: string } | null;
}
interface Statement {
  customer: Company; start: string; end: string; currency: string; opening_balance_fils: number;
  total_debit_fils: number; total_credit_fils: number; closing_balance_fils: number; rows: StatementRow[];
}
interface CompanyAccount {
  customer: Company; invoiced_fils: number; received_fils: number; returned_fils: number;
  refunded_fils: number; balance_fils: number; outstanding_fils: number; credit_fils: number;
}
interface CompanyAccounts {
  as_of: string; currency: string; companies: CompanyAccount[];
  total_outstanding_fils: number; total_credit_fils: number; net_balance_fils: number;
}
interface PaymentBody {
  customer_id: string; kind: string; amount_fils: number; date: string;
  payment_method: string; reference: string; reason: string; receipt_file_id?: string;
}

@Component({
  selector: 'app-statements', imports: [FormsModule, RouterLink],
  templateUrl: './statements.html', styleUrl: './statements.css',
})
export class Statements {
  readonly api=inject(Api);readonly i=inject(I18n);private readonly route=inject(ActivatedRoute);
  readonly customers=signal<Company[]>([]);readonly customersLoading=signal(true);
  readonly overview=signal<CompanyAccounts|null>(null);readonly overviewLoading=signal(false);readonly overviewError=signal('');
  readonly statement=signal<Statement|null>(null);readonly loadedQuery=signal<StatementQuery|null>(null);
  readonly loading=signal(false);readonly exporting=signal(false);readonly saving=signal(false);
  readonly error=signal('');readonly message=signal('');
  readonly downloadingPdf=signal(false);
  readonly pending=signal<{key:string;body:PaymentBody}|null>(null);
  readonly today=businessDate();
  customerId='';start=businessDate().slice(0,7)+'-01';end=businessDate();
  readonly uploading=signal(false);
  receiptFileId='';receiptFileName='';
  entry=this.newEntry();
  private request=0;

  constructor(){void this.initialize();}
  private newEntry(){return {kind:'receipt',amount:null as number|null,date:businessDate(),payment_method:'bank_transfer',reference:'',reason:''};}
  private async initialize(){
    void this.refreshOverview();
    try{
      const config=await firstValueFrom(this.api.get<{customers:Company[]}>('pos/configuration').pipe(timeout(20000)));
      this.customers.set(config.customers);
      const params=this.route.snapshot.queryParamMap;const requested=params.get('customer_id');
      this.customerId=requested?config.customers.find(c=>c.id===requested)?.id||'':config.customers[0]?.id||'';
      this.start=params.get('start')||this.start;this.end=params.get('end')||this.end;
      if(this.customerId)await this.load();
      else if(requested)this.error.set(this.i.text('The requested company is unavailable. Select one of the configured companies.','الشركة المطلوبة غير متاحة. اختر إحدى الشركات المحددة.'));
    }catch(error){this.error.set(apiError(error,this.i.text('Could not load company accounts. Please retry.','تعذر تحميل حسابات الشركات. أعد المحاولة.')));}
    finally{this.customersLoading.set(false);}
  }
  async retry(){if(this.customersLoading())return;this.customersLoading.set(true);await this.initialize();}
  async refreshOverview(){
    if(this.overviewLoading())return;this.overviewLoading.set(true);this.overviewError.set('');
    try{this.overview.set(await firstValueFrom(this.api.get<CompanyAccounts>(`reports/company-accounts?as_of=${businessDate()}`).pipe(timeout(20000))));}
    catch(error){this.overviewError.set(apiError(error,this.i.text('Could not refresh current company balances.','تعذر تحديث الأرصدة الحالية للشركات.')));}
    finally{this.overviewLoading.set(false);}
  }
  currentAccount(){const id=this.loadedQuery()?.customer_id;return this.overview()?.companies.find(c=>c.customer.id===id);}
  changedFilters(){const q=this.loadedQuery();return !!q&&(q.customer_id!==this.customerId||q.start!==this.start||q.end!==this.end);}
  async selectCompany(id:string){
    if(this.loading()||this.saving()||this.uploading()||this.pending())return;
    this.customerId=id;await this.load();
  }
  async load(query:StatementQuery={customer_id:this.customerId,start:this.start,end:this.end},keepMessage=false){
    if(this.pending()||this.saving()&&!keepMessage)return;
    const start=Date.parse(query.start),end=Date.parse(query.end);
    if(!query.customer_id||!/^\d{4}-\d{2}-\d{2}$/.test(query.start)||!/^\d{4}-\d{2}-\d{2}$/.test(query.end)||!Number.isFinite(start)||!Number.isFinite(end)||end<start||end-start>366*86400000){
      this.error.set(this.i.text('Choose a company and a valid date range of at most 366 days.','اختر شركة وفترة زمنية صحيحة لا تتجاوز ٣٦٦ يوماً.'));return;
    }
    const previous=this.loadedQuery()?.customer_id;const request=++this.request;
    this.loading.set(true);this.error.set('');if(!keepMessage)this.message.set('');
    try{
      const data=await firstValueFrom(this.api.get<Statement>(`reports/statement?${new URLSearchParams({...query})}`).pipe(timeout(20000)));
      if(request!==this.request)return;
      this.statement.set(data);this.loadedQuery.set({...query});
      if(previous!==query.customer_id){this.entry=this.newEntry();this.receiptFileId='';this.receiptFileName='';const input=document.querySelector<HTMLInputElement>('[name="payment-slip"]');if(input)input.value='';}
    }catch(error){
      if(request===this.request){this.statement.set(null);this.loadedQuery.set(null);this.error.set(apiError(error,this.i.text('Could not prepare this company statement.','تعذر إعداد كشف حساب هذه الشركة.')));}
    }finally{if(request===this.request)this.loading.set(false);}
  }
  amount(value:number){return this.i.amount(value).replace(/\s(?:KWD|د\.ك)$/,'');}
  balanceLabel(value:number){return value>0?this.i.text('Outstanding to Anncy Flowers','مستحق لأنسي للزهور'):value<0?this.i.text('Credit held for company','رصيد دائن للشركة'):this.i.text('Account settled','الحساب مسوّى');}
  paymentMethod(method:string){
    const names:Record<string,[string,string]>={cash:['Cash','نقداً'],bank_transfer:['Bank transfer','تحويل بنكي'],cheque:['Cheque','شيك'],on_account:['On account','على الحساب']};
    const name=names[method];return name?this.i.text(...name):method.replace(/_/g,' ');
  }
  kindName(kind:string){
    const names:Record<string,[string,string]>={
      invoice:['Invoice','فاتورة'],sale:['Invoice','فاتورة'],settlement:['Payment at checkout','دفعة عند البيع'],
      payment:['Payment received','دفعة مستلمة'],receipt:['Payment received','دفعة مستلمة'],customer_payment:['Customer payment','دفعة عميل'],
      payment_correction:['Payment entry reversed · not received','عكس قيد الدفع · لم تُستلم الدفعة'],return:['Goods return credit','رصيد مرتجع بضاعة'],cancellation:['Invoice cancellation','إلغاء فاتورة'],
      refund:['Refund paid','مبلغ مسترد مدفوع'],refund_payout:['Refund paid','مبلغ مسترد مدفوع'],
      return_refund:['Return refund paid','ردّ قيمة مرتجع'],cancellation_refund:['Cancellation refund','ردّ قيمة إلغاء'],
    };const name=names[kind];return name?this.i.text(...name):kind.replace(/_/g,' ');
  }
  print(){if(this.statement()&&!this.loading()&&!this.pending())window.print();}
  async pdf(){
    const query=this.loadedQuery();if(!query||this.downloadingPdf()||this.loading()||this.pending())return;
    this.downloadingPdf.set(true);this.error.set('');
    try{
      const blob=await firstValueFrom(this.api.statementPdf(query.customer_id,query.start,query.end,this.i.lang()).pipe(timeout(60000)));
      const url=URL.createObjectURL(blob);const link=document.createElement('a');link.href=url;
      link.download=`ANNCY-SOA-${this.statement()?.customer.prefix||'company'}-${query.start}-${query.end}.pdf`;
      link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
    }catch(error:any){
      if(error.error instanceof Blob){try{this.error.set(apiError({error:JSON.parse(await error.error.text())}));}catch{this.error.set(this.i.text('PDF download failed. Please retry.','تعذر تنزيل PDF. أعد المحاولة.'));}}
      else this.error.set(apiError(error,this.i.text('PDF download failed. Please retry.','تعذر تنزيل PDF. أعد المحاولة.')));
    }finally{this.downloadingPdf.set(false);}
  }
  async openInvoiceProof(id:string){
    try{const result=await firstValueFrom(this.api.get<{download_url:string}>(`invoices/${encodeURIComponent(id)}/receipt-proof/download-url`).pipe(timeout(20000)));const link=document.createElement('a');link.href=result.download_url;link.target='_blank';link.rel='noopener';link.click();}
    catch(error){this.error.set(apiError(error,this.i.text('Could not open the stamped invoice.','تعذر فتح الفاتورة المختومة.')));}
  }
  async excel(){
    const query=this.loadedQuery();if(!query||this.exporting()||this.loading())return;
    this.exporting.set(true);this.error.set('');
    try{
      const blob=await firstValueFrom(this.api.statementExcel(query.customer_id,query.start,query.end).pipe(timeout(20000)));
      const url=URL.createObjectURL(blob);const link=document.createElement('a');link.href=url;
      link.download=`ANNCY-SOA-${this.statement()?.customer.prefix||'company'}-${query.start}-${query.end}.xlsx`;
      link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
    }catch(error:any){
      if(error.error instanceof Blob){try{this.error.set(apiError({error:JSON.parse(await error.error.text())}));}catch{this.error.set(this.i.text('Excel export failed.','فشل تصدير Excel.'));}}
      else this.error.set(apiError(error,this.i.text('Excel export failed.','فشل تصدير Excel.')));
    }finally{this.exporting.set(false);}
  }
  async uploadPaymentSlip(event:Event){
    const input=event.target as HTMLInputElement;const file=input.files?.[0];
    if(!file||this.uploading()||this.saving()||this.pending())return;
    this.uploading.set(true);this.error.set('');this.receiptFileId='';this.receiptFileName='';
    try{this.receiptFileId=await firstValueFrom(this.api.upload(file,'payment_receipt').pipe(timeout(30000)));this.receiptFileName=file.name;}
    catch(error){input.value='';this.error.set(apiError(error,this.i.text('Could not attach the payment slip. Retry or continue without it.','تعذر إرفاق إيصال الدفع. أعد المحاولة أو تابع بدونه.')));}
    finally{this.uploading.set(false);}
  }
  async openPaymentSlip(id:string){
    try{const result=await firstValueFrom(this.api.get<{download_url:string}>(`uploads/${encodeURIComponent(id)}/download-url`));const link=document.createElement('a');link.href=result.download_url;link.target='_blank';link.rel='noopener';link.click();}
    catch(error){this.error.set(apiError(error));}
  }
  async savePayment(){
    const query=this.loadedQuery();if(!query||this.saving()||this.loading()||this.uploading())return;
    if(this.changedFilters()&&!this.pending()){this.error.set(this.i.text('Apply the company and date filters before recording a payment.','طبّق الشركة والتواريخ قبل تسجيل الدفعة.'));return;}
    this.error.set('');this.message.set('');
    try{
      if(!this.pending()){
        const body:PaymentBody={customer_id:query.customer_id,kind:this.entry.kind,amount_fils:scaled(this.entry.amount??''),date:this.entry.date,payment_method:this.entry.payment_method,reference:this.entry.payment_method==='cash'?'CASH-'+crypto.randomUUID():this.entry.reference.trim(),reason:this.entry.reason.trim(),...(this.receiptFileId?{receipt_file_id:this.receiptFileId}:{})};
        if(!body.amount_fils||!body.reference||body.reason.length<3)throw new Error(this.i.text('Enter a positive amount, payment reference and description.','أدخل مبلغاً موجباً ومرجع الدفعة ووصفها.'));
        this.pending.set({key:crypto.randomUUID(),body});
      }
      this.saving.set(true);const original=this.pending()!;
      await firstValueFrom(this.api.post('customer-payments',original.body,original.key).pipe(timeout(20000)));
      this.pending.set(null);this.entry=this.newEntry();this.receiptFileId='';this.receiptFileName='';
      const slip=document.querySelector<HTMLInputElement>('[name="payment-slip"]');if(slip)slip.value='';
      const savedDate=original.body.date;
      const refreshedQuery=savedDate<query.start||savedDate>query.end?{...query,start:savedDate.slice(0,7)+'-01',end:savedDate}:query;
      this.start=refreshedQuery.start;this.end=refreshedQuery.end;
      this.message.set(this.i.text('Account entry recorded.','تم تسجيل حركة الحساب.'));
      await Promise.all([this.load(refreshedQuery,true),this.refreshOverview()]);
    }catch(error:any){
      const definitive=error.status>0&&error.status<500&&error.status!==408&&error.status!==429;
      if(definitive)this.pending.set(null);
      this.error.set(apiError(error,this.i.text('Could not confirm the account entry. Retry the original request.','تعذر تأكيد حركة الحساب. أعد محاولة الطلب الأصلي.')));
    }finally{this.saving.set(false);}
  }
}

