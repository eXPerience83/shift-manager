"""Verify catalog administration, activation and the immutable ticket label."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from cryptography.fernet import Fernet
from django.core.exceptions import PermissionDenied
from django.db import OperationalError, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, RequestFactory

from shift_manager.accounts.factors import enroll
from shift_manager.accounts.models import Factor, Location, LocationGrant, Organization, User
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


@pytest.mark.django_db(transaction=True)
def test_catalog_postgresql_lock_excludes_concurrent_enrollment(organizations):
    assert connection.vendor == "postgresql"
    org, _ = organizations
    actor = User.objects.create_user(username="synthetic-superadmin", is_superuser=True)
    client = sign_in(actor)
    original = Factor.objects.get(user=actor).generation
    request = RequestFactory().post("/", {"name": "<b>Synthetic</b>", "active": "on"}, secure=True)
    request.user, request.session = actor, client.session

    def replace_factor_while_catalog_transaction_is_open():
        try:
            with pytest.raises(OperationalError) as failure, transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("SET LOCAL lock_timeout = '300ms'")
                enroll(actor)
            assert failure.value.__cause__.sqlstate == "55P03"
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool, transaction.atomic():
        assert catalog(request, org.pk).status_code == 302
        pool.submit(replace_factor_while_catalog_transaction_is_open).result(timeout=8)

    assert Factor.objects.get(user=actor).generation == original
    page = client.get(f"/catalogs/{org.pk}/", secure=True)
    assert b"&lt;b&gt;Synthetic&lt;/b&gt;" in page.content
    assert b"<b>Synthetic</b>" not in page.content
    enroll(actor)
    assert Factor.objects.get(user=actor).generation != original
    assert ServiceCategory.objects.filter(organization=org, name="<b>Synthetic</b>").exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("change", ["custom", "rename", "disable", "historical_label"])
def test_category_downgrade_refuses_loss_and_rolls_back(organizations, change):
    org, _ = organizations
    store = Location.objects.create(organization=org, name="Synthetic Store")
    actor = User.objects.create_user(username="synthetic-agent")
    general = ServiceCategory.objects.create(
        organization=org, name="General enquiry", legacy_code="general"
    )
    collection = ServiceCategory.objects.create(
        organization=org, name="Collection", legacy_code="collection"
    )
    QueueEntry.objects.create(
        location=store,
        created_by=actor,
        number=1,
        category_label=general.name,
        service_category=general,
    )
    changed_ticket = QueueEntry.objects.create(
        location=store,
        created_by=actor,
        number=2,
        category_label=collection.name,
        service_category=collection,
    )
    if change == "custom":
        ServiceCategory.objects.create(organization=org, name="New category")
    elif change == "rename":
        collection.name = "Renamed"
        collection.save(update_fields=["name"])
    elif change == "disable":
        collection.active = False
        collection.save(update_fields=["active"])
    else:
        changed_ticket.category_label = "Historical wording"
        changed_ticket.save(update_fields=["category_label"])
    events = QueueEntry.objects.order_by("pk")
    categories = ServiceCategory.objects.order_by("pk")
    before = list(events.values()), list(categories.values())
    with pytest.raises(RuntimeError, match="Restore a pre-migration backup"):
        MigrationExecutor(connection).migrate([("queue", "0003_successive_interactions")])
    assert (list(events.values()), list(categories.values())) == before
    assert ("queue", "0004_organization_categories") in MigrationExecutor(
        connection
    ).loader.applied_migrations
