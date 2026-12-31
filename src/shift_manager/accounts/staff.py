"""Allow store administrators to manage only the local agent grant."""

from django.contrib.auth.forms import UserCreationForm
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST

from shift_manager.accounts.models import Factor, Location, LocationGrant, LocationGrantEvent, User
from shift_manager.accounts.permissions import locations_for
from shift_manager.accounts.sessions import VERIFIED, session_time
from shift_manager.queue.field_policy import effective_hidden_fields
from shift_manager.queue.models import FollowUpEvent, Interaction, VisitDetails


class AgentForm(UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = User

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.is_bound:
            # This form sits below the roster; do not jump past it on page load.
            self.fields[User.USERNAME_FIELD].widget.attrs.pop("autofocus", None)


def _admin_location(request, location_id, *, mutation=False):
    if mutation:
        # Match platform mutations' user -> location lock order and recheck the
        # actual MFA generation after any concurrent factor reset has finished.
        actor = (
            User.objects.select_for_update(no_key=True)
            .filter(pk=request.user.pk, is_active=True)
            .first()
        )
        marker = request.session.get(VERIFIED)
        if (
            actor is None
            or not marker
            or not marker.get("generation")
            or not 0 <= session_time() - marker["start"] < 300
            or not Factor.objects.filter(user=actor, generation=marker["generation"]).exists()
        ):
            raise PermissionDenied(_("Sign out and sign back in to manage staff."))
    roles = [LocationGrant.Role.LOCATION_ADMIN]
    allowed = locations_for(request.user, roles=roles)
    locations = Location.objects.filter(pk__in=allowed.values("pk"))
    if mutation:
        locations = locations.select_for_update()
    location = get_object_or_404(locations, pk=location_id)
    if mutation and not locations_for(request.user, roles=roles).filter(pk=location_id).exists():
        raise Http404
    return location


@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def manage_staff(request, location_id):
    form = AgentForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        try:
            with transaction.atomic():
                store = _admin_location(request, location_id, mutation=True)
                if form.is_valid():
                    agent = form.save()
                    LocationGrant.objects.create(
                        user=agent, location=store, role=LocationGrant.Role.AGENT
                    )
                    LocationGrantEvent.objects.create(
                        location=store,
                        actor=request.user,
                        subject=agent,
                        action=LocationGrantEvent.Action.CREATED,
                    )
                    return redirect("manage-staff", location_id=location_id)
        except IntegrityError:
            form.add_error("username", _("Choose another username."))
    return _staff_page(request, _admin_location(request, location_id), form)


def _staff_page(request, store, form, *, problem="", status=200):
    grants = (
        LocationGrant.objects.filter(location=store, role=LocationGrant.Role.AGENT)
        .select_related("user")
        .order_by("user__username")
    )
    return render(
        request,
        "accounts/manage_staff.html",
        {
            "store": store,
            "grants": grants,
            "form": form,
            "problem": problem,
            "can_manage_staff": True,
            "show_unassigned": "follow_up" not in effective_hidden_fields(store.organization),
            "language_return_url": reverse("manage-staff", args=[store.pk]),
        },
        status=status,
    )


@never_cache
@require_POST
@transaction.atomic
def revoke_agent(request, location_id, grant_id):
    store = _admin_location(request, location_id, mutation=True)
    grant = get_object_or_404(
        LocationGrant, pk=grant_id, location=store, role=LocationGrant.Role.AGENT
    )
    if grant.user_id == request.user.pk:
        raise Http404
    if Interaction.objects.filter(
        entry__location=store, agent_id=grant.user_id, ended_at__isnull=True
    ).exists():
        return _staff_page(
            request,
            store,
            AgentForm(),
            problem=_("Complete the agent's active tickets before removing access."),
            status=409,
        )
    LocationGrantEvent.objects.create(
        location=store,
        actor=request.user,
        subject=grant.user,
        action=LocationGrantEvent.Action.REVOKED,
    )
    pending = VisitDetails.objects.filter(
        entry__location=store, follow_up=True, follow_up_grant=grant
    ).values_list("entry_id", flat=True)
    FollowUpEvent.objects.bulk_create(
        FollowUpEvent(
            entry_id=entry_id,
            actor=request.user,
            subject=grant.user,
            action=FollowUpEvent.Action.WITHDRAWN,
        )
        for entry_id in pending
    )
    grant.delete()
    return redirect("manage-staff", location_id=location_id)
