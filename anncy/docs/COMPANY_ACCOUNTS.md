# Company SOA and goods returns

Open **Company SOA** in the sidebar to see Trolley, Jamaya Al Multaa City and
Madinat Saad Al Abdullah Cooperative Society and any companies added under **Companies**. Every company appears, including
accounts with no activity. The overview shows current outstanding amounts,
company credit and the combined net balance. Select a company for its detailed
statement, receipts and refunds.

The current balance includes all recorded activity through the overview date.
The selected statement period separately shows opening, debits, credits, closing
and a running balance. A positive balance is due to Anncy Flowers; a negative
balance is credit held for the company. POS defaults to **Unpaid · payment pending**, so the full invoice remains
outstanding until money is received. Choose **Payment received · paid in full**
and the actual method only after receiving payment. That creates the matching
invoice and settlement entries.

## Enter a company payment

1. Open Payments or Company SOA and select the company.
2. In **Record a payment or refund**, select **Payment received**.
3. Enter the amount, actual date, method and description. Bank/cheque payments need a reference; cash receipts receive an automatic reference. A private image/PDF payment slip is optional.
4. Select **Record payment**. The current total and statement refresh.

## Enter returned goods

1. Open **Goods returns**, or use **Record goods return** on an invoice/SOA.
2. Select the company and the actual return date. Enter the required **Invoice / Bill No.** (1–100 characters).
3. Select a product, whole returned quantity, condition and reason. The dropdown includes all of the company's catalogue products, including unsold products, and shows the selected name below it. Products with no eligible sold quantity show **Available to return 0**; recording a return requires available sold quantity.
4. Check the calculated account credit and select **Record goods return**.
5. Open the updated company SOA from the confirmation.

The entered invoice number is saved as `invoice_reference` and displayed in the
confirmation, return history and the SOA goods return column, including print and
Excel exports. Return records show the date in the first column. Older returns
without an entered number use their linked sales invoice number in the SOA.
The server matches the oldest eligible sales automatically, including multiple
invoices when necessary. Credit uses each original invoice price after its discount.
`GET /company-returnable-products` supplies eligible quantities and pricing allocations;
`POST /company-returns` records one credit with source allocations and supports safe retries.
Repeated or partial
returns cannot exceed the original quantity or discounted line value. Cancelled
invoices cannot be returned. No warehouse, branch or stock receipt is needed.
Return records retain internal identifiers for audit and remain visible in the
company's return history and statement under their invoice / bill numbers.

A return always credits the current company account. It reduces an unpaid
balance, or becomes company credit if that invoice was already paid. Recording
a return does not imply that money was paid out. To make an actual payout, select
**Refund paid to company** in SOA and record the date/method/reference; the server
limits the refund to credit available for that company.

Example: a 72.000 KWD credit sale, a 12.000 KWD receipt and a 9.000 KWD return
credit leave **51.000 KWD outstanding**.

Statements support print/PDF and Excel. Current-company exports omit branch and
location columns. Opening balances carry earlier recorded transactions forward.
Save retries retain the original request and idempotency key, including when the
server committed a record but its response was lost.

## Correct a payment entered by mistake

If an invoice was saved as Cash/Transfer/Cheque even though payment was not
received, open it under **Invoices**, enter a reason in **Payment not received?**
and select **Mark as unpaid**. The invoice becomes unpaid, its amount is added
back to company outstanding, and SOA shows an audited reversal of the original
checkout payment. The original invoice and settlement remain in history; the
settlement is labelled as reversed. Use a normal company receipt when the money
actually arrives. The correction does not send or refund money.


Payments tab: record receipts/refunds, view balances and payment history. Cash references are generated automatically; bank and cheque references are entered manually. Optional image/PDF slips use private payment_receipt uploads and can be downloaded from payment history. Retries retain the original reference, attachment and idempotency key.
