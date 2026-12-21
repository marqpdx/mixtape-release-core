"""Guest identity matching and read-only bearer tokens."""

import hashlib
import hmac
import secrets

from django.conf import settings
from bazaar.services.validation import BazaarValidationError


def email_hash(email):
    key = getattr(settings, 'BAZAAR_EMAIL_HASH_KEY', '')
    if not key:
        raise BazaarValidationError('Guest checkout is not configured.', code='email_hash_key_not_configured')
    return hmac.new(key.encode(), email.strip().lower().encode(), hashlib.sha256).hexdigest()


def new_read_token():
    token = secrets.token_urlsafe(32)
    return token, hashlib.sha256(token.encode()).hexdigest()


def can_read_order(order, token):
    if not token or len(token) > 256:
        return False
    digest = hashlib.sha256(token.encode()).hexdigest()
    hashes = [order.guest_access_token_hash, *order.guest_email_token_hashes]
    # Check each stored hash without revealing which link matched.
    matches = [hmac.compare_digest(digest, stored) for stored in hashes if stored]
    return any(matches)
