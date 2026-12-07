"""Staff sign-in applies the effective authentication policy before starting a session."""

from django import forms
from django.contrib.auth import login, logout
from django.contrib.auth.forms import AuthenticationForm
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils.crypto import constant_time_compare
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST

from shift_manager.accounts.factors import allow_password_attempt, mfa_configured, verify_factor
from shift_manager.accounts.models import User
from shift_manager.accounts.sessions import PENDING, VERIFIED, password_only_policy, session_time


class FactorForm(forms.Form):
    code = forms.CharField(
        label=gettext_lazy("Code"),
        max_length=32,
        widget=forms.PasswordInput(attrs={"autocomplete": "one-time-code"}),
    )
    recovery = forms.BooleanField(required=False, label=gettext_lazy("Use a recovery code"))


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
                login(request, user)
                now = session_time()
                request.session[VERIFIED] = {
                    "start": now,
                    "seen": now,
                    "password_only_policy": policy,
                }
                return redirect("home")
            request.session[PENDING] = {
                "user": user.pk,
                "password": user.get_session_auth_hash(),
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
    form = FactorForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        user = User.objects.filter(pk=pending["user"], is_active=True).first()
        if user and constant_time_compare(user.get_session_auth_hash(), pending["password"]):
            generation = verify_factor(
                user, form.cleaned_data["code"], recovery=form.cleaned_data["recovery"]
            )
            if generation is not None:
                request.session.pop(PENDING, None)
                login(request, user)
                now = session_time()
                request.session[VERIFIED] = {
                    "start": now,
                    "seen": now,
                    "generation": str(generation),
                }
                return redirect("home")
        form.add_error(None, _("The code could not be verified."))
    return render(request, "accounts/factor.html", {"form": form})


@never_cache
@require_POST
def sign_out(request):
    logout(request)
    return redirect("home")
