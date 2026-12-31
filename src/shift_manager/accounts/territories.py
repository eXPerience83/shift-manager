"""Manage explicit coordination scope without adding operational store grants."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F
from django.shortcuts import get_object_or_404

from shift_manager.accounts.models import (
    Factor,
    Location,
    Organization,
    ReportProof,
    Territory,
    TerritoryEvent,
    TerritoryGrant,
    TrustedDevice,
    User,
    validate_display_name,
)
from shift_manager.accounts.platform import require_platform_admin, require_recent_platform_factor


class TerritoryConflict(Exception):
    """The submitted scope is no longer current."""


def _organization(request, organization_id):
    require_platform_admin(request, writing=True)
    return get_object_or_404(
        Organization.objects.select_for_update(no_key=True), pk=organization_id
    )


def _territory(organization, territory_id, revision):
    territory = get_object_or_404(
        Territory.objects.select_for_update(no_key=True), organization=organization, pk=territory_id
    )
    if territory.revision != revision:
        raise TerritoryConflict
    return territory


def _invalidate(user_ids):
    # Existing role changes and reassignment also lock these subjects. A competing
    # mutation must retry rather than wait while holding different store locks.
    subjects = list(
        User.objects.select_for_update(no_key=True, nowait=True)
        .filter(pk__in=user_ids)
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    User.objects.filter(pk__in=subjects).update(assignment_revision=F("assignment_revision") + 1)
    TrustedDevice.objects.filter(user_id__in=subjects).delete()
    ReportProof.objects.filter(user_id__in=subjects).delete()


@transaction.atomic
def save_territory(request, organization_id, name, *, territory_id=None, revision=None):
    organization = _organization(request, organization_id)
    validate_display_name(name)
    name = name.strip()
    if not name:
        raise ValidationError("Enter a territory name.")
    if territory_id is None:
        require_recent_platform_factor(request)
        territory = Territory.objects.create(organization=organization, name=name)
        action = TerritoryEvent.Action.CREATE
    else:
        territory = _territory(organization, territory_id, revision)
        require_recent_platform_factor(request)
        if territory.name == name:
            return territory
        territory.name = name
        territory.revision += 1
        territory.save(update_fields=["name", "revision"])
        action = TerritoryEvent.Action.RENAME
    TerritoryEvent.objects.create(
        organization=organization, actor=request.user, territory=territory, action=action
    )
    return territory


@transaction.atomic
def assign_location(request, organization_id, location_id, territory_id, revision):
    require_platform_admin(request, writing=True)
    store = get_object_or_404(
        Location.objects.select_for_update(no_key=True),
        pk=location_id,
        organization_id=organization_id,
    )
    organization = get_object_or_404(
        Organization.objects.select_for_update(no_key=True), pk=organization_id
    )
    if store.territory_revision != revision:
        raise TerritoryConflict
    previous = store.territory_id
    if territory_id is not None:
        get_object_or_404(Territory, organization=organization, pk=territory_id)
    require_recent_platform_factor(request)
    if previous == territory_id:
        return
    affected = list(
        TerritoryGrant.objects.filter(
            organization=organization, territory_id__in=[previous, territory_id]
        ).values_list("user_id", flat=True)
    )
    _invalidate(affected)
    require_recent_platform_factor(request)
    store.territory_id = territory_id
    store.territory_revision += 1
    store.save(update_fields=["territory", "territory_revision"])
    Territory.objects.filter(pk__in=[previous, territory_id]).update(revision=F("revision") + 1)
    TerritoryEvent.objects.create(
        organization=organization,
        actor=request.user,
        location=store,
        previous_id=previous,
        territory_id=territory_id,
        action=TerritoryEvent.Action.MOVE,
    )


@transaction.atomic
def change_territory_grant(request, organization_id, territory_id, user_id, revision, *, grant):
    organization = _organization(request, organization_id)
    territory = _territory(organization, territory_id, revision)
    subject = get_object_or_404(
        User.objects.select_for_update(no_key=True, nowait=True), pk=user_id
    )
    require_recent_platform_factor(request)
    if subject.pk == request.user.pk:
        raise PermissionDenied
    existing = TerritoryGrant.objects.filter(
        organization=organization, territory=territory, user=subject
    )
    if grant:
        if not subject.is_active or not Factor.objects.filter(user=subject).exists():
            raise PermissionDenied
        if existing.exists():
            return
        TerritoryGrant.objects.create(organization=organization, territory=territory, user=subject)
        action = TerritoryEvent.Action.GRANT
    else:
        if not existing.exists():
            return
        existing.delete()
        action = TerritoryEvent.Action.REVOKE
    _invalidate([subject.pk])
    territory.revision += 1
    territory.save(update_fields=["revision"])
    TerritoryEvent.objects.create(
        organization=organization,
        actor=request.user,
        subject=subject,
        territory=territory,
        action=action,
    )
