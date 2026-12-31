"""Contract checks for territory storage and authentication boundaries."""

import secrets

import pytest
from cryptography.fernet import Fernet
from django.contrib.auth import SESSION_KEY
from django.db import IntegrityError, connection, transaction
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.test import Client
from django.urls import reverse

from shift_manager.accounts.factors import enroll
from shift_manager.accounts.models import (
    Location,
    LocationGrant,
    Organization,
    Territory,
    TerritoryGrant,
    User,
)
from shift_manager.accounts.recovery import RecoveryError, _reconcile_territories
from shift_manager.accounts.sessions import ABSOLUTE_SECONDS, IDLE_SECONDS, session_limits
from shift_manager.accounts.trusted_devices import DEVICE_COOKIE, new_device


@pytest.fixture
def scenario(settings, db):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    password = secrets.token_urlsafe(24)
    user = User.objects.create_user(username="synthetic-agent", password=password)
    organization = Organization.objects.create(
        name="Synthetic organization",
        agent_mfa_required=False,
        agent_trusted_device_days=7,
        agent_idle_minutes=10,
        agent_absolute_minutes=600,
    )
    location = Location.objects.create(organization=organization, name="Synthetic location")
    grant = LocationGrant.objects.create(
        user=user, location=location, role=LocationGrant.Role.AGENT
    )
    territory = Territory.objects.create(organization=organization, name="Empty territory")
    return user, password, organization, location, grant, territory


def sign_in(client, user, password):
    return client.post(
        reverse("sign-in"), {"username": user.username, "password": password}, secure=True
    )


@pytest.mark.django_db(transaction=True)
def test_migration_round_trip_preserves_direct_grant_and_guards_empty_territory():
    previous = ("accounts", "0018_report_verification")
    current = ("accounts", "0019_territory_scope")
    executor = MigrationExecutor(connection)
    leaves = executor.loader.graph.leaf_nodes()
    try:
        executor.migrate([previous])
        apps = executor.loader.project_state([previous]).apps
        organization = apps.get_model("accounts", "Organization").objects.create(name="Synthetic")
        location = apps.get_model("accounts", "Location").objects.create(
            organization=organization, name="Store"
        )
        user = apps.get_model("accounts", "User").objects.create(username="synthetic-migration")
        grant = apps.get_model("accounts", "LocationGrant").objects.create(
            user=user, location=location, role="agent"
        )
        MigrationExecutor(connection).migrate(leaves)
        apps = MigrationExecutor(connection).loader.project_state([current]).apps
        new_location = apps.get_model("accounts", "Location").objects.get(pk=location.pk)
        assert new_location.territory_id is None
        assert new_location.territory_revision == 0
        assert (
            apps.get_model("accounts", "LocationGrant")
            .objects.filter(pk=grant.pk, user_id=user.pk, location_id=location.pk, role="agent")
            .exists()
        )
        territory = apps.get_model("accounts", "Territory").objects.create(
            organization_id=organization.pk, name="Empty"
        )
        with pytest.raises(IrreversibleError):
            MigrationExecutor(connection).migrate([previous])
        territory.delete()
        MigrationExecutor(connection).migrate([previous])
        apps = MigrationExecutor(connection).loader.project_state([previous]).apps
        assert (
            apps.get_model("accounts", "LocationGrant")
            .objects.filter(pk=grant.pk, user_id=user.pk, location_id=location.pk, role="agent")
            .exists()
        )
    finally:
        MigrationExecutor(connection).migrate(leaves)


@pytest.mark.django_db
def test_composite_organization_keys_and_unique_grant(scenario):
    user, _, organization, location, _, territory = scenario
    other = Organization.objects.create(name="Other synthetic organization")
    with pytest.raises(IntegrityError), transaction.atomic():
        Location.objects.create(organization=other, name="Invalid", territory=territory)
    with pytest.raises(IntegrityError), transaction.atomic():
        TerritoryGrant.objects.create(user=user, organization=other, territory=territory)
    TerritoryGrant.objects.create(user=user, organization=organization, territory=territory)
    with pytest.raises(IntegrityError), transaction.atomic():
        TerritoryGrant.objects.create(user=user, organization=organization, territory=territory)
    location.refresh_from_db()
    assert location.territory_id is None


@pytest.mark.django_db
def test_empty_territory_grant_revokes_password_only_and_uses_privileged_limits(scenario):
    user, password, organization, location, grant, territory = scenario
    client = Client()
    assert sign_in(client, user, password).url == reverse("home")
    assert session_limits(user) == (600, 36000)
    TerritoryGrant.objects.create(user=user, organization=organization, territory=territory)
    assert session_limits(user) == (IDLE_SECONDS, ABSOLUTE_SECONDS)
    assert client.get(reverse("location-queue", args=[location.pk]), secure=True).status_code == 302
    assert SESSION_KEY not in client.session
    assert sign_in(client, user, password).url == reverse("factor")
    assert SESSION_KEY not in client.session
    assert LocationGrant.objects.filter(pk=grant.pk, user=user, location=location).exists()


@pytest.mark.django_db
def test_empty_territory_grant_rejects_remembered_device(scenario):
    user, password, organization, _, _, territory = scenario
    enroll(user)
    user.refresh_from_db()
    device, token = new_device(user, user.factor.generation)
    client = Client()
    client.cookies[DEVICE_COOKIE] = token
    TerritoryGrant.objects.create(user=user, organization=organization, territory=territory)
    assert sign_in(client, user, password).url == reverse("factor")
    assert SESSION_KEY not in client.session
    assert new_device(user, user.factor.generation) is None
    assert device.user_id == user.pk


@pytest.mark.django_db
def test_recovery_keeps_only_exact_grants_and_rejects_changed_membership(scenario):
    user, _, organization, store, direct, territory = scenario
    store.territory = territory
    store.save(update_fields=["territory"])
    grant = TerritoryGrant.objects.create(user=user, organization=organization, territory=territory)
    unused = Territory.objects.create(organization=organization, name="Synthetic second")
    TerritoryGrant.objects.create(user=user, organization=organization, territory=unused)
    reference = {
        "territories": list(Territory.objects.values("id", "organization_id", "name", "revision")),
        "locations": list(
            Location.objects.values("id", "organization_id", "territory_id", "territory_revision")
        ),
        "territory_grants": list(
            TerritoryGrant.objects.filter(pk=grant.pk).values(
                "id", "organization_id", "territory_id", "user_id"
            )
        ),
    }
    for key in ("territories", "locations", "territory_grants"):
        with pytest.raises(RecoveryError), transaction.atomic():
            _reconcile_territories({k: v for k, v in reference.items() if k != key}, {user.pk})
    with pytest.raises(RecoveryError), transaction.atomic():
        _reconcile_territories(
            {**reference, "locations": [{**reference["locations"][0], "territory_id": unused.pk}]},
            {user.pk},
        )
    _reconcile_territories(reference, {user.pk})
    assert TerritoryGrant.objects.get(user=user).pk == grant.pk
    assert LocationGrant.objects.filter(pk=direct.pk).exists()
    store.refresh_from_db()
    territory.refresh_from_db()
    assert store.territory_revision == territory.revision == 1
    with pytest.raises(RecoveryError), transaction.atomic():
        _reconcile_territories(reference, {user.pk})
    assert TerritoryGrant.objects.get(user=user).pk == grant.pk
