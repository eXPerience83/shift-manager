"""Contract checks for territory storage and authentication boundaries."""

import secrets
from datetime import timedelta

import pytest
from cryptography.fernet import Fernet
from django.contrib.auth import SESSION_KEY
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, connection, transaction
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.http import Http404
from django.test import Client, RequestFactory
from django.urls import reverse
from django.utils import timezone
from test_platform_admin import sign_in as verified_client

from shift_manager.accounts.factors import enroll
from shift_manager.accounts.models import (
    Location,
    LocationGrant,
    Organization,
    ReportProof,
    Territory,
    TerritoryEvent,
    TerritoryGrant,
    User,
)
from shift_manager.accounts.recovery import (
    RecoveryError,
    _reconcile_territories,
    _territory_history,
)
from shift_manager.accounts.sessions import ABSOLUTE_SECONDS, IDLE_SECONDS, session_limits
from shift_manager.accounts.territories import (
    TerritoryConflict,
    assign_location,
    change_territory_grant,
    effective_window,
    save_territory,
    territory_at,
)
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
    previous = ("accounts", "0017_display_identity")
    current = ("accounts", "0018_territory_scope")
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
        "territory_history": _territory_history(),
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
    for key in ("territories", "locations", "territory_grants", "territory_history"):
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


def administrator(actor, *, age=0):
    client = verified_client(actor, age=age)
    request = RequestFactory().post("/", secure=True)
    request.user, request.session = actor, client.session
    return request


@pytest.mark.django_db
def test_territory_changes_keep_direct_scope_and_invalidate_affected_subjects(scenario):
    from shift_manager.accounts.permissions import locations_for

    user, _, organization, store, direct, first = scenario
    other = User.objects.create_user(username="synthetic-other")
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    request = administrator(root)
    second = save_territory(request, organization.pk, "Synthetic second")
    enroll(user)
    user.refresh_from_db()
    device, _ = new_device(user, user.factor.generation)
    enroll(other)
    change_territory_grant(request, organization.pk, first.pk, user.pk, 0, grant=True)
    assert not type(device).objects.filter(pk=device.pk).exists()
    change_territory_grant(request, organization.pk, second.pk, other.pk, 0, grant=True)
    now = timezone.now()
    for subject, digest in ((user, "a"), (other, "b")):
        ReportProof.objects.create(
            user=subject,
            organization=organization,
            session_digest=digest * 64,
            scope_digest="c" * 64,
            issued_at=now,
            expires_at=now + timedelta(minutes=15),
        )
    assign_location(request, organization.pk, store.pk, first.pk, 0)
    assert not ReportProof.objects.filter(user=user).exists()
    assert ReportProof.objects.filter(user=other).exists()
    assign_location(request, organization.pk, store.pk, second.pk, 1)
    assert not ReportProof.objects.filter(user=other).exists()
    with pytest.raises(TerritoryConflict):
        assign_location(request, organization.pk, store.pk, first.pk, 0)
    with pytest.raises(TerritoryConflict):
        change_territory_grant(request, organization.pk, first.pk, user.pk, 0, grant=False)
    store.refresh_from_db()
    assert store.territory_id == second.pk and store.territory_revision == 2
    user.refresh_from_db()
    other.refresh_from_db()
    assert user.assignment_revision == 3 and other.assignment_revision == 2
    assert list(locations_for(user, roles=[LocationGrant.Role.AGENT])) == [store]
    assert not locations_for(other, roles=[LocationGrant.Role.COORDINATOR]).exists()
    assert LocationGrant.objects.filter(pk=direct.pk, user=user).exists()
    first.refresh_from_db()
    change_territory_grant(request, organization.pk, first.pk, user.pk, first.revision, grant=False)
    assert not TerritoryGrant.objects.filter(user=user).exists()
    assert list(TerritoryEvent.objects.order_by("pk").values_list("action", flat=True)) == [
        "create",
        "grant",
        "grant",
        "move",
        "move",
        "revoke",
    ]
    assert TerritoryEvent.objects.filter(actor=root).count() == 6


@pytest.mark.django_db
def test_territory_changes_require_recent_superadmin_and_same_organization(scenario):
    user, _, organization, store, _, territory = scenario
    outsider = Organization.objects.create(name="Outside")
    external = Territory.objects.create(organization=outsider, name="Synthetic other")
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    invalid = administrator(user)
    with pytest.raises(Http404):
        save_territory(invalid, organization.pk, "Synthetic denied")
    old = administrator(root, age=301)
    with pytest.raises(PermissionDenied):
        assign_location(old, organization.pk, store.pk, territory.pk, 0)
    request = administrator(root)
    with pytest.raises(Http404):
        assign_location(request, organization.pk, store.pk, external.pk, 0)
    with pytest.raises(Http404):
        change_territory_grant(request, organization.pk, external.pk, user.pk, 0, grant=True)
    with pytest.raises(PermissionDenied):
        change_territory_grant(request, organization.pk, territory.pk, root.pk, 0, grant=True)
    assert not TerritoryGrant.objects.exists()
    assert not TerritoryEvent.objects.exists()
    store.refresh_from_db()
    assert store.territory_id is None and store.territory_revision == 0


