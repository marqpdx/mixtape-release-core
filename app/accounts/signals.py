"""Account lifecycle events; consumers register their own receivers."""

from django.dispatch import Signal

email_verified = Signal()
