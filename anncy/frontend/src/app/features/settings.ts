import { Component, inject } from '@angular/core';
import { RouterLink } from '@angular/router';
import { AuthService } from '../core/auth.service';
import { Connection } from '../core/connection.service';
import { I18n } from '../core/i18n.service';

@Component({selector:'app-settings',imports:[RouterLink],template:`
<header class="page-heading"><div><p class="eyebrow">ANNCY FLOWERS / {{i.text('PROFILE & PREFERENCES','الملف الشخصي والتفضيلات')}}</p><h1>{{i.text('Settings','الإعدادات')}}</h1><p class="muted">{{i.text('Your account, language and connection.','حسابك ولغتك والاتصال.')}}</p></div></header>
<section class="report-panel"><div class="section-heading"><div><h2>{{auth.profile()?.name||i.text('Your account','حسابك')}}</h2><p class="muted">{{auth.profile()?.email}}</p></div><button class="ghost" type="button" (click)="i.toggle()">English / العربية</button></div></section>
<section class="report-panel"><div class="section-heading"><h2>{{i.text('Connection','الاتصال')}}</h2><span class="badge" [class.warning]="!connection.online()">{{connection.online()?i.text('Network available','الشبكة متاحة'):i.text('Offline','غير متصل')}}</span></div><p class="muted">{{i.text('Sales and other transactions are saved directly to the server. A transaction is complete only after the server confirms it. An internet connection is required.','تُحفظ المبيعات والعمليات الأخرى مباشرة على الخادم. تكتمل العملية بعد تأكيد الخادم فقط. يلزم الاتصال بالإنترنت.')}}</p><p><a routerLink="/invoices">{{i.text('View invoices','عرض الفواتير')}} →</a></p></section>`})
export class Settings {
  readonly i = inject(I18n);
  readonly auth = inject(AuthService);
  readonly connection = inject(Connection);
}
