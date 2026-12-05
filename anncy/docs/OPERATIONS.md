# Setup, deployment, backup and handover

## Local fictional demonstration

The demo is separate from production authentication and storage. It uses a volatile, in-memory adapter, one fictional employee, and fictional sales. No real Firebase, R2 or platform connection is exercised. Data resets when its API restarts. Never host `app.demo` on a public interface. Use the dedicated ports below; they avoid an existing development app on ports 4200/8000.

From `anncy/backend`, in PowerShell:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.demo:app --host 127.0.0.1 --port 8010
```

If the virtual environment does not exist, create it with Python 3.12+ and install `requirements.txt` first. From `anncy/frontend`, in another terminal:

```powershell
npm ci
npm run build:demo
node scripts/serve-demo.mjs
```

Open **http://127.0.0.1:4210**, then choose **Open demonstration**. `npm ci` is only needed when dependencies are missing or the lockfile changes. The demo build is separate from `dist/anncy-flowers/browser`, the production output. `npm run demo -- --port 4210` is an alternative development server; the static demo above includes the built offline service worker.

Suggested walkthrough:

1. Review separate wholesale, direct and online dashboard sections.
2. Open POS. The default is a direct-sales channel. Add a bouquet and explicitly choose the payment method/status. Cash/bank transfer/cheque mean paid in full; On account means unpaid and requires a customer/company. Review Paid now and Outstanding, complete, open the issued invoice, then Print / Save as PDF.
3. Select the fictional Green Leaf company and issue invoices across wholesale, direct or online channels. All use its continuous `TGL#…` sequence, regardless of payment method. Changing the channel/branch does not reset the company counter. Walk-in sales without a selected customer use the shared `POS-…` sequence.
4. In Inventory & production, review stock, record reasoned damage/transfer, inspect movements. In BOM & production, inspect the recipe, save changes and produce stock. The demo's Joori recipe consumes 13 stems per bouquet.
5. Review purchases and supplier outstanding, then record a supplier payment. Record an expense separately from stock purchases.
6. Return part of a discounted invoice in good condition, then another part as damaged. The refund includes both, while only good stock returns to availability.
7. Complete a POS sale and verify its official invoice appears immediately after API confirmation. Interrupt the API connection during another checkout: the cart stays on screen with an error. Reconnect and retry manually. Reconnecting or reloading must never submit a sale automatically.
8. Switch to Arabic, inspect direction and isolated numbers, then export a financial report as Excel or print to PDF.
9. Open Statement of account, choose a company and dates, and review the opening balance, nine-column ledger and closing balance. The fictional Green Leaf account starts with 1.500 KWD due. Export Excel or Print / Save PDF. Try an On account POS sale with a customer and P.O. number, then record its customer payment in the statement page.

Checkout is API-only. There are no held carts, temporary receipts, background retries, synchronization controls, local sale queues or cached business catalogues. The browser's offline control is a test tool; unplugging internet while leaving localhost reachable will not simulate the API being unavailable. A failed checkout retains its cart in the open page. Definite validation/price/stock errors allow employees to review and edit the cart. If a response is uncertain, the original request and idempotency key remain in page memory, editing is locked, and Retry original sale sends the same request only when clicked. The server returns the original invoice if it already committed, so stock and numbering are not repeated. Keep that page open until the result is confirmed; after a reload or closed page, check Invoices before recreating a sale. Profile and catalogue data must load from the API. The service worker caches application assets only, not business requests.

Existing data from the former device queue is left untouched. This version does not open, automatically submit or delete those records. Reconcile any earlier saved requests against server invoices before a separately authorized migration or cleanup.

Stock is held in warehouses, not product unit labels. When adding a new product, enable Add starting stock with this product, choose its warehouse and enter the actual starting quantity. Opening stock uses the Reference cost entered above as its unit book cost; review that value before saving. Save record creates the product, barcode reservation, source adjustment, movement and balance together in one API transaction. If the API result is uncertain, the form locks its original values and offers a manual Retry original save with the same key; the stock cannot be added twice. This request exists only in the open page, with no local queue or automatic retry. Keep the page open to confirm an uncertain save; after closing it, check the product list/barcode before recreating it. Products created without starting stock have zero recorded availability. Inventory & production remains the place for later receipts, transfers and adjustments, and for receiving stock against existing products. Assigning channel availability controls where a product may be sold; the quantity must also exist in the warehouse used by the selling branch.

