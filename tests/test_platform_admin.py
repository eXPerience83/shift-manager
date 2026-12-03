"""Verify catalog administration, activation and the immutable ticket label."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from cryptography.fernet import Fernet
from django.core.exceptions import PermissionDenied
from django.db import close_old_connections, connection, connections
from django.test import Client, RequestFactory

from shift_manager.accounts.factors import enroll
from shift_manager.accounts.models import Location, LocationGrant, Organization, User
from shift_manager.accounts.sessions import VERIFIED, session_time
from shift_manager.queue.catalog import catalog
from shift_manager.queue.models import QueueEntry, ServiceCategory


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
    assert client.post(f"{url}{category.pk}/", {"name": "Repairs"}, secure=True).status_code == 302
    category.refresh_from_db()
    assert not category.active
    assert client.get(f"/queue/{store.pk}/", secure=True).status_code == 403


@pytest.mark.django_db
def test_active_categories_are_shared_and_old_tickets_keep_id_and_label(organizations):
    parent, other = organizations
    stores = [
        Location.objects.create(organization=parent, name=name) for name in ("North", "South")
    ]
    category = ServiceCategory.objects.create(organization=parent, name="Repairs")
    outside = ServiceCategory.objects.create(organization=other, name="Other")
    agent = User.objects.create_user(username="synthetic-agent")
    for store in stores:
        LocationGrant.objects.create(user=agent, location=store, role=LocationGrant.Role.AGENT)
    agent_client = sign_in(agent)
    for store in stores:
        url = f"/queue/{store.pk}/"
        assert b"Repairs" in agent_client.get(url, secure=True).content
        assert b"Other" not in agent_client.get(url, secure=True).content
        assert (
            agent_client.post(
                url, {"action": "enqueue", "category": outside.pk}, secure=True
            ).status_code
            == 400
        )
        assert (
            agent_client.post(
                url, {"action": "enqueue", "category": category.pk}, secure=True
            ).status_code
            == 302
        )

    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    root_client = sign_in(root)
    url = f"/catalogs/{parent.pk}/{category.pk}/"
    assert root_client.post(url, {"name": "Maintenance"}, secure=True).status_code == 302
    queue = f"/queue/{stores[0].pk}/"
    page = agent_client.get(queue, secure=True).content
    assert b"Repairs" in page and b"Maintenance" not in page
    assert (
        agent_client.post(
            queue, {"action": "enqueue", "category": category.pk}, secure=True
        ).status_code
        == 400
    )
    assert agent_client.post(queue, {"action": "enqueue"}, secure=True).status_code == 302
    assert (
        root_client.post(url, {"name": "Maintenance", "active": "on"}, secure=True).status_code
        == 302
    )
    assert (
        agent_client.post(
            queue, {"action": "enqueue", "category": category.pk}, secure=True
        ).status_code
        == 302
    )
    assert list(
        QueueEntry.objects.order_by("pk").values_list("service_category_id", "category_label")
    ) == [
        (category.pk, "Repairs"),
        (category.pk, "Repairs"),
        (None, ""),
        (category.pk, "Maintenance"),
    ]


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


@pytest.mark.django_db(transaction=True)
def test_postgresql_serializes_duplicate_store_requests(organizations):
    assert connection.vendor == "postgresql"
    org, _ = organizations
    admins = [
        sign_in(User.objects.create_user(username=f"synthetic-root-{i}", is_superuser=True))
        for i in range(2)
    ]
    ready = Barrier(2, timeout=10)
    path = f"/organizations/{org.pk}/"

    def create(client):
        close_old_connections()
        try:
            ready.wait()
            return client.post(
                path, {"name": "North", "timezone_name": "UTC"}, secure=True
            ).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(create, admins)) == [302, 400]
    assert Location.objects.filter(organization=org, name="North").count() == 1
