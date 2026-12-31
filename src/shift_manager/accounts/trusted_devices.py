"""Revocable, password-bound device credentials for enrolled commercial staff."""

import json
import re
import secrets
from datetime import timedelta
from hashlib import sha256

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_variables
from django.views.decorators.http import require_POST, require_safe

from shift_manager.accounts.models import Factor, LocationGrant, TrustedDevice

DEVICE_COOKIE = "__Host-shift-manager-device-token"


def device_policy(user):
    if user.territorygrant_set.exists():
        return None
    grants = list(
        LocationGrant.objects.filter(
            user=user,
            user__is_active=True,
            user__is_staff=False,
            user__is_superuser=False,
            user__login_mfa_required=True,
        )
        .order_by("pk")
        .values_list(
            "pk",
            "role",
            "location__organization__agent_trusted_device_days",
            "location__organization__agent_mfa_revision",
        )
    )
    if not grants or any(
        role != LocationGrant.Role.AGENT or days == 0 for _, role, days, _ in grants
    ):
        return None
    days = min(days for _, _, days, _ in grants)
    proof = [user.get_session_auth_hash(), grants]
    if user.assignment_revision:
        proof.append(user.assignment_revision)
    binding = salted_hmac(
        "shift-manager.trusted-device", json.dumps(proof), algorithm="sha256"
    ).hexdigest()
    return days, binding, tuple(grant_id for grant_id, _, _, _ in grants)


@sensitive_variables()
def new_device(user, generation):
    policy = device_policy(user)
    if policy is None:
        return None
    days, binding, _grants = policy
    token = secrets.token_urlsafe(32)
    device = TrustedDevice.objects.create(
        user=user,
        token_digest=sha256(token.encode("ascii")).hexdigest(),
        binding=binding,
        factor_generation=generation,
        expires_at=timezone.now() + timedelta(days=days),
    )
    return device, token


def _verified_device_policy(user, device):
    if device.expires_at <= timezone.now():
        return None
    policy = device_policy(user)
    if (
        policy is None
        or not constant_time_compare(device.binding, policy[1])
        or not Factor.objects.filter(user=user, generation=device.factor_generation).exists()
    ):
        return None
    return policy


@sensitive_variables()
@transaction.atomic
def consume_device(user, token):
    if not token or re.fullmatch(r"[A-Za-z0-9_-]{43}", token) is None:
        return None
    digest = sha256(token.encode("ascii")).hexdigest()
    device = (
        TrustedDevice.objects.select_for_update().filter(user=user, token_digest=digest).first()
    )
    if device is None or _verified_device_policy(user, device) is None:
        return None
    replacement = secrets.token_urlsafe(32)
    device.token_digest = sha256(replacement.encode("ascii")).hexdigest()
    device.save(update_fields=["token_digest"])
    return device, replacement


def device_session_is_valid(user, device_id):
    device = TrustedDevice.objects.filter(pk=device_id, user=user).first()
    if device is None or (policy := _verified_device_policy(user, device)) is None:
        return False
    user._session_agent_grants = policy[2]
    return True


@sensitive_variables()
def set_device_cookie(response, device, token):
    response.set_cookie(
        DEVICE_COOKIE,
        token,
        max_age=max(0, int((device.expires_at - timezone.now()).total_seconds())),
        secure=True,
        httponly=True,
        samesite="Strict",
        path="/",
    )


@never_cache
@require_safe
@login_required
def devices(request):
    return render(
        request,
        "accounts/trusted_devices.html",
        {
            "devices": TrustedDevice.objects.filter(
                user=request.user, expires_at__gt=timezone.now()
            ).order_by("-created_at"),
        },
    )


@never_cache
@require_POST
@login_required
def revoke_device(request, device_id):
    device = get_object_or_404(TrustedDevice, pk=device_id, user=request.user)
    device.delete()
    return redirect("trusted-devices")
