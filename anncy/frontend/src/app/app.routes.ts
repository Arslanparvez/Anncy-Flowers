import { Routes } from '@angular/router';
import { authGuard } from './core/auth.guard';
import { pricingGuard } from './core/role.guard';

export const routes: Routes = [
  { path: 'login', loadComponent: () => import('./features/auth/login').then(m => m.Login) },
  { path: '', canActivate: [authGuard], loadComponent: () => import('./layout/shell').then(m => m.Shell), children: [
    { path: '', pathMatch: 'full', redirectTo: 'pos' },
    { path: 'pos', loadComponent: () => import('./features/pos/simple-pos').then(m => m.Pos) },
    { path: 'companies', loadComponent: () => import('./features/companies').then(m => m.Companies) },
    { path: 'company-prices', canActivate: [pricingGuard], loadComponent: () => import('./features/company-prices').then(m => m.CompanyPrices) },
    { path: 'invoices', loadComponent: () => import('./features/invoices').then(m => m.Invoices) },
    { path: 'invoices/:id', loadComponent: () => import('./features/invoices').then(m => m.Invoices) },
    { path: 'statements', loadComponent: () => import('./features/statements').then(m => m.Statements) },
    { path: 'payments', loadComponent: () => import('./features/payments').then(m => m.Payments) },
    { path: 'returns', loadComponent: () => import('./features/goods-returns').then(m => m.GoodsReturns) },
    { path: 'operations/returns', pathMatch: 'full', redirectTo: 'returns' },
    { path: 'expenses', loadComponent: () => import('./features/expenses').then(m => m.Expenses) },
    { path: 'operations/expenses', pathMatch: 'full', redirectTo: 'expenses' },
    { path: 'settings', loadComponent: () => import('./features/settings').then(m => m.Settings) },
    // Suspended for the current single-company POS. Keep modules for later.
    /*
    { path: '', loadComponent: () => import('./features/overview').then(m => m.Overview) },
    { path: 'reports', loadComponent: () => import('./features/reports').then(m => m.Reports) },
    { path: 'reports/channels/:id', data: {scope:'channel'}, loadComponent: () => import('./features/reports').then(m => m.Reports) },
    { path: 'reports/branches/:id', data: {scope:'branch'}, loadComponent: () => import('./features/reports').then(m => m.Reports) },
    { path: 'branches', redirectTo: 'manage/branches' },
    { path: 'products', redirectTo: 'manage/products' },
    { path: 'manage/:kind', loadComponent: () => import('./features/management').then(m => m.Management) },
    { path: 'operations/:kind', loadComponent: () => import('./features/transactions').then(m => m.Transactions) },
    { path: 'invoices', loadComponent: () => import('./features/invoices').then(m => m.Invoices) },
    { path: 'invoices/:id', loadComponent: () => import('./features/invoices').then(m => m.Invoices) },
    { path: 'statements', loadComponent: () => import('./features/statements').then(m => m.Statements) },
    { path: 'settings', loadComponent: () => import('./features/settings').then(m => m.Settings) },
    { path: 'pos', loadComponent: () => import('./features/pos/pos').then(m => m.Pos) },
    { path: 'pos/:id', loadComponent: () => import('./features/pos/pos').then(m => m.Pos) },
    */
  ] },
  { path: '**', redirectTo: '' },
];
