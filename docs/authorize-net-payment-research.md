# Authorize.net member payments: research and recommendation

Researched November 12, 2026. Scope: a secure, usable credit-card integration for this Django academy CRM. This is a design and implementation brief, not a certification or a completed payment implementation.

## Recommendation

Use **Accept Hosted with a full-page handoff** for initial checkout, **Customer Profiles (CIM)** for explicitly authorized saved cards, and a **server-owned invoice/payment ledger**. Verify outcomes using authenticated gateway queries, signed webhooks, and scheduled reconciliation. Deliver one-time invoice payment first; activate recurring collection only after existing subscriptions and consent have been reconciled.

This recommendation is an engineering judgment based on the sources below and the repository inspection. It favors a smaller card-data exposure surface and predictable recovery over a highly customized card form. Authorize.net supports both redirect and embedded Accept Hosted flows; its hosted form token must be displayed within 15 minutes. [Accept Hosted](https://developer.authorize.net/api/reference/features/accept-hosted.html)

## Integration choices

| Approach | Benefit | Cost or limitation | Decision |
|---|---|---|---|
| Accept Hosted, full-page handoff | Gateway owns card entry and transaction submission; mobile-oriented form | Briefly leaves academy site; return is not proof of payment | Recommended initial checkout |
| Accept Hosted, embedded iframe | Keeps surrounding academy branding visible | More browser messaging, focus, layout, and script-security work | Optional later enhancement |
| Accept.js hosted information form | Hosted card collection with server-side transaction submission | More application responsibility for submitting and recovering charges | Alternative if a demonstrated requirement demands it |
| Accept.js with custom card inputs | Maximum control of card-entry design | Larger security and PCI scope | Avoid for this CRM |
| Card numbers submitted to Django | Full server control | Card-data exposure and substantial operational obligations | Exclude |

Authorize.net distinguishes Accept.js custom forms (SAQ A-EP) from its hosted information form (SAQ A). These are integration eligibility descriptions, not automatic compliance. [Accept.js](https://developer.authorize.net/api/reference/features/acceptjs.html)

PCI SSC's revised SAQ A guidance distinguishes embedded forms from redirects for the script-attack eligibility criterion. A redirect does not remove all merchant obligations. Confirm the actual integration, current questionnaire, scanning obligations, and responsibilities with the acquirer or qualified assessor. [PCI SSC clarification](https://blog.pcisecuritystandards.org/faq-clarifies-new-saq-a-eligibility-criteria-for-e-commerce-merchants)

## How academy platforms and stores solve the workflow

These are documented product capabilities, not independent audits of individual academies or claims about their internal implementation.

| Source | Documented approach | Application to this academy |
|---|---|---|
| Gymdesk memberships | Individual or family memberships; one family payment; recurring and one-time pricing | Separate the adult payer from students and allocate a family payment explicitly |
| Gymdesk portal | Upcoming, overdue, historical, and shop payments in one billing area | Give members one clear balance and payment history |
| Zen Planner | Automated dues, failed-payment recovery, family plans, member billing management | Add explicit autopay consent, payment-method updates, and bounded recovery workflows |
| WooCommerce Authorize.net | CIM, subscriptions, fraud protection, charge/authorization choices, refund management | Keep saved methods at the gateway and provide restricted, auditable refund controls |

Sources: [Gymdesk memberships](https://docs.gymdesk.com/en/help/docs/membership-options), [Gymdesk portal](https://docs.gymdesk.com/en/help/docs/member-portal-guide), [Zen Planner payments](https://www.zenplanner.com/features/payments-software), [WooCommerce integration](https://woocommerce.com/document/authorize-net-payments-for-woocommerce/).

The older WooCommerce Accept Hosted/SIM plugin is explicitly retired. Its documentation is historical context, not a recommendation to install it or evidence that Authorize.net Accept Hosted itself is retired. [Retired plugin notice](https://woocommerce.com/document/woocommerce-authorize-net-sim/)

## Critical gateway behavior

- **Approved, held, captured, and settled are different.** Fraud-held results must remain under review. A transaction ID or an API-level successful response alone does not establish payment. Refunds and voids also have different lifecycle rules. [Payment transactions](https://developer.authorize.net/api/reference/features/payment-transactions.html)
- **Webhooks are notifications, not the entire ledger.** Authorize.net documents HMAC-SHA512 verification, retry delivery, and querying transaction details. Use durable receipt, deduplication, and reconciliation. [Webhooks](https://developer.authorize.net/api/reference/features/webhooks.html)
- **Saved cards and recurring schedules are separate capabilities.** CIM stores gateway payment profiles and supports variable billing. ARB owns scheduled collection; successfully creating a subscription does not mean its first payment succeeded. [Customer profiles](https://developer.authorize.net/api/reference/features/customer-profiles.html), [ARB](https://developer.authorize.net/api/reference/features/recurring-billing.html)
- **Card-on-file rules depend on processor support.** Record storage consent and distinguish customer-initiated from merchant-initiated use. The newer support material lists broader processor coverage than the older developer guide, so verify the actual merchant processor before selecting request fields. [Current COF support article](https://support.authorize.net/knowledgebase/article/KA-10435/), [Developer COF guide](https://developer.authorize.net/api/reference/features/card-on-file.html), [Processor support](https://developer.authorize.net/api/reference/features/processor-support.html)
- **Sandbox is separate from production.** Sandbox Live Mode enables persisted simulated transactions; sandbox Test Mode returns transaction ID zero and does not store transactions. Neither moves real money. [Testing guide](https://developer.authorize.net/hello_world/testing_guide.html)

## Repository findings

Inspection covered the payment client, API routes, models, reconciliation/sync services, membership billing, settings declarations, and test configuration. No credentials or live gateway transactions were accessed. Findings describe code in the checkout, not verified production exposure.

| Finding | Evidence | Required consequence |
|---|---|---|
| Payment/member lookup routes allow anonymous access | `api/authorize_net_views.py`, `api/urls.py` | Require authentication and object-level authorization; return minimum necessary data |
| Verification accepts almost any non-error status | `get_member_payment_status()` in `api/authorize_net.py` | Verify transaction identity, obligation, amount, and explicit success state |
| Client retries HTTP/network failures automatically | `_post_json()` in `api/authorize_net.py` | Separate safe reporting retries from money-moving requests; unknown outcomes need reconciliation |
| Raw gateway data can be returned/stored | Client `raw` result; `Transaction.raw_response`; reconciliation storage | Introduce allowlisted representations and sanitized persistence |
| Charge endpoint is a 501 placeholder | `authorize_net_capture_payment()` | Build a real hosted-payment lifecycle, not a thin arbitrary charge endpoint |
| Gateway URL override defaults to sandbox independently of environment | `capstone/settings.py`, client URL selection | Validate environment, API host, hosted-form host, and webhook key together |
| Existing reporting distinguishes local payments from imported gateway records | `crm/services/billing.py`, `membership_billing.py` | Preserve history and prevent duplicate revenue during integration |
| Families already have transaction allocations; matching can use names and heuristics | `TransactionAllocation`, `PayerLink`, `api/transaction_reconciliation.py` | New charges require explicit payer/obligation links; historical name matches must never grant card access |
| Monthly dues are currently estimates, not actual collection instructions | `crm/services/membership_billing.py` | Do not turn estimates into charges or retroactive invoices without a controlled migration |
| Test settings use SQLite and disable migrations | `capstone/test_settings.py` | Add migration-enabled and production-database concurrency test lanes |

## Recurring billing decision

Default to one scheduler per billing agreement. For fixed, supported recurring terms, prefer ARB to avoid building a collection scheduler. Compare its calendar behavior to this CRM's anniversary/clamping rules before activation. For variable amounts, complex pauses, or proration, a CRM scheduler using CIM may be appropriate, but it needs stronger concurrency, consent, retry, and reconciliation controls.

Inventory existing gateway subscriptions first. A migration that activates CRM autopay while an existing ARB subscription remains active can double-charge members. An initial immediate payment must cover a defined period, and the subscription must begin at the next unpaid period. ARB creation and payment processing are separate events. [Recurring billing lifecycle](https://developer.authorize.net/api/reference/features/recurring-billing.html)

## Important tradeoff: duplicate prevention

Application locks and unique invoice keys can prevent the CRM from starting two operations concurrently. They cannot retroactively stop a gateway-hosted form already open in another tab. A cancelled browser flow is not proof that no payment occurred, and the hosted token's display deadline is not a proven transaction-cancellation deadline.

Keep one unresolved checkout per obligation, reconcile before replacing it, detect multiple gateway transactions against the same obligation, and route excess receipts to explicit review. Gateway duplicate detection is an additional control, not a distributed exactly-once guarantee. [Transaction settings](https://developer.authorize.net/api/reference/features/payment-transactions.html)

OWASP independently recommends server-side totals, verified callbacks, amount/order matching, and idempotent fulfillment. [Payment gateway integration guidance](https://github.com/OWASP/CheatSheetSeries/blob/master/cheatsheets/Third_Party_Payment_Gateway_Integration_Cheat_Sheet.md)

## Implementation deliverable

Use the companion `authorize-net-implementation-prompt.md` as the implementation assignment. It includes security invariants, data and UI requirements, a risk-based test matrix, sandbox evidence, migration requirements, and release gates. Tests can provide strong evidence but cannot guarantee the absence of all payment or security failures.

Merchant-specific facts still needing validation during implementation: actual processor/currency, existing ARB inventory, enabled CIM/AFDS services, refund/cancellation policies, production database and job runner, guardian account permissions, and PCI validation obligations. Keep dependent production features disabled until these facts are established; independent implementation and mocked tests can proceed.
