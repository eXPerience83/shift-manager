"""Second-factor enrollment, verification and attempt limits."""

import re
import secrets
from functools import lru_cache
from hashlib import sha256
from uuid import uuid4

import pyotp
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.debug import sensitive_variables

from shift_manager.accounts.models import Factor, FactorEvent, LoginWindow, RecoveryCode, User


@lru_cache(maxsize=1)
@sensitive_variables()
def _load_cipher(key):
    try:
        return Fernet(key)
    except (TypeError, ValueError) as error:
        raise ImproperlyConfigured("Set a valid, distinct MFA encryption key.") from error


def _cipher():
    return _load_cipher(settings.MFA_KEY)


def mfa_configured():
    try:
        _cipher()
    except ImproperlyConfigured:
        return False
    return True


@sensitive_variables()
def new_setup_seed():
    return _cipher().encrypt(pyotp.random_base32().encode("ascii")).decode("ascii")


@sensitive_variables()
def reveal_setup_seed(value):
    return _cipher().decrypt(value.encode("ascii")).decode("ascii")


def _digest(code):
    return sha256(code.encode("ascii")).hexdigest()


@sensitive_variables()
@transaction.atomic
def enroll(user, *, seed=None, verified_step=-1):
    """Replace the existing factor and invalidate its sessions and recovery codes."""
    user = User.objects.select_for_update().get(pk=user.pk, is_active=True)
    seed = seed or pyotp.random_base32()
    credentials = [secrets.token_urlsafe(24) for _ in range(8)]
    factor, created = Factor.objects.update_or_create(
        user=user,
        defaults={
            "encrypted_seed": _cipher().encrypt(seed.encode("ascii")).decode("ascii"),
            "generation": uuid4(),
            "last_step": verified_step,
            "limit_window": 0,
            "attempts": 0,
        },
    )
    RecoveryCode.objects.filter(factor=factor).delete()
    RecoveryCode.objects.bulk_create(
        RecoveryCode(factor=factor, digest=_digest(code)) for code in credentials
    )
    FactorEvent.objects.create(user=user, action="enrolled" if created else "reset")
    return seed, credentials


def _reserve_password_attempt(scope, value, minute, limit):
    key = salted_hmac(f"shift-manager.login.{scope}", value, algorithm="sha256").hexdigest()
    record, _ = LoginWindow.objects.select_for_update().get_or_create(key=key)
    if record.minute != minute:
        record.minute = minute
        record.attempts = 0
    if record.attempts >= limit:
        return False
    record.attempts += 1
    record.save(update_fields=["minute", "attempts"])
    return True


@transaction.atomic
def allow_password_attempt(address, username):
    minute = int(timezone.now().timestamp()) // 60
    # The proxy address can be shared. Reserve the lower account quota separately.
    if not _reserve_password_attempt("address", address, minute, 120):
        return False
    return _reserve_password_attempt("account", username, minute, 8)


@sensitive_variables()
@transaction.atomic
def verify_factor(user, code, *, recovery=False):
    factor = Factor.objects.select_for_update().filter(user=user).first()
    if factor is None:
        return None
    now = timezone.now()
    window = int(now.timestamp()) // 300
    if factor.limit_window != window:
        factor.limit_window = window
        factor.attempts = 0
    if factor.attempts >= 5:
        return None
    factor.attempts += 1
    factor.save(update_fields=["attempts", "limit_window"])

    try:
        seed = _cipher().decrypt(factor.encrypted_seed.encode("ascii")).decode("ascii")
    except ImproperlyConfigured, InvalidToken:
        return None

    if recovery:
        if not re.fullmatch(r"[A-Za-z0-9_-]{32}", code):
            return None
        deleted, _ = RecoveryCode.objects.filter(factor=factor, digest=_digest(code)).delete()
        return factor.generation if deleted else None

    step = int(now.timestamp()) // 30
    if not re.fullmatch("[0-9]{6}", code) or step <= factor.last_step:
        return None
    if not pyotp.TOTP(seed).verify(code, for_time=now):
        return None
    Factor.objects.filter(pk=factor.pk).update(last_step=step)
    return factor.generation
