"""Refund requests retain financial facts without a raw provider payload."""

from django.db import models


class BazaarRefund(models.Model):
    order = models.ForeignKey('bazaar.BazaarOrder', on_delete=models.PROTECT, related_name='refunds')
    stripe_refund_id = models.CharField(max_length=255, unique=True)
    amount = models.PositiveIntegerField()
    status = models.CharField(max_length=24)
    put_back_on_sale = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
