# Milestones and acceptance evidence

Updated: 18 November 2026. “Implemented” means code exists; “verified locally” does not mean verified against cloud services or accepted for live business use.

| Milestone | Implemented | Verification / remaining gate |
|---|---|---|
| Design package | Architecture, Firestore/query/index design, endpoints, numbering, ledger/BOM, threat review, recovery, API discovery, Figma-ready specification, estimates | `DESIGN.md`, `PLATFORM_RESEARCH.md`; no editable Figma artifact |
| 1 Setup / identity / configuration | Firebase token verification, provisioned profiles, MVP general business access; channel/branch/warehouse/company/supplier CRUD | Existing identity unit tests pass. Actual Firebase sign-in and deployment still require account configuration. User administration stays restricted. |
| 2 Products / pricing | Numeric barcode reservation, integer-fils catalogue, private image flow, live branch assignment, optional starting stock saved atomically with product creation, customer > channel > base price | Price/branch validation and opening-stock atomicity, rollback and idempotent-retry tests pass; R2 and index deployment still need cloud acceptance |
| 3 POS / invoices | Explicit paid-in-full/on-account selection, paid/outstanding preview, discounts, unique company prefixes, company-wide numbering, shared POS counter, cancellation reversal, immutable invoices, newest-first journal, printing/PDF | Checkout, invoice journal/search/error states, manual duplicate-safe retry and PDF verified in Edge demo. Prefix allocation, collision/rename and numbering covered by local tests. Real Firestore contention still requires cloud/emulator verification. |
| 4 Inventory / BOM | Warehouse book-value ledger, purchases, raw consumption, finished output, reasoned adjustments, damage and transfers | Purchase → production → sale → return and ledger reconciliation pass locally |
| 5 Operational records | Linked good/damaged returns, cumulative refund ceilings, explicit unlinked-return endpoint/UI, suppliers/payments/expenses | Local transaction tests; manual unlinked cost is flagged as estimated. Supplier attachments and settlement reconciliation need further polish. |
| 6 Dashboard / reports / export / recovery | Separate wholesale/direct/online totals, source drilldown, costs/commissions/refunds/expenses, Excel, browser PDF, atomic transaction audits, export and reconciliation CLI | Local report/OOXML tests and browser PDF pass. Scheduled cloud backups, point-in-time reporting, independent-copy automation and restoration remain unconfigured. |
| 7 API-only checkout | Direct API writes, official confirmation, cart retention on errors, manual idempotent retries; application-asset service worker only | Local business queue, sync, held carts and cached business data removed at user request. Browser verification covers errors, lost responses, manual retries and no background/reconnect/reload submissions. Offline business operation is deferred. |
| 8 Core cloud E2E | Locally exercised business paths | Pending real Firebase/Firestore/R2 exercise, printer trial, injected commit failures and contention/load test |
| 9 Roles / branch restrictions | Existing role/scope fields and helpers retained for future work | Deliberately not enabled. Every active MVP user has general business access. Configurable permissions/warehouse scopes must be completed and tested after core cloud E2E. |
| 10 Platform integration | Official research and manual online-channel entry | No live adapter or platform access is claimed. Requires written vendor access and suite/schema confirmation. |
| 11 Language / handover | English/Arabic screen labels, startup RTL, logical layouts, number isolation, design specification, run/training/recovery guides | Edge RTL and tablet-width layout checked. Human Arabic review, physical printer tests, actual staff training and ownership sign-off remain. |

## Reproducible local checks

Latest backend result: **112 passed, 1 skipped**. The skipped check requires a running Firestore emulator; no cloud contention test is reported as passed. Company numbering tests cover selected customers across all channel groups, independent walk-in counters, concurrency, cancellation and safe replay of earlier POS invoices. Seven frontend quantity/error-formatting checks run with `npm test`. Production Angular build and the Edge workflow check pass. The installed test client emits an upstream deprecation warning; it does not affect these results.

From backend: `.\.venv\Scripts\python.exe -m pytest tests -q`.

From frontend: `npm run build` and `npm run build:demo`. With the dedicated demo servers running, `node scripts/browser-check.mjs` uses the installed Edge browser, a separate headless profile and local-only DevTools. It checks sign-in, all 13 channels, direct checkout, cart retention on API failures, manual retries after lost responses without duplicate insertion, no local business database/background submissions, SOA, tablet/mobile navigation, Arabic direction, Excel/PDF generation and uncaught browser exceptions. It writes screenshots and sample exports into ignored `.qa/`.

## Cloud acceptance checklist (must still be performed)

- [ ] ANNCY owns projects, accounts, domain, source and billing; selected residency/pricing documented.
- [ ] Email/password sign-in, expired/revoked tokens, disabled profiles and direct-client Firestore denial verified.
- [ ] Two employees concurrently issue wholesale invoices for one company across branches; unique consecutive numbers and one stock issue per idempotency key.
- [ ] Timeout after commit retried with same key returns the original invoice/payment/return without another movement.
- [ ] Prefix/barcode collision and counter contention tested in real Firestore; all declared query/index paths exercised.
- [ ] Real private R2 upload, malformed content rejection, staging overwrite isolation, expired URL and exact-origin CORS tested.
- [ ] Purchase/production/sale/cancellation/partial good+damaged return reconcile quantity, book value, supplier balance and financial reports.
- [ ] Price change/insufficient stock produces a visible API error with the cart retained. Reconnection/reload does not automatically submit any sale, and uncertain manual retries return the original invoice.
- [ ] Print/PDF approved on the business's actual English/Arabic printers; Excel opened in its accounting software.
- [ ] Backup schedules, independent copies and alerts configured; restore into a separate project passes reconciliation and attachment checks.
- [ ] AWS TLS, secrets/workload identity, edge rate limits, logs and monitoring deployed and reviewed.
- [ ] Staff trained; owner accepts the demonstrated workflows; only then schedule permission and approved integration phases.
