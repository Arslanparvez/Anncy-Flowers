import { Injectable, signal, computed } from '@angular/core';
import { DICT } from './translations';
import { fils } from './money';

@Injectable({ providedIn: 'root' })
export class I18n {
  constructor() {
    document.documentElement.lang = this.lang();
    document.documentElement.dir = this.dir();
  }
  lang = signal<'en' | 'ar'>((localStorage.getItem('lang') as any) || 'en');
  dir = computed(() => this.lang() === 'ar' ? 'rtl' : 'ltr');
  t = (k: string) => DICT[this.lang()][k] ?? k;
  name = (o: any) => o?.[`name_${this.lang()}`] || o?.name_en || '';
  toggle() { const l = this.lang() === 'en' ? 'ar' : 'en'; this.lang.set(l); localStorage.setItem('lang', l);
    document.documentElement.lang = l; document.documentElement.dir = this.dir(); }
  money = (n: number) => `${(n ?? 0).toFixed(3)} ${this.t('kwd')}`;
  text = (en: string, ar: string) => this.lang() === 'ar' ? ar : en;
  amount = (value: number) => `${fils(value)} ${this.lang() === 'ar' ? 'د.ك' : 'KWD'}`;
  date = (value: string) => value ? new Date(value).toLocaleString(this.lang(), { timeZone: 'Asia/Kuwait' }) : '';
}
