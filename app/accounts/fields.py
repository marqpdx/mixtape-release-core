"""OTP secrets must never use the encrypted field's legacy/plaintext bypass."""
import re
from fundamentals.encrypted_fields import (
    EncryptedTextField, EncryptedFieldDecryptError, looks_like_fernet_token,
)


class EncryptedOTPSeedField(EncryptedTextField):
    def from_db_value(self, value, expression, connection):
        if value is not None and not looks_like_fernet_token(value):
            raise EncryptedFieldDecryptError("OTP seed is not encrypted.")
        return super().from_db_value(value, expression, connection)

    def get_prep_value(self, value):
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}", value):
            raise ValueError("OTP seed must be a generated 20-byte hex key.")
        return super().get_prep_value(value)
