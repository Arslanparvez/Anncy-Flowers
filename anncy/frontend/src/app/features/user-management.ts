import { Component, computed, inject, OnInit, signal } from '@angular/core';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { firstValueFrom } from 'rxjs';
import { Api } from '../core/api.service';
import { AuthService } from '../core/auth.service';
import { I18n } from '../core/i18n.service';

interface AppUser {
  id: string;
  name?: string;
  email?: string;
  identifier?: string;
  role: 'admin' | 'accountant' | 'user';
  active?: boolean;
}

@Component({
  selector: 'app-user-management',
  imports: [ReactiveFormsModule],
  template: `
    <section class="report-panel">
      <div class="section-heading">
        <div><h2>{{i.text('User management','إدارة المستخدمين')}}</h2><p class="muted">{{i.text('Add users and assign their role.','أضف المستخدمين وحدد صلاحياتهم.')}}</p></div>
        <button class="ghost" type="button" [disabled]="loading()" (click)="load()">{{i.text('Refresh','تحديث')}}</button>
      </div>

      <form [formGroup]="form" (ngSubmit)="createUser()" class="user-create-form">
        <label>{{i.text('Name','الاسم')}}<input formControlName="name" autocomplete="name" required></label>
        <label>{{i.text('Username or email','اسم المستخدم أو البريد الإلكتروني')}}<input formControlName="identifier" autocomplete="username" required></label>
        <label>{{i.text('Password','كلمة المرور')}}<input type="password" formControlName="password" autocomplete="new-password" required></label>
        <label>{{i.text('Role','الدور')}}
          <select formControlName="role"><option value="user">USER</option><option value="accountant">ACCOUNTANT</option><option value="admin">ADMIN</option></select>
        </label>
        <button class="primary" type="submit" [disabled]="form.invalid || saving()">{{saving() ? i.text('Adding…','جار الإضافة…') : i.text('Add user','إضافة مستخدم')}}</button>
      </form>

      @if(message()){<p role="status">{{message()}}</p>} @if(error()){<p role="alert" class="report-error">{{error()}}</p>}

      <div class="user-table">
        @for (row of activeUsers(); track row.id) {
          <div class="user-row">
            <div><strong>{{row.name || row.identifier || row.email}}</strong><small>{{row.identifier || row.email}}</small></div>
            <select [value]="row.role" (change)="changeRole(row.id, $any($event.target).value)">
              <option value="user">USER</option><option value="accountant">ACCOUNTANT</option><option value="admin">ADMIN</option>
            </select>
            <button class="ghost" type="button" [disabled]="row.id === auth.profile()?.id || removing()" (click)="openRemove(row)">{{i.text('Remove','إزالة')}}</button>
          </div>
        } @empty { <p class="muted">{{loading() ? i.text('Loading users…','جار تحميل المستخدمين…') : i.text('No active users.','لا يوجد مستخدمون نشطون.')}}</p> }
      </div>

      @if(pendingRemove(); as row) {
        <div class="remove-dialog-backdrop" role="presentation" (click)="cancelRemove()">
          <section class="remove-dialog" role="dialog" aria-modal="true" aria-labelledby="remove-user-title" (click)="$event.stopPropagation()">
            <div class="remove-dialog-icon" aria-hidden="true">!</div>
            <h2 id="remove-user-title">{{i.text('Remove user?','إزالة المستخدم؟')}}</h2>
            <p>{{removeDescription(row)}}</p>
            <div class="remove-dialog-actions">
              <button class="ghost" type="button" [disabled]="removing()" (click)="cancelRemove()">{{i.text('Cancel','إلغاء')}}</button>
              <button class="danger" type="button" [disabled]="removing()" (click)="confirmRemove()">{{removing() ? i.text('Removing…','جار الإزالة…') : i.text('Remove user','إزالة المستخدم')}}</button>
            </div>
          </section>
        </div>
      }
    </section>
  `,
  styles: [`
    .user-create-form{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px;margin:18px 0}
    .user-create-form label{display:grid;gap:7px}.user-create-form button{align-self:end}
    .user-table{display:grid;border-top:1px solid var(--line)}.user-row{display:grid;grid-template-columns:minmax(0,1fr) 150px auto;gap:12px;align-items:center;padding:12px 0;border-bottom:1px solid var(--line)}
    .user-row div{display:grid}.user-row small{color:var(--muted)}
    .remove-dialog-backdrop{position:fixed;inset:0;z-index:1000;display:grid;place-items:center;padding:20px;background:#173d3270;backdrop-filter:blur(3px)}
    .remove-dialog{width:min(430px,100%);padding:28px;border:1px solid var(--line);border-radius:16px;background:#fff;box-shadow:0 24px 70px #10261a40;text-align:center}
    .remove-dialog-icon{display:grid;place-items:center;width:48px;height:48px;margin:0 auto 14px;border-radius:50%;background:#fbeaea;color:#a53232;font-size:24px;font-weight:700}
    .remove-dialog h2{margin:0 0 8px}.remove-dialog p{margin:0;color:var(--muted);line-height:1.6}.remove-dialog-actions{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:22px}.danger{min-height:42px;border:0;border-radius:8px;background:#a53232;color:#fff;font-weight:700}
    @media(max-width:700px){.user-create-form{grid-template-columns:1fr}.user-row{grid-template-columns:1fr}.user-row select,.user-row button{width:100%}}
  `],
})
export class UserManagement implements OnInit {
  readonly i = inject(I18n);
  readonly api = inject(Api);
  readonly auth = inject(AuthService);
  readonly users = signal<AppUser[]>([]);
  readonly activeUsers = computed(() => this.users().filter(row => row.active !== false));
  readonly loading = signal(false);
  readonly saving = signal(false);
  readonly removing = signal(false);
  readonly pendingRemove = signal<AppUser | null>(null);
  readonly message = signal('');
  readonly error = signal('');