@pytest.mark.django_db
def test_territory_management_is_scoped_and_checks_stale_actions(scenario):
    user, _, organization, store, direct, territory = scenario
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    client = verified_client(root)
    page = reverse("platform-territories", args=[organization.pk])
    other = Organization.objects.create(name="Outside")
    external = Territory.objects.create(organization=other, name="Not shown")
    other_store = Location.objects.create(organization=other, name="Outside store")
    assert (
        page
        in client.get(
            reverse("platform-stores", args=[organization.pk]), secure=True
        ).content.decode()
    )
    response = client.get(page, secure=True)
    assert response.status_code == 200 and "no-store" in response.headers["Cache-Control"]
    assert (
        store.name in response.content.decode() and external.name not in response.content.decode()
    )
    assert other_store.name not in response.content.decode()
    assert user.username not in response.content.decode()

    def submit(action, **data):
        return client.post(page, {"action": action, **data}, secure=True).status_code

    assert submit("create", name=territory.name) == 400
    assert submit("create", name="Second territory") == 302
    assert submit("rename", territory=territory.pk, revision=0, name="Changed") == 302
    assert submit("rename", territory=territory.pk, revision=0, name="Stale") == 409
    assert submit("move", store=store.pk, revision=0, territory=external.pk) == 404
    assert submit("move", store=other_store.pk, revision=0, territory=territory.pk) == 404
    assert submit("move", store=store.pk, revision=0, territory=territory.pk) == 302
    assert submit("move", store=store.pk, revision=1) == 400
    assert submit("move", store=store.pk, revision=0, territory=0) == 409
    store.refresh_from_db()
    assert store.territory_id == territory.pk
    assert submit("move", store=store.pk, revision=1, territory=0) == 302
    enroll(user)
    assert submit("grant", territory=external.pk, revision=0, username=user.username) == 404
    assert submit("grant", territory=territory.pk, revision=3, username=user.username) == 302
    assert user.username in client.get(page, secure=True).content.decode()
    assert submit("revoke", territory=territory.pk, revision=3, member=user.pk) == 409
    assert submit("revoke", territory=territory.pk, revision=4, member=user.pk) == 302
    assert LocationGrant.objects.filter(pk=direct.pk).exists()
    assert not TerritoryGrant.objects.exists()
    assert TerritoryEvent.objects.filter(actor=root).count() == 6


@pytest.mark.django_db
@pytest.mark.parametrize("action", ["create", "rename"])
def test_territory_name_error_preserves_visible_text_without_reusing_stale_changes(
    scenario, action
):
    _, _, organization, _, _, territory = scenario
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    client = verified_client(root)
    page = reverse("platform-territories", args=[organization.pk])
    data = {"action": action, "name": 'New "<name>\x01'}
    if action == "rename":
        data.update(territory=territory.pk, revision=0)
    response = client.post(page, data, secure=True)
    assert response.status_code == 400
    assert "Use visible text without control characters." in response.text
    assert 'value="New &quot;&lt;name&gt;"' in response.text
    assert "\x01" not in response.text
    assert response.text.count('aria-invalid="true"') == 1
    assert response.text.count('id="territory-name-error"') == 1
    assert response.text.count('aria-describedby="territory-name-error"') == 1
    assert not TerritoryEvent.objects.exists()
    if action == "rename":
        stale = client.post(page, {**data, "revision": 1, "name": "Stale"}, secure=True)
        assert stale.status_code == 409 and "Stale" not in stale.text
        assert 'value="Empty territory"' in stale.text
        assert client.post(page, {**data, "name": "Current"}, secure=True).status_code == 302
        rejected = client.post(page, data, secure=True)
        assert rejected.status_code == 409
        assert 'value="Current"' in rejected.text
        assert 'value="New &quot;&lt;name&gt;"' not in rejected.text
        assert "territory-name-error" not in rejected.text
        assert TerritoryEvent.objects.count() == 1


@pytest.mark.django_db
def test_territory_page_denies_direct_access_and_expired_verification(scenario):
    user, _, organization, _, _, territory = scenario
    page = reverse("platform-territories", args=[organization.pk])
    client = verified_client(user)
    data = {"action": "rename", "territory": territory.pk, "revision": 0, "name": "Modified"}
    assert client.get(page, secure=True).status_code == 404
    assert client.post(page, data, secure=True).status_code == 404
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    client = verified_client(root, age=301)
    assert client.post(page, data, secure=True).status_code == 403
    assert (
        client.post(
            page,
            {
                "action": "grant",
                "territory": territory.pk,
                "revision": 0,
                "username": user.username,
            },
            secure=True,
        ).status_code
        == 403
    )
    assert (
        client.post(
            page, {"action": "move", "store": "x", "territory": 0, "revision": 0}, secure=True
        ).status_code
        == 400
    )
    assert not TerritoryEvent.objects.exists()


