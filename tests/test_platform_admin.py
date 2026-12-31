"""Verify catalog administration, activation and the immutable ticket label."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from cryptography.fernet import Fernet
from django.core.exceptions import PermissionDenied
from django.db import close_old_connections, connection, connections
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, RequestFactory
from django.urls import reverse
from queue_support import creation_command, enqueue_synthetic, start_synthetic

from shift_manager.accounts.factors import enroll
from shift_manager.accounts.grants import manage
from shift_manager.accounts.models import (
    InstanceIdentity,
    Location,
    LocationGrant,
    LocationGrantEvent,
    Organization,
    User,
)
from shift_manager.accounts.recovery import RecoveryError, _reconcile_scopes
from shift_manager.accounts.sessions import VERIFIED, session_time
from shift_manager.queue.catalog import catalog
from shift_manager.queue.models import Carrier, Interaction, QueueEntry, ServiceCategory


@pytest.fixture
def organizations(settings):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    return (
        Organization.objects.create(name="Fictional Stores A"),
        Organization.objects.create(name="Fictional Stores B"),
    )


def sign_in(actor, *, age=0):
    enroll(actor)
    actor.refresh_from_db()
    client = Client()
    client.force_login(actor)
    session = client.session
    now = session_time()
    session[VERIFIED] = {
        "start": now - age,
        "seen": now,
        "generation": str(actor.factor.generation),
    }
    session.save()
    return client


@pytest.mark.django_db
def test_carriers_are_optional_scoped_and_independent_of_reasons(organizations, settings):
    parent, other = organizations
    store = Location.objects.create(organization=parent, name="Synthetic store")
    reason = ServiceCategory.objects.create(organization=parent, name="Synthetic reason")
    outside = Carrier.objects.create(organization=other, name="Outside carrier")
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    url = f"/organizations/{parent.pk}/carriers/"
    data = {"name": "Synthetic carrier", "active": "on"}
    expired = sign_in(root, age=301)
    assert expired.get(url, secure=True).status_code == 200
    assert expired.post(url, data, secure=True).status_code == 403
    for role in LocationGrant.Role:
        actor = User.objects.create_user(username=f"synthetic-{role}")
        LocationGrant.objects.create(user=actor, location=store, role=role)
        client = sign_in(actor)
        assert client.get(url, secure=True).status_code == 404
        assert client.post(url, data, secure=True).status_code == 404

    client = sign_in(root)
    client.cookies[settings.LANGUAGE_COOKIE_NAME] = "es"
    page = client.get(url, secure=True)
    assert "Catálogo de compañías" in page.text and outside.name not in page.text
    # A multiline label would be unselectable when saving the visit snapshot.
    assert client.post(url, {"name": "Network\nlabel"}, secure=True).status_code == 400
    assert not Carrier.objects.filter(organization=parent).exists()
    assert client.post(url, data, secure=True).url == url
    carrier = Carrier.objects.get(organization=parent)
    assert carrier.active
    assert client.post(url, data, secure=True).status_code == 400
    assert client.post(url, {"name": " "}, secure=True).status_code == 400
    assert client.get(f"{url}{outside.pk}/", secure=True).status_code == 404
    assert client.post(f"{url}{outside.pk}/", data, secure=True).status_code == 404
    assert (
        client.post(
            f"{url}{carrier.pk}/", {"name": "Renamed", "organization": other.pk}, secure=True
        ).url
        == url
    )
    carrier.refresh_from_db()
    assert carrier.organization == parent and carrier.name == "Renamed" and not carrier.active
    assert "Inactiva" in client.get(url, secure=True).text
    outside.refresh_from_db()
    assert outside.name == "Outside carrier" and outside.active
    assert ServiceCategory.objects.get(organization=parent) == reason


@pytest.mark.django_db
def test_only_recent_mfa_platform_admin_can_change_catalog(organizations):
    parent, other = organizations
    store = Location.objects.create(organization=parent, name="North")
    outside = ServiceCategory.objects.create(organization=other, name="Other")
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    old = sign_in(root, age=301)
    url = f"/catalogs/{parent.pk}/"
    assert old.get(url, secure=True).status_code == 200
    assert old.post(url, {"name": "Repairs", "active": "on"}, secure=True).status_code == 403
    for role in LocationGrant.Role:
        actor = User.objects.create_user(username=f"synthetic-{role}")
        LocationGrant.objects.create(user=actor, location=store, role=role)
        client = sign_in(actor)
        assert client.get(url, secure=True).status_code == 404
        assert client.post(url, {"name": "Repairs", "active": "on"}, secure=True).status_code == 404
    assert not ServiceCategory.objects.filter(organization=parent).exists()

    client = sign_in(root)
    assert client.post(url, {"name": "Repairs", "active": "on"}, secure=True).status_code == 302
    category = ServiceCategory.objects.get(organization=parent)
    assert category.active and category.name == "Repairs"
    assert client.post(url, {"name": "Repairs", "active": "on"}, secure=True).status_code == 400
    assert client.post(f"{url}{outside.pk}/", {"name": "Wrong"}, secure=True).status_code == 404
    outside.refresh_from_db()
    assert outside.name == "Other"
    deactivation = client.post(f"{url}{category.pk}/", {"name": "Repairs"}, secure=True)
    assert deactivation.status_code == 400
    category.refresh_from_db()
    assert category.active
    assert client.get(f"/queue/{store.pk}/", secure=True).status_code == 403


@pytest.mark.django_db
def test_active_categories_are_shared_and_old_tickets_keep_id_and_label(organizations):
    parent, other = organizations
    stores = [
        Location.objects.create(organization=parent, name=name) for name in ("North", "South")
    ]
    category = ServiceCategory.objects.create(organization=parent, name="Repairs")
    outside = ServiceCategory.objects.create(organization=other, name="Other")
    clients = []
    for store in stores:
        agent = User.objects.create_user(username=f"synthetic-agent-{store.pk}")
        LocationGrant.objects.create(user=agent, location=store, role=LocationGrant.Role.AGENT)
        clients.append(sign_in(agent))
    for store, agent_client in zip(stores, clients, strict=True):
        url = f"/queue/{store.pk}/"
        assert b"Repairs" in agent_client.get(url, secure=True).content
        assert b"Other" not in agent_client.get(url, secure=True).content
        assert (
            agent_client.post(
                url, creation_command(agent_client, url, outside.pk), secure=True
            ).status_code
            == 400
        )
        assert (
            agent_client.post(
                url, creation_command(agent_client, url, category.pk), secure=True
            ).status_code
            == 302
        )

    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    root_client = sign_in(root)
    url = f"/catalogs/{parent.pk}/{category.pk}/"
    ServiceCategory.objects.create(organization=parent, name="Returns")
    assert root_client.post(url, {"name": "Maintenance"}, secure=True).status_code == 302
    queue = f"/queue/{stores[0].pk}/"
    agent_client = clients[0]
    page = agent_client.get(queue, secure=True).content
    assert b"Repairs" in page and b"Maintenance" not in page
    assert (
        agent_client.post(
            queue, creation_command(agent_client, queue, category.pk), secure=True
        ).status_code
        == 400
    )
    assert (
        agent_client.post(queue, creation_command(agent_client, queue, ""), secure=True).status_code
        == 400
    )
    assert (
        root_client.post(url, {"name": "Maintenance", "active": "on"}, secure=True).status_code
        == 302
    )
    assert (
        agent_client.post(
            queue, creation_command(agent_client, queue, category.pk), secure=True
        ).status_code
        == 302
    )
    assert list(
        QueueEntry.objects.order_by("pk").values_list("service_category_id", "category_label")
    ) == [
        (category.pk, "Repairs"),
        (category.pk, "Repairs"),
        (category.pk, "Maintenance"),
    ]


@pytest.mark.django_db(transaction=True)
def test_concurrent_deactivation_keeps_one_usable_category(organizations):
    parent, _ = organizations
    Location.objects.create(organization=parent, name="North")
    categories = [
        ServiceCategory.objects.create(organization=parent, name=name)
        for name in ("Repairs", "Returns")
    ]
    clients = [
        sign_in(User.objects.create_user(username=f"synthetic-root-{i}", is_superuser=True))
        for i in range(2)
    ]
    ready = Barrier(2, timeout=10)

    def deactivate(pair):
        client, category = pair
        close_old_connections()
        try:
            ready.wait()
            return client.post(
                f"/catalogs/{parent.pk}/{category.pk}/", {"name": category.name}, secure=True
            ).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(deactivate, zip(clients, categories, strict=True)))
    assert sorted(statuses) == [302, 400]
    assert ServiceCategory.objects.filter(organization=parent, active=True).count() == 1


@pytest.mark.django_db
def test_catalog_write_rechecks_factor_after_the_request_was_authenticated(organizations):
    parent, _ = organizations
    actor = User.objects.create_user(username="synthetic-root", is_superuser=True)
    client = sign_in(actor)
    request = RequestFactory().post(
        f"/catalogs/{parent.pk}/", {"name": "Repairs", "active": "on"}, secure=True
    )
    request.user = actor
    request.session = client.session
    # The request passed middleware before the second factor was replaced.
    enroll(actor)
    with pytest.raises(PermissionDenied):
        catalog(request, parent.pk)
    assert not ServiceCategory.objects.filter(organization=parent).exists()


@pytest.mark.django_db
def test_only_platform_admin_can_create_organizations_and_stores(organizations):
    parent, other = organizations
    admin = User.objects.create_user(username="synthetic-location-admin")
    LocationGrant.objects.create(
        user=admin,
        location=Location.objects.create(organization=other, name="Existing store"),
        role=LocationGrant.Role.LOCATION_ADMIN,
    )
    local = sign_in(admin)
    path = f"/organizations/{parent.pk}/"
    assert local.get("/organizations/", secure=True).status_code == 404
    assert local.get("/catalogs/", secure=True).status_code == 404
    assert local.post("/organizations/", {"name": "Denied"}, secure=True).status_code == 404
    assert (
        local.post(path, {"name": "Denied", "timezone_name": "UTC"}, secure=True).status_code == 404
    )

    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    old = sign_in(root, age=301)
    assert old.get(path, secure=True).status_code == 200
    assert (
        old.post(path, {"name": "Expired", "timezone_name": "UTC"}, secure=True).status_code == 403
    )
    client = sign_in(root)
    page = client.get(path, secure=True)
    assert page.status_code == 200
    assert b'<select name="timezone_name"' in page.content
    assert page.content.index(b'<select name="timezone_name"') < page.content.index(
        b"data-time-zone-tools hidden"
    )
    assert b"<details>\n          <summary>Search time zones</summary>" in page.content
    assert b'type="button" data-zone-suggestion hidden' in page.content
    assert b'<option value="UTC" selected>UTC</option>' in page.content
    assert b'<option value="Europe/Madrid">Europe/Madrid</option>' in page.content
    assert b'<option value="America/New_York">America/New York</option>' in page.content
    assert client.get("/catalogs/", secure=True).url == "/organizations/"
    response = client.post("/organizations/", {"name": "Synthetic New"}, secure=True)
    created = Organization.objects.get(name="Synthetic New")
    assert response.status_code == 302 and response.url == f"/organizations/{created.pk}/"
    assert client.post("/organizations/", {"name": "Synthetic New"}, secure=True).status_code == 400
    assert (
        client.post(path, {"name": "North", "timezone_name": "Invalid"}, secure=True).status_code
        == 400
    )
    assert (
        client.post(path, {"name": "North", "timezone_name": "UTC"}, secure=True).status_code == 400
    )
    assert not Location.objects.filter(organization=parent).exists()
    for organization in (parent, other):
        assert (
            client.post(
                f"/catalogs/{organization.pk}/", {"name": "General", "active": "on"}, secure=True
            ).status_code
            == 302
        )
    assert (
        client.post(
            path,
            {"name": "North", "timezone_name": "Europe/Madrid", "organization": other.pk},
            secure=True,
        ).status_code
        == 302
    )
    north = Location.objects.get(name="North")
    assert north.organization == parent and north.timezone_name == "Europe/Madrid"
    assert (
        client.post(path, {"name": "North", "timezone_name": "UTC"}, secure=True).status_code == 400
    )
    assert (
        client.post(
            f"/organizations/{other.pk}/", {"name": "North", "timezone_name": "UTC"}, secure=True
        ).status_code
        == 302
    )
    assert not LocationGrant.objects.filter(location=north).exists()
    assert client.get(f"/queue/{north.pk}/", secure=True).status_code == 403


def _role_url(store):
    return f"/organizations/{store.organization_id}/stores/{store.pk}/roles/"


@pytest.mark.django_db
def test_only_platform_admin_can_manage_roles_for_existing_identities(organizations):
    parent, other = organizations
    north = Location.objects.create(organization=parent, name="North")
    south = Location.objects.create(organization=parent, name="South")
    outside = Location.objects.create(organization=other, name="Outside")
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    staff = User.objects.create_user(username="synthetic-staff")
    form = {"username": staff.username, "role": LocationGrant.Role.COORDINATOR}

    old = sign_in(root, age=301)
    assert old.get(_role_url(north), secure=True).status_code == 200
    assert old.post(_role_url(north), form, secure=True).status_code == 403
    client = sign_in(root)
    roles_page = client.get(_role_url(north), secure=True)
    assert roles_page.status_code == 200
    assert f'href="/queue/{north.pk}/"'.encode() not in roles_page.content
    assert (
        client.post(
            f"/organizations/{parent.pk}/stores/{outside.pk}/roles/", form, secure=True
        ).status_code
        == 404
    )
    for invalid in (
        {**form, "role": LocationGrant.Role.AGENT},
        {**form, "username": "not-an-account"},
    ):
        assert client.post(_role_url(north), invalid, secure=True).status_code == 400
    assert User.objects.count() == 2

    for store in (north, south, north):
        assert client.post(_role_url(store), form, secure=True).status_code == 302
    assert (
        client.post(
            _role_url(north), {**form, "role": LocationGrant.Role.LOCATION_ADMIN}, secure=True
        ).status_code
        == 302
    )
    assert (
        LocationGrantEvent.objects.filter(
            actor=root, subject=staff, action=LocationGrantEvent.Action.ASSIGNED
        ).count()
        == 3
    )

    staff_client = sign_in(staff)
    coordinator = LocationGrant.objects.get(user=staff, location=south)
    revoke_coordinator = f"{_role_url(south)}{coordinator.pk}/revoke/"
    assert staff_client.get(_role_url(north), secure=True).status_code == 404
    assert staff_client.post(_role_url(south), form, secure=True).status_code == 404
    assert staff_client.post(revoke_coordinator, secure=True).status_code == 404
    assert staff_client.get(f"/queue/{south.pk}/", secure=True).status_code == 200
    assert staff_client.get(f"/queue/{outside.pk}/", secure=True).status_code == 403

    entry = enqueue_synthetic(staff, north.pk)
    assert (
        staff_client.post(
            f"/queue/{north.pk}/", {"action": "start", "entry": entry.pk}, secure=True
        ).status_code
        == 403
    )
    assert (
        client.post(f"{_role_url(north)}{coordinator.pk}/revoke/", secure=True).status_code == 404
    )
    assert client.get(revoke_coordinator, secure=True).status_code == 405
    assert client.post(revoke_coordinator, secure=True).status_code == 302
    assert staff_client.get(f"/queue/{south.pk}/", secure=True).status_code == 403
    assert staff_client.get(f"/queue/{north.pk}/staff/", secure=True).status_code == 200
    assert LocationGrantEvent.objects.filter(
        actor=root,
        location=south,
        subject=staff,
        action=LocationGrantEvent.Action.REVOKED,
        role=LocationGrant.Role.COORDINATOR,
    ).exists()

    agent = LocationGrant.objects.create(user=staff, location=north, role=LocationGrant.Role.AGENT)
    admin = LocationGrant.objects.get(
        user=staff, location=north, role=LocationGrant.Role.LOCATION_ADMIN
    )
    start_synthetic(staff, north.pk, entry_id=entry.pk)
    intervention = Interaction.objects.get(entry=entry)
    assert client.post(f"{_role_url(north)}{agent.pk}/revoke/", secure=True).status_code == 404
    assert client.post(f"{_role_url(north)}{admin.pk}/revoke/", secure=True).status_code == 302
    assert staff_client.get(f"/queue/{north.pk}/staff/", secure=True).status_code == 404
    assert staff_client.get(f"/queue/{north.pk}/", secure=True).status_code == 200
    assert LocationGrant.objects.filter(pk=agent.pk).exists()
    assert (
        staff_client.post(
            f"/queue/{north.pk}/",
            {"action": "finish", "entry": entry.pk, "interaction": intervention.pk},
            secure=True,
        ).status_code
        == 302
    )


@pytest.mark.django_db
def test_role_write_rechecks_factor_after_authentication(organizations):
    parent, _ = organizations
    store = Location.objects.create(organization=parent, name="North")
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    client = sign_in(root)
    request = RequestFactory().post(
        _role_url(store),
        {"username": root.username, "role": LocationGrant.Role.COORDINATOR},
        secure=True,
    )
    request.user = root
    request.session = client.session
    enroll(root)
    with pytest.raises(PermissionDenied):
        manage(request, parent.pk, store.pk)
    assert not store.grants.exists()


@pytest.mark.django_db(transaction=True)
def test_role_audit_migration_preserves_existing_events_and_guards_downgrade():
    previous = ("accounts", "0005_location_timezone")
    executor = MigrationExecutor(connection)
    executor.migrate([previous])
    try:
        accounts = executor.loader.project_state([previous]).apps
        organization = accounts.get_model("accounts", "Organization").objects.create(
            name="Synthetic"
        )
        store = accounts.get_model("accounts", "Location").objects.create(
            name="Synthetic North", organization=organization
        )
        user = accounts.get_model("accounts", "User")
        root = user.objects.create(username="synthetic-root")
        staff = user.objects.create(username="synthetic-staff")
        old_event = accounts.get_model("accounts", "LocationGrantEvent").objects.create(
            location=store, actor=root, subject=staff, action="revoked"
        )
    finally:
        restore = MigrationExecutor(connection)
        restore.migrate(restore.loader.graph.leaf_nodes())
    event = LocationGrantEvent.objects.get(pk=old_event.pk)
    assert (event.action, event.role, event.actor_id, event.subject_id, event.at) == (
        "revoked",
        LocationGrant.Role.AGENT,
        root.pk,
        staff.pk,
        old_event.at,
    )
    LocationGrantEvent.objects.create(
        location_id=store.pk,
        actor_id=root.pk,
        subject_id=staff.pk,
        action=LocationGrantEvent.Action.ASSIGNED,
        role=LocationGrant.Role.COORDINATOR,
    )
    try:
        with pytest.raises(IrreversibleError, match="administrative audit events"):
            MigrationExecutor(connection).migrate([previous])
    finally:
        restore = MigrationExecutor(connection)
        restore.migrate(restore.loader.graph.leaf_nodes())
    assert LocationGrantEvent.objects.count() == 2


@pytest.mark.django_db
def test_display_identity_is_scoped_previewable_and_reversible(organizations):
    parent, other = organizations
    store = Location.objects.create(organization=parent, name="Synthetic North")
    other_store = Location.objects.create(organization=other, name="Synthetic South")
    actor = User.objects.create_user(username="synthetic-agent")
    for location in (store, other_store):
        LocationGrant.objects.create(
            user=actor, location=location, role=LocationGrant.Role.COORDINATOR
        )
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    instance = reverse("instance-identity")
    scoped = reverse("organization-identity", args=[parent.pk])
    agent = sign_in(actor)
    for route in (instance, scoped):
        assert agent.get(route, secure=True).status_code == 404
        assert agent.post(route, {"action": "reset"}, secure=True).status_code == 404
        assert (
            sign_in(root, age=301).post(route, {"action": "reset"}, secure=True).status_code == 403
        )
    operator = sign_in(root)
    for title in ("x" * 81, "Synthetic\u202ealias", "Synthetic\nname"):
        assert (
            operator.post(
                instance, {"action": "save", "display_name": title}, secure=True
            ).status_code
            == 400
        )
    title = "Synthetic Public & Team"
    assert (
        operator.post(instance, {"action": "save", "display_name": title}, secure=True).status_code
        == 302
    )
    preview = operator.post(
        scoped, {"action": "preview", "display_name": "Synthetic Preview"}, secure=True
    )
    assert preview.status_code == 200 and "Synthetic Preview" in preview.text
    parent.refresh_from_db()
    assert not parent.display_name
    name = "Synthetic <Local>"
    assert (
        operator.post(scoped, {"action": "save", "display_name": name}, secure=True).status_code
        == 302
    )
    for route in (reverse("home"), reverse("sign-in")):
        response = Client().get(route, secure=True)
        assert (
            "Synthetic Public &amp; Team" in response.text
            and "Synthetic &lt;Local&gt;" not in response.text
        )
    manifest = agent.get(reverse("manifest"), secure=True)
    assert "no-store" in manifest.headers["Cache-Control"]
    data = json.loads(b"".join(manifest.streaming_content))
    assert data["name"] == data["short_name"] == title and data["id"] == "/"
    page = agent.get(reverse("location-queue", args=[store.pk]), secure=True)
    assert "Synthetic &lt;Local&gt;" in page.text and name not in page.text
    assert "Synthetic &lt;Local&gt;" in page.text.split("</title>", 1)[0]
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.LOCATION_ADMIN)
    inbox = agent.get(reverse("unassigned-follow-ups", args=[store.pk]), secure=True)
    assert (
        inbox.status_code == 200 and "Synthetic &lt;Local&gt;" in inbox.text.split("</title>", 1)[0]
    )
    page = agent.get(reverse("location-queue", args=[other_store.pk]), secure=True)
    assert "Synthetic Public &amp; Team" in page.text and "Synthetic &lt;Local&gt;" not in page.text
    assert operator.post(scoped, {"action": "reset"}, secure=True).status_code == 302
    assert operator.post(instance, {"action": "reset"}, secure=True).status_code == 302
    assert not InstanceIdentity.objects.get(pk=1).display_name
    parent.refresh_from_db()
    assert not parent.display_name and parent.name == "Fictional Stores A"


@pytest.mark.django_db
def test_identity_recovery_uses_the_current_reference_or_generic_fallback(organizations):
    parent, other = organizations
    InstanceIdentity.objects.create(display_name="Archived instance")
    parent.display_name = "Archived tenant"
    parent.save(update_fields=["display_name"])
    reference = {
        "organizations": list(
            Organization.objects.values(
                "id",
                "name",
                "hidden_visit_fields",
                "visit_retention_months",
                "agent_idle_minutes",
                "agent_absolute_minutes",
                "report_mode",
                "report_minutes",
                "report_revision",
            )
        ),
        "locations": [],
    }
    _reconcile_scopes(reference)
    parent.refresh_from_db()
    assert not parent.display_name and not InstanceIdentity.objects.get().display_name
    reference["instance_display_name"] = "Restored public title"
    for row in reference["organizations"]:
        row["report_revision"] += 1
        if row["id"] == parent.pk:
            row["display_name"] = "Restored tenant title"
    _reconcile_scopes(reference)
    parent.refresh_from_db()
    other.refresh_from_db()
    assert parent.display_name == "Restored tenant title"
    assert not other.display_name
    assert InstanceIdentity.objects.get().display_name == "Restored public title"
    reference["instance_display_name"] = "Invalid\u202etitle"
    with pytest.raises(RecoveryError):
        _reconcile_scopes(reference)


@pytest.mark.django_db(transaction=True)
def test_identity_migration_blocks_discarding_custom_names(organizations):
    # The fixture predates the later report policy migration.
    Organization.objects.update(report_mode=1)
    previous = ("accounts", "0016_exclusive_commercial_grant")
    executor = MigrationExecutor(connection)
    leaf_targets = executor.loader.graph.leaf_nodes()
    try:
        executor.migrate([previous])
        MigrationExecutor(connection).migrate(leaf_targets)
        parent, _ = organizations
        parent.refresh_from_db()
        assert not parent.display_name and parent.name == "Fictional Stores A"
        InstanceIdentity.objects.create(display_name="Synthetic")
        with pytest.raises(IrreversibleError, match="display names"):
            MigrationExecutor(connection).migrate([previous])
        assert InstanceIdentity.objects.get().display_name == "Synthetic"
    finally:
        MigrationExecutor(connection).migrate(leaf_targets)


@pytest.mark.django_db
def test_only_recent_mfa_platform_admin_can_set_scoped_palette(organizations):
    parent, other = organizations
    store = Location.objects.create(organization=parent, name="Synthetic North")
    elsewhere = Location.objects.create(organization=other, name="Synthetic South")
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    agent = User.objects.create_user(username="synthetic-agent")
    outside_agent = User.objects.create_user(username="synthetic-outside")
    LocationGrant.objects.create(user=agent, location=store, role=LocationGrant.Role.AGENT)
    LocationGrant.objects.create(
        user=outside_agent, location=elsewhere, role=LocationGrant.Role.AGENT
    )
    route = f"/organizations/{parent.pk}/appearance/"
    agent_client = sign_in(agent)
    assert agent_client.post(route, {"appearance_palette": "blue"}, secure=True).status_code == 404
    assert (
        sign_in(root, age=301).post(route, {"appearance_palette": "blue"}, secure=True).status_code
        == 403
    )
    operator = sign_in(root)
    assert operator.post(route, {"appearance_palette": "unknown"}, secure=True).status_code == 400
    assert operator.post(route, {"appearance_palette": "blue"}, secure=True).status_code == 302

    roles = operator.get(f"/organizations/{parent.pk}/stores/{store.pk}/roles/", secure=True)
    assert roles.status_code == 200
    assert b'data-default-palette="blue"' in roles.content

    first = agent_client.get(f"/queue/{store.pk}/", secure=True)
    second = sign_in(outside_agent).get(f"/queue/{elsewhere.pk}/", secure=True)
    assert b'data-default-palette="blue"' in first.content
    assert b'data-default-palette="green"' in second.content
    assert b'data-default-palette="green"' in Client().get("/", secure=True).content


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("language", "labels"),
    [
        ("en", ("Organization settings", "Operations", "Appearance", "Security", "Privacy")),
        (
            "es",
            (
                "Configuración de la organización",
                "Operativa",
                "Apariencia",
                "Seguridad",
                "Privacidad",
            ),
        ),
    ],
)
def test_organization_stores_precede_grouped_settings(organizations, settings, language, labels):
    parent, other = organizations
    stores = [
        Location.objects.create(organization=parent, name=f"Synthetic store {i:02d}")
        for i in range(34)
    ]
    Location.objects.create(organization=other, name="Outside organization")
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    client = sign_in(root)
    client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
    path = f"/organizations/{parent.pk}/"
    page = client.get(path, secure=True)
    assert page.status_code == 200
    assert page.headers["Content-Language"] == language
    content = page.content.decode()
    assert 'href="/organizations/"' in content
    assert 'href="#add-store"' in content
    assert 'href="#organization-settings"' in content
    add = content.index('id="add-store"')
    configuration = content.index('id="organization-settings"')
    assert all(content.index(store.name) < add for store in stores)
    assert add < configuration
    assert "Outside organization" not in content
    assert content.count("data-filter-name") == 34
    assert 'aria-controls="organization-stores"' in content
    assert all(label in content[configuration:] for label in labels)
    for route in (
        f"/catalogs/{parent.pk}/",
        f"{path}carriers/",
        f"{path}visit-fields/",
        f"{path}appearance/",
        f"{path}agent-mfa/",
        f"{path}agent-sessions/",
        f"{path}visit-retention/",
        f"{path}visit-exports/",
    ):
        link = f'href="{route}"'
        assert content[configuration:].count(link) == 1
        assert link not in content[:add]
    for store in stores:
        assert f'href="{_role_url(store)}"' in content
    invalid = client.post(path, {"name": "Invalid", "timezone_name": "Invalid"}, secure=True)
    assert invalid.status_code == 400
    assert 'role="alert"><a href="#add-store">' in invalid.content.decode()
    assert not Location.objects.filter(organization=parent, name="Invalid").exists()


@pytest.mark.django_db
def test_existing_store_roles_and_assignments_precede_role_form(organizations):
    parent, other = organizations
    store = Location.objects.create(organization=parent, name="Synthetic North")
    elsewhere = Location.objects.create(organization=other, name="Synthetic South")
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    coordinator = User.objects.create_user(username="synthetic-coordinator")
    agent = User.objects.create_user(username="synthetic-commercial")
    outsider = User.objects.create_user(username="synthetic-outsider")
    grant = LocationGrant.objects.create(
        user=coordinator, location=store, role=LocationGrant.Role.COORDINATOR
    )
    agent_grant = LocationGrant.objects.create(
        user=agent, location=store, role=LocationGrant.Role.AGENT
    )
    LocationGrant.objects.create(user=outsider, location=elsewhere, role=LocationGrant.Role.AGENT)
    client = sign_in(root)
    path = _role_url(store)
    page = client.get(path, secure=True)
    assert page.status_code == 200
    content = page.text
    form = content.index('id="assign-role"')
    assert content.index(coordinator.username) < form
    assert content.index(agent.username) < form
    assert outsider.username not in content
    assert f'href="/organizations/{parent.pk}/"' in content
    assert 'href="#assign-role"' in content
    assert f'action="{path}{grant.pk}/revoke/"' in content
    assert f'<span id="agent-{agent_grant.pk}" data-filter-name>{agent.username}</span>' in content
    assert "data-list-filter" not in content
    LocationGrant.objects.create(
        user=coordinator, location=store, role=LocationGrant.Role.LOCATION_ADMIN
    )
    LocationGrant.objects.create(
        user=outsider, location=elsewhere, role=LocationGrant.Role.COORDINATOR
    )
    scoped = client.get(path, secure=True).text
    assert 'aria-controls="administrative-roles"' in scoped
    assert scoped.count("data-filter-name") == 3
    assert outsider.username not in scoped
    assert f'aria-labelledby="reassign-{agent_grant.pk} agent-{agent_grant.pk}"' in content
    assert (
        f'href="/organizations/{parent.pk}/stores/{store.pk}/agents/{agent_grant.pk}/move/"'
        in content
    )
    invalid = client.post(path, {"username": "", "role": ""}, secure=True)
    assert invalid.status_code == 400
    assert 'role="alert"><a href="#assign-role">' in invalid.text
    assert invalid.context["form"].errors
    assert store.grants.count() == 3
    assert not LocationGrantEvent.objects.exists()