  readonly form = new FormGroup({
    name: new FormControl('', { nonNullable: true, validators: [Validators.required, Validators.maxLength(120)] }),
    identifier: new FormControl('', { nonNullable: true, validators: [Validators.required, Validators.minLength(2), Validators.maxLength(120)] }),
    password: new FormControl('', { nonNullable: true, validators: [Validators.required, Validators.minLength(12), Validators.maxLength(128)] }),
    role: new FormControl<'admin' | 'accountant' | 'user'>('user', { nonNullable: true }),
  });

  ngOnInit(): void { void this.load(); }

  async load(): Promise<void> {
    this.loading.set(true); this.error.set('');
    try { this.users.set(await firstValueFrom(this.api.users())); }
    catch { this.error.set(this.i.text('Could not load users.','تعذر تحميل المستخدمين.')); }
    finally { this.loading.set(false); }
  }

  async createUser(): Promise<void> {
    this.form.markAllAsTouched(); this.message.set(''); this.error.set('');
    if (this.form.invalid || this.saving()) return;
    this.saving.set(true);
    try {
      const body = this.form.getRawValue();
      await firstValueFrom(this.api.createUser(body));
      this.message.set(this.i.text('User added successfully.','تمت إضافة المستخدم بنجاح.'));
      this.form.reset({ name: '', identifier: '', password: '', role: 'user' });
      await this.load();
    } catch (error: unknown) {
      const failure = error as { error?: { detail?: string } };
      this.error.set(failure.error?.detail || this.i.text('Could not add user.','تعذرت إضافة المستخدم.'));
    } finally { this.saving.set(false); }
  }

  async changeRole(id: string, role: 'admin' | 'accountant' | 'user'): Promise<void> {
    this.error.set(''); this.message.set('');
    try {
      await firstValueFrom(this.api.updateUser(id, { role }));
      this.users.update(rows => rows.map(row => row.id === id ? { ...row, role } : row));
      this.message.set(this.i.text('User role updated.','تم تحديث دور المستخدم.'));
    } catch { this.error.set(this.i.text('Could not update role.','تعذر تحديث الدور.')); }
  }

  openRemove(row: AppUser): void {
    if (row.id === this.auth.profile()?.id || this.removing()) return;
    this.pendingRemove.set(row);
  }

  cancelRemove(): void {
    this.pendingRemove.set(null);
  }

  async confirmRemove(): Promise<void> {
    const row = this.pendingRemove();
    if (!row) return;
    this.removing.set(true); this.error.set(''); this.message.set('');
    try {
      await firstValueFrom(this.api.deactivateUser(row.id));
      this.users.update(rows => rows.filter(user => user.id !== row.id));
      this.message.set(this.i.text('User removed.','تمت إزالة المستخدم.'));
    } catch { this.error.set(this.i.text('Could not remove user.','تعذرت إزالة المستخدم.')); }
    finally { this.removing.set(false); this.pendingRemove.set(null); }
  }

  removeDescription(row: AppUser): string {
    const name = row.name || row.identifier || row.email || 'this user';
    return this.i.text(
      `This will deactivate ${name}. The user will no longer be able to sign in.`,
      `سيتم تعطيل ${name}. ولن يتمكن المستخدم من تسجيل الدخول بعد ذلك.`,
    );
  }
}
