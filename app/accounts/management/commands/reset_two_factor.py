"""CTO-run recovery: revoke credentials and return only this account to setup."""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from accounts import security
from accounts.security_models import PrivilegedAuthState, EncryptedTOTPDevice, HashedRecoveryDevice


class Command(BaseCommand):
    help = "Reset a privileged account's factor and revoke its sessions (requires --confirm)."

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("--confirm", action="store_true")

    def handle(self, *args, **options):
        if not options["confirm"]:
            raise CommandError("This revokes the account's credentials. Re-run with --confirm.")
        user = get_user_model().objects.filter(username=options["username"]).first()
        if not user or not security.privileged(user):
            raise CommandError("Privileged account not found.")
        with transaction.atomic():
            state, _ = PrivilegedAuthState.objects.get_or_create(user=user)
            state = PrivilegedAuthState.objects.select_for_update().get(pk=state.pk)
            security.invalidate_user(user, state)
            EncryptedTOTPDevice.objects.filter(user=user).delete()
            HashedRecoveryDevice.objects.filter(user=user).delete()
            state.enabled = True
            state.failures = 0
            state.locked_until = None
            state.save()
        self.stdout.write("Credentials revoked. Complete password-verified enrollment before privileged access.")
