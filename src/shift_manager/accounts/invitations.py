"""Single-use password setup for an inactive, explicitly scoped agent."""

import re
import secrets
from datetime import timedelta
from hashlib import sha256

import pyotp
from cryptography.fernet import InvalidToken
from django import forms
from django.contrib.auth.forms import SetPasswordForm, UsernameField
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods

from shift_manager.accounts.factors import (
    allow_password_attempt,
    enroll,
    mfa_configured,
    new_setup_seed,
    reveal_setup_seed,
)
from shift_manager.accounts.models import (
    Factor,
    Location,
    LocationGrant,
    LocationGrantEvent,
    Organization,
    StaffInvitation,
    User,
)
from shift_manager.accounts.staff import _admin_location

ACTIVATING = "staff_activation"
INVITATION_TTL = timedelta(hours=1)


class InviteForm(forms.Form):
    username = UsernameField(max_length=150, label=User._meta.get_field("username").verbose_name)

    def clean_username(self):
        username = self.cleaned_data["username"]
        for validator in User._meta.get_field("username").validators:
            validator(username)
        return username


def _eligible_invitee(user, store_id):
    if (
        user.is_active
        or user.is_staff
        or user.is_superuser
        or user.has_usable_password()
        or Factor.objects.filter(user=user).exists()
        or user.territorygrant_set.exists()
    ):
        return False
    grants = list(LocationGrant.objects.filter(user=user).values_list("location_id", "role"))
    return grants == [(store_id, LocationGrant.Role.AGENT)]


def _prepare_invitee(username, store, issuer):
    user = User.objects.select_for_update().filter(username=username).first()
    if user is not None:
        previous = (
            StaffInvitation.objects.select_for_update(no_key=True)
            .filter(user=user, store=store, used_at__isnull=True)
            .first()
        )
        if previous is None:
            return None
        if previous.recovery_reissue:
            # Offline recovery records explicit, current-source pending invitations only.
            # It restores no grant. A fresh scoped administrator must authorize it.
            if (
                user.is_active
                or user.is_staff
                or user.is_superuser
                or user.has_usable_password()
                or Factor.objects.filter(user=user).exists()
                or user.territorygrant_set.exists()
                or LocationGrant.objects.filter(user=user).exists()
            ):
                return None
            LocationGrant.objects.create(user=user, location=store, role=LocationGrant.Role.AGENT)
            LocationGrantEvent.objects.create(
                location=store, actor=issuer, subject=user, action=LocationGrantEvent.Action.CREATED
            )
        elif not _eligible_invitee(user, store.pk):
            return None
        # A previous exchanged session is bound to the old row identity.
        previous.delete()
        return user

    user = User.objects.create_user(username=username, is_active=False)
    LocationGrant.objects.create(user=user, location=store, role=LocationGrant.Role.AGENT)
    LocationGrantEvent.objects.create(
        location=store, actor=issuer, subject=user, action=LocationGrantEvent.Action.CREATED
    )
    return user


@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@transaction.atomic
def invite(request, location_id):
    writing = request.method == "POST"
    store = _admin_location(request, location_id, mutation=writing)
    form = InviteForm(request.POST if writing else None)
    if writing and form.is_valid():
        username = form.cleaned_data["username"]
        try:
            with transaction.atomic():
                user = _prepare_invitee(username, store, request.user)
                if user is not None:
                    token = secrets.token_urlsafe(32)
                    StaffInvitation.objects.create(
                        user=user,
                        store=store,
                        issuer=request.user,
                        token_digest=_digest(token),
                        expires_at=timezone.now() + INVITATION_TTL,
                    )
        except IntegrityError:
            if not User.objects.filter(username=username).exists():
                raise
            user = None
        if user is not None:
            url = request.build_absolute_uri(reverse("activate-staff")) + "#" + token
            return _private_page(request, {"store": store, "activation_url": url})
        form.add_error("username", _("Choose another username."))
    return _private_page(
        request, {"store": store, "invite_form": form}, status=400 if writing else 200
    )


@sensitive_variables()
def _private_page(request, context, *, status=200):
    response = render(request, "accounts/staff_activation.html", context, status=status)
    # HTTPS form submissions need a same-origin source for Django's CSRF checks.
    # Keep the stricter policy on the link, recovery codes and terminal pages.
    if not any(key in context for key in ("invite_form", "activation_start", "password_form")):
        response.headers["Referrer-Policy"] = "no-referrer"
    return response


@sensitive_variables()
def _digest(token):
    return sha256(token.encode("ascii")).hexdigest()


