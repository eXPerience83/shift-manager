"""Exercise store scope and role matching using synthetic grants."""

import pytest
from django.contrib.auth.models import AnonymousUser

from shift_manager.accounts.models import Location, LocationGrant, Organization, User
from shift_manager.accounts.permissions import locations_for

pytestmark = pytest.mark.django_db


def test_location_role_grants_match_the_same_location_and_user():
    first = Organization.objects.create(name="Fictional Stores A")
    second = Organization.objects.create(name="Fictional Stores B")
    a1 = Location.objects.create(organization=first, name="North")
    a2 = Location.objects.create(organization=first, name="South")
    b1 = Location.objects.create(organization=second, name="North")
    actor = User.objects.create_user(username="synthetic-operator", is_superuser=True)
    other = User.objects.create_user(username="synthetic-peer")
    role = LocationGrant.Role
    coordinator_grant = LocationGrant.objects.create(user=actor, location=a1, role=role.COORDINATOR)
    LocationGrant.objects.create(user=actor, location=a2, role=role.COORDINATOR)
    LocationGrant.objects.create(user=actor, location=a2, role=role.AGENT)
    LocationGrant.objects.create(user=other, location=a1, role=role.AGENT)
    outside = User.objects.create_user(username="synthetic-outside")
    LocationGrant.objects.create(user=outside, location=b1, role=role.AGENT)

    assert set(locations_for(actor, roles=[role.AGENT])) == {a2}
    assert set(locations_for(actor, roles=[role.COORDINATOR])) == {a1, a2}
    assert list(locations_for(actor, roles=[role.AGENT, role.COORDINATOR])).count(a2) == 1
    assert not locations_for(actor, roles=[]).exists()

    coordinator_grant.delete()
    assert set(locations_for(actor, roles=[role.COORDINATOR])) == {a2}
    actor.is_active = False
    assert not locations_for(actor, roles=role.values).exists()
    assert not locations_for(AnonymousUser(), roles=role.values).exists()
