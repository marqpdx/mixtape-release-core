# bazaar/payments/webhooks.py

"""
Stripe Webhook Handlers

Processes incoming Stripe webhook events for payment status updates.

Security:
- Validates webhook signature using STRIPE_WEBHOOK_SECRET
- Idempotent handling (safe to replay events)
- Logs all events for debugging

Events Handled:
- payment_intent.succeeded: Payment completed successfully
- payment_intent.payment_failed: Payment failed
- charge.refunded: Refund processed
- account.updated: Connect account status changed
"""

import json
import logging
from typing import Any, Dict, Optional

import stripe
from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.db import IntegrityError, transaction
from django.utils import timezone
from bazaar.models import StripeEvent, BazaarOrder
from bazaar.services import OrderService
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from bazaar.payments.stripe_service import StripeService, StripeServiceError


logger = logging.getLogger(__name__)


class WebhookError(Exception):
    """Raised when webhook processing fails."""

    def __init__(self, message: str, status_code: int = 400):
        self.message = message
        self.status_code = status_code
        super().__init__(self.message)


def verify_webhook_signature(payload: bytes, sig_header: str, *, connect=False) -> stripe.Event:
    """
    Verify Stripe webhook signature and construct event.

    Args:
        payload: Raw request body
        sig_header: Stripe-Signature header value

    Returns:
        Verified Stripe Event object

    Raises:
        WebhookError: If signature verification fails
    """
    secret_name = "STRIPE_CONNECT_WEBHOOK_SECRET" if connect else "STRIPE_WEBHOOK_SECRET"
    webhook_secret = getattr(settings, secret_name, None)

    if not webhook_secret:
        raise WebhookError(
            f"Stripe webhook secret not configured. Set {secret_name} in settings.",
            status_code=500,
        )

    try:
        event = stripe.Webhook.construct_event(
            payload,
            sig_header,
            webhook_secret,
        )
        return event
    except ValueError as e:
        logger.error(f"Invalid webhook payload: {e}")
        raise WebhookError("Invalid payload", status_code=400)
    except stripe.SignatureVerificationError as e:
        logger.error(f"Invalid webhook signature: {e}")
        raise WebhookError("Invalid signature", status_code=400)


def _webhook(request, *, connect):
    try:
        event = verify_webhook_signature(request.body, request.META.get("HTTP_STRIPE_SIGNATURE", ""), connect=connect)
    except WebhookError as exc:
        return HttpResponse(exc.message, status=exc.status_code)
    try:
        route_event(event)
    except Exception:
        logger.exception("Webhook processing failed; transaction rolled back for retry")
        return HttpResponse("Internal error", status=500)
    return HttpResponse("OK", status=200)


@csrf_exempt
@require_POST
def stripe_webhook(request):
    return _webhook(request, connect=False)


@csrf_exempt
@require_POST
def stripe_connect_webhook(request):
    return _webhook(request, connect=True)


@transaction.atomic
def route_event(event):
    # Insert before dispatch. The nested savepoint makes duplicate conflicts safe.
    try:
        with transaction.atomic():
            record = StripeEvent.objects.create(
                event_id=event["id"], type=event["type"],
                account=event.get("account") or "", livemode=event.get("livemode", False),
            )
    except IntegrityError:
        if StripeEvent.objects.filter(event_id=event["id"]).exists():
            return
        raise
    data = event["data"]["object"]
    handlers = {
        "payment_intent.succeeded": handle_payment_intent_succeeded,
        "payment_intent.payment_failed": handle_payment_intent_failed,
        "charge.refunded": handle_charge_refunded,
        "charge.dispute.created": handle_charge_dispute_created,
        "account.updated": handle_account_updated,
    }
    handler = handlers.get(event["type"])
    try:
        with transaction.atomic():
            if handler and not record.account:
                raise StripeServiceError('The event has no connected account.', code='missing_account')
            if event["type"].startswith(("payment_intent.", "charge.")) and handler:
                intent_id = data.get("id") if event["type"].startswith("payment_intent.") else data.get("payment_intent")
                order = BazaarOrder.objects.select_for_update().filter(
                    stripe_payment_intent_id=intent_id, deleted_at__isnull=True,
                ).first() if intent_id else None
                if order is None:
                    logger.info("No Bazaar order for Stripe event %s", record.event_id)
                    handler = None
                elif StripeService.payment_profile(order).stripe_account_id != record.account:
                    logger.error("Stripe merchant mismatch: event=%s order=%s account=%s",
                                 record.event_id, order.pk, record.account)
                    raise StripeServiceError("merchant mismatch", code="merchant_mismatch")
            if event["type"] == "account.updated" and record.account and record.account != data.get("id"):
                raise StripeServiceError("merchant mismatch in account update", code="merchant_mismatch")
            if handler:
                outcome_error = handler(data)
                if outcome_error:
                    record.error = outcome_error
                    logger.error('Stripe event %s completed with error: %s', record.event_id, record.error)
    except StripeServiceError as exc:
        record.error = f"{exc.code}: {exc.message}"
        logger.error("Stripe event %s rejected: %s", record.event_id, record.error)
    record.processed_at = timezone.now()
    record.save(update_fields=["processed_at", "error"])


