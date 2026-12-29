"""Guest checkout and deliberately narrow read-only order status."""

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.http import Http404
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView

from bazaar.guest_access import can_read_order, email_hash, new_read_token
from bazaar.models import BazaarOffering, BazaarOrder
from bazaar.payments.stripe_service import StripeService, StripeServiceError
from bazaar.services import OrderService, BazaarValidationError
from groups.models import Group


class GuestCheckoutThrottle(AnonRateThrottle):
    scope = 'bazaar_guest_checkout'

    def get_rate(self):
        return getattr(settings, 'BAZAAR_GUEST_CHECKOUT_RATE', '10/min')


class GuestReadThrottle(AnonRateThrottle):
    scope = 'bazaar_guest_read'

    def get_rate(self):
        return getattr(settings, 'BAZAAR_GUEST_READ_RATE', '60/min')


class CheckoutInput(serializers.Serializer):
    shop_slug = serializers.SlugField()
    offering_slug = serializers.SlugField()
    buyer_name = serializers.CharField(max_length=255)
    buyer_email = serializers.EmailField()
    buyer_note = serializers.CharField(required=False, allow_blank=True, max_length=2000)
    fulfilment_method = serializers.ChoiceField(choices=['pickup'], default='pickup')
    payment_mode = serializers.ChoiceField(choices=['test'], required=False)


@transaction.atomic
def guest_checkout(data):
    # Demo callers must fail before any order or provider write with live/missing keys.
    if data.get('payment_mode') == 'test' or getattr(settings, 'COMMONS_DEMO_LOCAL', False):
        secret = getattr(settings, 'STRIPE_SECRET_KEY', '') or ''
        public = getattr(settings, 'STRIPE_PUBLISHABLE_KEY', '') or ''
        if not secret.startswith(('sk_test_', 'rk_test_')) or not public.startswith('pk_test_'):
            raise BazaarValidationError('Test payments are not configured for this demo.',
                                        code='test_payments_not_configured')
    digest = email_hash(data['buyer_email'])
    shops = list(Group.objects.filter(slug=data['shop_slug'], deleted_at__isnull=True)[:2])
    if len(shops) != 1:
        raise Http404
    offering = BazaarOffering.objects.filter(
        slug=data['offering_slug'], sponsor_content_type=ContentType.objects.get_for_model(Group),
        sponsor_object_id=shops[0].pk, deleted_at__isnull=True, visibility='public', status='active',
    ).first()
    if offering is None:
        raise Http404
    method = data.get('fulfilment_method', 'pickup')
    if method not in (offering.fulfilment_options or []):
        raise BazaarValidationError('Pickup is not available for this piece.', code='fulfilment_unavailable')
    token, token_hash = new_read_token()
    order = OrderService.create_order(
        offering=offering, buyer=None, buyer_name=data['buyer_name'],
        buyer_email=data['buyer_email'].strip().lower(), buyer_email_hash=digest,
        guest_access_token_hash=token_hash, buyer_note=data.get('buyer_note', ''),
        fulfilment_method=method,
    )
    payment = StripeService.create_payment_intent(order)
    return {'order_id': str(order.pk), 'guest_access_token': token,
            'hold_expires_at': order.hold_expires_at, 'fulfilment_method': order.fulfilment_method, **payment}


class GuestCheckoutView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [GuestCheckoutThrottle]

    def post(self, request):
        serializer = CheckoutInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            return Response(guest_checkout(serializer.validated_data), status=201)
        except (BazaarValidationError, StripeServiceError) as exc:
            return Response({'error': exc.message, 'code': exc.code}, status=400)


class GuestOrderReadView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [GuestReadThrottle]

    def get(self, request, order_id):
        order = BazaarOrder.objects.filter(pk=order_id, deleted_at__isnull=True).first()
        if order is None or not can_read_order(order, request.query_params.get('t', '')):
            raise Http404
        return Response({'order_id': str(order.pk), 'status': order.status,
                         'amount': order.amount, 'currency': order.currency,
                         'hold_expires_at': order.hold_expires_at})
