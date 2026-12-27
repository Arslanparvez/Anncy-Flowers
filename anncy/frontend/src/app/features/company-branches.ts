import { ChangeDetectorRef, Component, OnInit, computed, inject, input, output, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { firstValueFrom, timeout } from 'rxjs';
import { Api } from '../core/api.service';
import { AuthService } from '../core/auth.service';
import { I18n } from '../core/i18n.service';
import { apiError } from '../core/api-error';

interface Branch { id: string; name_en: string; name_ar: string; revision?: number; }
interface BranchDraft { branch: Branch | null; name_en: string; name_ar: string; }
interface BranchRequest { path: string; body: object; key: string; }

@Component({selector:'app-company-branches',imports:[FormsModule],templateUrl:'./company-branches.html',
  styleUrls:['./company-branches.css','./invoice-confirmation.css']})
export class CompanyBranches implements OnInit {
  readonly customerId=input.required<string>();
  readonly parentBusy=input(false);
  readonly lockedChange=output<boolean>();
  readonly i=inject(I18n);
  private readonly api=inject(Api);
  private readonly auth=inject(AuthService);
  private readonly changeDetector=inject(ChangeDetectorRef);
  readonly canDelete=computed(()=>['admin','owner','accountant'].includes(this.auth.profile()?.role??''));
  readonly rows=signal<Branch[]>([]);
  readonly branchQuery=signal('');
  readonly matchingBranches=computed(()=>{
    const query=this.branchQuery().trim().toLowerCase();
    return this.rows().filter(branch=>[branch.name_en,branch.name_ar,branch.id].some(value=>value.toLowerCase().includes(query)));
  });
  readonly loading=signal(false);
  readonly loadError=signal('');
  readonly message=signal('');
  readonly error=signal('');
  readonly draft=signal<BranchDraft|null>(null);
  readonly deleteTarget=signal<Branch|null>(null);
  readonly saving=signal(false);
  readonly pending=signal<BranchRequest|null>(null);
  readonly locked=computed(()=>this.saving()||!!this.pending());

  ngOnInit(){void this.load();}

  private path(){return `pos/companies/${encodeURIComponent(this.customerId())}/branches`;}

  async load(){
    if(this.loading()||this.locked())return;
    this.loading.set(true);
    this.loadError.set('');
    try{
      this.rows.set(await firstValueFrom(this.api.get<Branch[]>(this.path()).pipe(timeout(20000))));
    }catch(error){
      this.loadError.set(apiError(error,this.i.text('Could not load branches.','تعذر تحميل الفروع.')));
    }finally{this.loading.set(false);}
  }

  startDraft(branch:Branch|null){
    if(this.parentBusy()||this.locked())return;
    this.error.set('');
    this.message.set('');
    this.draft.set({branch,name_en:branch?.name_en??'',name_ar:branch?.name_ar??''});
  }

  cancelDraft(){
    if(this.locked())return;
    this.draft.set(null);
    this.error.set('');
  }

  async save(){
    const draft=this.draft();
    if(!draft||this.parentBusy()||this.saving())return;
    const name_en=draft.name_en.trim(), name_ar=draft.name_ar.trim();
    if(!name_en&&!name_ar)return;
    const branch=draft.branch;
    const request=this.pending()??{
      path:branch?`${this.path()}/${encodeURIComponent(branch.id)}/edit`:this.path(),
      body:branch?{name_en,name_ar,expected_revision:branch.revision??0}:{name_en,name_ar},
      key:crypto.randomUUID(),
    };
    const saved=await this.submit(request);
    if(!saved)return;
    this.rows.update(rows=>branch?rows.map(row=>row.id===saved.id?saved:row):[...rows,saved]);
    this.draft.set(null);
    this.message.set(branch?this.i.text('Branch updated.','تم تعديل الفرع.'):this.i.text('Branch added.','تمت إضافة الفرع.'));
  }

  openDelete(dialog:HTMLDialogElement,branch:Branch){
    if(!this.canDelete()||this.parentBusy()||this.locked()||this.draft())return;
    this.error.set('');
    this.message.set('');
    this.deleteTarget.set(branch);
    this.changeDetector.detectChanges();
    dialog.showModal();
  }

  async confirmDelete(dialog:HTMLDialogElement){
    const branch=this.deleteTarget();
    if(!branch||!this.canDelete()||this.parentBusy()||this.saving())return;
    const result=await this.submit(this.pending()??{path:`${this.path()}/${encodeURIComponent(branch.id)}/delete`,
      body:{expected_revision:branch.revision??0},key:crypto.randomUUID()});
    if(!result)return;
    this.rows.update(rows=>rows.filter(row=>row.id!==branch.id));
    dialog.close();
    this.message.set(this.i.text('Branch deleted.','تم حذف الفرع.'));
  }

  private async submit(request:BranchRequest){
    this.pending.set(request);
    this.saving.set(true);
    this.lockedChange.emit(true);
    this.error.set('');
    try{
      const result=await firstValueFrom(this.api.post<Branch>(request.path,request.body,request.key).pipe(timeout(20000)));
      this.pending.set(null);
      return result;
    }catch(error){
      const {status=0}=error as {status?:number};
      if(status>0&&status<500&&status!==408&&status!==429)this.pending.set(null);
      this.error.set(apiError(error,this.i.text('Could not confirm the branch change. Retry the same request.','تعذر تأكيد تغيير الفرع. أعد محاولة الطلب نفسه.')));
      return null;
    }finally{
      this.saving.set(false);
      this.lockedChange.emit(this.locked());
    }
  }
}
