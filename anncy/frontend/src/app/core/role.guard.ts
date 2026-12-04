import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { firstValueFrom } from 'rxjs';
import { AuthService } from './auth.service';
import { Api } from './api.service';

export const pricingGuard: CanActivateFn = async () => {
  const auth = inject(AuthService);
  const api = inject(Api);
  const router = inject(Router);
  let role = auth.profile()?.role;
  if (!role) {
    try {
      const profile = await firstValueFrom(api.me());
      auth.setProfile(profile);
      role = profile.role;
    } catch {
      return router.createUrlTree(['/login']);
    }
  }
  return role === 'admin' || role === 'accountant' || role === 'owner'
    ? true
    : router.createUrlTree(['/pos']);
};
