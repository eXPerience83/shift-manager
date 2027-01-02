"""Move one commercial assignment while preserving operational history."""

from django import forms
from django.contrib.auth.decorators import login_required
from django.db import OperationalError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from shift_manager.accounts.factors import promote_login_mfa
from shift_manager.accounts.models import (
    Location,
    LocationGrant,
    LocationGrantEvent,
    Organization,
    TrustedDevice,
    User,
)
from shift_manager.accounts.platform import require_platform_admin, require_recent_platform_factor
from shift_manager.queue import privacy_journal
from shift_manager.queue.follow_up import has_unresolved_assignment_work


class ReassignmentForm(forms.Form):
    destination = forms.ModelChoiceField(
        queryset=Location.objects.none(), label=gettext_lazy("Destination store")
    )

    def __init__(self, source, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["destination"].queryset = (
            Location.objects.exclude(pk=source.pk)
            .select_related("organization")
            .order_by("organization__name", "name")
        )
        self.fields["destination"].label_from_instance = lambda store: (
            f"{store.organization.name} · {store.name}"
        )


class ReassignmentConflict(Exception):
    """The source assignment or its work needs attention before it can move."""


class ReassignmentUnavailable(Exception):
    """Protected records are unavailable for a safe move."""


@transaction.atomic
def _move(request, grant, destination):
    # Queue transitions serialize on the store. A concurrent transfer may
    # already hold the subject, so fail fast after locking both stores.
    stores = {
        store.pk: store
        for store in Location.objects.filter(pk__in=[grant.location_id, destination.pk])
        .select_for_update(no_key=True)
        .order_by("pk")
    }
    if len(stores) != 2:
        raise ReassignmentConflict(_("The selected assignment has changed."))
    source = stores[grant.location_id]
    destination = stores[destination.pk]
    # Serialize retention and promotion with both policies. Opposite moves
    # acquire the same organization locks in the same order.
    organizations = {
        org.pk: org
        for org in Organization.objects.filter(
            pk__in=[source.organization_id, destination.organization_id]
        )
        .select_for_update(no_key=True)
        .order_by("pk")
    }
    source.organization = organizations[source.organization_id]
    destination.organization = organizations[destination.organization_id]
    subject = (
        User.objects.select_for_update(no_key=True, nowait=True)
        .filter(pk=grant.user_id, is_active=True)
        .first()
    )
    if (
        subject is None
        or subject.pk == request.user.pk
        or not LocationGrant.objects.filter(
            pk=grant.pk, user=subject, location_id=grant.location_id, role=LocationGrant.Role.AGENT
        ).exists()
    ):
        raise ReassignmentConflict(_("The selected assignment has changed."))
    # Lock waits can expire MFA or leave a protected journal intent ahead of PostgreSQL.
    require_recent_platform_factor(request)
    if not privacy_journal.current():
        raise ReassignmentUnavailable(
            _("Protected visit records are unavailable. Try again later.")
        )
    if has_unresolved_assignment_work(subject.pk, source):
        raise ReassignmentConflict(_("Resolve the agent's active work and follow-ups first."))

    grant.delete()
    LocationGrant.objects.create(user=subject, location=destination, role=LocationGrant.Role.AGENT)
    LocationGrantEvent.objects.bulk_create(
        [
            LocationGrantEvent(
                location_id=grant.location_id,
                actor=request.user,
                subject=subject,
                role=LocationGrant.Role.AGENT,
                action=LocationGrantEvent.Action.REVOKED,
            ),
            LocationGrantEvent(
                location=destination,
                actor=request.user,
                subject=subject,
                role=LocationGrant.Role.AGENT,
                action=LocationGrantEvent.Action.ASSIGNED,
            ),
        ]
    )
    if destination.organization.agent_mfa_required:
        promote_login_mfa(subject)
    subject.assignment_revision += 1
    subject.save(update_fields=["assignment_revision"])
    TrustedDevice.objects.filter(user=subject).delete()


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required
@transaction.atomic
def reassign(request, organization_id, location_id, grant_id):
    writing = request.method == "POST"
    require_platform_admin(request, writing=writing)
    grant = get_object_or_404(
        LocationGrant.objects.select_related("location__organization", "user"),
        pk=grant_id,
        location_id=location_id,
        location__organization_id=organization_id,
        user__is_active=True,
        role=LocationGrant.Role.AGENT,
    )
    if grant.user_id == request.user.pk:
        raise Http404
    form = ReassignmentForm(grant.location, request.POST if writing else None)
    status = 400 if writing else 200
    if writing:
        require_recent_platform_factor(request)
    if writing and form.is_valid():
        destination = form.cleaned_data["destination"]
        try:
            _move(request, grant, destination)
        except ReassignmentUnavailable as error:
            form.add_error(None, str(error))
            status = 503
        except ReassignmentConflict as error:
            form.add_error(None, str(error))
            status = 409
        except OperationalError as error:
            if getattr(error.__cause__, "sqlstate", None) != "55P03":
                raise
            form.add_error(None, _("This account is being updated. Try again."))
            status = 409
        else:
            return redirect("platform-roles", destination.organization_id, destination.pk)
    return render(
        request, "accounts/reassignment.html", {"grant": grant, "form": form}, status=status
    )