In Products & pricing, selecting Channel availability loads that channel's current active branches from the API. Leaving every box unchecked means all active branches in that channel. Changing the channel clears the previous channel's selections. A channel with no active branches shows a Create branch link, opening the branch form in a separate tab with that channel selected; choose its name and stock warehouse, save, return to the product and Refresh branches. Failed branch lookups block saving until refreshed successfully. Existing unavailable assignments are shown for explicit review instead of being silently cleared.

Returns require an issued invoice: use the date filters to find it (newest first, with Load older invoices for additional pages), select it, then review the original product, branch and remaining returnable quantity. Enter quantity, condition and a reason. Good returns restore stock to the selected branch's warehouse; damaged returns refund without restoring available stock. The form reloads the latest invoice state, previews the proportional refund, and prevents quantities above the remaining amount. Original invoice unavailable requires an explicit refund, estimated unit cost, and an explanation of at least 10 characters.

## Customer statements

The Statement of account page follows the supplied SOA structure: Date, Location, P.O. number, Invoice number, Goods return number, Payment number, Debit, Credit and Balance. Select a customer/company and date range; the opening balance carries recorded earlier activity forward. It combines the customer's activity across channels and branches. Excel has numeric KWD cells with three decimals, running-balance formulas, bilingual headings, frozen headers and landscape print settings. The branded browser document prints to PDF. The reference workbook is a layout example; its transactions and contact details have not been imported into Firebase.

Existing cash, bank-transfer and cheque invoices were recorded as paid at checkout. They appear as an invoice debit and a matching settlement credit. Their returns/cancellations include the corresponding refund payout, so they do not become new unpaid debt. New On account sales require a customer/company and remain outstanding until customer payments or credit notes are recorded. Enter actual P.O. numbers separately from platform order references in POS.

Payment selection now starts blank and is required for every checkout. The form previews Paid now and Outstanding before submission, and resets the choice after a successful sale. A paid-in-full 900.000 KWD invoice therefore appears as 900.000 debit and 900.000 payment credit, with zero outstanding; a second manual receipt for that already-paid amount would duplicate the payment. The SOA labels checkout settlements explicitly. Issuing an invoice stores its official number and source in the API; a PDF file is created only when Print / Save as PDF is used. Invoices shows newest records first, clearly separates load failures from empty results, and supports search within the invoices already loaded for its applied date range.

Record customer receipts/refunds from the statement page with the actual date, method, unique reference and reason. Entries are immutable, audited and idempotent. A receipt reduces the amount due; an overpayment becomes customer credit. Refunds are limited atomically to available customer credit. Returns against an on-account invoice credit the account; record any money paid back to the customer separately. Positive statement balances are due from the customer; negative balances are customer credit. Unlinked returns without a customer attribution are excluded. A date range is limited to 366 days; opening history is included, with an explicit 10,000-record source limit that fails rather than truncates.

The side navigation now groups workspace, sales/accounts and management. Collapse the desktop sidebar, use the icon rail on tablets, or open the menu drawer on phones. English and Arabic layouts share the slate/navy/blue palette. Browser/PWA chrome uses the same blue theme.

## Approved opening stock, 18 November 2026

The user confirmed Root Stem 500 units and Rose 200 units in Bhiwandi. `backend/scripts/approved_opening_stock.py` previews the exact batch by default; `--apply` records it atomically once with fixed idempotency, source adjustments, movements and a maintenance audit identity. It refuses existing inventory activity or changed product reference costs. Opening book values use the products' existing reference costs (Root Stem 100.000 KWD/unit, Rose 250.000 KWD/unit), explicitly marked as estimates. A repeat after success reports the original batch and never adds quantities twice. This is a single approved correction, not a general stock import.

## Production setup

