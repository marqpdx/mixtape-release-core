# bazaar/payments/stripe_service.py

"""
Stripe Service for Bazaar

Handles all Stripe API interactions for payment processing.

Architecture:
- Uses Stripe Connect for multi-vendor payouts
- Direct charges on the sponsor account; no platform custody

Flow:
1. Buyer creates order → order.status = PENDING
2. Frontend requests PaymentIntent → StripeService.create_payment_intent()
3. Buyer completes payment in frontend (Stripe Elements)
4. Stripe webhook fires → StripeService.handle_payment_success()
5. Order confirmed → order.status = CONFIRMED
"""

import logging
from decimal import Decimal
from typing import Any, Dict, Optional

import stripe
from django.conf import settings
from django.db import transaction

from bazaar.models import BazaarOffering, BazaarOrder, VendorPaymentProfile
from django.contrib.contenttypes.models import ContentType
from django.utils import timezone
from bazaar.constants import OrderStatus
from bazaar.services import OrderService, FulfillmentService
from bazaar.services.validation import BazaarValidationError


logger = logging.getLogger(__name__)


class StripeServiceError(Exception):
    """Raised when a Stripe operation fails."""

    def __init__(self, message: str, code: Optional[str] = None, stripe_error: Optional[Exception] = None):
        self.message = message
        self.code = code or "stripe_error"
        self.stripe_error = stripe_error
        super().__init__(self.message)


