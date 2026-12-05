import { Component, computed, inject, input, signal } from '@angular/core';
import { firstValueFrom, timeout } from 'rxjs';
import { Api } from '../core/api.service';
import { apiError } from '../core/api-error';
import { I18n } from '../core/i18n.service';

interface ReceiptProof { invoice_id: string; file_id: string; filename: string; created_at: string; }
interface ProofBody { file_id: string; expected_file_id: string | null; }

@Component({
  selector: 'app-invoice-receipt-proof',
  templateUrl: './invoice-receipt-proof.html',
  styleUrl: './invoice-receipt-proof.css',
})
export class InvoiceReceiptProof {
  readonly i = inject(I18n);
  private readonly api = inject(Api);
  readonly invoiceId = input.required<string>();
  readonly proof = input<ReceiptProof | null>(null);
  readonly saved = signal<ReceiptProof | null>(null);
  readonly current = computed(() => this.saved()?.invoice_id === this.invoiceId() ? this.saved() : this.proof());
  readonly uploading = signal(false);
  readonly saving = signal(false);
  readonly error = signal('');
  readonly notice = signal('');
  readonly pending = signal<{ invoiceId: string; key: string; body: ProofBody } | null>(null);
  readonly locked = computed(() => this.uploading() || this.saving() || !!this.pending());
  readonly selectedName = signal('');

  async upload(event: Event): Promise<void> {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    if (!file || this.locked()) return;
    this.error.set(''); this.notice.set('');
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type) || file.size > 10 * 1024 * 1024 || !file.size) {
      input.value = '';
      this.error.set(this.i.text('Choose a JPG, PNG or WebP photo up to 10 MB.', 'اختر صورة JPG أو PNG أو WebP بحجم لا يتجاوز 10 ميجابايت.'));
      return;
    }
    this.uploading.set(true);
    this.selectedName.set(file.name);
    const invoiceId = this.invoiceId();
    const expected = this.current()?.file_id || null;
    try {
      const fileId = await firstValueFrom(this.api.upload(file, 'invoice_receipt_proof').pipe(timeout(60000)));
      this.pending.set({ invoiceId, key: crypto.randomUUID(), body: { file_id: fileId, expected_file_id: expected } });
    } catch (error) {
      const failure=error as {status?:number};
      this.error.set(failure.status===0
        ? this.i.text('Could not reach file storage. Check your connection and try again. If this continues, ask your administrator to check upload access for this website.', 'تعذر الاتصال بخدمة تخزين الملفات. تحقق من الاتصال وحاول مرة أخرى. إذا استمرت المشكلة، اطلب من المسؤول التحقق من صلاحية الرفع لهذا الموقع.')
        : apiError(error, this.i.text('Could not upload the stamped invoice. Please choose the photo again.', 'تعذر رفع الفاتورة المختومة. اختر الصورة مجدداً.')));
    } finally { this.uploading.set(false); input.value = ''; }
    if (this.pending()) await this.saveProof();
  }

  async saveProof(): Promise<void> {
    const original = this.pending();
    if (!original || this.saving() || this.uploading()) return;
    this.saving.set(true); this.error.set('');
    try {
      const result = await firstValueFrom(this.api.post<ReceiptProof>(
        `invoices/${encodeURIComponent(original.invoiceId)}/receipt-proof`, original.body, original.key,
      ).pipe(timeout(20000)));
      this.saved.set(result); this.pending.set(null);
      this.notice.set(this.i.text('Stamped invoice saved as customer receipt proof.', 'تم حفظ الفاتورة المختومة كإثبات استلام العميل.'));
    } catch (error: any) {
      if (error.status > 0 && error.status < 500 && error.status !== 408 && error.status !== 429) this.pending.set(null);
      this.error.set(apiError(error, this.i.text('Could not confirm the proof. Retry saving the original photo.', 'تعذر تأكيد الإثبات. أعد محاولة حفظ الصورة الأصلية.')));
    } finally { this.saving.set(false); }
  }

  async view(): Promise<void> {
    this.error.set('');
    try {
      const result = await firstValueFrom(this.api.get<{ download_url: string }>(
        `invoices/${encodeURIComponent(this.invoiceId())}/receipt-proof/download-url`,
      ).pipe(timeout(20000)));
      const link = document.createElement('a');
      link.href = result.download_url; link.target = '_blank'; link.rel = 'noopener'; link.click();
    } catch (error) { this.error.set(apiError(error, this.i.text('Could not open the stamped invoice.', 'تعذر فتح الفاتورة المختومة.'))); }
  }
}
