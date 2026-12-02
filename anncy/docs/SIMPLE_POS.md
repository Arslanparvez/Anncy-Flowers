# Current Anncy Flowers register

POS, Companies, Company prices, Invoices, Company SOA, Payments, Goods returns and Expenses are routed and linked. Login opens POS. Other
Angular routes and navigation are commented out; their feature source remains
available, including the old inventory register in `features/pos/pos.ts`.
The old expenses URL redirects to `/expenses`; the old returns URL redirects to `/returns`.
See [company accounts and returns](COMPANY_ACCOUNTS.md) for the account workflow.

`backend/app/pos_catalogue.py` is the current catalogue source. Its authenticated
`GET /pos/configuration` response supplies the three original bill catalogues and
any companies added through **Companies**, with customer-specific products, barcodes
and unit prices. Authenticated `POST /pos/companies` creates the company and products
together, reserves its invoice prefix, and supports idempotent retries. Custom
catalogues and saved original-company prices are stored in `pos_company_catalogues`;
the original bill data stays in `pos_catalogue.py` as the initial prices. Product dropdowns
show names only; the selected product's customer price appears separately. All automatic
discounts are disabled. The server uses that same catalogue at checkout,
rejects unknown customers/products and
stale expected prices, and saves immutable price/name snapshots with invoices.
No database catalogue import or starting stock is needed. Existing financial
records are retained. The older backend workflows remain available for existing
records and later rollout. Company statements and automatically matched goods returns
are now exposed in the current UI; inventory remains suspended.

## Changing a company's product prices

Open **Company prices**, select the company, edit its unit prices in KWD, then
choose **Save prices**. This works for the three original companies and newly
added companies. Prices allow zero and up to three decimal places. Save or
discard edits before switching companies. **Discard & reload** fetches the latest
saved prices and replaces unsaved edits.

Authenticated `POST /pos/companies/{company_id}/prices` accepts changed products,
each with `product_id`, `expected_price_fils` and `sale_price_fils`, plus an
`Idempotency-Key` header. All changes save atomically and affect only that
company. A stale expected price rejects the entire batch with HTTP 409; reload
and review before trying again. Unconfirmed saves retain their original values
and key for retry. Before/after prices and the employee identity are recorded in
`pos_company_price_changes` with the existing operation and audit records.

POS and the company directory read the saved prices. Checkout reads its catalogue
in the invoice transaction and rejects a cart with stale prices. New invoices use
the updated prices; issued invoices, account balances and returns against those
invoices retain the original sale amounts.

## Bill mapping used

The confirmed customers are Trolley, Jamaya Al Multaa City and Madinat Saad Al
Abdullah Cooperative Society. The bill bearing the Trolley stamp belongs to
Trolley.

| Customer | Bill | Product prices in KWD | Default discount |
| --- | --- | --- | --- |
| Madinat Saad Al Abdullah Cooperative Society | First attachment, 29 September 2026 | Astomeriya 3.400; Rose baby 4.000; Crazy 3.000; Roses 3.350; Liliyem 4.500 | None |
| Jamaya Al Multaa City | Second attachment, 30 September 2026 | Zohour Banch 4.500; Craz Bouquet 5.450; Rose Bouquet 6.250; Baby Rose bouquet 6.250; Rose Habbah 0.900; Balloon 0.900 | None |
| Trolley | Third attachment, 18 November 2026, Trolley stamp | Bouquet rose 8.093; Baby Rose Bouquet 6.175; Rose 1 1.073; Bouquet Crazy 3.575 | None |

Zero-quantity bill rows remain selectable products. Some printed barcodes have
different product descriptions across customers, so product IDs are specific to
each customer's bill. Prices are integer fils. No discount is applied automatically,
including the 25% printed on the cooperative reference bills. Manual discounts
remain available when deliberately entered. With the reference quantities and
listed unit prices, the current sale totals are 72.000 KWD, 127.750 KWD and
14.268 KWD respectively.

## Checkout and storage

New company sales default to unpaid (the API uses `on_account`). The user must
explicitly choose Payment received before a cash/transfer/cheque settlement is
recorded. An audited Mark as unpaid correction reverses a checkout payment
entered in error while preserving its original source.

New requests need only customer, products, quantity, payment and any discount or
order references. The server assigns the sole `anncy` channel. Branch and warehouse
are null. New invoices have `inventory_tracked: false` and never check or change
stock. Cancelling them reverses any receivable without generating stock.
Previously issued inventory invoices still reverse their original stock when
cancelled. Invoice numbers use reserved customer prefixes and transactional
customer counters. An unconfirmed save retains its original payload and
idempotency key; sale and expense retry cannot create duplicates.

Customer records and prefix reservations are created transactionally on their
first sale. Historical customer records, products, warehouses and stock are
preserved; they are not choices in the current register.

## Expense vendors and filtering

The expense form offers Uni Party, Al Khuzami Evet Company and Joy, with **Add new
vendor** inside the dropdown. Custom vendors persist in `expense_vendors` and
are reused across sessions. Expense records store an optional `vendor_id`, the
vendor's name at entry time, and an optional `bill_id` (up to 120 characters).
Older expenses without these fields still appear in unfiltered results.

Choose a month (or custom From/To dates), vendor and category, then **Show
expenses**. For example, choose Uni Party and Flower purchases to see that
vendor's flower spending, or switch the category to Rent. The filtered total,
record count and category count cover every matching record, including later
pages. The API scans the existing date index and supports periods of up to 366
days and 10,000 expenses; larger periods require a shorter date range rather
than returning an incomplete total. Expense saves retain their original vendor,
bill ID and idempotency key when retried.

## Verification

Run the backend tests and frontend tests/build as in the README. With the local
demonstration servers running, use `node scripts/simple-pos-browser-check.mjs`
from `frontend`. This is the browser check for the current company-account mode;
`browser-check.mjs` retains the suspended inventory workflow's checks.
Screenshots and a printed invoice PDF are written to ignored `.qa/`.
