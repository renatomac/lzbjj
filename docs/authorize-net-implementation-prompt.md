# Implementation prompt: secure Authorize.net member payments

Copy this document into an implementation task with access to this repository. Companion research: `docs/authorize-net-payment-research.md`. Research date: November 12, 2026.

## Assignment

Act as a senior Django payments engineer. Implement and test a secure, accessible, understandable credit-card payment workflow for this academy CRM using its existing Authorize.net account. Deliver working code, migrations, tests, operational documentation, and precise verification evidence. Prioritize correct money movement, protection of member data, and recoverability over cosmetic customization.

Treat the requirements below as proposed project requirements. Recheck gateway contracts against official documentation when implementing. Do not claim that passing tests proves PCI compliance or eliminates all fraud. Work in sandbox by default; production charges and deployment require an explicit release decision.

## 1. Inspect and preserve the existing system

Read applicable repository instructions and inspect these areas before changing code:

- `api/authorize_net.py`, `api/authorize_net_views.py`, `api/urls.py`.
- `api/transaction_reconciliation.py`, `api/transaction_sync.py`.
- `crm/models.py`: `Member`, `Payment`, `Transaction`, `TransactionAllocation`, `PayerLink`, plans and membership fields.
- `crm/services/billing.py`, `crm/services/membership_billing.py`.
- `crm/management/commands/sync_authorize_net_payments.py`.
- Billing templates, member login/guardian authorization, notifications and scheduled jobs.
- `api/tests.py`, `payments/tests.py`, `crm/test_manual_payments.py`, `crm/test_membership_billing.py`, `notifications/test_payment_overdue.py`.
- `capstone/settings.py`, `capstone/test_settings.py`, dependency versions and CI.

Preserve manual payments, historical allocations, member matching review, and settled-revenue reports. Existing dues estimates must not become retroactive charge instructions. Introduce an explicit effective date and reviewed opening balances for invoice migration.

Fix the observed public payment endpoints, permissive `payment_verified` check, raw response exposure, and environment/host ambiguity before enabling collection. Assess whether the existing SDK or httpx adapter is the better maintained fit; use one coherent adapter, not parallel implementations with different rules. Keep unrelated work intact.

## 2. Architecture and security invariants

Use Accept Hosted full-page checkout for v1. Django determines the obligation and requests the hosted form token; the customer enters card details at Authorize.net. Use authenticated customer profiles for saved cards only after explicit consent. Defer embedded checkout unless there is a concrete requirement.

Required invariants:

1. PAN, CVV, track data, and PIN data must never be accepted into Django payment forms, stored, logged, queued, emailed, or included in analytics, crash reports, screenshots, or support exports. Card entry and updates occur only in gateway-hosted interfaces. Do not build a staff card-number entry form.
2. The server owns amount, supported currency, payer, beneficiaries, invoice, discounts and period. Use `Decimal` or integer minor units throughout financial logic; serialize money as decimal strings. Reject nonfinite, negative, malformed, overprecision, and unsupported values.
3. A browser return, query parameter, transaction ID, API-level `Ok`, or subscription creation response cannot mark an obligation paid. Verify the relevant gateway transaction and expected obligation.
4. Only the correct payer/authorized guardian or specifically permitted staff can access or initiate an operation. Profile IDs, names, and historical payer matches are not authorization credentials.
5. One financial fact is posted once, regardless of duplicated jobs, callbacks, syncs, or browser requests. Refunds and reversals preserve history.
6. An uncertain charge outcome is `unknown/reconciling`, not a decline and not permission to charge again.
7. Authorization, capture awaiting settlement, settlement, fraud hold, decline, void, and refund remain distinct. Financial reporting and membership access use explicit, separately documented policies.
8. Exactly one scheduler owns recurring collection for a billing agreement. A stored card is not autopay consent.

