"""Scope operational location lookups before reading or mutating business data."""

from shift_manager.accounts.models import Location


def locations_for(user, *, roles):
    if not user.is_authenticated or not user.is_active:
        return Location.objects.none()
    return Location.objects.filter(grants__user_id=user.pk, grants__role__in=roles).distinct()