1. ANNCY creates/owns its Firebase project and billing account, AWS account, Cloudflare account, domain and source repository. Confirm residency and region choices using `DESIGN.md`; do not copy a demo identity into production.
2. Enable Firebase Email/Password Authentication, authorized app domains, Firestore Standard edition and billing for backup/export. Deploy root `firestore.rules` and `firestore.indexes.json` with Firebase CLI. Browser database access is denied; Admin SDK bypasses these rules.
3. Create an isolated Python virtual environment. `pip install -r requirements.txt`. Copy `backend/.env.example` to `.env`; set `FIREBASE_PROJECT_ID`, ADC/workload identity or a local credential path, approved CORS origins and private R2 settings. Leave credentials outside source. The example service-account path is only for local development.
4. Run `python -m app.bootstrap_owner` from backend. Provision other employees through the owner-only user API or trusted Firebase administration. Firebase owns passwords. Business endpoints give all active users general MVP access; roles and scope fields are preparation for a later accepted phase. User account administration remains a separate owner/accountant control-plane operation.
5. Configure `frontend/src/environments/environment.prod.ts` with the public Firebase web config and the HTTPS API origin. Use `npm ci`, then `npm run build`. Serve `frontend/dist/anncy-flowers/browser` with SPA fallback, correct JS MIME types and `sw.js` with no-cache. The service worker caches application files only, never authenticated API responses.
6. Build the backend container with `docker build -f deploy/Dockerfile -t anncy-api .` from the repository root. The non-root image runs `app.main`, never `app.demo`. `deploy/Caddyfile` is a TLS/reverse-proxy template; replace invalid example domains and mount frontend output. Deployment templates have not been run against AWS here.
7. Prefer AWS workload identity federation to Google ADC. If that is not feasible, retrieve a restricted Google credential and bucket-scoped R2 key from AWS Secrets Manager at runtime. Do not bake secrets into images or write them to frontend config. Set a 90-day credential rotation owner, test replacement, then revoke old credentials; rotate immediately on suspected exposure.
8. Put HTTPS at the edge, restrict instance ingress to TLS/admin access, configure health checks, edge rate limits and alerts for API errors, authentication failures, transaction contention, queue failures and backup failures. The code's process-local request limit is 600 requests/minute per peer and 2 MiB request bodies. It is not a distributed rate limiter. Forwarded headers are deliberately not trusted by the container; configure trusted proxies and a user-aware edge limit before horizontal scaling.
9. Exercise the cloud acceptance checklist in `MILESTONES.md`, including actual token verification, transaction contention, indexes and an independent restore drill. There is no production-readiness approval implied by a local demo.

### Vercel deployment

Import the same private Git repository into two Vercel projects. Set their root directories relative to the Git root. Start with the API.

| Project | Root directory | Production environment variables |
| --- | --- | --- |
| FastAPI | `backend` | `FIREBASE_PROJECT_ID` and `CORS_ORIGINS`. For service-account authentication, set `FIREBASE_SERVICE_ACCOUNT_JSON` to the full JSON as a sensitive variable. For receipt uploads, set `R2_ENDPOINT`, `R2_BUCKET`, `R2_KEY` and `R2_SECRET`. |
| Angular | `frontend` | `ANNCY_API_BASE_URL` set to the API's stable HTTPS production URL, such as `https://anncy-api.vercel.app`. |

Keep the API credentials on the backend project. The frontend's public Firebase config in `frontend/src/environments/environment.prod.ts` must point to the same Firebase project. Set `CORS_ORIGINS` to the frontend's exact production origin, without a trailing slash. Add the same origin to the private R2 bucket's CORS policy for receipt uploads. Changes to Vercel environment variables require a redeployment.

The project files set the API preset and Python 3.12, and the UI preset, production build and static output path. After deploying, check `/health` on the API. Sign in from the UI and verify `/auth/me`, refresh `/invoices`, and test an invoice and receipt upload with staging data. If using a new Firebase project, deploy the rules and indexes and provision the first owner as described above.

## Private R2 configuration

Create a private bucket with public access disabled. Grant the runtime only the chosen bucket. CORS must allow exact app origins, `PUT`/`GET`/`HEAD`, and `Content-Type`, without `*`. Backend presigned URLs default to 300 seconds and one specific object. Upload validation checks size, declared type, extension and file signature. Uploads go to staging, and validated bytes are promoted to a separate final key, so reusing an unexpired upload URL cannot overwrite an attached final document. File metadata stores a checksum, final object key and safe metadata; download URLs are generated on request.

