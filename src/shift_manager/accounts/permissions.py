"""Scope operational location lookups before reading or mutating business data."""

from shift_manager.accounts.models import Location, LocationGrant, Organization


def grants_for(user):
    if not user.is_authenticated or not user.is_active:
        return LocationGrant.objects.none()
    # A request authenticated before reassignment must not inherit the new grant.
    grants = LocationGrant.objects.filter(
        user=user, user__assignment_revision=user.assignment_revision
    )
    allowed = getattr(user, "_session_agent_grants", None)
    if allowed is not None:
        grants = grants.filter(pk__in=allowed, role=LocationGrant.Role.AGENT)
    return grants


def coordination_organizations(user):
    """Navigation only. The report checks current authority and proof separately."""
    if not user.is_authenticated or not user.is_active or hasattr(user, "_session_agent_grants"):
        return Organization.objects.none()
    return (
        Organization.objects.filter(
            territorygrant__user=user,
            territorygrant__user__assignment_revision=user.assignment_revision,
            territorygrant__territory__location__isnull=False,
        )
        .distinct()
        .order_by("name")
    )


def locations_for(user, *, roles):
    grants = grants_for(user).filter(role__in=roles)
    return Location.objects.filter(pk__in=grants.values("location_id"))
