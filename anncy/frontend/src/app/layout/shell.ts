import { Component, computed, inject, signal } from '@angular/core';
import { Router, RouterOutlet, RouterLink, RouterLinkActive } from '@angular/router';
import { firstValueFrom, timeout } from 'rxjs';
import { I18n } from '../core/i18n.service';
import { AuthService } from '../core/auth.service';
import { Api } from '../core/api.service';
import { Connection } from '../core/connection.service';
import { apiError } from '../core/api-error';
import { environment } from '../../environments/environment';

@Component({ selector: 'app-shell', imports: [RouterOutlet, RouterLink, RouterLinkActive], templateUrl: './shell.html' })
export class Shell {
  readonly i = inject(I18n);
  private readonly router = inject(Router);
  readonly auth = inject(AuthService);
  private readonly api = inject(Api);
  readonly connection = inject(Connection);
  readonly ready = computed(() => this.auth.profile() !== null);
  readonly profileError = signal('');
  readonly profileLoading = signal(false);
  demo = environment.demo;
  readonly collapsed = signal(false);
  readonly mobileOpen = signal(false);
  readonly initials = computed(() => (this.auth.profile()?.name||'ANNCY').trim().split(/\s+/).map(word=>word[0]).slice(0,2).join('').toUpperCase());
  readonly navGroups = [
    {en:'Workspace',ar:'مساحة العمل',links:[
      {path:'/pos',en:'POS',ar:'نقطة البيع',icon:'M4 3h16v13H4V3Zm4 17h8m-4-4v4M7 7h4m-4 4h2m5-4h3m-3 4h3'},
      {path:'/companies',en:'Companies',ar:'الشركات',icon:'M4 21V3h12v18M2 21h20M8 7h4m-4 4h4m-4 4h4m8-4v10'},
      {path:'/company-prices',en:'Company prices',ar:'أسعار الشركات',icon:'M20 13 13 20 3 10V3h7l10 10ZM7 7h.01'},
      {path:'/invoices',en:'Invoices',ar:'الفواتير',icon:'M6 3h9l4 4v14H6V3Zm8 0v5h5M9 12h7m-7 4h7'},
      {path:'/statements',en:'Company SOA',ar:'كشف حساب الشركات',icon:'M5 3h14v18H5V3Zm4 5h6m-6 4h6m-6 4h2m3 0h1'},
      {path:'/payments',en:'Payments',ar:'الدفعات',icon:'M3 5h18v14H3V5Zm0 4h18m-6 6h3'},
      {path:'/returns',en:'Goods returns',ar:'مرتجعات البضائع',icon:'M8 4 3 9l5 5M3 9h11a6 6 0 0 1 0 12h-3'},
      {path:'/expenses',en:'Expenses',ar:'المصروفات',icon:'M3 6h17v15H3V6Zm0 0 14-3v3m-3 6h7v5h-7v-5Zm3 2.5h.01'},
    ]},
  ];
  // Full navigation retained for a future rollout.
  /*
  readonly suspendedNavGroups = [
    {en:'Workspace',ar:'مساحة العمل',links:[
      {path:'/',en:'Dashboard',ar:'لوحة المعلومات',icon:'m3 10 9-7 9 7v10h-6v-7H9v7H3V10Z'},
      {path:'/pos',en:'POS checkout',ar:'نقطة البيع',icon:'M4 3h16v13H4V3Zm4 17h8m-4-4v4M7 7h4m-4 4h2m5-4h3m-3 4h3'},
    ]},
    {en:'Sales & accounts',ar:'المبيعات والحسابات',links:[
      {path:'/invoices',en:'Invoices',ar:'الفواتير',icon:'M6 3h9l4 4v14H6V3Zm8 0v5h5M9 12h7m-7 4h7'},
      {path:'/statements',en:'Statement of account',ar:'كشف الحساب',icon:'M5 3h14v18H5V3Zm4 5h6m-6 4h6m-6 4h2m3 0h1'},
      {path:'/operations/returns',en:'Returns',ar:'المرتجعات',icon:'M8 5 3 10l5 5M3 10h11a6 6 0 0 1 0 12M14 22h-3'},
      {path:'/reports',en:'Reports',ar:'التقارير',icon:'M4 3v18h17M8 16v-5m5 5V7m5 9V4'},
    ]},
    {en:'Manage',ar:'الإدارة',links:[
      {path:'/manage/products',en:'Products & pricing',ar:'المنتجات والأسعار',icon:'m12 3 9 5v9l-9 5-9-5V8l9-5Zm0 10 9-5m-9 5L3 8m9 5v9M7.5 5.5l9 5'},
      {path:'/operations/inventory',en:'Inventory & production',ar:'المخزون والإنتاج',icon:'M3 21V9l9-6 9 6v12H3Zm5 0v-9h8v9M8 16h8'},
      {path:'/operations/purchases',en:'Purchases & suppliers',ar:'المشتريات والموردون',icon:'M3 5h3l2 11h11l2-8H7M10 20h.01M18 20h.01'},
      {path:'/operations/expenses',en:'Expenses',ar:'المصروفات',icon:'M3 6h17v15H3V6Zm0 0 14-3v3m-3 6h7v5h-7v-5Zm3 2.5h.01'},
      {path:'/manage/branches',en:'Branches & channels',ar:'الفروع والقنوات',icon:'M12 3v7M5 15v-5h14v5M2 15h6v6H2v-6Zm7-12h6v5H9V3Zm7 12h6v6h-6v-6Z'},
    ]},
  ];
  */
  readonly isAdmin = computed(() => ['admin', 'owner', 'accountant'].includes(this.auth.profile()?.role ?? ''));
  readonly isPricingAuthorized = computed(() => ['admin', 'owner', 'accountant'].includes(this.auth.profile()?.role ?? ''));

  constructor() {
    void this.loadProfile();
  }

  async loadProfile(): Promise<void> {
    if (this.profileLoading()) return;
    this.profileLoading.set(true);
    this.profileError.set('');
    this.auth.setProfile(null);
    try {
      this.auth.setProfile(await firstValueFrom(this.api.me().pipe(timeout(20000))));
    } catch (error: any) {
      this.profileError.set(apiError(error, this.i.text('Profile unavailable. Check the API connection and retry.', 'الملف الشخصي غير متاح. تحقق من الاتصال بالخادم وأعد المحاولة.')));
    } finally {
      this.profileLoading.set(false);
    }
  }

  pageTitle(): string {
    const path=this.router.url;
    if(path.startsWith('/company-prices'))return this.i.text('Company prices','أسعار الشركات');
    return path.startsWith('/companies')?this.i.text('Companies','الشركات'):path.startsWith('/payments')?this.i.text('Payments','الدفعات'):path.startsWith('/invoices')?this.i.text('Invoices','الفواتير'):path.startsWith('/statements')?this.i.text('Company SOA','كشف حساب الشركات'):path.startsWith('/returns')?this.i.text('Goods returns','مرتجعات البضائع'):path.startsWith('/expenses')?this.i.text('Expenses','المصروفات'):this.i.text('Point of sale','نقطة البيع');
  }

  async out(): Promise<void> {
    await this.auth.signOut();
    await this.router.navigateByUrl('/login');
  }
}
