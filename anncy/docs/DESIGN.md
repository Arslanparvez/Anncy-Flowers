# ANNCY FLOWERS — design and implementation contract

Design baseline: 15 November 2026. This is a design specification, not a claim of production acceptance. See `MILESTONES.md` for evidence and unfinished work. Monetary estimates are in USD; no USD/KWD conversion is assumed. Business days use Kuwait (UTC+03:00), independently of the workstation timezone.

## Architecture and deployment

```mermaid
flowchart LR
  U[English / Arabic Angular PWA] -->|Sign in| A[Firebase Authentication]
  U -->|HTTPS + Firebase ID token + Idempotency-Key| API[FastAPI on AWS]
  API -->|Verify token and active profile| A
  API -->|Admin SDK / atomic transactions| F[(Cloud Firestore)]
  U -->|Object-specific short-lived PUT / GET| R[(Private Cloudflare R2)]
  API -->|Authorize and presign| R
  API --> S[AWS Secrets Manager / workload identity]
  F --> B[Scheduled export to private GCS]
  B --> I[Independent account backup]
  R --> I
  P[Approved platform adapter] -.->|Signed webhook / deduplicated inbox| API
```

Keep Angular, FastAPI, Firebase Auth, Firestore Standard edition, and private R2. No alternative database or storage replaces them. Proposed initial hosting: AWS Frankfurt with a single container/instance behind TLS; high availability requires a second instance and load balancer. Frankfurt is a documented Lightsail region. Bahrain is not on the current Lightsail region list; EC2 availability is a separate question. A static Angular build can be served by the same reverse proxy initially or private S3 with CloudFront origin access later. Firestore Frankfurt (`europe-west3`) is a candidate for reduced API/database distance; Doha and Dammam also exist. Region selection remains provisional until ANNCY confirms residency obligations and Kuwait-to-region latency is measured. A database location cannot be casually changed after creation. R2 location hints are best effort; current guaranteed jurisdictions are EU, US, and FedRAMP, not Kuwait. An EU bucket is an available option if the business accepts European storage. Authentication processing location must be assessed separately; a Firestore location is not a guarantee for all Firebase services.

Official sources checked:

