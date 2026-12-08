# Payment production readiness review

## December 7 continuation — current release gates

- December 5 final regression run after refund-allocation/reporting fixes:
  `test payments api crm notifications timers chat --settings=capstone.test_settings`
  discovered 363 tests: 358 passed, five expected skips. All five skipped checks
  (three concurrency and two migration tests) subsequently passed on isolated
  MySQL 8.0.44 with migration 0007. The disposable database was destroyed.
- Migration-enabled payment/member-report run: 94 tests, 91 passed and three
  MySQL skips; the additional historical refund migration test also passed.
- Enrollment fees no longer credit future monthly dues. Staff explicitly allocate
  refunds between enrollment and membership. Membership balances deduct only the
  membership allocation; member YTD totals and monthly actual-revenue trends now
  include completed production refunds. Gross revenue remains gross.
- Migration 0007 backfills zero enrollment allocation only where the historical
  invoice had no enrollment fee. Historical mixed-fee refunds remain unallocated
  for review and block additional refunds. Their balance treatment remains
  conservative (full refund deducted) until reviewed. Never guess the split.
- The isolated sandbox database was backed up before migration 0007 and the app
  and worker restarted with current code on December 7.
- Transaction 120095165166 is now verified settled. The synthetic payer consent
  screen showed $1 monthly (not the $2 initial invoice), starting January 5, 2027.
  Initial subscription creation was explicitly rejected E00040; one permitted
  payer retry created sandbox subscription 9982160. A gateway read confirmed
  active, $1.00, interval one month, January 5 start. Browser cancellation then
  produced CRM cancelled and authoritative gateway canceled. No scheduled payment
  from this new agreement was attempted; earlier recurring-settlement evidence
  remains in the November checkpoint.
- Production credential authentication passed read-only on December 5. Gateway
  inventory counts were 30 active and 38 inactive subscriptions. Counts are not
  a completed member-by-member inventory reconciliation. Existing collections
  must be mapped before enabling new agreements to avoid duplicate billing.
- Local production flags remain off. Local production Signature Key and HTTPS
  origin are missing/invalid. PythonAnywhere settings have not been inspected.
- Real email remains blocked: local SMTP values are examples, and the sandbox
  uses an in-memory backend. User approved one test to renato.220@gmail.com;
  sender mailbox/provider and secure SMTP configuration are still required.
- PythonAnywhere account sign-in is required to inspect deployed SHA, virtualenv,
  app path, production database, backups, security settings and job monitoring.
  Configured host renatomac.pythonanywhere.com is a candidate, not yet verified
  against the hosting dashboard. No production migration, reload or activation
  has occurred.

The earlier December 5 checkpoint below records historical progress; this section
supersedes its pending settlement status and older test counts.

## December 5, 2026 verification checkpoint

Current working-tree verification (not a deployed release):

- Broad regression command: `python manage.py test payments api crm notifications timers --settings=capstone.test_settings --noinput`.
  355 tests discovered, 351 passed, four expected skips (three MySQL concurrency tests and one migration test).
- Migration-enabled payment command: `python manage.py test payments --settings=payments.test_settings --noinput`.
  74 tests discovered, 71 passed, three MySQL concurrency skips.
- Separate MySQL 8.0.44 on localhost:3308: all three concurrency tests passed;
  full project migrations applied through payments 0006 to the disposable
  `test_crm_payments_isolated` database, which was destroyed afterward.
- `makemigrations payments --check --dry-run --settings=payments.test_settings`
  found no missing payment migrations. `git diff --check` passed.
- Read-only sandbox API authentication passed. The interactive sandbox database
  already has all six payment migrations applied.
- Fixed offline settings inheriting sandbox autopay/refund flags and fixed the
  invitation checkout test relying on globally enabled checkout credentials.
  Disabled Ably in offline settings after the broader run attempted a network publish.
  All 20 timer tests passed after that isolation change. The isolated MySQL test
  server was shut down cleanly after verification.

The user subsequently approved the temporary public sandbox tunnel and sandbox
webhook update. Both are running; public HTTPS login and rejection of unsigned
webhooks were verified. Browser testing verified new email-only payer setup,
an invoice with $1 enrollment plus $1 membership, copying its invitation, guest
review without login, blocked guest access to billing history, and hosted checkout
at test.authorize.net showing $2.00. The mobile invoice at a 390px viewport had no
horizontal overflow. A blank payer display for email-only accounts was corrected
to fall back to the payer email in staff and payer review templates.
The initial test-card entry was incomplete; the user corrected it and submitted
the sandbox checkout. Transaction 120095165166 was approved for $2.00. Its signed
authcapture webhook was received and processed once by the background worker
before returning from the gateway receipt. The CRM recorded attempt
a5022ac2-c503-4fc2-8e19-5eaec3000a6d as captured. A subsequent reconciliation
completed without errors and retained exactly one attempt. The browser return
showed "Payment received; awaiting settlement." Settlement and actual email
delivery remain pending. No production deployment or activation
has occurred. The six deployment security warnings below remain present in local
settings; this does not establish the PythonAnywhere configuration.

