# Membership payments: setup, collection and release

This is the current runbook. It supersedes the one-time-only limitations in
`authorize-net-workflow.md`; the earlier research documents remain reference material.

Confirmed business rule: a fixed monthly amount on the member's chosen billing date.
A separate sandbox account has now been exercised through hosted checkout,
recurring settlement, cancellation, price-change consent, refund settlement and
voiding. See `sandbox-session.md` for transaction evidence and MySQL concurrency
results. The sandbox currently uses a temporary HTTPS tunnel. Production ARB
subscription inventory and the deployment configuration still need review.

Production-account test mode is not a substitute for sandbox lifecycle validation:
test-mode transactions are not stored and return transaction ID zero. Such responses
must not mark CRM invoices paid. Use a separate sandbox account with its own API
credentials and test mode OFF (sandbox Live Mode) for persisted simulated payments;
this does not enable real-money processing on the production account. See the
[official testing guide](https://developer.authorize.net/hello_world/testing_guide.html).

## Staff and payer workflow

### Payment links and enrollment fees

Plans configure a one-time enrollment fee and a monthly membership fee. When
creating a request, membership defaults to the plan price; enrollment is selected
by default only when no uncancelled enrollment invoice exists for the member.
Staff can omit enrollment for an existing/waived fee after reviewing historical
payments. Existing invoices are not retroactively classified as enrollment.
Preview and payer invoice show both amounts. First checkout is one charge for
their sum; recurring agreements use only the monthly plan price. Enrollment is
immutable and cannot be invoiced again, even after refund/void, without review.

Billing setup accepts an existing payer or a new parent/member email. A new email
creates a normal account with no usable password. After invoice confirmation,
the sharing page offers Copy payment link and Send payment email. Email is sent
only on the staff POST action to the invoice payer address. Configure
DEFAULT_FROM_EMAIL and a working Django email backend before real delivery; the
local sandbox's in-memory backend does not deliver email outside the process.

Links expire after three days. Opening a valid invitation grants a browser session
access to that specific invoice's review, hosted checkout and payment status only.
No CRM login or password creation is required, and the visitor is not signed in as
the payer. The grant is revalidated on every request, including expiry, payer
activity and invoice cancellation. Checkout retains CSRF protection and duplicate
attempt prevention. Billing history and autopay consent still require login.
Anyone holding the private link can see and pay that invoice, so send it only to
the intended recipient. Previously issued unexpired invitation links also work.
The local tunnel must remain running, and the payer should return from hosted
checkout in the same browser. If the browser loses its session, reopen the original
unexpired invitation to regain access to the invoice status.

1. For a new student, use **Create member & configure payments** on the member form.
   For an existing student, open **Payments → Configure membership & payments**.
2. Select the plan, payment method, authorized payer account, membership dates and
   first reviewed billing date. Confirm payer/guardian authority. Save does not charge.
   Accounts must already exist. A child's guardian can be the payer without owning
   the child's student login. Historical name/profile matches grant no access.
3. Select **Create payment request**, review existing receipts, enter the outstanding
   amount and period, then confirm on the separate review page. Server-signed review
   data expires after 15 minutes. Repeated confirmation creates one invoice. Overlapping
   invoices are blocked. Unused invoices can be cancelled; hosted attempts cannot be
   cleared just because a browser closes or returns.
4. The payer opens **My invoices and payments** and pays through Accept Hosted.
   The member Payments tab and billing setup page show invoices and statuses.
   Captured, settled, declined, held and unknown results remain distinct.
5. For monthly autopay, staff select a settled payment from the same payer/student,
   confirm the existing subscription inventory has been checked, and choose a future
   start date after the paid period. The amount is snapshotted from the current plan.
   The payer reviews the exact amount/date and explicitly authorizes storage and
   recurring billing from their own login. Staff cannot consent for the payer.
6. ARB alone schedules the monthly charges. There is no competing CRM charge scheduler.
   The first period is separate from the signup payment. Authoritative subscription
   occurrences create unique invoices and use the existing settlement service.
7. A payer or staff member can request cancellation. The UI distinguishes a request
   from gateway-confirmed cancellation. To change a plan/price/payer/card, cancel and
   reconcile, then create a new agreement and obtain new consent. A replacement card
   is entered only at hosted checkout, never in a CRM card-number form. There is no
   automatic proration or retroactive repricing. Existing agreements keep their agreed
   price when a shared plan changes. Monthly billing follows the chosen start date,
   clamped in shorter months; confirm the merchant's desired schedule in sandbox.

## Refunds and accounting

Staff must enter both enrollment and membership refund portions; their sum must
equal the refund total and neither may exceed that fee's remaining refundable
balance. Enter zero when refunding none of a fee. Void operations still cancel
the full payment. Enrollment does not credit future monthly dues; completed
membership refunds reduce membership credits. Completed refunds reduce member
YTD payment totals and monthly actual revenue; the gross revenue metric remains
gross. Migration 0007 preserves unknown historical mixed-fee allocations for
review instead of guessing, and blocks another refund while that split is unknown.

Give designated operators `payments.issue_refund` in addition to normal staff access.
Use **Refund / void** beside a payment, enter the reason and amount, and explicitly
confirm. A refund requires a settled original; a void requires an eligible unsettled
original and the full amount. Pending/unknown operations reserve funds and block
another request. The gateway is checked before dispatch. Requests are never blindly
retried after an uncertain response. A refund is completed only after verified refund
settlement. The original sale remains intact; completed production refunds are
subtracted in the billing summary and membership balance calculation.

This UI handles single-student invoices. Family split refunds and unlinked Merchant
Interface refunds still require review; do not silently distribute them. Legacy
reports outside `crm.services.billing` must be checked for net-refund accounting
before release. Operations created outside the CRM are quarantined when linked to
these invoices rather than treated as new ordinary dues payments.

Manual payment recording is blocked while an outstanding online invoice or active/
uncertain subscription owns collection. Cancel unused invoices or reconcile scheduled
collection before recording a payment for the same obligation.

## Configuration and commands

Sandbox isolation update: `AUTHORIZE_ENVIRONMENT=sandbox` now selects only the
`SANDBOX_AUTHORIZE_*` namespace. Set sandbox login ID, transaction key, signature
key, API URL, public origin and feature flags with that prefix in `.env` and Django
settings. There is no fallback to unprefixed production credentials or flags.
`AUTHORIZE_ENVIRONMENT=production` continues to select `AUTHORIZE_*` settings.
For example, use `SANDBOX_AUTHORIZE_LOGIN_ID = env.str('SANDBOX_AUTHORIZE_LOGIN_ID', default='')`.
The sandbox API origin is `https://apitest.authorize.net`. Legacy `test_authorize`
now delegates to the sandbox-only preflight and does not print credential values.

The repository ignores deployment `settings.py`; keep secrets out of Git. Configure
`AUTHORIZE_ENVIRONMENT=sandbox`, matching sandbox login/key, `AUTHORIZE_API_URL=''`,
`AUTHORIZE_PUBLIC_ORIGIN=https://your-public-test-host`, and a 128-hex
`AUTHORIZE_SIGNATURE_KEY`. `live` is intentionally rejected as ambiguous; production
uses the explicit value `production` with the matching API origin.

Separate disabled-by-default flags:

- `AUTHORIZE_CHECKOUT_ENABLED`
- `AUTHORIZE_AUTOPAY_ENABLED`
- `AUTHORIZE_REFUNDS_ENABLED`
- `AUTHORIZE_PRODUCTION_RELEASE_APPROVED` (required additionally for production)

The flags support Django settings or process environment variables. Existing values
in Django settings take precedence. Do not enable production simply to bypass a check.

```text
python manage.py migrate
python manage.py check
python manage.py payment_preflight
python manage.py payment_preflight --sandbox-api
python manage.py reconcile_payments
python manage.py reconcile_payments --transaction-id GATEWAY_ID
python manage.py recover_payment_operation refund LOCAL_OPERATION_UUID GATEWAY_ID
python manage.py recover_payment_operation subscription LOCAL_AGREEMENT_UUID SUBSCRIPTION_ID
```

The sandbox preflight refuses any non-sandbox scope before network access. It only
authenticates; it is not proof of a hosted payment. Recovery commands validate the
gateway identity against the local reference/amount/owner scope. An operator must
investigate the gateway's history before linking an unknown operation. No recovery
command resubmits a charge. Subscription recovery can finish a cancellation already
requested by the payer. Unknown profile creation without a subscription remains
held for manual gateway review; never reset its state to force a retry.

Schedule `reconcile_payments` once per minute with a single worker. It processes the
durable webhook inbox, unsettled transactions, seven days of settlement reports,
known payment operations and subscription statuses. Monitor exit codes, stale unknown
attempts, pending cancellations and inbox backlog. Longer outages need explicit
transaction recovery and gateway history review. Webhook endpoint:
`/payments/webhook/`. Keep ingestion and reconciliation running when collection is off.

## Executable verification

```text
python manage.py test payments api crm.test_manual_payments crm.test_membership_billing notifications.test_payment_overdue --settings=payments.test_settings --noinput
python manage.py makemigrations payments --check --dry-run --settings=payments.test_settings
python manage.py test payments.test_concurrency --settings=payments.mysql_test_settings --noinput
```

The migration lane applies payment and CRM migrations. Only the historical
MySQL-specific notification migrations are skipped in the SQLite lane. The MySQL
lane uses all migrations and an explicitly named disposable database
`test_crm_payments_isolated`; configure `PAYMENT_TEST_DB_USER`,
`PAYMENT_TEST_DB_PASSWORD`, `PAYMENT_TEST_DB_HOST`, `PAYMENT_TEST_DB_PORT` using a
test-only account allowed to create/drop that test database. Never point it at a
production account. The invoice, checkout and refund concurrency tests are skipped
on SQLite, not reported as passed.

Coverage includes staff/payer access, CSRF, reviewed invoice replay, immutable amount,
cancel-before-checkout, held/declined/unknown states, consent-only ARB activation,
subscription timeout without resubmission, cancellation ambiguity, unique recurring
occurrences, refund authorization, reserved balance, no retry after refund timeout,
webhook signatures/replay, sandbox isolation and existing manual billing regressions.

## Blocking sandbox and release evidence

At implementation time the local environment was `live`, HTTPS origin/signature key
were absent, and collection flags were off. No gateway calls were made with those
credentials. Sandbox credentials and a reachable test URL must be supplied through
deployment configuration before live sandbox evidence can be collected.

Run the following in a separate sandbox deployment with synthetic users/invoices:

1. Authentication preflight, then an approved hosted payment on desktop/mobile.
2. Complete payment without returning to the CRM; verify signed webhook recovery.
3. Decline/hold test cases, duplicate delivery and an unavailable worker followed by
   recovery. Confirm amount, payer, period and invoice status against the merchant UI.
4. Wait for real sandbox settlement; test partial refund, remaining balance and void.
5. Consent to a future ARB schedule, verify its amount/profile/start date, cancel it,
   and verify cancellation in the gateway. Observe a scheduled occurrence and its
   unique invoice before declaring recurring settlement validated.
6. Run the included simultaneous invoice, checkout and refund tests on the production
   database engine, then test interrupted workers and restoration. Passing those
   races is a starting point, not full concurrency certification.

Record sanitized transaction references and observed outcomes; never record tokens,
credentials, PAN or CVV. Sandbox must be configured for persistent test transactions.
Configure required CVV/address fields and fraud controls in the merchant UI as well
as hosted settings. Verify USD processing and inventory every existing subscription
before enabling recurring collection.

Production activation remains blocked until this evidence, the desired monthly
schedule, refund/report behavior and merchant release decision are complete. No
production schema changes, charges or activation were performed by this development
task. Migrations are additive; do not reverse/drop financial history after use.

Contracts: [ARB](https://developer.authorize.net/api/reference/features/recurring-billing.html),
[customer profiles](https://developer.authorize.net/api/reference/features/customer-profiles.html),
[payment transactions](https://developer.authorize.net/api/reference/features/payment-transactions.html).

### Activation failures and recovery

The agreement page distinguishes `activation_failed` (subscription dispatch never
occurred, or the gateway explicitly rejected the request schema or profile reference) from `unknown`
(dispatch may have succeeded). Only `activation_failed` offers another payer
consent submission, with the normal date, scope and billing authorization checks.
Saved profile references are reused. Revoked consent cannot be retried.

For `unknown` or an unresolved cancellation, staff can enter an existing gateway
subscription ID on the agreement page. Recovery fetches the subscription and
checks reference, amount, monthly interval, start date, occurrence counts and both
profile IDs before linking it. It never creates a subscription. A prior cancellation
request is honored after linking. Failed lookups and mismatches leave the agreement
blocked. An empty gateway search is not sufficient evidence to automatically retry
a request with an uncertain outcome.

Activation logs contain the local agreement ID, operation stage, exception type
and validated gateway error codes only. Raw gateway messages and payment data are
not logged. Recovery and failed activation are recorded in the payment audit trail.