Describe these invariants and trust boundaries in a short design note before implementation. General payment verification principles: [OWASP](https://github.com/OWASP/CheatSheetSeries/blob/master/cheatsheets/Third_Party_Payment_Gateway_Integration_Cheat_Sheet.md).

## 3. Data model and migrations

Reuse existing models where their semantics fit; add explicit entities where needed:

- Billing account/payer with verified guardian-to-student permissions, independent of student login ownership.
- Invoice/obligation with immutable monetary snapshot, period, beneficiary allocations, supported currency, due date, version, and outstanding balance.
- Payment attempt with opaque UUID, actor, invoice version, idempotency key/request fingerprint, environment/merchant scope, correlation reference, gateway transaction ID when known, timestamps, and lifecycle state.
- Saved payment-method reference with gateway profile IDs, verified owner, brand/last four and permitted display metadata. No full card number/CVV. Isolate sandbox references from live references.
- Versioned card-storage and recurring-billing consent records, withdrawal time, agreed amount or calculation terms, schedule, and cancellation terms.
- Durable webhook inbox, reconciliation work items, transactional notification outbox, and restricted audit events.
- Refund/void operations linked to original transaction; partial refund allocations and cumulative reserved/refunded amounts.
- Recurring agreement with collection owner (`ARB` or CRM), effective dates, next period, gateway subscription ID where relevant, and lifecycle state.

Use database uniqueness/check constraints and transactions for idempotency, nonnegative allocations, one obligation per agreement/period, and unique gateway identities within environment/merchant. Validate cross-row allocation sums atomically. Keep financial/audit history from disappearing through cascaded member deletion. Review retention and access to legacy `raw_response`; new records use an allowlist. Plan a reversible migration and reviewed backfill without duplicate revenue or automatic charges.

Model invoice balance and transaction lifecycle separately. Do not overwrite a settled sale with a negative refund or count both a refund and a status change as two reversals. Preserve original amount, refunded amount, net amount, capture date and settlement date independently.

## 4. Checkout and member experience

Implement authenticated, CSRF-protected initiation and authorized status/receipt endpoints. Do not accept arbitrary charge amounts or unowned gateway IDs from the browser.

Flow:

1. Show an accessible review page: payer, students, billing period, itemized amount, amount already paid, exact total, and separate optional storage/autopay consent.
2. On POST, recheck authorization, invoice version, balance, eligibility and active collection reservations. Atomically create/reuse the attempt. Same key/same request returns the same operation; changed payload with the same key is a conflict.
3. Create the hosted token with a server-selected amount, reference, and allowlisted return/cancel URLs. Submit it by POST to the environment's gateway-hosted page. Tokens are short-lived sensitive capabilities; exclude them from URLs, logs, analytics and persistent browser storage.
4. Return to an authorized status page. A server worker resolves the outcome and the page polls with backoff and a bounded waiting UI. The user can close the page and later recover the same status from billing history.
5. Show accurate states: payment received/awaiting settlement, settled, under review, declined, or still checking. Avoid telling users to retry an unknown payment. Send one receipt per actual event, after durable recording.

Accept Hosted tokens are valid for display for 15 minutes; handle expiry without losing the local attempt. This does not prove an already-open form can no longer submit. Require CVV for fresh card entry where supported, collect appropriate billing address/ZIP, and disable bank-account and partial-authorization flows unless explicitly implemented. Configure saved-card UX to honor consent; if hosted options cannot guarantee the desired choice, provide a separate opt-in profile flow. Verify actual gateway field behavior in sandbox. [Accept Hosted contract](https://developer.authorize.net/api/reference/features/accept-hosted.html)

Do not open a second unresolved checkout for the same obligation. Browser cancel/back/close is abandonment, not a gateway void. Before replacing a session, reconcile available evidence and document residual late-submission risk. Handle two genuine gateway charges against one invoice as an overpayment requiring review; never silently credit the obligation twice or lose the second transaction.

Provide mobile layouts, keyboard operation, visible focus, descriptive buttons such as “Pay $120.00,” readable errors, live status announcements and no color-only statuses. Test the actual hosted handoff on mobile Safari and Chrome. Exclude session replay and advertising scripts from billing surfaces. For a future iframe version, validate message origins, source windows, schemas and correlation identifiers, and supply a full-page fallback.

## 5. Gateway adapter and unknown outcomes

Validate configuration at startup: accepted environment values, exact HTTPS API and hosted-form hosts, credentials, currency configuration, webhook key, and feature flags. Do not allow arbitrary gateway URL overrides in production or fall through to live on an unknown environment name. Keep API authentication and webhook-management authentication appropriate to their respective APIs.

Provide typed operations and results for hosted checkout, transaction details, settled/unsettled reporting, profile management, and optional ARB/refunds. Parse API result and transaction result separately. Validate malformed JSON, missing fields, `transId=0`, and unexpected statuses as failures/unknowns, not success.

Remove generic automatic retries from money-moving operations. A timeout, connection drop, or server error after dispatch may hide a successful charge/refund. Persist the attempt before dispatch; after ambiguity, reconcile using available transaction/reference data and time windows. A negative immediate lookup alone is not proof of failure. If lookup cannot conclusively resolve it, hold the operation for review rather than resubmit. Read-only operations may use bounded exponential backoff with jitter.

Do not hold database locks during network calls. Reserve work atomically, call the gateway, then finalize atomically. A worker lease expiring must not automatically resend an unresolved money-moving operation. Add crash recovery between each stage. Use gateway `duplicateWindow` only as defense in depth, not an application idempotency key; `refId`/invoice references are correlation data, not a guaranteed uniqueness mechanism. Refund eligibility depends on original transaction state and processor limits. [Transaction API](https://developer.authorize.net/api/reference/features/payment-transactions.html)

## 6. Webhooks and reconciliation

Implement a dedicated HTTPS webhook endpoint; only this machine endpoint may be exempt from CSRF. Verify `X-ANET-Signature` using HMAC-SHA512 over the exact raw body with the configured Signature Key and constant-time comparison. Validate key decoding and header format against official samples and a known-good sandbox delivery. Reject invalid authentication before processing. Deduplicate by notification ID and scope. [Webhook contract](https://developer.authorize.net/api/reference/features/webhooks.html)

Durably save an allowlisted inbox item before HTTP 200; return a retryable error if durable persistence fails. Asynchronously fetch authoritative details, validate reference/amount/owner/environment, and apply the shared state transition service. Recover inbox work even if queue publication fails. Signed unknown event types can be recorded and ignored safely.

Handle late events, reordering, delivery replay, unavailable transaction details, held transactions, and changes made in the Merchant Interface. Do not impose a short timestamp freshness rule that rejects legitimate delayed retries. Do not assume every decline or settlement has a webhook. Periodically reconcile unsettled transactions, settled batches, refunds, stale unknown attempts, and subscriptions using pagination, overlap windows, and recoverable checkpoints. Confirm supported event names in official docs; do not invent a settlement event.

Both webhooks and the existing importer must converge through one persistence/state-transition path. Preserve reviewed historical allocations. Never rematch a new known invoice by cardholder-name heuristics. Quarantine inconsistencies. Monitor last successful sync, stale attempts, inactive webhook subscriptions, inbox backlog and mismatches. Support safe reprocessing by local record ID without another charge.

## 7. Saved cards, families and recurring payments

Use hosted profile-management interfaces to add/update cards, re-fetch sanitized profile metadata, and prove the local payer owns the associated gateway profile. A parent may pay for multiple students, but a sibling or another family must not inherit card access from a shared name. Prevent removal/replacement races with active attempts and explain impact on autopay. CIM references enable reusable gateway storage. [Customer profiles](https://developer.authorize.net/api/reference/features/customer-profiles.html)

Implement recurring collection behind a separate disabled-by-default flag. Inventory existing subscriptions and map each to an agreement before any activation. Choose ARB for supported fixed schedules; use a CRM-owned CIM scheduler only when documented requirements need variable schedules/amounts. Do not implement both as simultaneous collectors. Compare ARB date behavior to the academy's current monthly anniversary behavior, including month ends and time zones. Subscription creation is not proof of payment; an immediate signup charge and future recurring schedule must cover different periods. [ARB](https://developer.authorize.net/api/reference/features/recurring-billing.html)

Store explicit autopay consent and revocation; support permitted pauses, cancellations, expiration, card replacement, plan changes and family allocation changes. Changing a stored default card must not silently migrate another payer's agreement. Recheck balance and consent immediately before dispatch. Coordinate pay-now with scheduled collection: if either operation may already be dispatched, reconcile before starting the other.

Verify current customer-initiated/merchant-initiated stored-credential fields and processor requirements; retain appropriate network references where required. Do not fabricate universal 3-D Secure, wallet, or COF support. Never store CVV for recurring charges. [COF guidance](https://support.authorize.net/knowledgebase/article/KA-10435/)

Retry only conclusively failed, eligible payments under an explicit bounded policy consistent with processor/network rules. Hard declines, fraud holds, revoked consent and unknown outcomes cannot enter blind retry loops. Provide a secure update-payment-method route and a clear staff review queue. Do not add late fees, surcharges, or automatic membership suspension without existing documented business policy.

## 8. Staff operations and production hardening

Separate permissions for viewing billing, initiating charges, issuing refunds, reviewing fraud holds, and changing gateway settings. Use strong staff authentication and reauthentication for sensitive actions as supported by the application. Refunds require the original transaction, reason, explicit confirmation, remaining refundable amount, and immutable audit record. Restrict fraud release actions; do not auto-approve holds.

A gateway void applies only when supported for the current transaction state; recheck immediately before submission. Reserve pending refunds so concurrent requests cannot exceed the refundable balance. Timeouts remain unresolved until reconciled. Show “refund requested” versus “refund completed.” Define beneficiary allocations for partial family refunds.

Require TLS verification, secure session cookies, appropriate HSTS/CSRF/CSP/referrer/cache headers, escaped output, strict redirect allowlists, request size limits, rate limits and card-testing controls. Use account/payer and IP limits without treating an IP as identity. Keep secrets server-side in deployment secret storage; redact headers, request bodies, gateway error text and observability exports. Avoid blanket payload logging. Configure gateway AVS/CVV and fraud controls deliberately and record the configuration in the runbook.

Feature flags must stop new attempts/recurring dispatch while allowing receipt ingestion and reconciliation to continue. Alerts and dashboards must use opaque identifiers and sanitized data. Define a recovery owner, review queue, backup/restore behavior and key-rotation procedure. Reconcile external payments after database restore before resuming collection.

## 9. Required tests and acceptance assertions

Create executable tests for all applicable scenarios below. Split parameterized rows into meaningful cases. Add cases discovered during implementation and map each requirement to test names. Pure unit tests may mock the adapter; integration tests must exercise real database constraints and state transitions. A mocked suite alone is not sufficient evidence for gateway compatibility.

### Authorization, privacy and configuration

| ID | Scenarios | Required assertions |
|---|---|---|
| SEC-01 | Anonymous calls to existing verify/status/capture and new routes | Denied; no member/profile/gateway data and no gateway call |
| SEC-02 | Member A requests B's invoice, receipt, attempt or card; forged guardian relationship | Denied at object level, including list/export endpoints |
| SEC-03 | Staff roles, inactive users, revoked guardian access | Only permitted actions; revocation applies to subsequent requests |
| SEC-04 | CSRF, cross-origin submission, mutation via GET | No state or gateway mutation |
| SEC-05 | Tampered amount, student, currency, discount, invoice version or profile ID | Reject or use server-owned values; no unauthorized charge |
| SEC-06 | Missing credentials; typo environment; HTTP or foreign host; sandbox/live mismatch | Fail closed before network use |
| SEC-07 | Logs, exceptions, audit, queue, raw-response field, browser storage, telemetry | No secrets, PAN/CVV, hosted tokens or unnecessary PII; use synthetic sentinels |
| SEC-08 | XSS in member names, gateway errors and references; malicious return URL | Escaped UI and allowlisted redirects |
| SEC-09 | Flood initiation/status endpoints and repeated declines | Effective bounds, auditable throttling, no unbounded gateway traffic |
| SEC-10 | Missing/wrong signature, changed raw body, malformed header, rotated keys | Reject invalid deliveries; expected keys accept known-good fixtures |

### Money, identity and state

| ID | Scenarios | Required assertions |
|---|---|---|
| MONEY-01 | Zero, negative, NaN, infinity, excessive precision, maximum/overflow | Exact deterministic validation; no float arithmetic |
| MONEY-02 | Full/partial prior payments, adjustments and stale review page | Never collect more than permitted remaining balance |
| MONEY-03 | Family splits, rounding remainder, invalid beneficiary or negative split | Exact sum, authorized beneficiaries and preserved attribution |
| MONEY-04 | API Ok with decline/error/held; authorization-only; missing/zero transaction ID | No false paid status or settled revenue |
| MONEY-05 | Transaction belongs to another invoice/profile/environment; wrong amount | Quarantine; no credit or entitlement |
| MONEY-06 | Captured pending settlement, settled, settlement error, void and refund | Correct distinct transitions, dates, balances and access policy |
| MONEY-07 | Unknown gateway status or malformed response | Safe unresolved state; alert instead of guessed success |
| MONEY-08 | Duplicate gateway/import/local Payment representation | One revenue contribution; existing manual payments remain valid |
| MONEY-09 | Same transaction reused across two obligations | Rejected/quarantined; never double fulfillment |
| MONEY-10 | Unexpected partial authorization | No full payment/activation; preserve and resolve actual partial amount |

### Concurrency, retries and crash recovery

| ID | Scenarios | Required assertions |
|---|---|---|
| RACE-01 | Double-click, refresh, same-key replay | One attempt and one intended gateway initiation |
| RACE-02 | Same idempotency key with changed request | Conflict; original operation unchanged |
| RACE-03 | Different keys, simultaneous tabs/devices, two workers for same invoice | Database guard allows one unresolved collection reservation |
| RACE-04 | Customer pay-now races scheduled collection/manual payment | Shared guard/balance policy prevents a second dispatch where controllable |
| RACE-05 | Read/connect timeout, reset, HTTP 500/429 after dispatched mutation | No blind retry; unresolved attempt persists |
| RACE-06 | Gateway succeeds, response lost, worker crashes before local commit | Reconciliation records one financial event and one entitlement change |
| RACE-07 | Crash after reservation but before dispatch; stale worker lease | Recovery distinguishes safe work from potentially sent mutation |
| RACE-08 | Same event delivered concurrently with importer and return polling | Unique records and idempotent state updates |
| RACE-09 | Captured event arrives after settled/refunded event | Current verified state wins; no regression or restored balance |
| RACE-10 | Two valid hosted submissions/late submission against one invoice | Both external transactions retained; excess flagged; no duplicate entitlement |
| RACE-11 | Queue unavailable after durable inbox/outbox commit | HTTP acknowledgement reflects durability; recovery worker drains backlog |
| RACE-12 | Notification worker crash before/after send | Defined deduplication/recovery; no duplicate financial posting even if transport duplicates |

### Webhooks and reporting

| ID | Scenarios | Required assertions |
|---|---|---|
| SYNC-01 | Valid known-good signature with whitespace/non-ASCII fixtures | Raw-byte signature handling matches gateway evidence |
| SYNC-02 | Duplicate ID, same transaction via distinct events, late retry | Idempotent processing; legitimate delayed delivery retained |
| SYNC-03 | Oversized/malformed body; signed unknown event | Bounded safe handling without unsafe mutation |
| SYNC-04 | DB failure before inbox commit | No success acknowledgement that loses the event |
| SYNC-05 | Gateway details temporarily unavailable or lagging | Retriable reconciliation; no false failure/success |
| SYNC-06 | Browser never returns; webhook missing or inactive | Scheduled reporting recovers the payment |
| SYNC-07 | Pagination >1 page; repeated pages; partial batch failure; overlap replay | Complete import or visible incomplete checkpoint; no duplicate records |
| SYNC-08 | Manual gateway void/refund and fraud release/decline | CRM converges to actual state without duplicate refund |
| SYNC-09 | UTC/local conversion, DST, midnight and delayed settlement | Correct period attribution and nonmissing sync windows |
| SYNC-10 | Existing reviewed family split and unmatched history | New imports preserve decisions; unverified matches grant no authorization |

### Saved cards and recurring billing

| ID | Scenarios | Required assertions |
|---|---|---|
| REC-01 | Save consent absent/present; autopay consent independently absent/present | No unwanted storage/enrollment; evidence recorded |
| REC-02 | Forged profile, deleted profile, updated card and revoked guardian | No cross-account use; safe recovery and correct owner |
| REC-03 | Successful subscription creation without first payment | Scheduled status only; no payment credit |
| REC-04 | Signup paid now plus first recurring installment | Different covered periods, no double initial collection |
| REC-05 | Existing ARB subscription imported and CRM scheduler started | One collection owner; duplicate activation blocked |
| REC-06 | Jan 29/30/31, February, leap years, annual renewals, expiration boundary | Documented calendar semantics, no skipped/duplicate obligation |
| REC-07 | Pause/cancel/revoke races due worker; already-dispatched request | Stop unsent work; reconcile dispatched work; honest cancellation status |
| REC-08 | Plan/family changes, proration and default-card changes | Approved terms and version checks; no unintended retroactive charges |
| REC-09 | Soft decline, hard decline, fraud hold, unknown timeout | Only eligible definitive failures retry; bounded attempts and notifications |
| REC-10 | Subscription update/cancel times out or is duplicated | Reconcile actual subscription; no duplicate replacement |
| REC-11 | Stored-credential metadata by enabled processor/use case | Contract-correct fields; consent and references retained |
| REC-12 | Agreement cancellation versus membership cancellation | Distinct policies, preserved history and clear user messaging |

### Refunds, UX, migration and operations

| ID | Scenarios | Required assertions |
|---|---|---|
| OPS-01 | Unsettled void versus settled refund, eligibility changes during request | Correct operation or safe conflict; original sale retained |
| OPS-02 | Partial/full/excess refund; concurrent refunds; timeout replay | Refunded plus reserved amount never exceeds eligible balance; no blind resend |
| OPS-03 | Partial family refund and revenue report | Correct beneficiary credits and net revenue exactly once |
| OPS-04 | Forged return success, cancel/back, expired form, offline/slow network | Accurate status; no false success and no unsafe retry prompt |
| OPS-05 | Keyboard, screen reader, 200% zoom, narrow phone layouts | Usable review/payment/status/receipt flow with readable errors |
| OPS-06 | Browser/session expires during payment | Payment still reconciles; reauthentication restores authorized receipt |
| OPS-07 | Receipt/reminder replay and settlement/decline notifications | Correct recipients, safe content, no excessive duplicate messaging |
| OPS-08 | Migration on populated copy, rollback rehearsal, repeat backfill | Historical totals/allocations preserved; no new collection |
| OPS-09 | Feature kill switch during worker execution | No new unsent dispatch; in-flight work and callbacks reconciled |
| OPS-10 | Database restore, secret rotation, disabled webhook, extended gateway outage | Documented recovery, alerts and no double collection on restart |
| OPS-11 | Existing manual payment, billing report, overdue and member tests | No regressions or duplicate reminders for pending verified collection |
| OPS-12 | Production startup settings and CI network boundary | Sandbox-only tests cannot accidentally reach production payment hosts |

Use property-based tests for allocation conservation, cumulative refunds, idempotent replay and valid state transitions where useful. Run critical races with separate database connections and explicit barriers on the production database engine. SQLite-only tests cannot establish locking correctness. Run migrations with migrations enabled: existing `capstone/test_settings.py` disables them.

## 10. Sandbox and release evidence

Maintain three explicit test lanes:

1. Offline unit/integration suite: deterministic fixtures, injected clock/failures, gateway network denied by default.
2. Production-engine database suite: migrations, constraints, concurrent workers and crash recovery.
3. Opt-in Authorize.net sandbox contract/E2E suite: hosted handoff, real signed webhook delivery, saved method flow, approved/declined/held results where supported, voids, refunds after settlement and recurring lifecycle. Use official test values and documented response triggers. Sandbox must be in Live Mode for persistent simulated transactions; it still moves no real funds. [Testing guide](https://developer.authorize.net/hello_world/testing_guide.html)

Store test card values only in isolated sandbox fixtures and enter them only into gateway-hosted forms. Sanitize network recordings and screenshots. Distinguish actual sandbox results from simulated faults; document scenarios the sandbox cannot represent. Pending settlement/subscription checks must be reported as pending, not passed. Never use production cards or credentials in CI.

Release gates:

- Every critical matrix scenario has passing executable coverage or a named, blocking external validation item.
- No unresolved authorization bypass, secret/card-data leakage, duplicate-dispatch, false-paid or refund-overrun defect.
- Migration-enabled tests and database concurrency tests pass; existing billing tests pass.
- Sandbox evidence includes a successful return and a successful payment where the browser never returns.
- Gateway settings, supported processor/currency, existing subscriptions, business rules and PCI responsibilities are verified for the actual merchant.
- Restore/reconciliation, webhook monitoring, kill switch and unknown-payment procedures are documented and rehearsed.
- Production starts disabled; enabling requires the merchant's release decision. Do not silently activate autopay on historical members.

Use the official [go-live checklist](https://developer.authorize.net/hello_world/go-live.html) as an additional account configuration check. PCI scope must be validated for the actual deployment, especially if moving from redirect to embedded collection. [PCI SSC guidance](https://blog.pcisecuritystandards.org/faq-clarifies-new-saq-a-eligibility-criteria-for-e-commerce-merchants)

## 11. Deliverables and working method

Implement in reviewable stages: endpoint hardening and adapter; ledger/migrations; one-time checkout; webhook/reconciliation; saved methods; refunds; recurring collection under its own flag; operational rollout. Complete dependent tests alongside each stage.

Return code/migrations, architecture and state diagrams, setup variables without secret values, a requirement-to-test map, exact commands/results, sanitized sandbox evidence, and an operations runbook. Explicitly list anything not run or not validated. If credentials are unavailable, finish offline code and tests, provide a runnable opt-in sandbox suite, and leave sandbox verification as an unmet release gate.

Do not substitute a stub charge endpoint, simulated success page, or checkbox-only security checklist for working code and evidence. Do not claim global exactly-once gateway execution: demonstrate local idempotency, safe handling of ambiguity, and detection/recovery of externally duplicated transactions.
