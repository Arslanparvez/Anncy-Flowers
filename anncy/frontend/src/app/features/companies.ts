import { Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { firstValueFrom, timeout } from 'rxjs';
import { Api } from '../core/api.service';
import { I18n } from '../core/i18n.service';
import { scaled } from '../core/money';
import { apiError } from '../core/api-error';
import { CompanyBranches } from './company-branches';

interface Product { id: string; name_en: string; name_ar?: string; barcode?: string; sale_price_fils: number; }
interface Company { id: string; name_en: string; name_ar?: string; prefix: string; products: Product[]; }
interface ProductDraft { key: string; name_en: string; name_ar: string; barcode: string; price: number | null; }
interface CompanyBody { name_en?: string; name_ar?: string; prefix?: string; products: {name_en: string; name_ar?: string; barcode?: string; sale_price_fils: number}[]; }

@Component({selector:'app-companies',imports:[FormsModule,RouterLink,CompanyBranches],templateUrl:'./companies.html',styleUrl:'./companies.css'})
export class Companies {
  readonly i=inject(I18n);private readonly api=inject(Api);
  readonly companies=signal<Company[]>([]);readonly selectedId=signal('');readonly query=signal('');
  readonly loading=signal(false);readonly saving=signal(false);readonly error=signal('');readonly listError=signal('');readonly message=signal('');
  readonly pending=signal<{key:string;body:CompanyBody}|null>(null);
  readonly branchLocked=signal(false);
  readonly locked=computed(()=>this.saving()||!!this.pending()||this.branchLocked());
  readonly selected=computed(()=>this.companies().find(c=>c.id===this.selectedId()));
  readonly filtered=computed(()=>{const q=this.query().trim().toLowerCase();return this.companies().filter(c=>!q||`${c.name_en} ${c.name_ar||''} ${c.prefix}`.toLowerCase().includes(q));});
  readonly productCount=computed(()=>this.companies().reduce((sum,c)=>sum+c.products.length,0));
  companyName='';companyArabic='';prefix='';products:ProductDraft[]=[this.blankProduct()];

  constructor(){void this.load();}
  private blankProduct():ProductDraft{return {key:crypto.randomUUID(),name_en:'',name_ar:'',barcode:'',price:null};}
  addProduct(){if(!this.locked()&&this.products.length<40)this.products=[...this.products,this.blankProduct()];}
  removeProduct(key:string){if(!this.locked()&&this.products.length>1)this.products=this.products.filter(p=>p.key!==key);}
  select(id:string){if(!this.locked())this.selectedId.set(id);}
  async load(){
    if(this.loading())return;this.loading.set(true);this.listError.set('');
    try{const result=await firstValueFrom(this.api.get<{customers:Company[]}>('pos/configuration').pipe(timeout(20000)));this.companies.set(result.customers);if(!this.selectedId()||!result.customers.some(c=>c.id===this.selectedId()))this.selectedId.set(result.customers[0]?.id||'');}
    catch(error){this.listError.set(apiError(error,this.i.text('Could not load companies. Please retry.','تعذر تحميل الشركات. أعد المحاولة.')));}
    finally{this.loading.set(false);}
  }
  async save(){
    if(this.saving()||this.branchLocked())return;this.error.set('');this.message.set('');
    try{
      if(!this.pending()){
        if(!this.companyName.trim()&&!this.companyArabic.trim())throw new Error(this.i.text('Enter the company name in English or Arabic.','أدخل اسم الشركة بالإنجليزية أو العربية.'));
        if(!this.products.length||this.products.some(p=>!p.name_en.trim()||p.price===null))throw new Error(this.i.text('Each product needs a name and unit price.','أدخل اسم وسعر كل منتج.'));
        const body:CompanyBody={...(this.companyName.trim()?{name_en:this.companyName.trim()}:{}),...(this.companyArabic.trim()?{name_ar:this.companyArabic.trim()}:{}),...(this.prefix.trim()?{prefix:this.prefix.trim().toUpperCase()}:{}),products:this.products.map(p=>({name_en:p.name_en.trim(),...(p.name_ar.trim()?{name_ar:p.name_ar.trim()}:{}),...(p.barcode.trim()?{barcode:p.barcode.trim()}:{}),sale_price_fils:scaled(p.price!)}))};
        this.pending.set({key:crypto.randomUUID(),body});
      }
      this.saving.set(true);const original=this.pending()!;
      const response=await firstValueFrom(this.api.post<Company|{company:Company}>('pos/companies',original.body,original.key).pipe(timeout(20000)));
      const company='company' in response?response.company:response;
      this.pending.set(null);this.companyName='';this.companyArabic='';this.prefix='';this.products=[this.blankProduct()];
      if(company.id){this.companies.update(rows=>[...rows.filter(c=>c.id!==company.id),company]);this.selectedId.set(company.id);}
      this.message.set(this.i.text('Company created. Its products and prices are ready in POS.','تم إنشاء الشركة. منتجاتها وأسعارها جاهزة في نقطة البيع.'));
      await this.load();
    }catch(error:any){
      const definitive=error.status>0&&error.status<500&&error.status!==408&&error.status!==429;
      if(definitive)this.pending.set(null);
      this.error.set(apiError(error,this.i.text('Could not confirm the new company. Retry the original request.','تعذر تأكيد الشركة الجديدة. أعد محاولة الطلب الأصلي.')));
    }finally{this.saving.set(false);}
  }
}