- [Firestore locations](https://firebase.google.com/docs/firestore/locations)
- [Firestore pricing and billable operations](https://firebase.google.com/docs/firestore/pricing)
- [Firestore quotas](https://firebase.google.com/docs/firestore/quotas)
- [Transactions](https://firebase.google.com/docs/firestore/manage-data/transactions)
- [AWS Lightsail regions](https://docs.aws.amazon.com/lightsail/latest/userguide/understanding-regions-and-availability-zones-in-amazon-lightsail.html)
- [AWS Lightsail pricing](https://aws.amazon.com/lightsail/pricing/)
- [Firebase pricing](https://firebase.google.com/pricing)
- [Identity Platform pricing](https://cloud.google.com/identity-platform/pricing)
- [R2 pricing](https://developers.cloudflare.com/r2/pricing/)
- [R2 data location](https://developers.cloudflare.com/r2/reference/data-location/)

## Firestore model

All collections below are top level unless a subcollection is specified. IDs are opaque, except unique-key reservation documents. No company document contains its invoices. All source financial records have `schema_version`, `actor_uid`, `created_at`, and integer `*_fils` fields. Quantities use integer thousandths (`qty_milli`), so one stem is 1000, 1.25 bunches is 1250. Documents never contain binary attachments or credentials.

| Collection | Key / main fields | Purpose and queries |
|---|---|---|
| users | Firebase UID; active, name, role, branch_ids, channel_ids, permissions | Verified profile; MVP general access, future scopes |
| channels | ID; bilingual names, group, active, commission_bps | Wholesale, direct, online; editable configuration |
| branches | ID; channel_id, warehouse_id, bilingual names, active | Locations; channel equality |
| warehouses | ID; bilingual names, active | Independently extensible stock locations |
| customers | ID; bilingual names, prefix, active | Company identity across branches; prefix generated from the name on creation |
| invoice_prefixes | Uppercase prefix; customer_id | Atomic uniqueness; retired prefixes stay reserved |
| invoice_prefix_allocations | Initials; last_suffix | Transactional cursor for automatic suffix allocation, separate from official invoice counters |
| products | ID; barcode, bilingual names, kind, unit, price_fils, cost_fils, active, branch_ids | Filtered catalogue; raw and finished goods |
| product_barcodes | Numeric barcode string; product_id | Global uniqueness, leading zeros preserved |
| price_lists | Hash of scope/product; product_id, customer_id or channel_id, price_fils | Customer price > channel price > base price |
| boms | Finished product ID; bounded components, version | Production recipe snapshots |
| production_batches | Operation ID; recipe snapshot, warehouse_id, qty_milli, costs | Immutable source for production movements |
| inventory_balances | Hash of warehouse/product; qty_milli, value_fils | Rebuildable quantity and moving-average cost projection |
| inventory_moves | Operation/line ID; product_id, warehouse_id, delta_milli, value_delta_fils, reason, source_id, actor_uid | Append-only stock ledger; product/date queries |
| invoice_counters | customer ID or shared-pos; last_value | Company-wide sequence, shared POS sequence |
| invoices | Operation ID; number, prefix, customer/channel/branch/platform snapshots, totals, payment, source lines | Immutable issued source; date and scope queries |
| invoices/{id}/lines | Stable line index; product snapshot, quantity, price, discount, historical cost | Written with header and ledger; bounded duplicate snapshot on header for reads |
| invoice_state | Invoice ID; cancelled, returned quantities, refunded totals | Mutable projection; source invoice never edited |
| cancellations | Invoice ID; reason, reversal snapshot | One reversal per invoice; number reserved |
| returns | Operation ID; invoice_id/number, branch, condition, reason, refund_fils | Refunds for both conditions; stock restored only if good |
| damaged_stock | Operation ID; product, quantity, cost, reason | Separate from sellable stock; source damage/return references |
| suppliers | ID; bilingual names, active | Supplier catalogue |
| purchases | Operation ID; supplier, lines, amount_fils, warehouse_id | Receipt updates stock atomically |
| supplier_payments | Operation ID; supplier, amount_fils, payment_method | Immutable payment history |
| supplier_balances | Supplier ID; outstanding_fils | Rebuildable projection; no overpayment in MVP |
| expenses | Operation ID; date, description, category, amount_fils, method, receipt_file_id | Operational expenses, date range |
| file_metadata | Opaque ID; object_key, type, size, uploader, status | Never a permanent public or presigned URL |
| operations | Hash of actor/action/idempotency key; request_hash, result | Atomic deduplication, different payload => 409 |
| audit_logs | ID; actor, action, entity, timestamp | Append-only; transaction audits committed with source |
| integration_settings / sync_jobs | Platform ID / job ID; approved status, secret reference, cursor | No secret values; adapters disabled pending access |
| report_snapshots | Date/scope/version | Future reconciled projections; do not treat as source |

In MVP, at most 40 distinct invoice/purchase lines, 40 production components, and 1000 quantity units per item. Operations reject larger requests and require splitting before numbering. This keeps documents under the 1 MiB cap and requests under 10 MiB; transactions have 270s total/60s idle limits. The application also keeps writes well below a conservative 500-write budget (the current quota's 500 field transformations is a per-document limit, not a universal transaction write guarantee). All reads occur before writes. Do not loop commits for one invoice. Large imports should be staged as validation jobs, then issue separately atomic invoices; no partial official invoice.

Queries: invoice and return ranges use `created_at` / `at` with half-open UTC bounds converted from Kuwait days. List pages use bounded pages and document cursors. Reports aggregate bounded date ranges and refuse oversized results rather than silently returning partial totals. Per-channel/branch reports filter authorized records before disclosure. Composite indexes live in `firestore.indexes.json`. Do not run an unbounded annual invoice scan for every dashboard refresh. Comparison queries should use daily snapshots after reconciliation jobs are operational; MVP comparisons use bounded source queries and signal limits.

Planning reads/writes for 100 invoices/day, 5 distinct lines: roughly 20–35 reads and 20–30 writes per sale including token profile, product, price, stock, sequence, line, movement, state, operation and audit documents. 3000 sales/month: about 60k–105k reads and 60k–90k writes before returns, lists and reports. A 500-product catalogue read by 20 devices five times/day costs 1.5m document reads/month, so catalogue caching matters more than invoice headers. Index reads, retries, backups, egress and storage incur additional costs. Free tier allowances are per day and do not imply free backup/PITR. Disable indexing large invoice/recipe snapshots and metadata maps; retain query fields.

## Money, inventory, numbering, and retries

- KWD uses integer fils (1000 per KWD), displayed to 3 decimals. API accepts integer fils. Any legacy KWD decimal is converted using Decimal, rejecting more than 3 decimals; never store binary floating point amounts. Quantities use fixed integer thousandths.
- POS quantities accept whole units from 1 to 1000; the API requires sales `qty_milli` to be a multiple of 1000. The POS quantity field uses integer steps and permits a temporarily empty value while editing, with checkout disabled until every quantity is valid. Invoices, receipts and inventory displays omit trailing decimal zeroes; actual fractional quantities on older records and raw-material movements retain their precise values. KWD amounts keep three decimals.
- Percentages use integer basis points, 10000 = 100%. Round half up at each line's gross, then at invoice discount. Allocate discount proportionally by largest remainder with stable line-order tie breaking; allocated discounts sum exactly to the invoice discount.
- Inventory uses weighted-average book value per warehouse. Partial stock issues allocate value proportionally with half-up rounding; the final issue consumes the remaining value. Production transfers raw book value into finished stock; purchases add actual cost. Sales snapshot issued cost; changing catalogue cost cannot rewrite COGS. Good returns restore the original allocated cost; damaged returns reverse revenue but retain original COGS. Standalone damage reduces inventory and is an expense/loss. Transfers move the same book value between warehouses.
- No negative available stock. API validation failures retain the open cart for review; uncertain outcomes reuse the original key on manual retry. Do not silently change totals or sell the same stock twice.
- Every invoice with a selected customer/company uses that customer's reserved prefix and `invoice_counters/customer:{id}`, regardless of wholesale/direct/online channel or paid/on-account method. The transaction increments the company counter, assigns `TGL#01`, and writes header, lines, stock, movements, operation and audit together. All branches and channels share that customer's sequence. Wholesale still requires a customer. Company prefixes are unique case-insensitively; POS is reserved. Prefix changes do not change counter identity or historical snapshots. Retired prefixes remain reserved.
- Customer creation automatically generates its prefix: multiple English words use their initials (`The Green Leaf` → `TGL`); a single word uses up to three letters (`Trolley` → `TRO`). Accents are normalized and names without Latin letters use `CUST`. Matching initials receive numeric suffixes (`TGL2`, `TGL3`), reserved atomically with the customer. The assigned prefix is returned and displayed after saving. Editing a name without an explicit API prefix override keeps its existing prefix and sequence. Customer creation reserves no official invoice number; the first customer-linked sale receives `PREFIX#01` in the sale transaction.
- Direct and online walk-in sales without a selected customer share `shared-pos`, yielding `POS-00001`. Cancelled numbers remain reserved. Already-issued invoices keep their original numbers, including older customer-linked POS invoices; retrying an already-committed operation returns its original result without renumbering or stock changes. No independent `next_number()` call occurs in business writes. Serialization on one customer counter is intentional at this volume. Firestore retries contention; after exhaustion return retryable failure and reuse the same idempotency key. If throughput requires preallocation later, strict consecutive chronological numbering must be revisited explicitly.
- Every mutating financial request requires `Idempotency-Key`. Deduplication is scoped by actor and action, hash-bound to a canonical payload. Source IDs derive from that operation. All retry attempts return the original result; key reuse with another payload is rejected. Audit writes are part of the same transaction, avoiding a successful sale followed by a failed standalone audit response.
- Issued sources are immutable. Cancellation and return events reverse source effects; invoice state and stock balances are projections. Cancel after any return is rejected. Cumulative returns cannot exceed original quantity or net price, including discounts. Unlinked returns require an explicit refund and cost snapshot, reason, and manual review.

## API outline

All routes except health require a valid Firebase ID token and active provisioned user. MVP authorization grants general application access. User administration stays a separate trusted control-plane action. Future RBAC is an explicit deployment setting after core acceptance.

| Area | Endpoints |
|---|---|
| Identity | GET /auth/me; trusted CLI bootstrap; /users admin control plane |
| Configuration | GET/POST/PATCH /channels, /branches, /warehouses, /customers, /suppliers |
| Catalogue | GET/POST/PATCH /products; GET/POST /price-lists; PUT /boms/{product_id} |
| POS | POST /invoices; GET /invoices; GET /invoices/{id}; POST /invoices/{id}/cancel |
| Inventory | GET /inventory/balances; GET /inventory/moves; POST /inventory/produce, /adjust, /transfer, /damage |
| Operations | GET/POST /returns, /purchases, /supplier-payments, /expenses |
| Reporting | GET /dashboard, /reports/branches/{id}, /reports/channels/{id}, /reports/financial |
| Export | GET /exports/report.xlsx; printable invoice/detail and browser Save as PDF |
| Files | POST /uploads/presign; POST /uploads/{id}/complete; GET /uploads/{id}/download-url |
| Recovery | Trusted backup/export/reconciliation CLI; no public restore route |

## API-only operation

Current scope is API-only at the user's request. Checkout calls the invoice endpoint directly with a UUID idempotency key. Official numbering and success appear only after the server confirms the transaction. There are no local business queues, catalogue/profile caches, held carts, temporary receipts, background retries or synchronization controls. API failures leave the cart in the open page. A definite validation failure releases the request key so the employee can review and edit; uncertain network/timeout/408/429/5xx results retain the original body and key in memory, lock editing, and allow only an explicit manual retry. The server's operation record returns the original invoice after a lost success response. Reconnection and reload do not post data. Closing/reloading an uncertain checkout discards its in-memory request; check server invoices before recreating it. Older device queues are not read, submitted or deleted by this version. Firebase authentication persistence and language preferences remain separate from business data. A service worker caches application assets only and never authenticated API requests. Offline business operation is deferred.

## Reports and reconciliation

Gross = sum issued line gross, less cancellation reversal gross in the cancellation period. Discounts = allocated issued discounts less cancellation discount reversals. Returns = all refunds (both good and damaged). Net sales = gross − discounts − returns. Platform commissions are separately snapshotted; no contractual commission is invented. Net revenue = net sales − commissions. COGS = historical issued cost − cancellation reversals − good-return cost restorations. Gross profit = net sales − COGS. Net profit = net revenue − COGS − operating expenses − standalone damage loss. Flower stock purchases capitalize inventory; entering them again as an operating expense double counts costs. Supplier outstanding = purchases − supplier payments; do not label it customer receivables. MVP sales are fully paid; credit/customer receivables require an additional settlement workflow.

Cancellation-period reporting preserves prior-day issued totals instead of rewriting history. Zero tax is not a legal conclusion: tax is disabled, and enabling tax requires confirming Kuwait requirements and adding tested configuration and calculation. Reconciliation recomputes ledger quantity/value, supplier balances, invoice allocations, refund ceilings and report totals from immutable records. Any mismatch is a reported exception, never a silent automatic ledger edit.

## Security and threat review

| Risk | Control / acceptance evidence |
|---|---|
| Forged/expired identity | Firebase Admin token verification with revocation check; no custom passwords |
| Direct database bypass | Firestore deny-all browser rules; Admin SDK routes still authorize |
| Duplicate/partially committed sale | Atomic operation marker, numbering, stock and source; crash/retry tests |
| Stale prices / overselling | Expected price/total check; explicit API conflict; transactional nonnegative stock |
| Prefix or barcode collision | Unique reservation document in same transaction |
| Object disclosure | Private bucket, 5-minute object-specific URLs, attachment ownership and safe disposition |
| Malicious upload | Extension/MIME/size checks, magic-byte validation, random key, quarantine before ready |
| Presigned PUT reuse | Upload to staging key, promote validated bytes to independent final key; presign expiry does not make same-key overwrite safe |
| Role/scope bypass later | Explicit mode, server checks, dedicated scope tests; no frontend-only authorization |
| Secret theft | Workload identity federation on AWS where practical; restricted secret store fallback, 90-day rotation and revocation drill |
| Abuse / sensitive logs | Request-size limit, rate limiting, safe errors, no tokens or customer payloads in logs; distributed edge limit before scale out |
| Compromised Admin account | Separate IAM for runtime, backup and deploy; no delete privileges for financial source collections where IAM permits |

Use TLS at reverse proxy, restrictive CSP, HSTS after domain validation, exact CORS origins, dependency updates and monitored authentication failures. Rate limiting in one process is insufficient across multiple replicas; configure AWS WAF/edge limits before scaling. Source immutability is application-enforced; privileged cloud administrators remain a trust boundary. Independent immutable backups reduce that risk.

## Backup, retention, export and recovery

Retention proposals require business/legal confirmation: financial source and related attachments 7 years; audit 7 years; disabled users pseudonymized where permitted; operation keys retained with their sources; pending uncompleted uploads 24 hours. The current client does not persist business requests. Older device records require a separately authorized reconciliation/migration. No production deletion job should be enabled before approval of actual retention requirements.

Schedule daily Firestore managed backups with up to 14-week retention, plus daily managed exports to a private GCS bucket. Backup/PITR require billing; PITR is a distinct feature. Copy exports and R2 files daily into an independent account with immutable dated manifests and SHA-256 verification. R2 bucket locks exist; do not assume full S3 Object Lock compatibility or object versioning. Use unique immutable final keys and separate backup copies; a replication of deletions is not a backup. Backups need secrets, index definitions, rules, Firebase project metadata and Auth user exports in addition to database records. Secure Auth exports as highly sensitive.

Target (not achieved): 24-hour RPO, 8-hour RTO. Online recovery/PITR may improve RPO after configuration and a drill. Restore into a separate Firebase project/database and new R2 bucket, verify hashes/counts, run reconciliation, authenticate a test user, check sample PDFs and purchases/returns, then switch API configuration. Do not overwrite the live database during a drill. Test quarterly; record actual RPO/RTO and recovery evidence. Export: page every collection/subcollection into typed JSONL (timestamps preserved), export Auth with the trusted Firebase CLI, download ready attachment objects to their opaque keys, emit manifest and hashes, verify, encrypt archive, transfer to ANNCY. Never include active secrets in export. See `OPERATIONS.md` for executable/local tools and cloud actions that remain unconfigured.

## UI specification (Figma-ready; not an editable Figma file)

Desktop frame 1440px: 232px botanical sidebar, 32px content margins, 12-column grid with 20px gutters. Tablet POS 1024px: catalogue and 340px cart; mobile below 800px: scrollable navigation and stacked cart. Palette: botanical #164B3B, ivory #F7F6F0, white #FFFFFF, rose #A45D70, ink #172E25, muted #607068. Body system font with Arabic-capable fallbacks, 14–16px; headings 24–32px. Logical CSS properties, document lang/dir set on startup and language switch; money/barcodes/reference numbers isolated LTR. 44px touch targets, visible labels and focus, accessible alert/status states; never communicate status only by color.

Reusable elements: primary/secondary/danger buttons, labeled fields, date and scope selectors, sortable/filterable tables, metric cards, empty/error/loading/success states, confirmation/reason fields for reversals, status badges, invoice paper layout, and attachment control.

| Screen | Layout and main interaction |
|---|---|
| Dashboard | Kuwait date, day/week/month, clickable metric cards, separate wholesale/direct/online cards, comparison chart |
| POS | Channel + branch + optional company, search/scanner, image tiles, quantity cart, discounts, cash/bank/cheque, complete/hold/cancel |
| Company checkout | Company selection shows prefix preview `TGL#…` in every channel (never promise next number); wholesale requires a company |
| Invoices | Bounded date list, search, immutable detail, cancellation reason, print / Save as PDF |
| Products | Bilingual names, numeric barcode, kind/unit/category, cost/selling price, optional private image, branch availability |
| Pricing | Product, customer or channel, fixed KWD price, editable/deactivatable entries |
| Inventory | Warehouse balances, quantity and book value, drill-through ledger, reasoned adjustment/transfer/damage |
| BOM / production | Finished product, bounded raw components, produce quantity, costed movement summary |
| Returns | Original invoice, line, quantity, returning branch, good/damaged, reason, refund result |
| Configuration | Channels/branches/customers/warehouses; activate/deactivate; automatically assigned company prefixes |
| Suppliers / purchases | Supplier list, receipt lines/costs, payments and outstanding totals |
| Expenses | Date/category/description/amount/method, private optional receipt |
| Reports | Date range and scope, separate revenue/cost/commission/expense rows, source drilldown, Excel/print |
| Identity | Firebase email/password sign-in, current profile; no public employee registration |
| Settings | Profile, language and connection status; business transactions use the API directly |

## Delivery estimates and gates

Assume one experienced developer, an available business reviewer, 100 invoices/day, 500 products, 20 staff, 5 lines/invoice, no existing data migration, and responsive web rather than native mobile. Estimates are planning ranges, not a commercial quote or a claim this session supplies weeks of operational validation.

| Milestone | Estimate | Acceptance gate |
|---|---|---|
| 1 Setup / Firebase / configuration | 1–2 weeks | Real project sign-in, profiles, active branch/channel CRUD |
| 2 Catalogue / pricing / indexes | 1–2 weeks | Barcode collision, price precedence, validated image |
| 3 POS / company sequence | 2–3 weeks | Concurrent numbering, retry safety, cancellation, printed invoice |
| 4 Inventory / BOM | 2–3 weeks | Purchase-to-production-to-sale book value reconciles |
| 5 Returns / suppliers / expenses | 1–2 weeks | Discounted partial return, damaged return, payment ceiling |
| 6 Reporting / export / backup | 2–3 weeks | Accountant reconciliation, Excel/PDF, restore drill |
| 7 API checkout and core E2E | 2–3 weeks | Direct writes, API errors, manual idempotent retry and no background submissions; offline features deferred |
| 8 Later RBAC | 1–2 weeks | Server permissions and cross-scope denial after core passes |
| 9 Arabic / training / handover | 1–2 weeks | Arabic review, printer/tablet trial, ANNCY-owned accounts |

Approximately 13–22 developer weeks, 520–880 hours. At an assumed $30–$60/hour: $15,600–$52,800 excluding integration, tax, migration, hardware and support. A local implementer's rate may differ.

Recurring cost inputs: R2 Standard $0.015/GB-month, $4.50/million Class A, $0.36/million Class B, no internet egress fee; free allowance currently 10 GB-month, 1m A and 10m B. Example 30 GB storage, 20k A, 100k B: about $0.30/month after that allowance, before independent backups and other services. Identity Platform email tier is free through 50k MAU; phone/MFA messages and other providers differ. Lightsail container Small is listed at $15/node-month with 1GB/0.5 shared vCPU; Medium $40/node-month with 2GB/1 vCPU. These are published tier inputs, not a selected production sizing. Region/capacity and billed currency must be verified in the account. Firestore rates depend on selected location; budget using `(reads/100k × regional read price) + (writes/100k × regional write price) + storage + index reads + network + backup/PITR`. No unverified regional unit rate is asserted. Planning allowance for compute, Firestore, monitoring, DNS and independent backups: $40–$150/month for a small single-server pilot; HA and support are extra. Capture actual calculator quotes before purchase.

Platform adapters, only after written access: Talabat 40–100 hours, Deliveroo 40–100, Keeta 40–120, Jahez/Snoonu 40–120 each after documentation discovery, ANNCY website 24–80 after identifying its technology. At the assumed rate each is hours × $30–$60; vendor fees, certification waiting time, support and portal approval are excluded. Unknown API access can make an estimate invalid. See `PLATFORM_RESEARCH.md`.
