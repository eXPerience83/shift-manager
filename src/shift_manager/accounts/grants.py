"""Assign explicit store administration roles to existing identities."""

from django import forms
from django.contrib.auth.decorators import login_required
from django.db import OperationalError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from shift_manager.accounts.factors import promote_login_mfa
from shift_manager.accounts.models import Location, LocationGrant, LocationGrantEvent, User
from shift_manager.accounts.platform import require_platform_admin, require_recent_platform_factor

ADMIN_ROLES = (LocationGrant.Role.COORDINATOR, LocationGrant.Role.LOCATION_ADMIN)


class GrantForm(forms.Form):
    username = forms.CharField(max_length=150, label=gettext_lazy("Existing username"))
    role = forms.ChoiceField(
        choices=[(role.value, role.label) for role in ADMIN_ROLES], label=gettext_lazy("Role")
    )

    def clean_username(self):
        user = User.objects.filter(username=self.cleaned_data["username"], is_active=True).first()
        if user is None:
            raise forms.ValidationError(_("No active account matches this username."))
        return user


def _store(request, organization_id, location_id, *, writing):
    require_platform_admin(request, writing=writing)
    locations = Location.objects.all()
    if writing:
        locations = locations.select_for_update()
    store = get_object_or_404(locations, organization_id=organization_id, pk=location_id)
    if writing:
        require_recent_platform_factor(request)
    return store


@transaction.atomic
def _assign_grant(store, actor, subject_id, role):
    # Transfer holds this same row lock while it relies on the grant set.
    # Fail fast after locking the target store to avoid a reversed lock wait.
    subject = User.objects.select_for_update(no_key=True, nowait=True).get(
        pk=subject_id, is_active=True
    )
    _, created = LocationGrant.objects.get_or_create(location=store, user=subject, role=role)
    if created:
        promote_login_mfa(subject)
        LocationGrantEvent.objects.create(
            location=store,
            actor=actor,
            subject=subject,
            role=role,
            action=LocationGrantEvent.Action.ASSIGNED,
        )


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required
@transaction.atomic
def manage(request, organization_id, location_id):
    writing = request.method == "POST"
    store = _store(request, organization_id, location_id, writing=writing)
    form = GrantForm(request.POST if writing else None)
    status = 400 if writing else 200
    if writing and form.is_valid():
        try:
            _assign_grant(
                store, request.user, form.cleaned_data["username"].pk, form.cleaned_data["role"]
            )
        except User.DoesNotExist:
            form.add_error("username", _("No active account matches this username."))
        except OperationalError as error:
            if getattr(error.__cause__, "sqlstate", None) != "55P03":
                raise
            form.add_error(None, _("This account is being updated. Try again."))
            status = 409
        else:
            return redirect("platform-roles", organization_id, location_id)
    return render(
        request,
        "accounts/administrative_grants.html",
        {
            "managed_store": store,
            "form": form,
            "grants": store.grants.filter(role__in=ADMIN_ROLES)
            .select_related("user")
            .order_by("user__username", "role"),
            "agents": store.grants.filter(role=LocationGrant.Role.AGENT, user__is_active=True)
            .exclude(user=request.user)
            .select_related("user")
            .order_by("user__username"),
            "language_return_url": reverse("platform-roles", args=[organization_id, location_id]),
        },
        status=status,
    )


@never_cache
@require_POST
@login_required
@transaction.atomic
def revoke(request, organization_id, location_id, grant_id):
    store = _store(request, organization_id, location_id, writing=True)
    grant = get_object_or_404(store.grants, pk=grant_id, role__in=ADMIN_ROLES)
    LocationGrantEvent.objects.create(
        location=store,
        actor=request.user,
        subject_id=grant.user_id,
        role=grant.role,
        action=LocationGrantEvent.Action.REVOKED,
    )
    grant.delete()
    return redirect("platform-roles", organization_id, location_id)