### Fixing receipt uploads on a deployed website

The local `backend/.env` is not included in a Git deployment. In the Vercel **API
project**, open **Settings → Environment Variables** and set `R2_ENDPOINT`,
`R2_BUCKET`, `R2_KEY` (Access Key ID), and `R2_SECRET` (Secret Access Key) for
**Production**. Include **Preview** if testing a preview deployment. Use the
working values from the local backend configuration and keep credentials on the
backend. Redeploy the API after changing variables; existing deployments retain
their old environment.

In Cloudflare **R2 → your bucket → Settings → CORS Policy**, add the exact frontend
origin to the existing policy. For example, replace the example origin below with
the deployed website's origin, preserving any other origins already in use:

```json
[
  {
    "AllowedOrigins": ["https://your-frontend.vercel.app"],
    "AllowedMethods": ["GET", "PUT", "HEAD"],
    "AllowedHeaders": ["Content-Type"],
    "ExposeHeaders": ["ETag"],
    "MaxAgeSeconds": 3600
  }
]
```

Origins have no path or trailing slash. `http://localhost:4200` and
`http://127.0.0.1:4200` are different origins; allowing one does not allow the other.
Also include the frontend origin in the API project's `CORS_ORIGINS`.

For a continuing failure, inspect the failed request in the browser's Network
panel: `/uploads/presign` is the backend authorization step, the R2 `PUT` uploads
the bytes, and `/uploads/{id}/complete` validates the upload. Read the backend
response body and deployment logs for API errors. A successful local upload does
not verify the deployed API's variables or the deployed frontend's bucket access.
Receipt upload errors preserve the actual API explanation; HTTP 503 alone does
not establish that R2 variables are missing.

