import { inject } from '@angular/core';
import { HttpInterceptorFn } from '@angular/common/http';
import { from, switchMap } from 'rxjs';
import { AuthService } from './auth.service';
import { environment } from '../../environments/environment';

export const authInterceptor: HttpInterceptorFn = (request, next) => {
  const auth = inject(AuthService);
  const apiBase = environment.apiBaseUrl.replace(/\/$/, '');

  // Never forward Firebase ID tokens to R2 or another third-party host.
  if (!request.url.startsWith(`${apiBase}/`) && request.url !== apiBase) return next(request);

  return from(auth.idToken()).pipe(
    switchMap((token) => next(token
      ? request.clone({ setHeaders: { Authorization: `Bearer ${token}` } })
      : request)),
  );
};
