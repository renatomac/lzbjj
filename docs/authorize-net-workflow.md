# Authorize.net one-time checkout

Historical v1 design: see [membership-payments.md](membership-payments.md) for the
current member setup, recurring billing, refunds, verification and release procedure.

## Design and trust boundaries

The CRM issues explicit, reviewed invoices; dues estimates never generate charges.
An invoice identifies one payer and one student. Assigning a payer is a privileged
staff action after verifying their authority; name matches never grant access.
Only that active payer may initiate checkout. Staff may view with billing permission.
The immutable invoice snapshot owns USD amount and period. An invoice has at most
one attempt, enforced by a database unique key. Unresolved or abandoned attempts
are never automatically replaced. No database lock is held during gateway calls.

Card entry occurs exclusively on Accept Hosted. Tokens live only in the immediate
POST response, never in the database or URLs. Browser returns only display local
state. Signed webhooks are durably stored as minimal identifiers and processed by
a scheduled command fetching authoritative transaction details. Reporting imports
of known checkout transactions use the same transition service. Settlement alone
credits the invoice; capture is shown as awaiting settlement. Neither changes
membership dates. Duplicate charges and mismatches require staff review.

States: preparing -> pending / unknown -> authorized / held / captured / settled /
declined / voided / review. A later stale result cannot regress settlement. Refunds
and unexpected additional transactions are quarantined for review. Existing manual
payments and legacy allocations are not rewritten. Sandbox transactions stay out
of the production revenue table.

This delivery covers one-time payments. Saved cards, recurring collection, family
splits and merchant-initiated refunds are separate release stages and have no
dispatch routes. No historical invoice backfill or automatic renewal is performed.

## Setup and operation

This repository ignores `capstone/settings.py`. Configure the following in deployment
settings/secret storage (the three new options also support process environment
variables through `payments.config`):

| Setting | Value |
|---|---|
| `AUTHORIZE_ENVIRONMENT` | `sandbox` initially; only `production` selects live |
| `AUTHORIZE_API_URL` | empty (recommended); otherwise exact matching API origin |
| `AUTHORIZE_LOGIN_ID`, `AUTHORIZE_TRANSACTION_KEY` | credentials for that environment |
| `AUTHORIZE_PUBLIC_ORIGIN` | canonical HTTPS academy origin, no path/query |
| `AUTHORIZE_SIGNATURE_KEY` | 128 hexadecimal characters from that merchant |
| `AUTHORIZE_CHECKOUT_ENABLED` | `False` initially |

The API origins are `https://apitest.authorize.net` and `https://api.authorize.net`.
Old `sandbox-api.authorize.net` overrides and ambiguous environment names fail
closed. No secrets belong in source control. The local ignored settings file was
updated with these options; deployments must set them independently.

1. Back up the database. Run `python manage.py migrate` and `python manage.py check`
   on the target database. The migration only adds payment tables; it creates no
   historical invoices, charges, or subscriptions.
2. Give designated staff `payments.add_invoice` / `payments.view_invoice` rights
   and admin access. In Django admin, create an invoice after reviewing the payer's
   authority, student, billing period, amount, and existing manual/gateway payments.
   An invoice represents the entire outstanding amount; partial payments and
   concurrent manual collection of that same invoice are not supported in v1.
3. Register `/payments/webhook/` with Authorize.net for relevant payment and fraud
   events. Validate a real signature before enabling checkout.
4. Schedule `python manage.py reconcile_payments` every minute with one worker.
   It drains up to 500 inbox entries, scans unsettled and seven days of settled
   transactions, and refreshes known transaction IDs. Failures exit nonzero.
   Monitor backlog, attempts stuck in preparing/unknown, review receipts and job
   freshness. Polling pages read local state and never call the gateway.
5. Members open **My invoices and payments** from the account menu, review their
   invoice, and POST the token to Authorize.net. Browser cancel/return never clears
   an attempt. On-screen receipts/status are available from billing history;
   email receipts and a transactional notification outbox are not implemented.
