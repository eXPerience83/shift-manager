"""Browser-facing queue endpoints protect scoped data and mutations."""

import pytest
from cryptography.fernet import Fernet
from django.test import Client

from shift_manager.accounts.factors import enroll
from shift_manager.accounts.models import Location, LocationGrant, Organization, User
from shift_manager.accounts.sessions import VERIFIED, session_time
from shift_manager.queue.models import Interaction, QueueEntry


@pytest.fixture
def signed_agent(settings):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    actor = User.objects.create_user(username="synthetic-agent")
    enroll(actor)
    client = Client()
    client.force_login(actor)
    session = client.session
    now = session_time()
    session[VERIFIED] = {
        "start": now,
        "seen": now,
        "generation": str(actor.factor.generation),
    }
    session.save()
    return client, actor


@pytest.mark.django_db
def test_queue_reads_and_transitions_are_guarded(signed_agent):
    client, actor = signed_agent
    first = Organization.objects.create(name="Fictional Stores A")
    second = Organization.objects.create(name="Fictional Stores B")
    store = Location.objects.create(organization=first, name="Synthetic North")
    other = Location.objects.create(organization=second, name="Synthetic South")
    grant = LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    path = f"/queue/{store.pk}/"
    remote = f"/queue/{other.pk}/"

    assert Client().get(path, secure=True).status_code == 302
    response = client.get("/queue/", secure=True)
    assert b"Synthetic North" in response.content
    assert b"Synthetic South" not in response.content
    assert "no-store" in response.headers["Cache-Control"]
    assert client.get(remote, secure=True).status_code == 403
    assert client.post(remote, {"action": "enqueue"}, secure=True).status_code == 403

    assert client.post(path, {"action": "enqueue"}, secure=True).status_code == 302
    assert b"Waiting" in client.get(path, secure=True).content
    assert client.post(path, {"action": "start"}, secure=True).status_code == 302
    page = client.get(path, secure=True)
    assert b"In service" in page.content
    ticket = store.queueentry_set.get()
    assert (
        client.post(path, {"action": "finish", "entry": ticket.pk}, secure=True).status_code == 302
    )
    assert b"No active tickets" in client.get(path, secure=True).content

    grant.delete()
    assert client.get(path, secure=True).status_code == 403
    assert client.post(path, {"action": "enqueue"}, secure=True).status_code == 403


@pytest.mark.django_db
def test_queue_mutation_rejects_missing_csrf_token(signed_agent):
    client, actor = signed_agent
    store = Location.objects.create(
        organization=Organization.objects.create(name="Fictional Stores"),
        name="Synthetic North",
    )
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    client.handler.enforce_csrf_checks = True
    path = f"/queue/{store.pk}/"
    assert client.get(path, secure=True).status_code == 200
    assert client.post(path, {"action": "enqueue"}, secure=True).status_code == 403
    assert not store.queueentry_set.exists()


@pytest.mark.django_db
def test_active_visits_remain_visible_beyond_queue_page(signed_agent):
    client, actor = signed_agent
    store = Location.objects.create(
        organization=Organization.objects.create(name="Fictional Stores"),
        name="Synthetic North",
    )
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    QueueEntry.objects.bulk_create(
        QueueEntry(location=store, number=number, created_by=actor) for number in range(1, 53)
    )
    owned = QueueEntry.objects.get(location=store, number=52)
    Interaction.objects.create(entry=owned, agent=actor)
    page = client.get(f"/queue/{store.pk}/", secure=True)
    assert page.status_code == 200
    assert b"Complete ticket 52" in page.content
    assert [ticket.number for ticket in page.context["page"]] == list(range(1, 51))
    assert not page.context["can_manage_staff"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "command",
    [
        pytest.param({"action": "enqueue", "category": "invalid"}, id="invalid-form"),
        pytest.param({"action": "finish"}, id="invalid-command"),
    ],
)
def test_queue_validation_error_is_translated(signed_agent, command):
    client, actor = signed_agent
    store = Location.objects.create(
        organization=Organization.objects.create(name="Fictional Stores"),
        name="Synthetic North",
    )
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)

    response = client.post(
        f"/queue/{store.pk}/",
        command,
        secure=True,
        headers={"Accept-Language": "es"},
    )

    assert response.status_code == 400
    assert response.headers["Content-Language"] == "es"
    assert "Comprueba el turno y la categoría y vuelve a intentarlo." in response.text
    assert not store.queueentry_set.exists()
