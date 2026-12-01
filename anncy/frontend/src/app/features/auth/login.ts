import { Component, inject, signal } from '@angular/core';
import { Router } from '@angular/router';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { firstValueFrom, timeout } from 'rxjs';
import { I18n } from '../../core/i18n.service';
import { Api } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { environment } from '../../../environments/environment';

@Component({ selector: 'app-login', imports: [ReactiveFormsModule], templateUrl: './login.html', styleUrl: './login.css' })
export class Login {
  readonly i = inject(I18n);
  private readonly api = inject(Api);
  private readonly auth = inject(AuthService);
  private readonly router = inject(Router);
  readonly form = new FormGroup({
    email: new FormControl('', { nonNullable: true, validators: [Validators.required, Validators.email] }),
    password: new FormControl('', { nonNullable: true, validators: [Validators.required] }),
  });
  showPassword = false;
  readonly busy = signal(false);
  readonly error = signal('');
  demo = environment.demo;

  async demoSignIn(): Promise<void> {
    if (this.busy()) return;
    this.error.set('');
    this.busy.set(true);
    try {
      await this.auth.signIn('', '');
      this.auth.setProfile(await firstValueFrom(this.api.me().pipe(timeout(20000))));
      await this.router.navigateByUrl('/');
    } catch {
      this.error.set(this.i.text('Start the local demonstration API first.','شغّل خادم العرض المحلي أولاً.'));
    } finally {
      this.busy.set(false);
    }
  }

  async go(): Promise<void> {
    if (this.busy()) return;
    this.error.set('');
    const emailControl = this.form.controls.email;
    emailControl.setValue(emailControl.value.trim());
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      return;
    }
    this.busy.set(true);
    let authenticated = false;
    try {
      const { email, password } = this.form.getRawValue();
      await this.auth.signIn(email, password);
      authenticated = true;
      const profile = await firstValueFrom(this.api.me().pipe(timeout(20000)));
      this.auth.setProfile(profile);
      await this.router.navigateByUrl('/');
    } catch (error: unknown) {
      const failure = error as { code?: string; error?: { detail?: unknown } } | undefined;
      const detail = failure?.error?.detail;
      if (typeof detail === 'string' && detail.trim()) {
        this.error.set(detail);
      } else if (failure?.code === 'auth/too-many-requests') {
        this.error.set(this.i.text('Too many attempts. Please try again later.','محاولات كثيرة. يرجى المحاولة لاحقًا.'));
      } else if (authenticated || failure?.code === 'auth/network-request-failed') {
        this.error.set(this.i.text('Could not complete sign-in. Please try again.','تعذّر إكمال تسجيل الدخول. يرجى المحاولة مرة أخرى.'));
      } else {
        this.error.set(this.i.text('Unable to sign in. Check your credentials or contact your administrator.','تعذّر تسجيل الدخول. تحقّق من بيانات الدخول أو تواصل مع مسؤول النظام.'));
      }
      if (authenticated) await this.auth.signOut().catch(() => undefined);
    } finally {
      this.busy.set(false);
    }
  }
}