def _pending_invitation(**criteria):
    candidates = StaffInvitation.objects.filter(
        used_at__isnull=True, recovery_reissue=False, **criteria
    )
    identity = candidates.values_list("store_id", "user_id").first()
    if identity is None:
        return None
    store_id, user_id = identity
    # Explicit order shared with issuance: location -> invitee -> invitation.
    # Lock the organization last to freeze the current MFA policy at redemption.
    store = Location.objects.select_for_update().filter(pk=store_id).first()
    if store is None:
        return None
    user = User.objects.select_for_update().filter(pk=user_id).first()
    if user is None:
        return None
    invitation = (
        candidates.select_for_update(no_key=True)
        .filter(store_id=store_id, user_id=user_id, expires_at__gt=timezone.now())
        .first()
    )
    if invitation is None or not _eligible_invitee(user, store_id):
        return None
    store.organization = Organization.objects.select_for_update(no_key=True).get(
        pk=store.organization_id
    )
    invitation.user = user
    invitation.store = store
    if not LocationGrant.objects.filter(
        user=invitation.issuer,
        user__is_active=True,
        location_id=store_id,
        role=LocationGrant.Role.LOCATION_ADMIN,
    ).exists():
        return None
    return invitation


def _invalid(request):
    request.session.pop(ACTIVATING, None)
    return _private_page(
        request, {"activation_error": _("The activation link is invalid or expired.")}, status=400
    )


def _allow_attempt(request, scope):
    return allow_password_attempt(request.META.get("REMOTE_ADDR", ""), f"activation:{scope}")


class ActivationForm(SetPasswordForm):
    def __init__(self, *args, needs_factor=False, **kwargs):
        super().__init__(*args, **kwargs)
        if needs_factor:
            self.fields["code"] = forms.RegexField(
                r"^[0-9]{6}$",
                label=_("Code"),
                widget=forms.TextInput(
                    attrs={"autocomplete": "one-time-code", "inputmode": "numeric"}
                ),
            )


@sensitive_variables()
@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@transaction.atomic
def activate(request, *, setup=False):
    if not request.is_secure() or request.user.is_authenticated:
        raise PermissionDenied
    if not mfa_configured():
        return _private_page(
            request, {"activation_error": _("Sign-in is unavailable.")}, status=503
        )
    if not setup and request.method == "POST":
        token = request.POST.get("token", "")
        if re.fullmatch(r"[A-Za-z0-9_-]{43}", token) is None:
            return _invalid(request)
        digest = _digest(token)
        if not _allow_attempt(request, f"exchange:{digest}"):
            return _private_page(
                request,
                {"activation_error": _("Too many sign-in attempts. Try again shortly.")},
                status=429,
            )
        invitation = _pending_invitation(token_digest=digest)
        if invitation is None:
            return _invalid(request)
        request.session.flush()
        request.session[ACTIVATING] = {"id": invitation.pk}
        return redirect("activate-staff-setup")

    if not setup:
        return _private_page(request, {"activation_start": True})
    marker = request.session.get(ACTIVATING)
    if not marker:
        return redirect("activate-staff")
    writing = request.method == "POST"
    if writing and not _allow_attempt(request, marker["id"]):
        return _private_page(
            request,
            {"activation_error": _("Too many sign-in attempts. Try again shortly.")},
            status=429,
        )
    invitation = _pending_invitation(pk=marker["id"])
    if invitation is None:
        return _invalid(request)
    required = invitation.store.organization.agent_mfa_required
    seed = None
    if required:
        if "seed" not in marker:
            marker = {**marker, "seed": new_setup_seed()}
            request.session[ACTIVATING] = marker
            if request.method == "POST":
                return redirect("activate-staff-setup")
        try:
            seed = reveal_setup_seed(marker["seed"])
        except InvalidToken:
            return _invalid(request)

    form = ActivationForm(invitation.user, request.POST if writing else None, needs_factor=required)
    if writing and form.is_valid():
        now = timezone.now()
        if seed and not pyotp.TOTP(seed).verify(form.cleaned_data["code"], for_time=now):
            form.add_error("code", _("The code could not be verified."))
        else:
            user = form.save(commit=False)
            user.is_active = True
            user.save(update_fields=["password", "is_active"])
            recovery_codes = []
            if seed:
                _enrolled_seed, recovery_codes = enroll(
                    user, seed=seed, verified_step=int(now.timestamp()) // 30
                )
            invitation.used_at = now
            invitation.save(update_fields=["used_at"])
            request.session.flush()
            return _private_page(request, {"activated": True, "recovery_codes": recovery_codes})
    return _private_page(
        request,
        {"password_form": form, "seed": seed, "activation_username": invitation.user.username},
        status=400 if writing else 200,
    )