@pytest.mark.django_db
def test_territory_never_supplies_store_authority(scenario):
    actor, _, organization, store, direct, territory = scenario
    outside = Location.objects.create(organization=organization, name="Synthetic second")
    store.territory = territory
    store.save(update_fields=["territory"])
    TerritoryGrant.objects.create(organization=organization, territory=territory, user=actor)
    direct.location = outside
    direct.save(update_fields=["location"])
    client = verified_client(actor)
    for endpoint in (
        "location-queue",
        "queue-snapshot",
        "my-visits",
        "my-follow-up-agenda",
        "store-follow-up-agenda",
        "unassigned-follow-ups",
        "daily-report",
    ):
        response = client.get(reverse(endpoint, args=[store.pk]), secure=True)
        assert response.status_code == 403, endpoint
        assert store.name not in response.text
    export = reverse("export-my-visits", args=[store.pk])
    assert client.post(export, secure=True).status_code == 403
    assert (
        client.post(reverse("assign-follow-ups", args=[store.pk]), secure=True).status_code == 404
    )
    assert client.get(reverse("manage-staff", args=[store.pk]), secure=True).status_code == 404
    assert client.get(reverse("location-queue", args=[outside.pk]), secure=True).status_code == 200


@pytest.mark.django_db
def test_effective_history_and_live_grant_are_distinct_after_return(
    scenario, django_assert_num_queries
):
    actor, _, org, store, direct, first = scenario
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    request = administrator(root)
    enroll(actor)
    second = save_territory(request, org.pk, "Synthetic second")
    assign_location(request, org.pk, store.pk, first.pk, 0)
    first.refresh_from_db()
    change_territory_grant(request, org.pk, first.pk, actor.pk, first.revision, grant=True)
    actor.refresh_from_db()
    store.refresh_from_db()
    start = TerritoryEvent.objects.get(action="move").at
    granted = TerritoryEvent.objects.get(action="grant").at
    assert territory_at(store, start - timedelta(microseconds=1)) == (False, None)
    assert territory_at(store, start) == (True, first.pk)
    with django_assert_num_queries(1):
        assert effective_window(actor, store) == granted
    original = _territory_history()
    assign_location(request, org.pk, store.pk, second.pk, 1)
    moved = TerritoryEvent.objects.get(action="move", territory=second).at
    assert effective_window(actor, store) is None
    store.refresh_from_db()
    actor.refresh_from_db()
    assert effective_window(actor, store) is None
    assert territory_at(store, moved - timedelta(microseconds=1)) == (True, first.pk)
    assert territory_at(store, moved) == (True, second.pk)
    assign_location(request, org.pk, store.pk, first.pk, 2)
    store.refresh_from_db()
    actor.refresh_from_db()
    returned = TerritoryEvent.objects.filter(action="move").latest("pk").at
    assert effective_window(actor, store) == returned
    assert territory_at(store, moved) == (True, second.pk)
    assert territory_at(store, returned) == (True, first.pk)
    assert LocationGrant.objects.filter(pk=direct.pk, user=actor).exists()
    assert _territory_history() != original
    with pytest.raises(RecoveryError, match="history differs"):
        _reconcile_territories(
            {
                "territory_history": original,
                "territories": [],
                "locations": [],
                "territory_grants": [],
            },
            {actor.pk},
        )
    first.refresh_from_db()
    change_territory_grant(request, org.pk, first.pk, actor.pk, first.revision, grant=False)
    assert effective_window(actor, store) is None
    first.refresh_from_db()
    change_territory_grant(request, org.pk, first.pk, actor.pk, first.revision, grant=True)
    assert effective_window(actor, store) is None
    actor.refresh_from_db()
    assert (
        effective_window(actor, store)
        == TerritoryEvent.objects.filter(action="grant").latest("pk").at
    )
    assign_location(request, org.pk, store.pk, None, 3)
    store.refresh_from_db()
    assert territory_at(store, TerritoryEvent.objects.latest("pk").at) == (True, None)
    assert effective_window(actor, store) is None


@pytest.mark.django_db
def test_ambiguous_transition_rolls_back_all_changes(scenario, monkeypatch):
    _, _, org, store, _, territory = scenario
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    request = administrator(root)
    assign_location(request, org.pk, store.pk, territory.pk, 0)
    instant = TerritoryEvent.objects.get().at
    monkeypatch.setattr(timezone, "now", lambda: instant)
    with pytest.raises(TerritoryConflict):
        assign_location(request, org.pk, store.pk, None, 1)
    store.refresh_from_db()
    assert store.territory_id == territory.pk and store.territory_revision == 1
    assert TerritoryEvent.objects.count() == 1
