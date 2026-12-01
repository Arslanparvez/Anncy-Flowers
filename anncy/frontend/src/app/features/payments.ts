import {Component} from '@angular/core';
import {FormsModule} from '@angular/forms';
import {RouterLink} from '@angular/router';
import {Statements} from './statements';
@Component({selector:'app-payments',imports:[FormsModule,RouterLink],templateUrl:'./payments.html',styleUrl:'./statements.css',styles:[`:host { display: block; }
.payment-balance { display: grid; gap: 8px; margin-bottom: 24px; }
.payment-balance span,.payment-balance small { color: #75877e; }
.payment-balance strong { font-size: 1.75rem; color: #194c3c; }
.payment-history { margin-top: 24px; }
.payment-history h2 { margin-bottom: 18px; }
.payment-history-row { display: grid; grid-template-columns: 105px minmax(170px,1.4fr) 110px 120px minmax(160px,1fr) auto; gap: 14px; align-items: center; padding: 18px 0; border-top: 1px solid #e3ebe5; }
.payment-history-row bdi { overflow-wrap: anywhere; }
@media(max-width:900px) { .payment-history-row { grid-template-columns: 1fr 1fr; } }
@media(max-width:540px) { .payment-history-row { grid-template-columns: 1fr; gap: 8px; } }
`]})
export class Payments extends Statements {
  currentBalance(){return this.overview()?.companies.find(row=>row.customer.id===this.loadedQuery()?.customer_id)?.balance_fils??0;}
  paymentRows(){return this.statement()?.rows.filter(row=>['receipt','refund'].includes(row.kind))??[];}
}