6. To recover a missing/older transaction, use
   `python manage.py reconcile_payments --transaction-id <gateway-id>`.
   This fetches evidence and never charges. Check the configured scope first.
7. Disable `AUTHORIZE_CHECKOUT_ENABLED` to stop new checkout while continuing
   reconciliation. Do not delete attempts or issue replacement invoices to bypass
   an unknown result. Staff must reconcile the gateway and any still-open hosted
   forms before a separately reviewed collection. Automated checkout replacement
   and retry after decline are deliberately unavailable in this version.

Review receipts preserve extra charges without allocating them twice. External
refunds linked by `refTransId` are quarantined; automated refund accounting and
net-revenue adjustments are not implemented. Do not activate production checkout
until refund/reversal operations and manual-payment coordination are defined and
validated. The legacy revenue table has globally unique transaction IDs; operate
one production merchant per database, and keep sandbox data in the new scoped
ledger. Restore recovery must reconcile external transactions before collection
is re-enabled. Reversing the payment migration removes its tables: do not roll it
back after collecting payments; retain the ledger and disable checkout instead.

## Verification and remaining release gates

Offline commands (Windows: prefix with `.venv\\Scripts\\python.exe` instead of `python`):

```text
python manage.py test payments api crm.test_manual_payments crm.test_membership_billing notifications.test_payment_overdue --settings=capstone.test_settings --noinput
python manage.py test payments --settings=payments.test_settings --noinput
python manage.py makemigrations payments --check --dry-run --settings=payments.test_settings
```

The first suite covers billing regressions and 22 new payment cases. The second
applies actual payment/CRM migrations on SQLite; only `crm_notifications` migrations
are disabled because its existing migration 0002 contains MySQL-only SQL. SQLite
does not establish production-engine locking behavior. No production schema was
changed and no gateway transaction was initiated during implementation.

| Requirement | Automated evidence (`payments.tests.CheckoutTests`) |
|---|---|
| Authentication, ownership, CSRF | `test_authentication_and_object_access`, `test_receipt_access_is_scoped`, `test_csrf_and_tampering` |
| Server amount, immutable snapshot | `test_invalid_money`, `test_invoice_snapshot_is_immutable`, `test_amount_mismatch_does_not_credit` |
| Idempotency, ambiguity | `test_checkout_handoff_and_replay`, `test_database_enforces_one_attempt`, `test_unknown_never_retries`, `test_hosted_request_never_retried` |
| Evidence-based lifecycle | `test_return_cannot_mark_paid`, `test_capture_is_not_paid`, `test_decline_hold_and_authorization_are_distinct`, `test_bad_response_code_is_not_paid` |
| Replay and external duplication | `test_settlement_replay_and_stale_capture`, `test_duplicate_requires_review`, `test_live_settlement_posts_once` |
| Scope and configuration | `test_scope_mismatch_is_ignored`, `test_bad_environment_and_host_fail_closed`, `test_kill_switch` |
| Durable webhook and recovery | `test_webhook_signature_replay_and_minimization`, `test_worker_retries_inbox_without_charge` |

Not run: real sandbox handoff, real signed webhook delivery, settlement lifecycle,
Safari/Chrome mobile checkout, or MySQL concurrency/crash-recovery tests. These
are blocking release evidence, not simulated successes. Sandbox validation must
include payment completion without a browser return, held/declined outcomes,
duplicate delivery, worker outage/recovery, and a settlement reporting import.
Require CVV and billing fields in the Merchant Interface as well as hosted options;
verify USD processor configuration and fraud settings with the merchant.

Other deferred parts of the broader research proposal: guardian revocation workflow,
family invoice splits, saved methods and consent records, ARB/autopay, refunds/void
dispatch, automated notifications, distributed throttling and monitoring dashboards.
Production remains disabled until those applicable operational requirements and
the external validation gates are resolved. No PCI compliance claim is made.

Gateway contracts checked against the official
[Accept Hosted documentation](https://developer.authorize.net/api/reference/features/accept-hosted.html)
and [webhook documentation](https://developer.authorize.net/api/reference/features/webhooks.html).
