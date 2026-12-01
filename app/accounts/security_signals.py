"""Invalidate bound authority when an account's authentication status changes."""
from django.conf import settings
from django.db import transaction
from django.db.models.signals import pre_save
from django.dispatch import receiver

from . import security


@receiver(pre_save, sender=settings.AUTH_USER_MODEL, dispatch_uid="accounts.security_status_change")
def invalidate_changed_status(sender, instance, raw=False, update_fields=None, **kwargs):
    fields = {"is_active", "is_staff", "is_superuser"}
    if raw or instance._state.adding or not security.available():
        return
    if update_fields is not None and not fields.intersection(update_fields):
        return
    previous = sender.objects.filter(pk=instance.pk).first()
    if previous is None or not any(
        getattr(previous, field) != getattr(instance, field)
        for field in fields if update_fields is None or field in update_fields
    ):
        return
    # Revoke before the status write. If the write fails, conservative revocation
    # remains safe; enclosing caller transactions still make the pair atomic.
    with transaction.atomic():
        security.invalidate_user(previous)