# -----------------------------------------------------------------------------
# Event Handlers
# -----------------------------------------------------------------------------


def handle_payment_intent_succeeded(payment_intent: Dict[str, Any]) -> None:
    """
    Handle successful payment.

    Updates order status and triggers fulfillment.
    """
    payment_intent_id = payment_intent.get("id")
    charge_id = payment_intent.get("latest_charge")

    # Get charge ID from the latest charge
    charges = payment_intent.get("charges", {})
    if charges and charges.get("data"):
        charge_id = charges["data"][0].get("id")

    logger.info(f"Payment succeeded: {payment_intent_id}")

    StripeService.handle_payment_success(
        payment_intent_id=payment_intent_id,
        charge_id=charge_id,
    )


def handle_payment_intent_failed(payment_intent: Dict[str, Any]) -> None:
    """
    Handle failed payment.

    Logs failure and optionally notifies buyer.
    """
    payment_intent_id = payment_intent.get("id")
    last_error = payment_intent.get("last_payment_error", {})
    failure_message = last_error.get("message", "Payment failed")

    logger.warning(f"Payment failed: {payment_intent_id} - {failure_message}")

    StripeService.handle_payment_failed(
        payment_intent_id=payment_intent_id,
        failure_message=failure_message,
    )


def handle_charge_refunded(charge: Dict[str, Any]) -> None:
    """
    Handle refund completion.

    Updates order status if fully refunded.
    """
    charge_id = charge.get("id")
    payment_intent_id = charge.get("payment_intent")
    amount_refunded = charge.get("amount_refunded", 0)
    amount_captured = charge.get("amount_captured", 0)
    fully_refunded = charge.get("refunded", False)

    logger.info(
        f"Charge refunded: {charge_id}, "
        f"amount_refunded={amount_refunded}, "
        f"fully_refunded={fully_refunded}"
    )

    # Find and update the order
    if payment_intent_id:
        from bazaar.models import BazaarOrder
        from bazaar.services import OrderService

        try:
            order = BazaarOrder.objects.get(
                stripe_payment_intent_id=payment_intent_id,
                deleted_at__isnull=True,
            )

            if fully_refunded:
                # Add note about full refund
                OrderService.add_vendor_note(
                    order,
                    f"Full refund processed: {amount_refunded / 100:.2f} {order.currency}",
                )
                # Optionally cancel the order
                # OrderService.cancel_order(order, reason="Full refund processed")
            else:
                # Partial refund - just add note
                OrderService.add_vendor_note(
                    order,
                    f"Partial refund processed: {amount_refunded / 100:.2f} {order.currency}",
                )

        except BazaarOrder.DoesNotExist:
            logger.warning(f"Order not found for PaymentIntent {payment_intent_id}")


def handle_account_updated(account: Dict[str, Any]) -> None:
    """
    Handle Stripe Connect account updates.

    Updates vendor's payment capability status.
    """
    return StripeService.update_connect_account(account)


# -----------------------------------------------------------------------------
# Checkout Session Handlers (optional, for Checkout integration)
# -----------------------------------------------------------------------------


def handle_checkout_session_completed(session: Dict[str, Any]) -> None:
    """
    Handle Checkout Session completion.

    Used if using Stripe Checkout instead of custom PaymentIntent flow.
    """
    session_id = session.get("id")
    payment_intent_id = session.get("payment_intent")
    metadata = session.get("metadata", {})

    logger.info(f"Checkout completed: {session_id}")

    if payment_intent_id:
        StripeService.handle_payment_success(
            payment_intent_id=payment_intent_id,
        )


def handle_charge_dispute_created(dispute):
    order = BazaarOrder.objects.select_for_update().filter(
        stripe_payment_intent_id=dispute.get("payment_intent"), deleted_at__isnull=True,
    ).first()
    if order:
        message = f"Stripe dispute {dispute.get('id')}: {dispute.get('reason', 'unspecified')}"
        logger.error("%s (order %s)", message, order.pk)
        OrderService.add_vendor_note(order, message)
