from __future__ import annotations

import json
import logging
import re
import time
from datetime import date, datetime
from typing import Any, Dict, List, Optional

import httpx
from payments.config import settings
from django.core.exceptions import ImproperlyConfigured

logger = logging.getLogger(__name__)


class GatewayRejected(ValueError):
    """Expose validated API codes only, never gateway-provided error text."""
    def __init__(self, messages):
        items = messages if isinstance(messages, list) else [messages]
        self.codes = tuple(dict.fromkeys(item['code'] for item in items if isinstance(item, dict)
                           and isinstance(item.get('code'), str) and re.fullmatch(r'E\d{5}', item['code'])))[:10]
        super().__init__('Authorize.net rejected the request' + (': ' + ', '.join(self.codes) if self.codes else ''))


class AuthorizeNetClient:
    """Thin wrapper around Authorize.Net's payment and reporting API."""

    def __init__(self, login_id: Optional[str] = None, transaction_key: Optional[str] = None, environment: Optional[str] = None):
        self.environment = (environment or getattr(settings, "AUTHORIZE_ENVIRONMENT", "sandbox")).lower()
        scoped_settings = settings.for_environment(self.environment)
        self.login_id = login_id or scoped_settings.AUTHORIZE_LOGIN_ID
        self.transaction_key = transaction_key or scoped_settings.AUTHORIZE_TRANSACTION_KEY

        hosts = {"sandbox": "https://apitest.authorize.net", "production": "https://api.authorize.net"}
        if self.environment not in hosts:
            raise ImproperlyConfigured("Invalid Authorize.net environment")
        self.base_url = hosts[self.environment]
        override = scoped_settings.AUTHORIZE_API_URL.rstrip("/")
        if override and override != self.base_url:
            raise ImproperlyConfigured("Authorize.net API host does not match environment")
        self.hosted_url = ("https://test.authorize.net/payment/payment" if self.environment == "sandbox"
                           else "https://accept.authorize.net/payment/payment")

    def _post_json(self, payload: Dict[str, Any], max_attempts: int = 4) -> Dict[str, Any]:
        if not self.is_configured:
            raise ValueError("Authorize.net credentials are not configured")

        # Only reporting operations are safe to retry automatically.
        if not all(name.startswith("get") and name != "getHostedPaymentPageRequest" for name in payload):
            max_attempts = 1

        for attempt in range(max_attempts):
            try:
                response = httpx.post(
                    f"{self.base_url}/xml/v1/request.api",
                    json=payload,
                    headers=self._auth_headers(),
                    timeout=30,
                )
                if response.status_code == 429 or response.status_code >= 500:
                    if attempt == max_attempts - 1:
                        response.raise_for_status()
                    delay = min(30, 2 ** attempt)
                    logger.warning("Authorize.Net returned HTTP %s; retrying in %ss", response.status_code, delay)
                    time.sleep(delay)
                    continue
                response.raise_for_status()
                break
            except (httpx.HTTPError, OSError):
                if attempt == max_attempts - 1:
                    raise
                delay = min(30, 2 ** attempt)
                logger.warning("Authorize.Net reporting request failed; retrying in %ss", delay)
                time.sleep(delay)

        try:
            body = response.json()
        except ValueError as exc:
            raise ValueError("Invalid gateway response") from None

        if not isinstance(body, dict):
            raise ValueError("Invalid gateway response")

        messages = body.get("messages") if isinstance(body, dict) else {}
        if isinstance(messages, dict):
            result_code = str(messages.get("resultCode") or "").lower()
            message_items = messages.get("message") or []
            if result_code == "error":
                raise GatewayRejected(message_items)
        if not isinstance(messages, dict) or messages.get("resultCode") != "Ok":
            raise ValueError("Invalid gateway result")

        return body

    @property
    def is_configured(self) -> bool:
        return bool(self.login_id and self.transaction_key)

    def _auth_headers(self) -> Dict[str, str]:
        if not self.is_configured:
            raise ValueError("Authorize.Net credentials are not configured.")

        return {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def hosted_checkout(self, attempt, return_url):
        options = {
            "hostedPaymentReturnOptions": {"showReceipt": True, "url": return_url, "cancelUrl": return_url},
            "hostedPaymentPaymentOptions": {"cardCodeRequired": True, "showCreditCard": True, "showBankAccount": False},
            "hostedPaymentCustomerOptions": {"addPaymentProfile": False},
            "hostedPaymentBillingAddressOptions": {"show": True, "required": True},
            "hostedPaymentSecurityOptions": {"captcha": True},
        }
        body = self._post_json({"getHostedPaymentPageRequest": {
            "merchantAuthentication": {"name": self.login_id, "transactionKey": self.transaction_key},
            "refId": attempt.reference,
            "transactionRequest": {
                "transactionType": "authCaptureTransaction", "amount": str(attempt.invoice.amount),
                "order": {"invoiceNumber": attempt.reference},
                "transactionSettings": {"setting": [{"settingName": "allowPartialAuth", "settingValue": "false"}]},
            },
            "hostedPaymentSettings": {"setting": [{"settingName": name, "settingValue": json.dumps(value)}
                                                   for name, value in options.items()]},
        }}, max_attempts=1)
        token = body.get("token")
        if not isinstance(token, str) or not token:
            raise ValueError("Missing hosted payment token")
        return token

    def transaction_details(self, transaction_id):
        body = self._post_json({"getTransactionDetailsRequest": {
            "merchantAuthentication": {"name": self.login_id, "transactionKey": self.transaction_key},
            "transId": str(transaction_id),
        }})
        tx = body.get("transaction")
        if not isinstance(tx, dict) or str(tx.get("transId")) != str(transaction_id) or str(transaction_id) == "0":
            raise ValueError("Invalid transaction identity")
        return tx

    def operation(self, name, fields):
        return self._post_json({name: {"merchantAuthentication": {
            "name": self.login_id, "transactionKey": self.transaction_key}, **fields}}, max_attempts=1)

    def profile_from_transaction(self, attempt):
        body = self.operation("createCustomerProfileFromTransactionRequest", {
            "transId": attempt.gateway_id, "customer": {"merchantCustomerId": str(attempt.invoice.payer_id)}})
        profile = str(body.get("customerProfileId", ""))
        profiles = body.get("customerPaymentProfileIdList") or []
        if isinstance(profiles, dict):
            profiles = profiles.get("numericString", [])
        if isinstance(profiles, str):
            profiles = [profiles]
        if not profile.isdigit() or not profiles or not str(profiles[0]).isdigit():
            raise ValueError("Missing payment profile identity")
        return profile, str(profiles[0])

    def create_subscription(self, agreement):
        body = self.operation("ARBCreateSubscriptionRequest", {"refId": agreement.reference, "subscription": {
            "name": agreement.reference, "paymentSchedule": {"interval": {"length": 1, "unit": "months"},
                "startDate": agreement.start_date.isoformat(), "totalOccurrences": 9999},
            "amount": str(agreement.amount),
            "profile": {"customerProfileId": agreement.customer_profile_id,
                        "customerPaymentProfileId": agreement.payment_profile_id}}})
        identity = str(body.get("subscriptionId", ""))
        if not identity.isdigit() or identity == "0":
            raise ValueError("Missing subscription identity")
        return identity

    def cancel_subscription(self, identity):
        self.operation("ARBCancelSubscriptionRequest", {"subscriptionId": identity})

    def subscription(self, identity):
        return self.operation("ARBGetSubscriptionRequest", {"subscriptionId": identity, "includeTransactions": True}).get("subscription", {})

    def refund_or_void(self, operation, original):
        request = {"transactionType": "refundTransaction" if operation.kind == "refund" else "voidTransaction"}
        if operation.kind == "refund":
            import re
            card = (original.get("payment") or {}).get("creditCard") or {}
            last_four = str(card.get("cardNumber", ""))[-4:]
            if not re.fullmatch(r"\d{4}", last_four):
                raise ValueError("Missing masked card reference")
            request.update(amount=str(operation.amount), payment={"creditCard": {"cardNumber": last_four, "expirationDate": "XXXX"}})
        # Authorize.net converts JSON to its ordered XML schema: amount and
        # payment must precede refTransId.
        request["refTransId"] = operation.attempt.gateway_id
        body = self.operation("createTransactionRequest", {"refId": operation.id.hex[:20], "transactionRequest": request})
        result = body.get("transactionResponse") or {}
        if str(result.get("responseCode")) != "1" or not str(result.get("transId", "")).isdigit() or str(result["transId"]) == "0":
            raise ValueError("Operation outcome requires reconciliation")
        return str(result["transId"])

    def unsettled_transactions(self):
        offset = 1
        while True:
            body = self._post_json({"getUnsettledTransactionListRequest": {
                "merchantAuthentication": {"name": self.login_id, "transactionKey": self.transaction_key},
                "paging": {"limit": "1000", "offset": str(offset)},
            }})
            rows = body.get("transactions") or []
            if not isinstance(rows, list):
                raise ValueError("Invalid unsettled transaction list")
            yield from rows
            if len(rows) < 1000:
                break
            offset += 1000

    def get_transaction_details(self, transaction_id: str) -> Dict[str, Any]:
        """Fetch transaction details by transaction ID using Authorize.Net reporting API."""
        if not self.is_configured:
            return {
                "status": "not_configured",
                "message": "Authorize.Net credentials are not configured.",
            }

        try:
            payload = {
                "getTransactionDetailsRequest": {
                    "merchantAuthentication": {
                        "name": self.login_id,
                        "transactionKey": self.transaction_key,
                    },
                    "transId": str(transaction_id),
                }
            }
            body = self._post_json(payload)

            tx = body.get("transaction") or body
            return {
                "transaction_id": tx.get("transId") or tx.get("trans_id") or transaction_id,
                "status": tx.get("transactionStatus") or tx.get("transaction_status"),
                "response_code": tx.get("responseCode") or tx.get("response_code"),
                "amount": tx.get("authAmount") or tx.get("settleAmount") or tx.get("amount"),
                "auth_code": tx.get("authCode") or tx.get("authorizationCode"),
                "settlement_state": tx.get("settlementState") or tx.get("settlement_state"),
                "raw": body,
            }
        except Exception as exc:
            logger.warning("Authorize.Net transaction lookup failed")
            return {
                "status": "error",
                "message": "Unable to retrieve transaction details from Authorize.Net.",
                "transaction_id": str(transaction_id),
            }

    def get_transactions_for_date_range(self, start_date, end_date) -> List[Dict[str, Any]]:
        """Return every transaction in settled batches, paging each batch.

        Accepts either `date` (whole-day range) or `datetime` (precise range,
        used for the rolling-hour recurring sync) for start_date/end_date.
        """
        if not self.is_configured:
            return []

        def _to_iso(value, end_of_day):
            if isinstance(value, datetime):
                return value.strftime("%Y-%m-%dT%H:%M:%SZ")
            return f"{value.isoformat()}T{'23:59:59' if end_of_day else '00:00:00'}Z"

        batch_payload = {
            "getSettledBatchListRequest": {
                "merchantAuthentication": {
                    "name": self.login_id,
                    "transactionKey": self.transaction_key,
                },
                "firstSettlementDate": _to_iso(start_date, end_of_day=False),
                "lastSettlementDate": _to_iso(end_date, end_of_day=True),
            }
        }
        batch_body = self._post_json(batch_payload)
        batches = batch_body.get("batchList") or []
        if isinstance(batches, dict):
            batches = batches.get("batch") or []
        if not isinstance(batches, list):
            return []

        all_transactions: List[Dict[str, Any]] = []
        for batch in batches:
            batch_id = batch.get("batchId")
            if not batch_id:
                continue

            # Settlement date/time is a batch-level attribute, not per-transaction.
            batch_settlement_utc = batch.get("settlementTimeUTC")
            batch_settlement_local = batch.get("settlementTimeLocal")

            offset = 1
            while True:
                tx_list_payload = {
                    "getTransactionListRequest": {
                        "merchantAuthentication": {
                            "name": self.login_id,
                            "transactionKey": self.transaction_key,
                        },
                        "batchId": str(batch_id),
                        "sorting": {"orderBy": "submitTimeUTC", "orderDescending": True},
                        "paging": {"limit": "1000", "offset": str(offset)},
                    }
                }
                tx_body = self._post_json(tx_list_payload)
                tx_response = tx_body.get("transactions") or tx_body.get("getTransactionListResponse", {}).get("transactions") or {}
                if isinstance(tx_response, dict):
                    transaction_items = tx_response.get("transaction") or []
                elif isinstance(tx_response, list):
                    transaction_items = tx_response
                else:
                    transaction_items = []

                if isinstance(transaction_items, dict):
                    transaction_items = [transaction_items]

                for item in transaction_items:
                    item["_batchId"] = batch_id
                    item["_settlementTimeUTC"] = batch_settlement_utc
                    item["_settlementTimeLocal"] = batch_settlement_local

                all_transactions.extend(transaction_items)
                if len(transaction_items) < 1000:
                    break
                offset += 1000

        return all_transactions


def get_member_payment_status(member, transaction_id: Optional[str] = None, amount: Optional[str] = None):
    """Return a normalized membership payment and expiration status for a member."""
    from crm.models import Payment

    today = date.today()
    membership_start = member.membership_start_date
    membership_end = member.membership_end_date

    if membership_end:
        days_until_expiration = (membership_end - today).days
    else:
        days_until_expiration = None

    is_expired = bool(membership_end and membership_end < today)
    is_active = bool(membership_end and membership_end >= today and member.is_active)

    latest_payment = (
        Payment.objects.filter(user=member.user).order_by("-payment_date", "-timestamp").first()
        if member.user_id
        else None
    )

    result = {
        "member_id": member.id,
        "member_name": str(member),
        "is_active": bool(member.is_active),
        "membership_start_date": membership_start.isoformat() if membership_start else None,
        "membership_end_date": membership_end.isoformat() if membership_end else None,
        "is_expired": is_expired,
        "membership_status": "expired" if is_expired else "active" if is_active else "pending",
        "days_until_expiration": days_until_expiration,
        "latest_payment": {
            "id": latest_payment.id,
            "amount": str(latest_payment.amount),
            "payment_date": latest_payment.payment_date.isoformat() if latest_payment.payment_date else None,
            "status": latest_payment.status,
            "payment_method": latest_payment.payment_method,
        } if latest_payment else None,
        "payment_verified": False,
    }

    if transaction_id:
        from payments.models import PaymentAttempt
        result["payment_verified"] = PaymentAttempt.objects.filter(
            invoice__member=member, gateway_id=str(transaction_id), state="settled",
            environment=getattr(settings, "AUTHORIZE_ENVIRONMENT", "sandbox"),
            merchant=getattr(settings, "AUTHORIZE_LOGIN_ID", ""),
        ).exists()

    if amount and latest_payment is not None:
        from payments.services import money
        result["amount_matches"] = latest_payment.amount >= money(amount)
    else:
        result["amount_matches"] = None

    return result
