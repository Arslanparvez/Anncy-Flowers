# ANNCY FLOWERS · POS and business management

Angular + FastAPI, Firebase Authentication, Firestore and private Cloudflare R2. The repository includes a design package, implemented MVP workflows, a fictional local demonstration and acceptance checklists. **Cloud deployment and production acceptance are still pending.**

The current interface contains **POS, Companies, Company prices, Invoices, Company SOA, Payments, Goods returns and Expenses**. Anncy Flowers
is the fixed selling company. The three original customer catalogues remain available;
use **Companies** to add a customer with products and its unit prices in KWD.
Selecting a customer in POS loads its products and prices. Automatic discounts are disabled.
Use **Company prices** to select a customer and update its agreed product prices in KWD.
Saved prices apply to future sales; existing invoices and their returns keep the original prices.
Company creation accepts either English or Arabic. The backend fills the missing
name when saving, and the saved company card displays both names.
Automatic names use free offline models. Run `python scripts/install_translation_models.py`
once from `backend`.
Company SOA includes a direct **Download PDF** action. Each invoice has a
**Customer receipt proof** field for uploading a photo of the customer's stamped
invoice; saved photos can also be opened from that invoice's SOA entry.
Selecting a customer fetches its active branches from the API. Trolley has 19 branches
and Jamaya Al Multaa City has 5; select one before checkout. Its saved English/Arabic
name appears on the invoice and printed PDF. Checkout does not require a warehouse
or inventory. Company SOA shows outstanding balances,
receipts, return credits and explicit refunds. Goods returns needs only a company, product,
quantity, date and reason; original sales are matched automatically, retaining invoice references for audit. Other feature
routes/navigation are commented out and their source/data are retained.
See [the current catalogue, confirmed bill mapping and verification notes](docs/SIMPLE_POS.md).

All current UI styles load through `frontend/src/styles.css`. It imports the base,
workspace and invoice styles in order. `business.css` forwards to the current
workspace theme for development servers started with the older Angular settings;
the suspended styles are retained in `legacy-business.css`.

- [System design, data model, UI specification and estimates](docs/DESIGN.md)
- [Milestone status and acceptance checklist](docs/MILESTONES.md)
- [Run guide, deployment, recovery and handover](docs/OPERATIONS.md)
- [Official platform API research](docs/PLATFORM_RESEARCH.md)

## Try the fictional local demo

Requires Python 3.12+ and Node.js 24.15+. The demo uses volatile local data; it does not connect to Firebase, R2 or delivery platforms. Production startup is separate and verifies Firebase identities.

Terminal 1, from `backend` (create `.venv` and install `requirements.txt` if needed):

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.demo:app --host 127.0.0.1 --port 8010
```

Terminal 2, from `frontend`:

```powershell
npm ci
npm run build:demo
node scripts/serve-demo.mjs
```

Open **http://127.0.0.1:4210** and select **Open demonstration**. The separate demo ports avoid existing development services. Data resets on API restart. Do not expose this demo publicly.

## Retained MVP capabilities

The following broader workflows remain in source; the current interface above
exposes the current pages listed above.

General access for active authenticated users, editable branches/channels/warehouses/companies, products and fixed customer/channel pricing, POS with cash/transfer/cheque/on-account, company-wide `TGL#01` numbering across every channel and branch when a customer is selected, and shared `POS-00001` numbering for walk-in sales. Already-issued numbers remain unchanged. Atomic transactions combine source records, stock, numbering, audit and idempotency.

Inventory includes book-value movements, BOM production, adjustments, transfers, damage, purchases and supplier payments. Returns restore stock only when good, with cumulative discounted refund ceilings. Expenses, source financial reports, Excel, printable/PDF invoice layouts and English/Arabic RTL are included. POS sends each sale directly to the API and displays an official invoice only after server confirmation. API failures retain the cart for a manual retry; sales and catalogues are not saved to a local queue. Private uploads use staging validation and separate final keys.

Unlinked returns have an explicit manual refund and estimated historical cost. Customer statements include company-wide opening/running/closing balances, invoice and return references, customer receipts/refunds, Excel and printable PDF. POS requires an explicit paid-in-full or on-account payment choice and supports separate purchase-order references. New products can include starting quantity and warehouse in one atomic, idempotent save. The invoice journal shows newest records first and clearly separates loading errors from an empty period. The current UI uses a forest-green sidebar, white workspace cards, quick product selection, quantity controls, invoice/expense summaries and a mobile drawer. Tax is disabled. Role/scope fields are retained, but business permissions are intentionally not enabled during MVP. User-account administration remains separately restricted. No live platform integration is implemented.

## Verification

```powershell
# backend
.\.venv\Scripts\python.exe -m pytest tests -q
# frontend
npm test
npm run build
# With both fictional demo servers running, and Edge installed:
node scripts/simple-pos-browser-check.mjs
node scripts/customer-branches-browser-check.mjs
```

The current browser check exercises customer-specific prices, switching customers, whole-unit quantities, stock-free checkout, invoice PDF, expense entry, retry after lost sale/expense responses, mobile layout and Arabic direction. Artifacts appear in ignored `.qa/`. `browser-check.mjs` retains checks for the suspended broader workflows. Backend tests use an isolated transactional adapter; real Firestore transaction/index behavior and Firebase/R2 access still require cloud tests.

For production, configure the Firebase project, ADC/workload identity and R2 private bucket; run `python -m app.bootstrap_owner`; fill `environment.prod.ts`; deploy rules/indexes and the TLS/container templates. Follow the full operations guide before processing live sales. Scheduled cloud backups, independent copies, restore drills, printer trials, staff training, permission rollout and vendor integrations remain explicit acceptance gates.

For Vercel, follow the [two-project deployment setup](docs/OPERATIONS.md#vercel-deployment).
