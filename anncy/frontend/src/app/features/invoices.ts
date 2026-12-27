import { ChangeDetectorRef, Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { firstValueFrom, timeout } from 'rxjs';
import { Api } from '../core/api.service';
import { I18n } from '../core/i18n.service';
import { businessDate, formatQuantity } from '../core/money';
import { apiError } from '../core/api-error';
import { InvoiceReceiptProof } from './invoice-receipt-proof';
import { InvoiceEditor } from './invoice-editor';

interface InvoiceConfirmation {
  action: 'cancel' | 'delete';
  invoiceId: string;
  number: string;
  revision: number;
  reason: string;
}

@Component({
  selector:'app-invoices',
  imports:[FormsModule,RouterLink,InvoiceReceiptProof,InvoiceEditor],
  styleUrls:['./invoices.css', './invoice-confirmation.css'],
  template:`
<div class="invoice-workspace">
<header class="page-heading no-print">
  <div><p class="eyebrow">{{i.text('SALES & BILLING','المبيعات والفوترة')}}</p><h1>{{invoice()?invoice().number:detailId()?i.text('Invoice','الفاتورة'):i.text('Invoices','الفواتير')}}</h1><p class="muted">{{detailId()?i.text('A clear record of every detail.','سجل واضح لجميع التفاصيل.'):i.text('Your sales, organised. Every invoice in one place.','مبيعاتك منظمة. جميع الفواتير في مكان واحد.')}}</p></div>
  <div class="invoice-heading-actions">
    @if(invoice()){
      @if(invoice().editable&&!editing()){<button type="button" class="ghost" [disabled]="loading()||busy()||correctionLocked()||!!deletePending()" (click)="startEdit()">{{i.text('Edit invoice','تعديل الفاتورة')}}</button>}
      <button class="primary invoice-print" [disabled]="loading()||cashPhotoLoading()||correctionLocked()||editing()||!!deletePending()" (click)="print()"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 8V3h10v5M7 17H4V9h16v8h-3M7 14h10v7H7zM17 11h.01"/></svg>{{i.text('Print / Save as PDF','طباعة / حفظ PDF')}}</button>
    }
    @else if(!detailId()){<a class="invoice-new-sale" routerLink="/pos"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>{{i.text('New sale','بيع جديد')}}</a>}
  </div>
</header>
@if(error()){<div class="report-error no-print" role="alert">{{error()}}</div>}
@if(editNotice()){<div class="success-message no-print" role="status">{{editNotice()}}</div>}
@if(correctionNotice()){<div class="success-message unpaid-correction-result no-print" role="status">{{correctionNotice()}}</div>}
@if(loading()){<p class="invoice-loading no-print" role="status"><span aria-hidden="true"></span>{{i.text('Loading invoices…','جار تحميل الفواتير…')}}</p>}

@if(invoice();as inv){
  @if(editing()){<app-invoice-editor [invoice]="inv" (saved)="finishEdit($event)" (closed)="finishEdit()" />}
  <div class="invoice-detail-toolbar no-print">
    <a class="report-back" routerLink="/invoices"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 3h14v18H5zM9 8h6M9 12h6M9 16h4"/></svg>{{i.text('All invoices','كل الفواتير')}}</a>
    <span class="invoice-saved"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12 4 4L19 6"/></svg>{{i.text('Saved invoice','فاتورة محفوظة')}}</span>
  </div>
  @if(inv.customer_id){<div class="invoice-account-actions no-print"><a routerLink="/statements" [queryParams]="{customer_id:inv.customer_id}">{{i.text('View company SOA','عرض كشف حساب الشركة')}}</a>@if(inv.status!=='cancelled'&&inv.inventory_tracked===false){<a routerLink="/returns" [queryParams]="{customer_id:inv.customer_id,invoice_id:inv.id}">{{i.text('Record goods return','تسجيل مرتجع بضاعة')}}</a>}</div>}
  <article class="invoice-paper">
    <div class="invoice-brand">
      <div class="invoice-identity"><img class="invoice-logo" src="/branding/anncy-logo.jpg" width="112" height="112" alt="ANNCY Flower Boutique"><div><h2>ANNCY FLOWERS</h2><p>أنسي للزهور · {{i.text('Kuwait','الكويت')}}</p></div></div>
      <div class="invoice-reference">
        @if(inv.invoice_header_reference){<p class="invoice-header-reference invoice-document-label">{{i.text('Customer reference','مرجع العميل')}} <strong><bdi>{{inv.invoice_header_reference}}</bdi></strong></p>}
        <p class="invoice-document-label">{{i.text('SALES INVOICE','فاتورة مبيعات')}}</p><h3><bdi>{{inv.number}}</bdi></h3><time [attr.datetime]="inv.created_at">{{i.date(inv.created_at)}}</time>
      </div>
    </div>
    <div class="invoice-meta">
      <div class="invoice-bill-to"><small>{{i.text('Billed to','فاتورة إلى')}}</small><b><bdi>{{customerName(inv)}}</bdi></b>
        @if(inv.cash_sell && inv.customer_contact_number){<small>{{i.text('Contact number','رقم التواصل')}} <bdi dir="ltr">{{inv.customer_contact_number}}</bdi></small>}
        @if(inv.cash_sell && inv.customer_address){<small>{{i.text('Address','العنوان')}} <bdi style="white-space:pre-line;overflow-wrap:anywhere">{{inv.customer_address}}</bdi></small>}
      </div>
      <div><small>{{i.text('Company','الشركة')}}</small><b>Anncy Flowers</b></div>
      @if(inv.branch_name_en||inv.branch_name_ar){<div class="invoice-branch"><small>{{i.text('Branch','الفرع')}}</small><b dir="auto">{{i.lang()==='ar'?(inv.branch_name_ar||inv.branch_name_en):(inv.branch_name_en||inv.branch_name_ar)}}</b></div>}
      <div><small>{{i.text('Payment status','حالة الدفع')}}</small><b>{{payment(inv.payment_method)}}</b></div>
      <div><small>{{i.text('Invoice status','حالة الفاتورة')}}</small><span class="invoice-status" [class.is-cancelled]="inv.status==='cancelled'"><span aria-hidden="true"></span>{{inv.status==='cancelled'?i.text('Cancelled','ملغاة'):i.text('Issued','صادرة')}}</span></div>
    </div>
    @if(inv.cash_sell){
      <div class="table-scroll"><table class="invoice-line-table cash-invoice-lines"><colgroup><col><col class="cash-amount-column"></colgroup><thead><tr><th>{{i.text('Description','الوصف')}}</th><th>{{i.text('Amount','المبلغ')}}</th></tr></thead><tbody>
        @for(line of inv.lines;track line.product_id){<tr><td><div class="cash-line-description" dir="auto">{{i.name(line)}}</div></td><td><bdi>{{i.amount(line.total_fils)}}</bdi></td></tr>}
      </tbody></table></div>
      @if(cashPhotoUrl();as url){
        <img [src]="url" [alt]="i.text('Product photo','صورة المنتج')" style="display:block;max-width:min(160px,100%);max-height:128px;margin-block-start:12px;break-inside:avoid" (load)="finishCashPhoto(url,true)" (error)="finishCashPhoto(url,false)">
      }
      @if(cashPhotoLoading()){<small class="block muted no-print" role="status">{{i.text('Loading product photo…','جار تحميل صورة المنتج…')}}</small>}
      @if(cashPhotoError()){
        <div class="no-print"><small class="block" role="status">{{cashPhotoError()}}</small><button type="button" class="ghost" (click)="loadCashPhoto()">{{i.text('Retry photo','إعادة تحميل الصورة')}}</button></div>
      }
    }@else{
      <div class="table-scroll"><table class="invoice-line-table"><thead><tr><th>{{i.text('Product','المنتج')}}</th><th>{{i.text('Quantity','الكمية')}}</th><th>{{i.text('Unit price','سعر الوحدة')}}</th><th>{{i.text('Discount','الخصم')}}</th><th>{{i.text('Total','الإجمالي')}}</th></tr></thead><tbody>@for(line of inv.lines;track line.product_id){<tr><td><b>{{i.name(line)}}</b><small class="block"><bdi>{{line.barcode}}</bdi></small></td><td><bdi>{{qty(line.qty_milli)}}</bdi></td><td><bdi>{{i.amount(line.unit_price_fils)}}</bdi></td><td><bdi>{{i.amount(line.discount_fils)}}</bdi></td><td><bdi>{{i.amount(line.total_fils)}}</bdi></td></tr>}</tbody></table></div>
    }
    <div class="invoice-bottom">
      <div class="invoice-order-notes">
        @if(inv.po_number){<div><small>{{i.text('P.O. number','رقم أمر الشراء')}}</small><bdi>{{inv.po_number}}</bdi></div>}
        @if(inv.external_ref){<div><small>{{i.text('Order reference','مرجع الطلب')}}</small><bdi>{{inv.external_ref}}</bdi></div>}
        @if(inv.state?.payment_correction;as correction){<div class="invoice-payment-audit"><small>{{i.text('Payment corrected','تم تصحيح حالة الدفع')}} · {{i.date(correction.created_at)}}</small><b>{{i.text('Marked unpaid / payment pending','غير مدفوع / بانتظار الدفع')}}</b><p>{{correction.reason}}</p></div>}
        <p>{{i.text('Thank you for choosing Anncy Flowers.','شكراً لاختياركم أنسي للزهور.')}}</p>
      </div>
      <div class="invoice-totals">
        <div class="row"><span>{{i.text('Subtotal','المجموع الفرعي')}}</span><bdi>{{i.amount(inv.subtotal_fils)}}</bdi></div>
        <div class="row"><span>{{i.text('Discount','الخصم')}} (<bdi>{{discountPercentage(inv)}}</bdi>)</span><bdi>{{i.amount(inv.discount_fils)}}</bdi></div>
        <div class="row total"><span>{{inv.payment_method==='on_account'?i.text('Invoice total · unpaid','إجمالي الفاتورة · غير مدفوع'):i.text('Total paid','الإجمالي المدفوع')}}</span><bdi>{{i.amount(inv.total_fils)}}</bdi></div>
        @if(inv.state?.refund_fils){<div class="row"><span>{{inv.inventory_tracked===false||inv.payment_method==='on_account'?i.text('Return credits','أرصدة المرتجعات'):i.text('Refunded','المبلغ المسترد')}}</span><bdi>{{i.amount(inv.state.refund_fils)}}</bdi></div>}
      </div>
    </div>
    <footer class="invoice-footer"><span>ANNCY FLOWERS</span><small>{{i.text('Kuwait · All amounts in Kuwaiti dinars','الكويت · جميع المبالغ بالدينار الكويتي')}}</small></footer>
  </article>
  @if(!editing()){
  <app-invoice-receipt-proof [invoiceId]="inv.id" [proof]="inv.receipt_proof||null" />
  @if((canMarkUnpaid()||correctionPending())&&!deletePending()){<section class="report-panel unpaid-correction-panel no-print"><h2>{{i.text('Payment not received?','لم تُستلم الدفعة؟')}}</h2><p class="muted">{{i.text('This invoice was recorded as paid at checkout. If no payment was received, mark it unpaid to restore the amount due in Company SOA.','سُجلت هذه الفاتورة مدفوعة عند البيع. إذا لم تُستلم الدفعة، سجّلها غير مدفوعة لإعادة المبلغ المستحق إلى كشف حساب الشركة.')}}</p><form #unpaidForm="ngForm" (ngSubmit)="(unpaidForm.valid||correctionPending())&&markUnpaid()"><div class="scope-bar"><label>{{i.text('Correction reason','سبب التصحيح')}}<input name="unpaid-correction-reason" [(ngModel)]="correctionReason" minlength="3" maxlength="500" [disabled]="correctionLocked()||busy()||loading()" [placeholder]="i.text('Explain why the checkout payment was entered incorrectly','وضّح سبب تسجيل الدفعة بالخطأ')" required></label><button type="submit" class="primary" [disabled]="correctionSaving()||busy()||loading()||(!correctionPending()&&unpaidForm.invalid)">{{correctionSaving()?i.text('Saving correction…','جار حفظ التصحيح…'):correctionPending()?i.text('Retry unpaid correction','إعادة محاولة تصحيح عدم الدفع'):i.text('Mark as unpaid','تسجيل كغير مدفوع')}}</button></div></form><p class="muted">{{correctionPending()?i.text('The result is unconfirmed. Retry these original details to avoid a duplicate correction.','النتيجة غير مؤكدة. أعد المحاولة بالبيانات الأصلية لتجنب تكرار التصحيح.'):i.text('An audited correction will reverse the recorded checkout payment. Record the actual payment in Company SOA when it is received.','سيعكس تصحيح موثق دفعة البيع المسجلة. سجّل الدفعة الفعلية في كشف حساب الشركة عند استلامها.')}}</p></section>}
  @if(inv.status!=='cancelled'&&!deletePending()){<details class="invoice-cancel-panel no-print"><summary>{{i.text('Cancel this invoice','إلغاء هذه الفاتورة')}}</summary><div class="invoice-cancel-body"><div><h2>{{i.text('Cancel issued invoice','إلغاء الفاتورة الصادرة')}}</h2><p class="muted">{{i.text('The invoice number stays reserved. Any outstanding amount is reversed.','يبقى رقم الفاتورة محجوزاً ويُعكس أي مبلغ مستحق.')}}</p></div><label>{{i.text('Cancellation reason','سبب الإلغاء')}}<input name="invoice-cancellation-reason" [(ngModel)]="reason" minlength="3" maxlength="500" [disabled]="busy()||correctionLocked()"></label><button type="button" class="danger" [disabled]="busy()||correctionLocked()||reason.trim().length<3" (click)="openConfirmation(invoiceConfirmation,'cancel')">{{i.text('Cancel invoice','إلغاء الفاتورة')}}</button></div></details>}
  @if(inv.deletable){
    <details class="invoice-cancel-panel no-print">
      <summary>{{i.text('Delete this invoice','حذف هذه الفاتورة')}}</summary>
      <form class="invoice-cancel-body" (ngSubmit)="openConfirmation(invoiceConfirmation,'delete')">
        <div>
          <h2>{{i.text('Delete invoice','حذف الفاتورة')}} <bdi>{{inv.number}}</bdi></h2>
          <p class="muted">{{i.text('The invoice is removed from the journal and its accounting history is kept. The next number follows the highest invoice left in this series.','تُزال الفاتورة من السجل مع الاحتفاظ بسجلها المحاسبي. يتبع الرقم التالي أعلى رقم فاتورة متبقٍ في هذه السلسلة.')}}</p>
          @if(inv.status!=='cancelled'&&inv.payment_method!=='on_account'){
            <p class="muted">{{i.text('Deleting also records a reversal of the checkout payment.','يؤدي الحذف أيضاً إلى تسجيل عكس الدفعة المحصّلة عند البيع.')}}</p>
          }
        </div>
        <label>{{i.text('Reason for deletion','سبب الحذف')}}<input name="invoice-delete-reason" [(ngModel)]="deleteReason" minlength="3" maxlength="500" [disabled]="busy()||correctionLocked()||!!deletePending()" required></label>
        <button type="submit" class="danger" [disabled]="busy()||correctionLocked()||loading()||(!deletePending()&&deleteReason.trim().length<3)">
          {{busy()?i.text('Deleting…','جار الحذف…'):deletePending()?i.text('Retry deletion','إعادة محاولة الحذف'):i.text('Delete invoice','حذف الفاتورة')}}
        </button>
      </form>
    </details>
  }
  }
<dialog #invoiceConfirmation class="invoice-confirmation no-print" aria-labelledby="invoice-confirmation-title" aria-describedby="invoice-confirmation-description" (close)="onConfirmationClosed(invoiceConfirmation)">
  @let confirmation = invoiceAction();
  @let deleting = confirmation?.action === 'delete';
  <h2 id="invoice-confirmation-title">{{deleting ? i.text('Delete invoice','حذف الفاتورة') : i.text('Cancel invoice','إلغاء الفاتورة')}} <bdi>{{confirmation?.number}}</bdi>{{i.text('?','؟')}}</h2>
  <p id="invoice-confirmation-description">{{deleting
    ? i.text('The invoice will be removed from the journal and its accounting history will be kept. The next number follows the highest invoice left in this series.','ستُزال الفاتورة من السجل مع الاحتفاظ بسجلها المحاسبي. يتبع الرقم التالي أعلى رقم فاتورة متبقٍ في هذه السلسلة.')
    : i.text('The invoice will be marked cancelled. Its number stays reserved and any outstanding amount is reversed.','ستُسجّل الفاتورة كملغاة، وسيبقى رقمها محجوزاً ويُعكس أي مبلغ مستحق.')}}</p>
  <div class="invoice-confirmation-actions">
    <button type="button" class="ghost" autofocus (click)="invoiceConfirmation.close('keep')">{{i.text('Keep invoice','الإبقاء على الفاتورة')}}</button>
    <button type="button" class="danger" (click)="invoiceConfirmation.close('confirm')">{{deleting ? i.text('Delete invoice','حذف الفاتورة') : i.text('Cancel invoice','إلغاء الفاتورة')}}</button>
  </div>
</dialog>
} @else if(detailId()) {
  @if(!loading()){<section class="report-panel invoice-unavailable no-print"><div class="invoice-empty-symbol"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 3h9l4 4v14H6zM14 3v5h5M12 11v4M12 18h.01"/></svg></div><h2>{{i.text('This invoice could not be opened','تعذر فتح هذه الفاتورة')}}</h2><p class="muted">{{i.text('Check the connection or invoice reference, then try again.','تحقق من الاتصال أو مرجع الفاتورة، ثم أعد المحاولة.')}}</p><div class="invoice-empty-actions"><button class="primary" (click)="load()">{{i.text('Try again','إعادة المحاولة')}}</button><a routerLink="/invoices">{{i.text('Browse issued invoices','تصفح الفواتير الصادرة')}}</a></div></section>}
} @else {
  <div class="invoice-overview no-print">
    <div class="invoice-metric"><span class="invoice-metric-icon"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 3h9l4 4v14H6zM14 3v5h5M9 12h7M9 16h5"/></svg></span><div><span>{{i.text('Issued invoices','الفواتير الصادرة')}}</span><strong>{{summary().issued}}</strong></div></div>
    <div class="invoice-metric"><span class="invoice-metric-icon"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6h18v13H3zM3 10h18M7 15h3M17 6V3H6v3"/></svg></span><div><span>{{i.text('Invoiced amount','قيمة الفواتير')}}</span><strong><bdi>{{i.amount(summary().total)}}</bdi></strong></div></div>
    <div class="invoice-metric"><span class="invoice-metric-icon is-amber"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM12 7v5l3 2"/></svg></span><div><span>{{i.text('Invoiced on account','فواتير على الحساب')}}</span><strong><bdi>{{i.amount(summary().onAccount)}}</bdi></strong></div></div>
  </div>
  <p class="invoice-overview-note no-print">{{i.text('Figures reflect loaded invoices for the selected dates and exclude cancelled invoices.','تعكس الأرقام الفواتير المحمّلة للتواريخ المحددة ولا تشمل الفواتير الملغاة.')}}</p>
  <section class="invoice-journal report-panel" [attr.aria-busy]="loading()">
    <div class="invoice-panel-heading"><div><h2>{{i.text('Invoice journal','سجل الفواتير')}}</h2><p>{{i.text('Browse, search and open your sales records.','تصفح سجلات المبيعات وابحث فيها وافتحها.')}}</p></div><span class="invoice-record-count">{{rows().length}} {{i.text('loaded','محمّلة')}}</span></div>
    <div class="invoice-filter-bar no-print">
      <form class="invoice-date-filters" #dateFilters="ngForm" (ngSubmit)="dateFilters.valid&&load()"><label>{{i.text('From','من')}}<input name="invoice-start" type="date" [(ngModel)]="start" [max]="end" required [disabled]="loading()"></label><label>{{i.text('To','إلى')}}<input name="invoice-end" type="date" [(ngModel)]="end" [min]="start" required [disabled]="loading()"></label><button class="invoice-filter-submit" [disabled]="loading()||dateFilters.invalid"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5h16M7 12h10M10 19h4"/></svg>{{i.text('Show invoices','عرض الفواتير')}}</button></form>
      <label class="journal-search">{{i.text('Search loaded invoices','البحث في الفواتير المحملة')}}<span class="invoice-search-input"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 20l-5-5M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0Z"/></svg><input name="invoice-search" type="search" [ngModel]="query()" (ngModelChange)="query.set($event)" [placeholder]="i.text('Invoice number or customer','رقم الفاتورة أو العميل')" maxlength="120"></span></label>
    </div>
    @if(rangeChanged()){<p class="journal-range-note no-print" role="status">{{i.text('Date filters changed. Select Show invoices to apply them.','تغيّرت تواريخ التصفية. اضغط عرض الفواتير لتطبيقها.')}}</p>}
    @if(appliedRange();as range){<div class="journal-summary"><span>{{i.text('Newest first','الأحدث أولاً')}}</span><bdi>{{range.start}} — {{range.end}}</bdi></div>}
    <div class="table-scroll"><table class="invoice-journal-table mobile-records"><thead><tr><th>{{i.text('Invoice','الفاتورة')}}</th><th>{{i.text('Customer','العميل')}}</th><th>{{i.text('Payment method','طريقة الدفع')}}</th><th class="invoice-amount-column">{{i.text('Total','الإجمالي')}}</th><th>{{i.text('Status','الحالة')}}</th><th><span class="sr-only">{{i.text('Open invoice','فتح الفاتورة')}}</span></th></tr></thead><tbody>
    @for(row of filtered();track row.id){<tr><td [attr.data-label]="i.text('Invoice','الفاتورة')"><a class="invoice-number" [routerLink]="['/invoices',row.id]"><bdi>{{row.number}}</bdi></a><small class="block invoice-row-date">{{i.date(row.created_at)}}</small></td><td class="record-party" [attr.data-label]="i.text('Customer','العميل')"><div class="invoice-customer"><span class="invoice-customer-avatar" aria-hidden="true">{{customerInitials(row)}}</span><span>{{customerName(row)}}</span></div></td><td [attr.data-label]="i.text('Payment','الدفع')"><span class="invoice-payment" [class.is-on-account]="row.payment_method==='on_account'">{{payment(row.payment_method)}}</span></td><td class="invoice-amount-column" [attr.data-label]="i.text('Total','الإجمالي')"><bdi>{{i.amount(row.total_fils)}}</bdi></td><td [attr.data-label]="i.text('Status','الحالة')"><span class="invoice-status" [class.is-cancelled]="row.status==='cancelled'"><span aria-hidden="true"></span>{{row.status==='cancelled'?i.text('Cancelled','ملغاة'):i.text('Issued','صادرة')}}</span></td><td class="record-actions"><a class="invoice-open" [routerLink]="['/invoices',row.id]" [attr.aria-label]="i.text('Open invoice ','فتح الفاتورة ')+row.number"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 3H5v18h14V8M14 3v5h5M9 12h6M9 16h6"/></svg><span class="record-action-label">{{i.text('View invoice','عرض الفاتورة')}}</span></a></td></tr>}
    @empty{<tr><td colspan="6"><div class="invoice-empty-state"><div class="invoice-empty-symbol"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 3h9l4 4v14H6zM14 3v5h5M9 12h7M9 16h4"/></svg></div><h3>{{loading()?i.text('Loading invoices…','جار تحميل الفواتير…'):!hasLoaded()?i.text('Invoices are unavailable','الفواتير غير متاحة'):rows().length?i.text('No matching invoices','لا توجد فواتير مطابقة'):i.text('No invoices in this period','لا توجد فواتير في هذه الفترة')}}</h3><p>{{loading()?i.text('Your sales records will appear here.','ستظهر سجلات المبيعات هنا.'):!hasLoaded()?i.text('Select Show invoices to try loading your records again.','اضغط عرض الفواتير لمحاولة تحميل سجلاتك مجدداً.'):rows().length?i.text('Try another invoice number or customer name.','جرّب رقم فاتورة أو اسم عميل آخر.'):i.text('Choose a wider date range or create your next sale.','اختر فترة زمنية أوسع أو سجّل عملية البيع التالية.')}}</p>@if(hasLoaded()&&!rows().length){<a class="invoice-empty-sale" routerLink="/pos">{{i.text('Create a sale','إنشاء عملية بيع')}}</a>}</div></td></tr>}
    </tbody></table></div>
    @if(cursor()){<div class="invoice-pagination no-print"><span>{{i.text('Showing loaded invoices','عرض الفواتير المحمّلة')}} · {{rows().length}}</span><button class="ghost" [disabled]="loading()" (click)="load(true)">{{i.text('Load older invoices','تحميل فواتير أقدم')}}</button></div>}
  </section>
}
</div>
`
})
export class Invoices {
  i=inject(I18n);api=inject(Api);route=inject(ActivatedRoute);invoice=signal<any>(null);rows=signal<any[]>([]);cursor=signal<string|null>(null);error=signal('');loading=signal(false);busy=signal(false);reason='';start=businessDate().slice(0,7)+'-01';end=businessDate();qty=formatQuantity;
  readonly detailId=signal<string|null>(null);readonly query=signal('');readonly hasLoaded=signal(false);readonly appliedRange=signal<{start:string;end:string}|null>(null);
  readonly correctionSaving=signal(false);readonly correctionNotice=signal('');
  readonly editing = signal(false);
  readonly editNotice = signal('');
  readonly cashPhotoUrl = signal('');
  readonly cashPhotoLoading = signal(false);
  readonly cashPhotoError = signal('');
  private cashPhotoRequest = 0;
  readonly invoiceAction = signal<InvoiceConfirmation | null>(null);
  private readonly router = inject(Router);
  private readonly changeDetector = inject(ChangeDetectorRef);
  readonly deletePending = signal<{ invoiceId: string; key: string; body: { expected_revision: number; reason: string } } | null>(null);
  deleteReason = '';
  readonly correctionPending=signal<{invoiceId:string;key:string;body:{reason:string;expected_total_fils:number}}|null>(null);
  readonly correctionLocked=computed(()=>this.correctionSaving()||!!this.correctionPending());
  correctionReason='';
  readonly summary = computed(() => {
    const issued = this.rows().filter(row => row.status !== 'cancelled');
    return {
      issued: issued.length,
      total: issued.reduce((sum, row) => sum + row.total_fils, 0),
      onAccount: issued.filter(row => row.payment_method === 'on_account').reduce((sum, row) => sum + row.total_fils, 0),
    };
  });
  customerName(row:any){const name=this.i.lang()==='ar'?(row.customer_name_ar||row.customer_name_en||row.channel_name_ar||row.channel_name_en):(row.customer_name_en||row.channel_name_en);return name||this.i.text('Walk-in customer','عميل نقدي');}
  customerInitials(row:any){return this.customerName(row).trim().split(/\s+/).slice(0,2).map((word:string)=>word[0]).join('').toUpperCase();}
  discountPercentage(invoice: { subtotal_fils: number; discount_fils?: number; discount_type?: string; discount_bps?: number }) {
    const effectiveRate = invoice.subtotal_fils > 0 ? (invoice.discount_fils ?? 0) / invoice.subtotal_fils : 0;
    const rate = invoice.discount_type === 'percent' && invoice.discount_bps != null
      ? invoice.discount_bps / 10_000
      : effectiveRate;
    return new Intl.NumberFormat(this.i.lang(), { style: 'percent', maximumFractionDigits: 2 }).format(rate);
  }
  private cancelKey=crypto.randomUUID();private request=0;private activeDetail:string|null=null;
  constructor(){
    const deletedNumber = this.router.currentNavigation()?.extras.state?.['deletedInvoiceNumber'];
    if (typeof deletedNumber === 'string') this.editNotice.set(this.i.text(`Invoice ${deletedNumber} deleted.`, `تم حذف الفاتورة ${deletedNumber}.`));
    this.route.paramMap.subscribe(()=>void this.load());
  }
  payment(value:string){return value==='on_account'?this.i.text('Unpaid / payment pending','غير مدفوع / بانتظار الدفع'):value==='cash'?this.i.text('Cash · received','نقداً · مستلم'):value==='cheque'?this.i.text('Cheque · received','شيك · مستلم'):value==='bank_transfer'?this.i.text('Bank transfer · received','تحويل بنكي · مستلم'):this.i.text('Not recorded','غير مسجل');}
  print(){if(this.invoice()&&!this.loading()&&!this.cashPhotoLoading()&&!this.correctionLocked()&&!this.editing()&&!this.deletePending())window.print();}

  async loadCashPhoto(){
    const invoice=this.invoice();
    if(!invoice?.cash_sell_photo_file_id||this.cashPhotoLoading())return;
    const request=++this.cashPhotoRequest;
    this.cashPhotoLoading.set(true);
    this.cashPhotoError.set('');
    try{
      const photo=await firstValueFrom(this.api.get<{download_url:string}>(
        `invoices/${encodeURIComponent(invoice.id)}/cash-sell-photo/download-url`,
      ).pipe(timeout(20000)));
      if(request!==this.cashPhotoRequest)return;
      this.cashPhotoUrl.set(photo.download_url);
      setTimeout(()=>{
        if(request===this.cashPhotoRequest&&this.cashPhotoLoading())this.finishCashPhoto(photo.download_url,false);
      },20000);
    }catch(error){
      if(request!==this.cashPhotoRequest)return;
      this.cashPhotoLoading.set(false);
      this.cashPhotoError.set(apiError(error,this.i.text('Could not load the product photo.','تعذر تحميل صورة المنتج.')));
    }
  }

  finishCashPhoto(url:string,loaded:boolean){
    if(url!==this.cashPhotoUrl())return;
    this.cashPhotoLoading.set(false);
    if(!loaded){
      this.cashPhotoUrl.set('');
      this.cashPhotoError.set(this.i.text('Could not load the product photo.','تعذر تحميل صورة المنتج.'));
    }
  }
  startEdit() {
    if (!this.invoice()?.editable || this.loading() || this.busy() || this.correctionLocked() || this.deletePending()) return;
    this.error.set('');
    this.editNotice.set('');
    this.correctionNotice.set('');
    this.editing.set(true);
  }
  async finishEdit(number?: string) {
    this.editing.set(false);
    if (number) this.editNotice.set(this.i.text(`Invoice ${number} updated.`, `تم تحديث الفاتورة ${number}.`));
    await this.load();
  }
  canMarkUnpaid(){const invoice=this.invoice();return !!invoice&&invoice.inventory_tracked===false&&!!invoice.customer_id&&invoice.status!=='cancelled'&&!invoice.state?.payment_correction&&['cash','bank_transfer','cheque'].includes(invoice.payment_method);}
  rangeChanged(){const range=this.appliedRange();return !!range&&(range.start!==this.start||range.end!==this.end);}
  filtered(){const query=this.query().trim().toLowerCase();return this.rows().filter(row=>!query||[row.number,row.customer_name_en,row.customer_name_ar,row.channel_name_en,row.channel_name_ar,row.branch_name_en,row.branch_name_ar,row.cash_sell?'Cash Sell بيع نقدي':''].join(' ').toLowerCase().includes(query));}
  async load(more=false){
    if(this.correctionPending())return;
    const id=this.route.snapshot.paramMap.get('id');this.detailId.set(id);
    if(id!==this.activeDetail){this.activeDetail=id;this.cancelKey=crypto.randomUUID();this.reason='';this.correctionReason='';this.correctionNotice.set('');this.editing.set(false);this.editNotice.set('');this.deleteReason='';this.deletePending.set(null);this.invoiceAction.set(null);}
    if(!id&&more&&!this.cursor())return;
    const range=more?this.appliedRange():{start:this.start,end:this.end};
    if(!id&&(!range||!/^\d{4}-\d{2}-\d{2}$/.test(range.start)||!/^\d{4}-\d{2}-\d{2}$/.test(range.end)||range.end<range.start||Date.parse(range.end)-Date.parse(range.start)>366*86400000)){
      this.error.set(this.i.text('Choose a valid date range of at most 366 days.','اختر فترة زمنية صحيحة لا تتجاوز ٣٦٦ يوماً.'));return;
    }
    const request=++this.request;this.error.set('');this.loading.set(true);this.invoice.set(null);
    this.cashPhotoRequest++;
    this.cashPhotoUrl.set('');this.cashPhotoLoading.set(false);this.cashPhotoError.set('');
    if(!id&&!more){this.rows.set([]);this.cursor.set(null);this.hasLoaded.set(false);this.appliedRange.set(null);}
    try{
      if(id){
        const invoice=await firstValueFrom(this.api.get<any>(`invoices/${encodeURIComponent(id)}`));
        if(request!==this.request)return;
        this.invoice.set(invoice);
        if(invoice.cash_sell_photo_file_id)void this.loadCashPhoto();
      }
      else if(range){
        const params=new URLSearchParams({start:range.start,end:range.end,limit:'100',newest_first:'true'});if(more&&this.cursor())params.set('after',this.cursor()!);
        const result=await firstValueFrom(this.api.get<any>(`invoices?${params.toString()}`));if(request!==this.request)return;
        this.rows.set(more?[...this.rows(),...result.items]:result.items);this.cursor.set(result.next_cursor);this.appliedRange.set({...range});this.hasLoaded.set(true);
      }
    }catch(e:any){if(request===this.request)this.error.set(apiError(e,this.i.text('Could not load invoices. Check the API connection and try again.','تعذر تحميل الفواتير. تحقق من اتصال الخادم وأعد المحاولة.')));}
    finally{if(request===this.request)this.loading.set(false);}
  }
  async markUnpaid(){
    if(this.correctionSaving()||this.busy()||this.loading()||this.deletePending())return;
    this.error.set('');this.correctionNotice.set('');
    try{
      if(!this.correctionPending()){
        if(!this.canMarkUnpaid())throw new Error(this.i.text('This invoice cannot be marked unpaid.','لا يمكن تسجيل هذه الفاتورة كغير مدفوعة.'));
        const reason=this.correctionReason.trim();if(reason.length<3)throw new Error(this.i.text('Enter a correction reason of at least three characters.','أدخل سبباً للتصحيح من ثلاثة أحرف على الأقل.'));
        const invoice=this.invoice();this.correctionPending.set({invoiceId:invoice.id,key:crypto.randomUUID(),body:{reason,expected_total_fils:invoice.total_fils}});
      }
      this.correctionSaving.set(true);const original=this.correctionPending()!;
      await firstValueFrom(this.api.post(`invoices/${encodeURIComponent(original.invoiceId)}/mark-unpaid`,original.body,original.key).pipe(timeout(20000)));
      this.correctionPending.set(null);this.correctionReason='';this.correctionNotice.set(this.i.text('Invoice marked as unpaid. The amount is now due in Company SOA.','سُجلت الفاتورة غير مدفوعة. يظهر المبلغ الآن مستحقاً في كشف حساب الشركة.'));
      await this.load();
    }catch(error:any){
      const definitive=error.status>0&&error.status<500&&error.status!==408&&error.status!==429;
      if(definitive)this.correctionPending.set(null);
      const message=apiError(error,this.i.text('Could not confirm the correction. Retry the original unpaid correction.','تعذر تأكيد التصحيح. أعد محاولة التصحيح الأصلي.'));
      if(error.status===409&&!this.correctionPending())await this.load();
      this.error.set(message);
    }finally{this.correctionSaving.set(false);}
  }
  openConfirmation(dialog: HTMLDialogElement, action: InvoiceConfirmation['action']) {
    const invoice = this.invoice();
    if (!invoice || dialog.open || this.invoiceAction() || this.busy() || this.loading() || this.correctionLocked() || this.editing()) return;
    if (action === 'delete' && !invoice.deletable) return;
    if (action === 'cancel' && (invoice.status === 'cancelled' || this.deletePending())) return;
    if (action === 'delete' && this.deletePending()) {
      void this.deleteInvoice();
      return;
    }
    const reason = (action === 'delete' ? this.deleteReason : this.reason).trim();
    if (reason.length < 3 || reason.length > 500) return;
    this.invoiceAction.set({ action, invoiceId: invoice.id, number: invoice.number, revision: invoice.revision ?? 0, reason });
    this.changeDetector.detectChanges();
    dialog.returnValue = '';
    dialog.showModal();
  }

  onConfirmationClosed(dialog: HTMLDialogElement) {
    const confirmation = this.invoiceAction();
    this.invoiceAction.set(null);
    if (dialog.returnValue !== 'confirm' || !confirmation || this.detailId() !== confirmation.invoiceId) return;
    if (confirmation.action === 'cancel') void this.cancelInvoice(confirmation);
    else void this.deleteInvoice(confirmation);
  }

  private async cancelInvoice(confirmation: InvoiceConfirmation) {
    if (this.busy() || this.correctionLocked() || this.deletePending()) return;
    this.busy.set(true);
    this.error.set('');
    try {
      await firstValueFrom(this.api.post(`invoices/${encodeURIComponent(confirmation.invoiceId)}/cancel`,
        { reason: confirmation.reason }, this.cancelKey));
      if (this.detailId() === confirmation.invoiceId) await this.load();
    } catch (error) {
      if (this.detailId() === confirmation.invoiceId) this.error.set(apiError(error, this.i.text('Cancellation failed.','فشل الإلغاء.')));
    } finally {
      this.busy.set(false);
    }
  }

  private async deleteInvoice(confirmation?: InvoiceConfirmation) {
    if (this.busy() || this.loading() || this.correctionLocked() || this.editing()) return;
    const invoice = this.invoice();
    if (!invoice?.deletable) return;
    if (!this.deletePending()) {
      if (!confirmation) return;
      this.deletePending.set({ invoiceId: confirmation.invoiceId, key: crypto.randomUUID(),
        body: { expected_revision: confirmation.revision, reason: confirmation.reason } });
    }
    const request = this.deletePending()!;
    this.busy.set(true);
    this.error.set('');
    try {
      const result = await firstValueFrom(this.api.post<{ number: string }>(
        `invoices/${encodeURIComponent(request.invoiceId)}/delete`, request.body, request.key,
      ).pipe(timeout(20000)));
      if (this.detailId() !== request.invoiceId) return;
      this.deletePending.set(null);
      await this.router.navigate(['/invoices'], { replaceUrl: true, state: { deletedInvoiceNumber: result.number } });
    } catch (error) {
      if (this.detailId() !== request.invoiceId) return;
      const { status = 0 } = error as { status?: number };
      if (status > 0 && status < 500 && status !== 408 && status !== 429) this.deletePending.set(null);
      this.error.set(this.deletePending()
        ? this.i.text('Deletion could not be confirmed. Retry the same request.', 'تعذر تأكيد الحذف. أعد المحاولة بالطلب نفسه.')
        : apiError(error, this.i.text('Could not delete the invoice.', 'تعذر حذف الفاتورة.')));
    } finally {
      this.busy.set(false);
    }
  }
}
