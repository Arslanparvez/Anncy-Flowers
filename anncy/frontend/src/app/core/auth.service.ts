import { Injectable, signal } from '@angular/core';
import {
  Auth,
  User,
  connectAuthEmulator,
  getAuth,
  onAuthStateChanged,
  signInWithEmailAndPassword,
  signOut,
  EmailAuthProvider,
  reauthenticateWithCredential,
  updatePassword,
} from 'firebase/auth';
import { FirebaseApp, initializeApp } from 'firebase/app';
import { environment } from '../../environments/environment';

export interface UserProfile {
  id: string;
  email?: string;
  name?: string;
  role: 'admin' | 'accountant' | 'user' | 'owner' | 'employee';
  active: boolean;
  permissions: string[];
  branch_ids: string[];
  channel_ids: string[];
  [key: string]: unknown;
}

@Injectable({ providedIn: 'root' })
export class AuthService {
  private readonly app: FirebaseApp | null = environment.demo ? null : initializeApp(environment.firebase);
  readonly auth: Auth | null = this.app ? getAuth(this.app) : null;
  private readonly profileState = signal<UserProfile | null>(null);
  readonly profile = this.profileState.asReadonly();
  private readonly authReady: Promise<void>;

  constructor() {
    if (environment.demo) { this.authReady = Promise.resolve(); return; }
    if (!environment.production && environment.authEmulatorUrl) {
      connectAuthEmulator(this.auth!, environment.authEmulatorUrl, { disableWarnings: true });
    }
    this.authReady = new Promise((resolve) => {
      const unsubscribe = onAuthStateChanged(
        this.auth!,
        () => { unsubscribe(); resolve(); },
        () => { unsubscribe(); resolve(); },
      );
    });
  }

  async signIn(identifier: string, password: string): Promise<void> {
    if (environment.demo) { sessionStorage.setItem('anncy-demo-session', '1'); return; }
    const value = identifier.trim().toLowerCase();
    const loginEmail = value.includes('@') ? value : `${value}@anncy.local`;
    await signInWithEmailAndPassword(this.auth!, loginEmail, password);
  }

  async idToken(): Promise<string | null> {
    await this.authReady;
    if (environment.demo) return sessionStorage.getItem('anncy-demo-session') ? 'local-fictional-demo' : null;
    const user: User | null = this.auth!.currentUser;
    return user ? user.getIdToken() : null;
  }

  async isSignedIn(): Promise<boolean> {
    await this.authReady;
    return environment.demo ? !!sessionStorage.getItem('anncy-demo-session') : this.auth!.currentUser !== null;
  }

  setProfile(profile: UserProfile | null): void {
    this.profileState.set(profile);
  }

  async signOut(): Promise<void> {
    this.profileState.set(null);
    if (environment.demo) { sessionStorage.removeItem('anncy-demo-session'); return; }
    await signOut(this.auth!);
  }

  async changePassword(currentPassword: string, newPassword: string): Promise<void> {
    if (environment.demo) throw new Error('Password changes are unavailable in the local demonstration.');
    const user = this.auth!.currentUser;
    if (!user?.email) throw new Error('Your account email is unavailable.');
    const credential = EmailAuthProvider.credential(user.email, currentPassword);
    await reauthenticateWithCredential(user, credential);
    await updatePassword(user, newPassword);
  }
}
