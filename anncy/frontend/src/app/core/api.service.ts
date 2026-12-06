import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable, map, switchMap } from 'rxjs';
import { environment } from '../../environments/environment';

interface UploadAuthorization {
  file_id: string;
  upload_url: string;
  headers: Record<string, string>;
  max_size_bytes: number;
}

@Injectable({ providedIn: 'root' })
export class Api {
  private readonly http = inject(HttpClient);
  private readonly baseUrl = environment.apiBaseUrl.replace(/\/$/, '');

  me() { return this.http.get<any>(`${this.baseUrl}/auth/me`); }
  dashboard(period: 'day' | 'week' | 'month' = 'day', day?: string) {
    const params = new URLSearchParams({ period });
    if (day) params.set('day', day);
    return this.http.get<any>(`${this.baseUrl}/dashboard?${params.toString()}`);
  }
  channelReport(id: string, period: 'day' | 'week' | 'month' = 'day', day?: string) {
    const params = new URLSearchParams({ period });
    if (day) params.set('day', day);
    return this.http.get<any>(`${this.baseUrl}/reports/channels/${encodeURIComponent(id)}?${params.toString()}`);
  }
  channels() { return this.http.get<any[]>(`${this.baseUrl}/channels`); }
  branches(id?: string) {
    const query = id ? `?channel_id=${encodeURIComponent(id)}` : '';
    return this.http.get<any[]>(`${this.baseUrl}/branches${query}`);
  }
  addBranch(body: unknown) { return this.http.post<any>(`${this.baseUrl}/branches`, body); }
  editBranch(id: string, body: unknown) { return this.http.patch<any>(`${this.baseUrl}/branches/${encodeURIComponent(id)}`, body); }
  products(channelId?: string, branchId?: string, includeInactive = false) {
    const params = new URLSearchParams();
    if (channelId) params.set('channel_id', channelId);
    if (branchId) params.set('branch_id', branchId);
    if (includeInactive) params.set('include_inactive', 'true');
    const query = params.size ? `?${params.toString()}` : '';
    return this.http.get<any[]>(`${this.baseUrl}/products${query}`);
  }
  addProduct(body: unknown, key?: string) { return this.http.post<any>(`${this.baseUrl}/products`, body, key ? {headers:{'Idempotency-Key':key}} : {}); }
  editProduct(id: string, body: unknown) { return this.http.patch<any>(`${this.baseUrl}/products/${encodeURIComponent(id)}`, body); }
  productImage(id: string, branchId?: string) {
    const query = branchId ? `?branch_id=${encodeURIComponent(branchId)}` : '';
    return this.http.get<any>(`${this.baseUrl}/products/${encodeURIComponent(id)}/image-url${query}`);
  }
  invoice(body: unknown, key: string) { return this.http.post<any>(`${this.baseUrl}/invoices`, body, { headers: { 'Idempotency-Key': key } }); }
  get<T = any>(path: string) { return this.http.get<T>(`${this.baseUrl}/${path}`); }
  post<T = any>(path: string, body: unknown, key: string = crypto.randomUUID()) {
    return this.http.post<T>(`${this.baseUrl}/${path}`, body, { headers: { 'Idempotency-Key': key } });
  }
  put<T = any>(path: string, body: unknown) { return this.http.put<T>(`${this.baseUrl}/${path}`, body); }
  excel(start: string, end: string) { return this.http.get(`${this.baseUrl}/exports/report.xlsx?start=${start}&end=${end}`, { responseType: 'blob' }); }
  expenseExcel(params: URLSearchParams) {
    return this.http.get(`${this.baseUrl}/exports/expenses.xlsx?${params}`, { responseType: 'blob' });
  }
  statementExcel(customerId: string, start: string, end: string) {
    const params = new URLSearchParams({ customer_id: customerId, start, end });
    return this.http.get(`${this.baseUrl}/exports/statement.xlsx?${params.toString()}`, { responseType: 'blob' });
  }
  statementPdf(customerId: string, start: string, end: string, language: string) {
    const params = new URLSearchParams({ customer_id: customerId, start, end, language });
    return this.http.get(`${this.baseUrl}/exports/statement.pdf?${params.toString()}`, { responseType: 'blob' });
  }
  branchReport(id: string, period: 'day' | 'week' | 'month' = 'day', day?: string) {
    const params = new URLSearchParams({ period });
    if (day) params.set('day', day);
    return this.http.get<any>(`${this.baseUrl}/reports/branches/${encodeURIComponent(id)}?${params.toString()}`);
  }
  upload(file: File, purpose = 'product_image'): Observable<string> {
    return this.http.post<UploadAuthorization>(`${this.baseUrl}/uploads/presign`, {
      file_name: file.name,
      content_type: file.type,
      size_bytes: file.size,
      purpose,
    }).pipe(
      switchMap((authorization) => {
        if (file.size > authorization.max_size_bytes) {
          throw new Error('File exceeds the configured upload limit');
        }
        return this.http.put(authorization.upload_url, file, {
          headers: authorization.headers,
          responseType: 'text',
        }).pipe(
          switchMap(() => this.http.post(`${this.baseUrl}/uploads/${encodeURIComponent(authorization.file_id)}/complete`, {})),
          map(() => authorization.file_id),
        );
      }),
    );
  }
  users() { return this.http.get<any[]>(`${this.baseUrl}/users`); }
  createUser(body: unknown) { return this.http.post<any>(`${this.baseUrl}/users`, body); }
  updateUser(id: string, body: unknown) { return this.http.patch<any>(`${this.baseUrl}/users/${encodeURIComponent(id)}`, body); }
  deactivateUser(id: string) { return this.http.delete<void>(`${this.baseUrl}/users/${encodeURIComponent(id)}`); }
}
