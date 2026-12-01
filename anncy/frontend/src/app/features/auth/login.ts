import { Component, inject } from '@angular/core';
import { Router } from '@angular/router';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { firstValueFrom } from 'rxjs';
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
  busy = false;
  error = '';
  demo = environment.demo;

  async demoSignIn(): Promise<void> {
    this.busy = true;
    try { await this.auth.signIn('', ''); this.auth.setProfile(await firstValueFrom(this.api.me())); await this.router.navigateByUrl('/'); }
    catch { this.error = this.i.text('Start the local demonstration API first.','شغّل خادم العرض المحلي أولاً.'); }
    finally { this.busy = false; }
  }

  async go(): Promise<void> {
    if (this.form.invalid || this.busy) {
      this.form.markAllAsTouched();
      return;
    }
    this.busy = true;
    this.error = '';
    let authenticated = false;
    try {
      const { email, password } = this.form.getRawValue();
      await this.auth.signIn(email, password);
      authenticated = true;
      const profile = await firstValueFrom(this.api.me());
      this.auth.setProfile(profile);
      await this.router.navigateByUrl('/');
    } catch (error: unknown) {
      if (authenticated) await this.auth.signOut().catch(() => undefined);
      const code = (error as { code?: string; error?: { detail?: string } })?.code;
      const detail = (error as { error?: { detail?: string } })?.error?.detail;
      this.error = detail || (code === 'auth/too-many-requests'
        ? 'Too many attempts. Please try again later.'
        : 'Unable to sign in. Check your credentials or contact your administrator.');
    } finally {
      this.busy = false;
    }
  }
}
