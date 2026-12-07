# Interactive sandbox session — November 15, 2026

## December 7 settlement and monthly-only autopay

Transaction 120095165166 reconciled as settled. The synthetic payer's browser
consent page for agreement 06a4cdbc-9541-4c30-906b-38955a46be9d displayed $1 monthly
starting January 5, 2027, after the initial paid period, excluding the $1 enrollment.
The test fixture gave only this synthetic email-only payer a usable test password
to exercise authenticated consent; this is not evidence of a real customer
password-setup/email-delivery workflow.

The first subscription request was explicitly rejected E00040. One permitted
retry reused the saved profile and created subscription 9982160. Independent
gateway readback showed active, amount 1.0, monthly interval 1, start 2027-01-05.
The payer browser then requested cancellation. Independent readback confirmed
gateway canceled, matching CRM cancelled. This new schedule was cancelled before
its first occurrence; it does not add new recurring settlement evidence.

The sandbox app and worker were restarted with migration 0007 and current refund
allocation code, preserving the existing temporary tunnel. Production was unchanged.

## December 5 guest enrollment checkout

The user approved restarting the temporary public sandbox tunnel and updating
the sandbox webhook. Synthetic member 5 and a new email-only payer were configured
through the browser. Invoice 4799791b-1ed5-4db9-9233-5958e0477dbb combines $1
enrollment with $1 membership for December 5–January 4. Guest invitation access
worked without login; billing history still required login. The 390px invoice
layout had no horizontal overflow. Fixed the blank email-only payer display to
fall back to email; all 11 invitation/member workflow tests passed.

The initial test-card entry was incomplete; the user corrected it and completed
checkout. Authorize.net displayed approval for $2.00, transaction 120095165166.
Before clicking Continue, the signed authcapture webhook was durably received and
then processed once by the background reconciliation worker. Attempt
a5022ac2-c503-4fc2-8e19-5eaec3000a6d became captured. A subsequent explicit
reconciliation returned zero failures and retained exactly one attempt.
Returning to the CRM showed payment received, awaiting settlement.

Settlement remains pending. Actual outbound email delivery is untested because
the sandbox uses the in-memory backend. No production payment or deployment
was performed. Retain this transaction for settlement and monthly-only autopay
verification; do not mark it settled manually.

## November 17 recurring payment checkpoint

Final settlement verification: Authorize.net subsequently reported
`settledSuccessfully` for recurring transaction `80062870783` and
`refundSettledSuccessfully` for refund transaction `120094016615`.
Both were reconciled through the shared transaction handler. Refund operation
`83ae5d1f-e814-42ae-9f6d-8b939e861ab4` is completed with a completion timestamp.
This supersedes the pending-settlement observations below.

### MySQL concurrency verification — November 17

All three `payments.test_concurrency` tests passed on a separate local MySQL
8.0.44 instance bound to 127.0.0.1:3308. The runner used the restricted
`payment_test` account and disposable `test_crm_payments_isolated` database.
All project migrations, including the MySQL-specific notifications migration and
payments migration 0005, applied successfully. No tests were skipped.

The tests verified that two concurrent requests issue one hosted token, create
one invoice obligation, and reserve/dispatch only one refund. Gateway calls were
mocked; these results validate database concurrency, not live gateway behavior.
Django destroyed the test database after the run. The separate server was shut
down afterward; operational and interactive sandbox databases were not used.
Local reusable setup/runner and private generated credentials are under ignored
`.local/payment-mysql/`. This is a targeted race check, not exhaustive concurrency
certification.

Void test passed: separate one-time $1 invoice
`370a73b2-40c5-4139-ae67-452b60a01d33` was paid through hosted checkout.
Transaction `120094017340` was verified as capturedPendingSettlement before
the application's void workflow submitted operation
`0887cc5e-deec-416a-8eaf-47e33abafefc`. A subsequent gateway lookup reported
`voided`; reconciliation marked the operation completed and the original attempt
`cd3d835c-2ffc-4b91-bf08-bf0b15acae52` voided. No replacement charge was created.

Partial refund test: operation `d8c07c1f-98c4-42d6-924c-8c5272b9aa32` requested
$1 against original transaction `120093864972`. The operation is `unknown` with
no returned gateway ID. A subsequent unsettled-transaction lookup found only the
scheduled $1 sale; the original sale still reported settled. This is not proof
that the refund failed, so it has not been resubmitted or marked completed.
Inspection found refund payload fields were in the wrong gateway schema order;
the adapter now places amount/payment before refTransId, with a regression test.
Safe error-code logging was added for future refund failures. The original
exception was not retained, so the cause of that specific attempt is unconfirmed.
Merchant-side investigation is required before another refund against this payment.

The user subsequently confirmed no refunds in settled/unsettled merchant views and
explicitly authorized a corrected retry. A fresh API lookup found no related refund
in unsettled transactions or settled batches covering the original attempt window.
The original operation was retained as failed with an investigation audit event.
Replacement operation `83ae5d1f-e814-42ae-9f6d-8b939e861ab4` submitted a $1 refund,
gateway transaction `120094016615`. Authorize.net reports `refundPendingSettlement`;
the CRM correctly records `submitted`, not completed. Refund settlement remains
to be verified. The local retry helper uses a fixed operation ID to prevent reruns
from issuing another refund and is restricted to the isolated sandbox database.

