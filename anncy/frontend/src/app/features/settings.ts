import { Component, computed, inject, signal } from '@angular/core';
import { AbstractControl, FormControl, FormGroup, ReactiveFormsModule, ValidationErrors, Validators } from '@angular/forms';
import { AuthService } from '../core/auth.service';
import { Connection } from '../core/connection.service';
import { I18n } from '../core/i18n.service';
import { Api } from '../core/api.service';
import { UserManagement } from './user-management';

@Component({
  selector: 'app-settings',
  imports: [ReactiveFormsModule, UserManagement],
  template: `
    <header class="page-heading">
      <div><p class="eyebrow">ANNCY FLOWERS / {{i.text('PROFILE & SECURITY','الملف الشخصي والأمان')}}</p>
      <h1>{{i.text('Settings','الإعدادات')}}</h1>
      <p class="muted">{{i.text('Manage your account password and connection.','أدر كلمة مرور حسابك واتصالك.')}}</p></div>
    </header>

    <section class="report-panel">
      <div class="section-heading"><div><h2>{{auth.profile()?.name || i.text('Your account','حسابك')}}</h2><p class="muted">{{auth.profile()?.email}}</p></div>
      <span class="badge">{{auth.profile()?.role}}</span></div>
    </section>

    <section class="report-panel">
      <div class="section-heading"><h2>{{i.text('Change password','تغيير كلمة المرور')}}</h2></div>
      <form [formGroup]="passwordForm" (ngSubmit)="changePassword()">
        <label>{{i.text('Current password','كلمة المرور الحالية')}}
          <input type="password" autocomplete="current-password" formControlName="currentPassword" required>
        </label>
        <label>{{i.text('New password','كلمة المرور الجديدة')}}
          <input type="password" autocomplete="new-password" formControlName="newPassword" required>
        </label>
        <label>{{i.text('Confirm new password','تأكيد كلمة المرور الجديدة')}}
          <input type="password" autocomplete="new-password" formControlName="confirmPassword" required>
        </label>
        @if(passwordForm.errors?.['mismatch'] && passwordForm.controls.confirmPassword.touched){<p class="login-field-error">{{i.text('Passwords do not match.','كلمتا المرور غير متطابقتين.')}}</p>}
        @if(message()){<p role="status">{{message()}}</p>}
        @if(error()){<p role="alert" class="report-error">{{error()}}</p>}
        <button class="primary" type="submit" [disabled]="busy() || passwordForm.invalid">{{busy() ? i.text('Changing…','جار التغيير…') : i.text('Change password','تغيير كلمة المرور')}}</button>
      </form>
    </section>

    @if(auth.profile()?.role === 'admin' || auth.profile()?.role === 'owner') {<app-user-management/>}

    <section class="report-panel">
      <div class="section-heading"><h2>{{i.text('Connection','الاتصال')}}</h2>
      <span class="badge" [class.warning]="!connection.online()">{{connection.online() ? i.text('Network available','الشبكة متاحة') : i.text('Offline','غير متصل')}}</span></div>
    </section>`,
})
export class Settings {
  readonly i = inject(I18n);
  readonly auth = inject(AuthService);
  readonly connection = inject(Connection);
  readonly api = inject(Api);
  readonly busy = signal(false);
  readonly message = signal('');
  readonly error = signal('');

  readonly passwordForm = new FormGroup({
    currentPassword: new FormControl('', { nonNullable: true, validators: [Validators.required] }),
    newPassword: new FormControl('', { nonNullable: true, validators: [Validators.required, Validators.minLength(12)] }),
    confirmPassword: new FormControl('', { nonNullable: true, validators: [Validators.required] }),
  }, { validators: Settings.passwordMatch });

  static passwordMatch(control: AbstractControl): ValidationErrors | null {
    const form = control as FormGroup;
    return form.get('newPassword')?.value === form.get('confirmPassword')?.value ? null : { mismatch: true };
  }

  async changePassword(): Promise<void> {
    this.passwordForm.markAllAsTouched();
    this.message.set('');
    this.error.set('');
    if (this.passwordForm.invalid || this.busy()) return;
    this.busy.set(true);
    try {
      const { currentPassword, newPassword } = this.passwordForm.getRawValue();
      await this.auth.changePassword(currentPassword, newPassword);
      this.passwordForm.reset();
      this.message.set(this.i.text('Password changed successfully.','تم تغيير كلمة المرور بنجاح.'));
    } catch (error: unknown) {
      const failure = error as { code?: string };
      this.error.set(failure.code === 'auth/wrong-password' || failure.code === 'auth/invalid-credential'
        ? this.i.text('The current password is incorrect.','كلمة المرور الحالية غير صحيحة.')
        : this.i.text('Could not change password. Please try again.','تعذّر تغيير كلمة المرور. يرجى المحاولة مرة أخرى.'));
    } finally {
      this.busy.set(false);
    }
  }
}
