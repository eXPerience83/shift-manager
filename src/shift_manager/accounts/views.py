"""Staff sign-in applies the effective authentication policy before starting a session."""

from django import forms
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils.crypto import constant_time_compare
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST

from shift_manager.accounts.factors import allow_password_attempt, mfa_configured, verify_factor
from shift_manager.accounts.models import Factor, TrustedDevice, User
from shift_manager.accounts.sessions import PENDING, VERIFIED, password_only_policy, session_time
from shift_manager.accounts.trusted_devices import (
    DEVICE_COOKIE,
    consume_device,
    device_policy,
    new_device,
    set_device_cookie,
)


class FactorForm(forms.Form):
    code = forms.CharField(
        label=gettext_lazy("Code"),
        max_length=32,
        widget=forms.PasswordInput(attrs={"autocomplete": "one-time-code"}),
    )
    recovery = forms.BooleanField(required=False, label=gettext_lazy("Use a recovery code"))

    def __init__(self, *args, can_remember=False, **kwargs):
        super().__init__(*args, **kwargs)
        if can_remember:
            self.fields["remember_device"] = forms.BooleanField(
                required=False,
                label=gettext_lazy("Remember this device"),
                help_text=gettext_lazy("Choose this only on a device you control."),
            )


def _start_session(request, user, **proof):
    login(request, user)
    now = session_time()
    request.session[VERIFIED] = {
        "start": now,
        "seen": now,
        "assignment_revision": user.assignment_revision,
        **proof,
    }
    return redirect("home")


@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "POST"])
def sign_in(request):
    if not request.is_secure():
        return HttpResponse(_("HTTPS is required for staff sign-in."), status=403)
    if request.user.is_authenticated:
        return redirect("home")
    form = AuthenticationForm(request, data=request.POST if request.method == "POST" else None)
    if request.method == "POST":
        if not mfa_configured():
            return HttpResponse(_("Sign-in is unavailable."), status=503)
        try:
            username = form.fields["username"].clean(request.POST.get("username"))
        except forms.ValidationError:
            username = ""
        if not allow_password_attempt(request.META.get("REMOTE_ADDR", ""), username):
            return HttpResponse(_("Too many sign-in attempts. Try again shortly."), status=429)
        if form.is_valid():
            user = form.get_user()
            request.session.flush()
            if policy := password_only_policy(user):
                return _start_session(request, user, password_only_policy=policy)
            if remembered := consume_device(user, request.COOKIES.get(DEVICE_COOKIE)):
                device, token = remembered
                response = _start_session(request, user, trusted_device=device.pk)
                set_device_cookie(response, device, token)
                return response
            request.session[PENDING] = {
                "user": user.pk,
                "password": user.get_session_auth_hash(),
                "assignment_revision": user.assignment_revision,
                "until": session_time() + 300,
            }
            return redirect("factor")
    return render(request, "accounts/sign_in.html", {"form": form})


@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "POST"])
def factor(request):
    if not request.is_secure():
        return HttpResponse(_("HTTPS is required for staff sign-in."), status=403)
    if request.user.is_authenticated:
        return redirect("home")
    pending = request.session.get(PENDING)
    if not pending or pending["until"] <= session_time() or not mfa_configured():
        request.session.pop(PENDING, None)
        return redirect("sign-in")
    user = User.objects.filter(pk=pending["user"], is_active=True).first()
    if (
        not user
        or pending.get("assignment_revision", 0) != user.assignment_revision
        or not constant_time_compare(user.get_session_auth_hash(), pending["password"])
    ):
        request.session.pop(PENDING, None)
        return redirect("sign-in")
    form = FactorForm(
        request.POST if request.method == "POST" else None,
        can_remember=device_policy(user) is not None,
    )
    if request.method == "POST" and form.is_valid():
        recovery = form.cleaned_data["recovery"]
        generation = verify_factor(user, form.cleaned_data["code"], recovery=recovery)
        if generation is not None:
            request.session.pop(PENDING, None)
            response = _start_session(
                request, user, generation=str(generation), method="recovery" if recovery else "totp"
            )
            if not recovery and form.cleaned_data.get("remember_device"):
                if remembered := new_device(user, generation):
                    set_device_cookie(response, *remembered)
            return response
        form.add_error(None, _("The code could not be verified."))
    return render(request, "accounts/factor.html", {"form": form})


@never_cache
@require_POST
def sign_out(request):
    logout(request)
    return redirect("home")


@never_cache
@require_POST
def reauthenticate_password_change(request):
    # Session middleware may already have logged out an expired trusted-device session.
    logout(request)
    response = redirect("sign-in")
    response.delete_cookie(DEVICE_COOKIE, path="/", samesite="Strict")
    return response


def _recent_password_factor(user, marker):
    generation = marker.get("generation")
    return (
        generation
        and 0 <= session_time() - marker["start"] < 300
        and Factor.objects.filter(user=user, generation=generation).exists()
    )


@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required
@transaction.atomic
def change_password(request):
    writing = request.method == "POST"
    user = request.user
    marker = request.session.get(VERIFIED, {})
    if not _recent_password_factor(user, marker):
        return render(request, "accounts/change_password.html", status=403)
    if writing:
        # MFA/session validity can change while waiting for the user lock.
        current = (
            User.objects.select_for_update(no_key=True).filter(pk=user.pk, is_active=True).first()
        )
        if (
            current is None
            or not constant_time_compare(
                current.get_session_auth_hash(), user.get_session_auth_hash()
            )
            or not _recent_password_factor(current, marker)
        ):
            return render(request, "accounts/change_password.html", status=403)
        user = current
    form = PasswordChangeForm(user, request.POST if writing else None)
    if writing and form.is_valid():
        if not _recent_password_factor(user, marker):
            return render(request, "accounts/change_password.html", status=403)
        form.save()
        TrustedDevice.objects.filter(user=user).delete()
        logout(request)
        response = render(request, "accounts/change_password.html", {"changed": True})
        response.delete_cookie(DEVICE_COOKIE, path="/", samesite="Strict")
        return response
    return render(
        request,
        "accounts/change_password.html",
        {"form": form},
        status=400 if writing else 200,
    )