The user confirmed the release method: push from this laptop to GitHub, then pull
through the PythonAnywhere interface. Before producing an executable production
command sequence, record the actual web-app domain, checkout path, virtualenv,
deployed Git SHA, database identity and current working-tree status there.
Deployment settings are ignored by Git and must be configured on the server.

Remaining release gates, in order:

1. Finish sandbox browser checks for invitations, enrollment/monthly amounts,
   expiry, mobile checkout, webhook delivery and interrupted-worker recovery.
   Verify real email delivery through the intended mail backend to an approved
   test recipient; the current sandbox backend only stores mail in memory.
2. Inspect PythonAnywhere settings and existing live subscription inventory;
   verify production credential authentication, Signature Key, HTTPS origin,
   security settings, refund operators and net-refund reporting.
3. Confirm database/media backup and isolated restoration, reconciliation job
   supervision/alerts, and a schema-preserving rollback procedure.
4. Review and commit the tested source and migrations, then push the approved
   release. Record its exact SHA. Do not commit ignored sandbox data or secrets.
5. On PythonAnywhere, preserve local changes/configuration, pull the release,
   review `migrate --plan`, apply migrations, run checks and collectstatic, and
   reload with checkout/autopay/refunds and release approval disabled. Verify
   login, payment pages and signed production webhook delivery.
6. Make the separate activation decision only after gates pass; monitor initial
   collections and settlement. Do not reverse financial migrations or overwrite
   new production activity with an old backup as an automatic rollback.

## November 17 review (historical)

Reviewed November 17, 2026. This is a review of this workstation's configuration,
not proof of the configuration on a deployed production server. No production API
calls, payments, schema migrations or feature activation were performed.

## Evidence completed

- Sandbox hosted checkout and signed webhook delivery.
- Monthly recurring payment approved, settled and reconciled exactly once.
- Cancellation confirmed by the gateway.
- Changed membership price requires a replacement agreement and fresh consent.
- Partial refund accepted, settled and marked completed.
- Separate unsettled payment voided and marked completed.
- All three MySQL concurrency tests passed on isolated MySQL 8.0.44 with all
  migrations applied. These tests mock gateway calls.

Detailed evidence is recorded in `sandbox-session.md`. This does not cover every
production failure mode or legacy report.

## Configuration blockers

The production credential fields are populated, but have not been authenticated.
The configured production API origin matches the expected origin. However:

- The production Signature Key is missing or not 128 hexadecimal characters.
- The production public HTTPS origin is missing.
- Checkout, autopay, refunds and production release approval are all disabled.

`manage.py check --deploy --settings=capstone.settings` reports six warnings:
missing HSTS, no application HTTPS redirect, weak/development SECRET_KEY,
non-secure session and CSRF cookies, and DEBUG enabled. Review these on the actual
deployment: HTTPS redirect may be provided by its proxy, and HSTS requires a
verified HTTPS setup. Supply secrets via deployment configuration, never Git/chat.
Do not blindly change the local development settings to represent production.

Before release, also verify existing live subscription inventory, designated
refund operators, legacy net-refund reports, backups/restore, a continuously
running reconciliation worker with failure alerts, and a signed production webhook.
Plan database migration and rollback procedures against the deployment database.
Live activation remains a separate release decision after these checks.

## Stable sandbox hostname

Pending input: the chosen hostname and its DNS provider. No local Cloudflare
tunnel credentials/configuration were found in the standard user directory.
The existing Quick Tunnel provides a temporary hostname and depends on this
computer and its processes remaining online.

For a Cloudflare-managed domain, use a named tunnel with one explicit hostname
mapped to `http://127.0.0.1:8012` and a catch-all 404 ingress rule. Authenticate
with the user's Cloudflare account locally; do not paste credentials in chat.
After DNS and tunnel configuration are ready:

1. Set the sandbox origin to the permanent HTTPS hostname.
2. Restart the sandbox app so exact ALLOWED_HOSTS and CSRF origins refresh.
3. Update the existing sandbox webhook and verify signed delivery.
4. Verify login, invoice review and return URLs on the new hostname.
5. Run the tunnel, app and worker under a persistent supervisor if continuous
   availability is required. A stable DNS name alone does not provide uptime.

Do not publish the operational CRM database via this sandbox route. Retain the
isolated sandbox settings/database and keep production feature flags off.

Reference: [Cloudflare named-tunnel setup](https://developers.cloudflare.com/tunnel/features/locally-managed-tunnels/create-local-tunnel/).
