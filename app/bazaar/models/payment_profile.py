import uuid

from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import models

from groups.models import Group


class VendorPaymentProfile(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sponsor_content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT)
    sponsor_object_id = models.UUIDField()
    sponsor = GenericForeignKey('sponsor_content_type', 'sponsor_object_id')
    stripe_account_id = models.CharField(max_length=255, unique=True)
    charges_enabled = models.BooleanField(default=False)
    payouts_enabled = models.BooleanField(default=False)
    details_submitted = models.BooleanField(default=False)
    send_stripe_receipts = models.BooleanField(default=True)
    apple_pay_domain_registered_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=['sponsor_content_type', 'sponsor_object_id'], name='bazaar_payment_profile_sponsor_unique',
        )]

    def clean(self):
        super().clean()
        if not isinstance(self.sponsor, Group):
            raise ValidationError({'sponsor_object_id': 'Only Groups can sell in this pilot.'})

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)