Sandbox subscription `9961879` is active at $1 monthly. The gateway approved its
first occurrence, transaction `80062870783`. Reconciliation recorded it as captured
for November 17–December 16, with attempt `734835e1-ba67-444b-85b4-438616b7f6a9`.
Replaying reconciliation returned the same attempt and retained exactly one invoice
and one payment attempt. Recurring settlement is still pending.

A separate cancellation-test agreement for the original synthetic member is
offered: `c1f21f08-4b2d-4967-9bb4-0bae59d5deed`, $120 monthly beginning December 15.
It requires the synthetic payer's consent before activation. Use it for the
cancellation test; retain the $1 subscription for settlement verification.

The payer consented. Initial subscription creation explicitly failed with E00040;
the saved payment profile was subsequently readable. A single investigated retry
created sandbox subscription `9963316`, then the application's cancellation flow
cancelled it. Authorize.net independently returned `canceled`. Subscription
`9961879` remained active. E00040 now follows the retryable rejection path, with
regression coverage; timeouts and duplicate errors remain blocked as uncertain.

Use `capstone.sandbox_settings` for this interactive session. It uses real sandbox
credentials but a separate SQLite database at `.local/payment-sandbox/sandbox.sqlite3`.
The normal CRM database and production collection flags are unchanged. This local
session skips the existing MySQL-only notification migration; it does not replace
production-engine testing.

The temporary Cloudflare URL is stored in `.local/payment-sandbox/origin.txt`.
Synthetic staff/payer login details and the ready-to-pay invoice URL are in
`.local/payment-sandbox/test-accounts.txt`. Do not commit these files. The public
URL is temporary and depends on the local tunnel and server continuing to run.

Completed real sandbox checks:

- Authentication with sandbox API credentials.
- Public HTTPS login, CSRF-protected sign-in and authorized invoice review.
- Unsigned webhook rejected with HTTP 403.
- Gateway-created webhook ping delivered and durably stored with HTTP 200.
- Webhook activated in the sandbox merchant account.
- Hosted payment token issued for a separate synthetic contract-check invoice;
  its token was neither logged nor persisted, and no card was submitted.

The real ping verified that webhook HMAC-SHA512 uses the Signature Key's ASCII
text bytes, not hex-decoded bytes. The verifier and replay/tamper tests were fixed.
The gateway's synthetic ping transaction ID 245 was marked processed with an audit
event after verification; it is not a financial receipt or a successful payment.

Reconciliation runs every 30 seconds in a background process using only the sandbox
settings/database. Autopay and refunds remain disabled for this first checkout test.

The synthetic payer completed hosted checkout. On November 15, the isolated CRM
recorded the $120 payment as `captured`, transaction `120093864972`, attempt
`a18dadfe-c495-4d4f-a8d8-334da48b49c8`. Settlement remains pending; captured status
does not establish settlement. The invoice covers through December 14, 2026.

Next sandbox test, after reconciliation records this payment as `settled`:

1. Enable autopay in `capstone.sandbox_settings` and restart the sandbox server
   and reconciliation worker.
2. Sign in as synthetic staff and open `/payments/members/1/autopay/`.
3. Select the settled payment and a start date of December 15, 2026 or later,
   matching the payer's chosen monthly billing date. Review the plan price.
4. Sign in as the synthetic payer and review and accept the agreement terms.
5. Verify the sandbox subscription ID, amount, start date and active status.
6. Test cancellation, then a plan change and a new offer with fresh payer consent.

Do not mark the source payment settled manually to bypass the enrollment guard.
On November 15, all 18 tests in `payments.test_recurring_operations` and
`payments.test_member_workflow` passed. These use mocked gateway responses and do
not establish that a real sandbox subscription has been created. Never use
production card data for these tests.

To inspect reconciliation manually:

### Short-period recurring test

A separate synthetic member, `Sandbox Short Period` (member 3), now has a $1
initial invoice covering November 15 only and a $1 monthly plan. Invoice ID:
`e9908a63-cb4b-4547-b567-4a9fdaf79b0f`. Use the existing synthetic payer account
to pay it. Details are in `.local/payment-sandbox/short-period-test.txt`.
The idempotent local `prepare_short_test.py` helper requires the isolated sandbox
database and creates no gateway transaction or subscription.

After the initial payment settles, choose a start date later than both the current
date and this invoice's period end. This removes the December 15 restriction for
this separate member; it does not accelerate the gateway's batch processing.
Use `/payments/members/3/autopay/` as staff to prepare the agreement once sandbox
autopay is enabled. The payer must still review and accept the agreement.

Twenty focused tests now pass, including next-day enrollment after a one-day
initial period and replay of a declined recurring occurrence without recording
a paid renewal. Those additional checks use mocked gateway responses.

Manual reconciliation command:

```powershell
.\.venv\Scripts\python.exe manage.py reconcile_payments --settings=capstone.sandbox_settings
```

To end the test session (from the repository root):

```powershell
& .\.local\payment-sandbox\stop.ps1
```

The stop script deactivates only the registered sandbox webhook, verifies the local
process identities, and stops the sandbox worker, server and tunnel. It retains
the isolated database and evidence. Restarting a Quick Tunnel changes its URL;
update `origin.txt`, the webhook URL, and restart the sandbox server together.

A local restart helper now performs those steps together and preserves the existing
database, accounts and attempts. From the repository root run:

```powershell
& .\.local\payment-sandbox\start.ps1
```

It prints the new HTTPS login URL, updates the existing sandbox webhook, verifies
public access, and starts reconciliation. Old Quick Tunnel bookmarks will stop
working; use the URL printed by the helper or saved in `origin.txt`.