class StripeService:
    """
    Service for Stripe payment operations.

    All methods are classmethods for stateless operation.
    Configure Stripe API key in settings.STRIPE_SECRET_KEY.
    """

    @staticmethod
    def platform_fee_percent():
        fee = Decimal(str(getattr(settings, "BAZAAR_PLATFORM_FEE_PERCENT", 0)))
        if not fee.is_finite() or not 0 <= fee <= 1:
            raise StripeServiceError("Platform fee must be a fraction between 0 and 1.", code="invalid_platform_fee")
        return fee

    @classmethod
    def _get_stripe(cls):
        """Get configured Stripe module."""
        api_key = getattr(settings, "STRIPE_SECRET_KEY", None)
        if not api_key:
            raise StripeServiceError(
                "Stripe API key not configured. Set STRIPE_SECRET_KEY in settings.",
                code="stripe_not_configured",
            )
        stripe.api_key = api_key
        api_version = getattr(settings, "STRIPE_API_VERSION", "2025-12-15.clover")
        if not api_version:
            raise StripeServiceError(
                "Set STRIPE_API_VERSION to an explicit Stripe API version.",
                code="stripe_api_version_not_configured",
            )
        stripe.api_version = api_version
        return stripe

    # -------------------------------------------------------------------------
    # PaymentIntent Operations
    # -------------------------------------------------------------------------

    @classmethod
    def create_payment_intent(
        cls,
        order: BazaarOrder,
    ) -> Dict[str, Any]:
        """
        Create a Stripe PaymentIntent for an order.

        Args:
            order: The pending order

        Returns:
            Dict with payment_intent_id and client_secret

        Raises:
            StripeServiceError: If PaymentIntent creation fails
            BazaarValidationError: If order is not in valid state
        """
        if order.status != OrderStatus.PENDING:
            raise BazaarValidationError(
                f"Cannot create PaymentIntent for order in status {order.status}. Must be PENDING.",
                code="invalid_order_status",
            )

        if order.amount == 0:
            # Free order - no payment needed
            return cls._handle_free_order(order)

        profile = cls.payment_profile(order)
        if not profile.charges_enabled:
            raise StripeServiceError("The shop cannot accept charges yet.", code="charges_disabled")
        stripe_client = cls._get_stripe()

        try:
            # Build PaymentIntent params
            params = {
                "amount": order.amount,
                "currency": order.currency.lower(),
                "metadata": {
                    "order_id": str(order.id),
                    "offering_id": str(order.offering_id),
                },
                "description": f"Order {order.id} - {order.offering.title}",
            }
            if order.buyer_id:
                params['metadata']['buyer_id'] = str(order.buyer_id)
            else:
                params['metadata']['buyer_email_hash'] = order.buyer_email_hash
            receipt_address = order.buyer.email if order.buyer_id else order.buyer_email
            if profile.send_stripe_receipts and receipt_address:
                params['receipt_email'] = receipt_address

            params["stripe_account"] = profile.stripe_account_id
            params["automatic_payment_methods"] = {"enabled": True}
            fee = int(order.amount * cls.platform_fee_percent())
            if fee > 0:
                params["application_fee_amount"] = fee

            # Create PaymentIntent
            payment_intent = stripe_client.PaymentIntent.create(**params)

            # Store PaymentIntent ID on order
            order.stripe_payment_intent_id = payment_intent.id
            order.save(update_fields=["stripe_payment_intent_id", "updated_at"])

            logger.info(f"Created PaymentIntent {payment_intent.id} for order {order.id}")

            return {
                "payment_intent_id": payment_intent.id,
                "client_secret": payment_intent.client_secret,
                "publishable_key": getattr(settings, "STRIPE_PUBLISHABLE_KEY", ""),
                "stripe_account": profile.stripe_account_id,
                "amount": order.amount,
                "currency": order.currency,
            }

        except stripe.StripeError as e:
            logger.error('Stripe error creating PaymentIntent (%s)', type(e).__name__)
            raise StripeServiceError(
                'Failed to create payment.',
                code="payment_intent_failed",
                stripe_error=e,
            )

    @staticmethod
    def payment_profile(order):
        offering = order.offering
        try:
            return VendorPaymentProfile.objects.get(
                sponsor_content_type=offering.sponsor_content_type,
                sponsor_object_id=offering.sponsor_object_id,
            )
        except VendorPaymentProfile.DoesNotExist as exc:
            raise StripeServiceError("The shop has not connected Stripe.", code="vendor_not_connected") from exc

    @classmethod
    def _handle_free_order(cls, order: BazaarOrder) -> Dict[str, Any]:
        """
        Handle a free order (no payment required).

        Immediately confirms the order.
        """
        with transaction.atomic():
            OrderService.confirm_order(order)
            FulfillmentService.handle_order_confirmed(order)
            from bazaar.emails import deliver_order_emails
            transaction.on_commit(lambda: deliver_order_emails(order.pk))

        return {
            "payment_intent_id": None,
            "client_secret": None,
            "amount": 0,
            "currency": order.currency,
            "free": True,
            "order_status": order.status,
        }

    @classmethod
    def retrieve_payment_intent(cls, payment_intent_id: str, *, order: BazaarOrder) -> Dict[str, Any]:
        """
        Retrieve a PaymentIntent from Stripe.

        Args:
            payment_intent_id: Stripe PaymentIntent ID

        Returns:
            PaymentIntent data
        """
        stripe_client = cls._get_stripe()

        try:
            payment_intent = stripe_client.PaymentIntent.retrieve(payment_intent_id, stripe_account=cls.payment_profile(order).stripe_account_id)
            return {
                "id": payment_intent.id,
                "status": payment_intent.status,
                "amount": payment_intent.amount,
                "currency": payment_intent.currency,
                "metadata": payment_intent.metadata,
            }
        except stripe.StripeError as e:
            logger.error(f"Stripe error retrieving PaymentIntent: {e}")
            raise StripeServiceError(
                f"Failed to retrieve payment: {str(e)}",
                code="payment_intent_retrieve_failed",
                stripe_error=e,
            )

    @classmethod
    def cancel_payment_intent(cls, payment_intent_id: str, *, order: BazaarOrder) -> bool:
        """
        Cancel a PaymentIntent.

        Args:
            payment_intent_id: Stripe PaymentIntent ID

        Returns:
            True if cancelled successfully
        """
        stripe_client = cls._get_stripe()

        try:
            stripe_client.PaymentIntent.cancel(payment_intent_id, stripe_account=cls.payment_profile(order).stripe_account_id)
            logger.info(f"Cancelled PaymentIntent {payment_intent_id}")
            return True
        except stripe.StripeError as e:
            logger.error('Stripe error cancelling PaymentIntent (%s)', type(e).__name__)
            return False

    # -------------------------------------------------------------------------
    # Payment Success Handling
    # -------------------------------------------------------------------------

    @classmethod
    @transaction.atomic
    def handle_payment_success(
        cls,
        payment_intent_id: str,
        charge_id: Optional[str] = None,
    ) -> BazaarOrder:
        """
        Handle successful payment (webhook callback).

        Confirms the order and triggers fulfillment.

        Args:
            payment_intent_id: Stripe PaymentIntent ID
            charge_id: Stripe Charge ID (optional)

        Returns:
            Confirmed order

        Raises:
            StripeServiceError: If order not found or already processed
        """
        # Find order by PaymentIntent ID
        try:
            order = BazaarOrder.objects.select_for_update().get(
                stripe_payment_intent_id=payment_intent_id,
                deleted_at__isnull=True,
            )
        except BazaarOrder.DoesNotExist:
            raise StripeServiceError(
                f"Order not found for PaymentIntent {payment_intent_id}",
                code="order_not_found",
            )

        if order.status == OrderStatus.CANCELLED or (
            order.status == OrderStatus.PENDING and order.hold_expires_at is not None
            and order.hold_expires_at <= timezone.now()
        ):
            return cls._refund_unavailable_payment(order, charge_id)

        # Check if already processed
        if order.status != OrderStatus.PENDING:
            logger.info(f"Order {order.id} already processed (status: {order.status})")
            return order

        # Confirm the order
        try:
            order = OrderService.confirm_order(
                order, stripe_payment_intent_id=payment_intent_id, stripe_charge_id=charge_id or '',
            )
        except BazaarValidationError as exc:
            if exc.code in ('hold_expired', 'offering_sold'):
                return cls._refund_unavailable_payment(order, charge_id)
            raise StripeServiceError(exc.message, code=exc.code) from exc

        # Handle post-confirmation fulfillment
        order = FulfillmentService.handle_order_confirmed(order)
        from bazaar.emails import deliver_order_emails
        transaction.on_commit(lambda: deliver_order_emails(order.pk))

        logger.info(f"Order {order.id} confirmed via PaymentIntent {payment_intent_id}")

        return order

    @classmethod
    def _refund_unavailable_payment(cls, order, charge_id):
        if order.refunded_amount >= order.amount:
            return order
        order.stripe_charge_id = charge_id or order.stripe_charge_id
        order.save(update_fields=['stripe_charge_id', 'updated_at'])
        try:
            cls.create_refund(order, put_back_on_sale=False)
        except StripeServiceError:
            # This must roll back the event so Stripe can retry a failed refund.
            raise RuntimeError('Late payment refund needs retry.') from None
        order.refresh_from_db()
        return order

    @classmethod
    @transaction.atomic
    def handle_payment_failed(cls, payment_intent_id: str, failure_message: str = "") -> BazaarOrder:
        """
        Handle failed payment.

        Optionally cancels the order or leaves it pending for retry.

        Args:
            payment_intent_id: Stripe PaymentIntent ID
            failure_message: Reason for failure

        Returns:
            Order (may be updated)
        """
        try:
            order = BazaarOrder.objects.select_for_update().get(
                stripe_payment_intent_id=payment_intent_id,
                deleted_at__isnull=True,
            )
        except BazaarOrder.DoesNotExist:
            raise StripeServiceError(
                f"Order not found for PaymentIntent {payment_intent_id}",
                code="order_not_found",
            )

        # Log the failure
        if order.status != OrderStatus.PENDING:
            return order
        logger.warning('Payment failed for order %s', order.id)

        # Add note about failure (don't cancel - allow retry)
        OrderService.add_vendor_note(order, f"Payment failed: {failure_message}")
        return OrderService.cancel_order(order, reason='Payment failed')

    # -------------------------------------------------------------------------
    # Refund Operations (v1)
    # -------------------------------------------------------------------------

    @classmethod
    def create_refund(
        cls,
        order: BazaarOrder,
        amount: Optional[int] = None,
        reason: str = "",
        put_back_on_sale: bool = True,
    ) -> Dict[str, Any]:
        """
        Create a refund for an order.

        Args:
            order: The order to refund
            amount: Amount to refund in minor units (None = full refund)
            reason: Reason for refund

        Returns:
            Refund data

        Raises:
            StripeServiceError: If refund fails
        """
        from bazaar.services.refund_service import RefundService
        return RefundService.create(order, amount, reason, put_back_on_sale=put_back_on_sale)

    # -------------------------------------------------------------------------
    # Stripe Connect (Vendor Onboarding)
    # -------------------------------------------------------------------------

    @classmethod
    @transaction.atomic
    def create_connect_account(cls, sponsor, owner):
        # Lock the shop, including its first onboarding, to avoid duplicate accounts.
        sponsor = type(sponsor).objects.select_for_update().get(pk=sponsor.pk)
        ct = ContentType.objects.get_for_model(sponsor)
        profile = VendorPaymentProfile.objects.filter(
            sponsor_content_type=ct, sponsor_object_id=sponsor.pk,
        ).first()
        sdk = cls._get_stripe()
        try:
            if profile is None:
                account = sdk.Account.create(
                    type="standard", email=owner.email,
                    idempotency_key=f"bazaar-connect-{sponsor.pk}",
                )
                profile = VendorPaymentProfile.objects.create(
                    sponsor=sponsor, stripe_account_id=account.id,
                )
            counter = f"{settings.FRONTEND_URL.rstrip('/')}/groups/{sponsor.slug}/counter/payments"
            link = sdk.AccountLink.create(
                account=profile.stripe_account_id, refresh_url=counter,
                return_url=counter, type="account_onboarding",
            )
            return {"account_id": profile.stripe_account_id, "onboarding_url": link.url}
        except stripe.StripeError as exc:
            raise StripeServiceError(str(exc), code="connect_account_failed") from exc

    @classmethod
    @transaction.atomic
    def update_connect_account(cls, account):
        profile = VendorPaymentProfile.objects.select_for_update().filter(
            stripe_account_id=account.get("id"),
        ).first()
        if profile is None:
            return
        for field in ("charges_enabled", "payouts_enabled", "details_submitted"):
            setattr(profile, field, bool(account.get(field, False)))
        profile.save(update_fields=['charges_enabled', 'payouts_enabled', 'details_submitted', 'updated_at'])
        if profile.details_submitted and profile.apple_pay_domain_registered_at is None:
            domain = getattr(settings, "BAZAAR_SHOPFRONT_DOMAIN", "")
            if not domain:
                return 'shopfront_domain_not_configured: Set BAZAAR_SHOPFRONT_DOMAIN before registering the domain.'
            try:
                cls._get_stripe().PaymentMethodDomain.create(
                    domain_name=domain, stripe_account=profile.stripe_account_id,
                    idempotency_key=f"bazaar-domain-{profile.stripe_account_id}-{domain}",
                )
            except stripe.StripeError:
                return 'domain_registration_failed: Payment-method domain registration failed.'
            except StripeServiceError as exc:
                return f'{exc.code}: Payment-method domain registration could not be completed.'
            profile.apple_pay_domain_registered_at = timezone.now()
            profile.save(update_fields=['apple_pay_domain_registered_at', 'updated_at'])
        return None

    @classmethod
    def get_connect_account_status(cls, account_id: str) -> Dict[str, Any]:
        """
        Get Stripe Connect account status.

        Args:
            account_id: Stripe Connect account ID

        Returns:
            Account status data
        """
        stripe_client = cls._get_stripe()

        try:
            account = stripe_client.Account.retrieve(account_id)

            return {
                "account_id": account.id,
                "charges_enabled": account.charges_enabled,
                "payouts_enabled": account.payouts_enabled,
                "details_submitted": account.details_submitted,
                "requirements": account.requirements,
            }

        except stripe.StripeError as e:
            logger.error(f"Stripe error retrieving Connect account: {e}")
            raise StripeServiceError(
                f"Failed to retrieve vendor account: {str(e)}",
                code="connect_account_retrieve_failed",
                stripe_error=e,
            )