See [Vercel environment variables](https://vercel.com/docs/environment-variables/managing-environment-variables)
and [Cloudflare R2 CORS](https://developers.cloudflare.com/r2/buckets/cors/).

Configure lifecycle deletion of abandoned `pending/` objects after one day. Final objects are retained; the normal delete API refuses completed attachments. A retention/archival process must be configured after legal/business confirmation. Bucket locks are available but are not equivalent to every S3 Object Lock feature. Do not assume object versioning. Files must be independently backed up before any retention deletion.

File contents are signature-checked, not malware-scanned or fully decoded. PDFs download as attachments. Add an antivirus/quarantine service if the operating threat model requires it; no scan is claimed. R2 upload/download and CORS still require a real-bucket acceptance test.

## Backups, restoration and full ownership export

Implemented locally: read-only ledger/supplier/invoice reconciliation and a complete typed JSONL + attachment export CLI. These are tools, not a configured backup schedule. The JSONL export is not a point-in-time snapshot while writes continue. Quiesce business writes or use managed export/PITR for a consistent cloud snapshot. Missing parent documents with orphan subcollections require separate Firestore managed-export recovery; the JSONL traversal follows existing document snapshots.

Trusted commands from backend:

```powershell
python -m app.maintenance reconcile
python -m app.maintenance export --output ..\exports\anncy-2026-11-15
```

Use a new empty output directory. The export includes subcollections, typed timestamps, document paths, final attachments, and a manifest with SHA-256 checksums. Treat exports as private company data; encrypt and restrict access before transfer. `--without-attachments` is explicitly metadata-only. The CLI never exports active credentials.

Cloud backup actions still to configure in the ANNCY accounts:

1. Enable daily Firestore managed backups with an agreed retention (proposal: 14 weeks), and optionally PITR. Schedule daily managed exports to private GCS using a service account with export-only responsibilities. See [scheduled backup documentation](https://firebase.google.com/docs/firestore/backups) and [managed export/import](https://firebase.google.com/docs/firestore/manage-data/export-import).
2. Copy dated exports and final R2 objects daily to independent-account storage. Use append-only snapshot manifests and independently restricted deletion credentials. An `rclone sync` that propagates deletion is insufficient; use dated copy snapshots or independently immutable retention. Alert on failure and verify checksums.
3. Export Firebase Auth through the trusted Firebase CLI and store it encrypted. Archive indexes, rules, deployment manifests, environment variable names, bucket CORS/lifecycle definitions and secret-store references. Auth export is sensitive and is never placed in this repository.
4. Test recovery into a separate project/database and bucket quarterly. Import the managed database export; restore attachment objects to new private keys with matching metadata; verify every manifest hash and counts; run reconciliation; test sign-in, one purchase/production/sale/return, one invoice PDF and a financial report. Record actual RPO/RTO. Targets of 24h RPO and 8h RTO have not been measured.
5. Approve a cutover window only after validation. Update runtime project/bucket configuration, deploy against the restored resources and recheck. Keep original sources intact until the business approves archival.

No job has been scheduled, no cloud backup created and no cloud restoration tested in this session. These require ANNCY-owned account configuration and a controlled recovery exercise.

## Legacy data and current limits

Company invoice prefixes are assigned automatically when a customer/company is saved. Enter its name; the directory shows the assigned prefix and the confirmation shows its initial company invoice format. Every new invoice with that company selected uses its prefix and continuous counter across all channels and payment methods. Matching initials receive a unique numeric suffix. Existing customer prefixes and counters are preserved when editing names. API callers can omit `prefix`, send null, or leave it blank to use this behavior; explicit prefixes remain supported for existing integrations and controlled configuration changes. Already-issued invoices retain their original numbers, including earlier company-linked POS numbers. Manual retries of those completed requests return the original invoice; no historical cloud records are automatically rewritten.

Do not auto-convert live prototype records. Catalogue writes now store integer fils; issued legacy invoices and old stock quantities need a separately reviewed migration, opening-stock ledger and source reconciliation. Financial reports reject legacy records rather than silently mixing their float amounts. Old write routers are not mounted in `app.main`.

MVP limits: 40 distinct lines/recipe components, thousandth quantity precision, 1000 catalogue/configuration records per collection, 10000 source records per collection/report range and 200 movement records per product view. List APIs provide cursors. Date ranges are at most 366 days. Reports are assembled from multiple read queries, so transactions committing during the request can span snapshots; finalized accountant reports require a close-of-day snapshot procedure. Comparison charts use Firestore server sums to avoid downloading a year of invoices. Branch/channel operating expenses and damage are not arbitrarily allocated; their net-profit fields are unavailable. Supplier outstanding is current, not a historical period-end payable. Credit sales/customer receivables, tax, platform settlement adjustments and configurable permission enforcement are later work.

POS sales use positive whole-unit quantities from 1 to 1000. Clearing a quantity while editing disables checkout until a valid value is entered; a corrected value clears its field warning. Prices remain in KWD with three decimals. The POS shows the selected branch's stock warehouse and a snapshot of available units, with a refresh action and a Record stock link that preselects the warehouse. Availability is verified again in the API sale transaction. Checkout requires server confirmation.

The product's Unit of measure is a label such as `pcs`, `stem`, or `bouquet`. A value such as `500` in that field creates no inventory. Opening stock, purchase receipts, production or transfers create the warehouse balance and its audit movements. Existing fractional inventory/history values are displayed accurately without unnecessary trailing zeroes.

PWA verification covers the installed Edge browser. Tablet-width layout and Arabic direction were exercised; native tablet printers, Safari/iOS installation, Arabic linguistic review and multi-device Firestore concurrency remain acceptance checks. Business data requires an API connection. An unconfirmed cart exists only in its open page; use the original manual retry and check Invoices after closing/reloading an uncertain checkout. Use managed staff devices, screen locks and remote wipe.

## Training and handover

Give the owner the source archive/repository, project IDs, billing ownership, domain/DNS access, release/build steps, credential rotation contacts, backup schedule, export manifest specification and recovery drill evidence. Train staff on channel/company selection, official invoice confirmation, payment methods, good vs damaged returns and manual retries after API failures. Train accounting on gross/discount/refund/commission/COGS/expense separation and avoiding duplicate flower-purchase expenses. ANNCY must sign off the demonstration, live test workflow, bilingual invoice and recovery exercise before final acceptance/payment. This document is a training outline; a staff training session has not occurred.
