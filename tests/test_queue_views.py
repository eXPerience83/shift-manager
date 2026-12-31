"""Browser-facing queue endpoints protect scoped data and mutations."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from django.core import signing
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from queue_support import creation_command, enqueue_synthetic, queue_reason, start_synthetic

from shift_manager.accounts.factors import enroll
from shift_manager.accounts.models import Location, LocationGrant, Organization, User
from shift_manager.accounts.sessions import IDLE_SECONDS, VERIFIED, session_time
from shift_manager.queue.models import (
    Interaction,
    QueueEntry,
    QueueEvent,
    ServiceCategory,
    VisitDetails,
)
from shift_manager.queue.service import change_queue_disposition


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
    landing = client.get("/", secure=True)
    assert landing.status_code == 302
    assert landing.url == path
    queue = client.get(path, secure=True)
    assert queue.context["shell_agent"]
    assert queue.context["shell_store"] == store
    for route in ("my-follow-up-agenda", "my-visits", "daily-report"):
        forbidden = client.get(reverse(route, args=[other.pk]), secure=True)
        assert forbidden.status_code == 403

    assert client.get(remote, secure=True).status_code == 403
    assert client.post(remote, {"action": "enqueue"}, secure=True).status_code == 403

    assert (
        client.post(
            path, creation_command(client, path, queue_reason(store.pk)), secure=True
        ).status_code
        == 302
    )
    assert b"Waiting" in client.get(path, secure=True).content
    assert client.post(path, {"action": "start"}, secure=True).status_code == 302
    page = client.get(path, secure=True)
    assert b"In service" in page.content
    ticket = store.queueentry_set.get()
    legacy = client.post(path, {"action": "finish", "entry": ticket.pk}, secure=True)
    assert legacy.status_code == 302
    assert ticket.interactions.get().ended_at is None
    assert b'value="finish"' not in page.content
    category = ServiceCategory.objects.create(
        organization=store.organization, name="Synthetic reason"
    )
    revision = client.get(legacy.url, secure=True).context["revision"]
    assert (
        client.post(
            legacy.url, {"category": category.pk, "revision": revision}, secure=True
        ).status_code
        == 302
    )
    assert b"No active tickets" in client.get(path, secure=True).content

    grant.delete()
    assert client.get(path, secure=True).status_code == 403
    assert client.post(path, {"action": "enqueue"}, secure=True).status_code == 403


@pytest.mark.django_db
@pytest.mark.parametrize("action", ["fifo", "manual", "immediate"])
def test_claim_opens_existing_private_details_without_requiring_data(signed_agent, action):
    client, actor = signed_agent
    store = Location.objects.create(
        organization=Organization.objects.create(name="Fictional Stores"), name="Synthetic North"
    )
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    path = reverse("location-queue", args=[store.pk])
    reason = ServiceCategory.objects.create(
        organization=store.organization, name="Synthetic reason"
    )
    command = {"action": "immediate" if action == "immediate" else "start"}
    if action == "immediate":
        command = creation_command(client, path, reason.pk, action="immediate")
    if action != "immediate":
        first = enqueue_synthetic(actor, store.pk, category=str(reason.pk))
        if action == "manual":
            selected = enqueue_synthetic(actor, store.pk, category=str(reason.pk))
            command["entry"] = selected.pk
        else:
            selected = first

    response = client.post(path, command, secure=True)
    interaction = Interaction.objects.get(agent=actor, ended_at__isnull=True)
    if action != "immediate":
        assert interaction.entry_id == selected.pk
    detail_path = reverse(
        "close-visit-details", args=[store.pk, interaction.entry_id, interaction.pk]
    )
    assert response.status_code == 302 and response["Location"] == detail_path
    page = client.get(detail_path, secure=True)
    assert page.status_code == 200 and "no-store" in page.headers["Cache-Control"]
    assert b"data-visit-form" in page.content
    assert b"Back to queue" in page.content
    assert not VisitDetails.objects.exists()
    assert client.get(path, secure=True).status_code == 200
    interaction.refresh_from_db()
    assert interaction.ended_at is None
    if action == "manual":
        assert client.post(path, command, secure=True).status_code == 409
        assert Interaction.objects.filter(agent=actor).count() == 1
    assert page.context["form"]["category"].value() == reason.pk
    revision = page.context["revision"]
    assert client.post(detail_path, {"revision": revision}, secure=True).status_code == 400
    assert (
        client.post(
            detail_path, {"category": reason.pk, "revision": revision}, secure=True
        ).status_code
        == 302
    )
    interaction.refresh_from_db()
    assert interaction.ended_at is not None
    assert not VisitDetails.objects.exists()


@pytest.mark.django_db
def test_unavailable_details_still_provide_return_to_queue(signed_agent, monkeypatch):
    client, actor = signed_agent
    store = Location.objects.create(
        organization=Organization.objects.create(name="Fictional Stores"), name="Synthetic North"
    )
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    path = reverse("location-queue", args=[store.pk])
    started = client.post(
        path,
        creation_command(client, path, queue_reason(store.pk), action="immediate"),
        secure=True,
    )
    monkeypatch.setattr("shift_manager.queue.details.privacy_journal.current", lambda: False)
    response = client.get(started["Location"], secure=True)
    assert response.status_code == 503
    assert b"Back to queue" in response.content
    assert b"data-visit-form" not in response.content
    active = Interaction.objects.get(agent=actor)
    assert active.ended_at is None
    assert (
        client.post(
            path,
            {"action": "finish", "entry": active.entry_id, "interaction": active.pk},
            secure=True,
        ).status_code
        == 302
    )
    rejected = client.post(started["Location"], {"category": 1}, secure=True)
    assert rejected.status_code == 503
    active.refresh_from_db()
    assert active.ended_at is None


@pytest.mark.django_db
def test_one_waiting_ticket_form_requires_an_explicit_category(signed_agent):
    client, actor = signed_agent
    parent = Organization.objects.create(name="Fictional Stores")
    store = Location.objects.create(organization=parent, name="Synthetic North")
    grant = LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    path = f"/queue/{store.pk}/"
    assert b'data-queue-focus="enqueue"' not in client.get(path, secure=True).content

    category = ServiceCategory.objects.create(organization=parent, name="Repairs")
    page = client.get(path, secure=True)
    assert page.content.count(b'name="action" value="enqueue"') == 1
    assert b'name="category" data-queue-focus="category" required' in page.content
    assert b'data-queue-focus="quick-enqueue"' not in page.content
    assert client.post(path, creation_command(client, path, ""), secure=True).status_code == 400
    assert not store.queueentry_set.exists()
    assert (
        client.post(path, creation_command(client, path, category.pk), secure=True).status_code
        == 302
    )
    ticket = store.queueentry_set.get()
    assert ticket.service_category == category
    assert not VisitDetails.objects.exists()

    spanish = client.get(path, secure=True, headers={"Accept-Language": "es"})
    assert "Crear turno" in spanish.text
    category.active = False
    category.save(update_fields=["active"])
    assert b'data-queue-focus="enqueue"' not in client.get(path, secure=True).content
    grant.role = LocationGrant.Role.COORDINATOR
    grant.save(update_fields=["role"])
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
    assert b"Resume ticket 52" in page.content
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


@pytest.mark.django_db
def test_snapshot_is_read_only_scoped_and_does_not_extend_idle_session(signed_agent, monkeypatch):
    client, actor = signed_agent
    owner = Organization.objects.create(name="Fictional Stores")
    store = Location.objects.create(organization=owner, name="Synthetic North")
    other = Location.objects.create(organization=owner, name="Synthetic South")
    grant = LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    path = f"/queue/{store.pk}/snapshot/"
    seen = client.session[VERIFIED]["seen"]
    now = seen + IDLE_SECONDS - 1
    monkeypatch.setattr("shift_manager.accounts.sessions.session_time", lambda: now)

    assert Client().get(path, secure=True).status_code == 302
    assert client.get(f"/queue/{other.pk}/snapshot/", secure=True).status_code == 403
    response = client.get(path, secure=True)
    assert response.status_code == 200
    assert "no-store" in response.headers["Cache-Control"]
    # Older shells reload when the snapshot contract version changes.
    assert f'data-queue-snapshot="{actor.pk}:10"' in response.text
    assert 'data-shell-agent="yes"' in response.text
    assert 'data-shell-agenda="yes"' in response.text
    assert 'data-shell-pending="yes"' in response.text
    assert client.session[VERIFIED]["seen"] == seen
    assert client.post(path, {"action": "enqueue"}, secure=True).status_code == 405
    assert not store.queueentry_set.exists()
    grant.role = LocationGrant.Role.COORDINATOR
    grant.save(update_fields=["role"])
    changed_role = client.get(path, secure=True)
    assert changed_role.status_code == 200
    assert 'data-shell-agent="no"' in changed_role.text
    assert b"Serve walk-in" not in changed_role.content
    grant.delete()
    assert client.get(path, secure=True).status_code == 403
    grant.save()
    now += 1
    assert client.get(path, secure=True).status_code == 302


@pytest.mark.django_db
def test_snapshot_tracks_navigation_visibility_when_field_policy_changes(signed_agent):
    client, actor = signed_agent
    organization = Organization.objects.create(name="Synthetic policy store")
    store = Location.objects.create(organization=organization, name="Synthetic policy location")
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    path = f"/queue/{store.pk}/snapshot/"

    def visible_links():
        response = client.get(path, secure=True)
        assert response.status_code == 200
        agenda = 'data-shell-agenda="yes"' in response.text
        pending = 'data-shell-pending="yes"' in response.text
        assert ('data-queue-focus="personal-agenda"' in response.text) == agenda
        assert ('data-queue-focus="pending"' in response.text) == pending
        return agenda, pending

    assert visible_links() == (True, True)
    organization.hidden_visit_fields = ["next_contact"]
    organization.save(update_fields=["hidden_visit_fields"])
    assert visible_links() == (False, True)
    organization.hidden_visit_fields = ["follow_up"]
    organization.save(update_fields=["hidden_visit_fields"])
    assert visible_links() == (False, False)
    organization.hidden_visit_fields = []
    organization.save(update_fields=["hidden_visit_fields"])
    assert visible_links() == (True, True)


@pytest.mark.django_db
def test_snapshot_state_tracks_scope_and_menu_grant_changes(signed_agent):
    client, actor = signed_agent
    organization = Organization.objects.create(name="Synthetic scope organization")
    store = Location.objects.create(organization=organization, name="Synthetic active store")
    other = Location.objects.create(organization=organization, name="Synthetic other store")
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    path = f"/queue/{store.pk}/snapshot/"

    def current_state():
        response = client.get(path, secure=True)
        assert response.status_code == 200
        return (
            response.text.split('data-shell-state="', 1)[1].split('"', 1)[0],
            response.context["shell_choose_scope"],
            response.context["shell_team_link"],
        )

    original = current_state()
    assert current_state() == original

    other_grant = LocationGrant.objects.create(
        user=actor, location=other, role=LocationGrant.Role.COORDINATOR
    )
    scoped = current_state()
    assert scoped[0] != original[0]
    assert scoped[1]
    assert not scoped[2]
    other_grant.delete()
    assert current_state() == original

    menu_grant = LocationGrant.objects.create(
        user=actor, location=store, role=LocationGrant.Role.LOCATION_ADMIN
    )
    menu = current_state()
    assert menu[0] != original[0]
    assert menu[1]
    assert menu[2]
    menu_grant.delete()
    assert current_state() == original


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("hour", "offset"),
    [(0, "+02:00"), (1, "+01:00")],
)
def test_queue_metrics_across_pages_and_repeated_local_hour(
    signed_agent, monkeypatch, hour, offset
):
    client, actor = signed_agent
    org = Organization.objects.create(name="Fictional Stores")
    store = Location.objects.create(
        organization=org, name="Synthetic North", timezone_name="Europe/Madrid"
    )
    other = Location.objects.create(organization=org, name="Synthetic South")
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    captured = datetime(2026, 10, 25, hour, 15, tzinfo=UTC)
    arrival = captured - timedelta(minutes=10)
    monkeypatch.setattr("shift_manager.queue.views.timezone", SimpleNamespace(now=lambda: captured))
    QueueEntry.objects.bulk_create(
        QueueEntry(location=store, number=number, created_by=actor, arrived_at=arrival)
        for number in range(1, 55)
    )
    QueueEntry.objects.create(location=other, number=1, created_by=actor, arrived_at=arrival)
    entries = {entry.number: entry for entry in store.queueentry_set.filter(number__gte=53)}
    Interaction.objects.create(
        entry=entries[53], agent=actor, started_at=arrival + timedelta(minutes=3)
    )
    Interaction.objects.create(
        entry=entries[54], agent=actor, started_at=arrival, ended_at=captured
    )

    full = client.get(f"/queue/{store.pk}/", secure=True)
    fragment = client.get(f"/queue/{store.pk}/snapshot/?page=2", secure=True)
    for response in (full, fragment):
        assert response.status_code == 200
        assert response.context["counts"] == {"waiting": 52, "serving": 1}
        assert f'datetime="2026-10-25T02:15:00{offset}"' in response.text
        assert "Wait: 10 minutes" in response.text
        assert "Wait: 3 minutes" in response.text
        assert "Resume ticket 53" in response.text
    assert [ticket.number for ticket in fragment.context["page"]] == [51, 52]


@pytest.mark.django_db
def test_local_day_excludes_waiting_and_absent_before_cleanup(signed_agent, monkeypatch):
    client, actor = signed_agent
    store = Location.objects.create(
        organization=Organization.objects.create(name="Synthetic"),
        name="North",
        timezone_name="Europe/Madrid",
    )
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    now = datetime(2026, 12, 31, 23, tzinfo=UTC)
    monkeypatch.setattr("shift_manager.queue.views.timezone", SimpleNamespace(now=lambda: now))
    for number, state in enumerate(["", QueueEntry.InactiveReason.ABSENT, ""], 1):
        QueueEntry.objects.create(
            location=store,
            created_by=actor,
            number=number,
            inactive_reason=state,
            arrived_at=now if number == 3 else now - timedelta(seconds=1),
        )
    for route in ("location-queue", "queue-snapshot"):
        path = reverse(route, args=[store.pk])
        response = client.get(path, secure=True)
        assert response.context["counts"] == {"waiting": 1, "serving": 0}
        assert [row.number for row in response.context["page"]] == [3]
        absent = client.get(path, {"view": "absent", "lifecycle": "1"}, secure=True)
        assert not list(absent.context["page"])
    assert not QueueEntry.objects.filter(inactive_reason=QueueEntry.InactiveReason.EXPIRED).exists()


@pytest.mark.django_db
def test_absent_board_and_snapshot_keep_active_counts_and_hide_cancellations(signed_agent):
    client, actor = signed_agent
    store = Location.objects.create(
        organization=Organization.objects.create(name="Fictional Stores"), name="Synthetic North"
    )
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    path = f"/queue/{store.pk}/"
    first, second = [
        QueueEntry.objects.create(location=store, number=number, created_by=actor)
        for number in (1, 2)
    ]
    legacy = client.get(f"{path}snapshot/", secure=True)
    assert 'value="start"' in legacy.text
    for value in ("absent", "cancel", "restore"):
        assert f'value="{value}"' not in legacy.text
    updated = client.get(f"{path}snapshot/?lifecycle=1", secure=True)
    assert 'value="cancel"' in updated.text
    assert (
        client.post(path, {"action": "absent", "entry": first.pk}, secure=True).status_code == 302
    )
    assert (
        client.post(path, {"action": "cancel", "entry": second.pk}, secure=True).status_code == 302
    )
    snapshot = client.get(
        f"{path}snapshot/?lifecycle=1&view=absent", secure=True, headers={"Accept-Language": "es"}
    )
    assert snapshot.context["counts"] == {"waiting": 0, "serving": 0}
    assert [entry.number for entry in snapshot.context["page"]] == [1]
    assert "Recuperar turno 1" in snapshot.text
    assert "turno 2" not in snapshot.text.lower()
    restored = client.post(
        f"{path}?view=absent", {"action": "restore", "entry": first.pk}, secure=True
    )
    assert restored.status_code == 302
    assert restored["Location"] == f"{path}?view=absent"
    assert client.get(path, secure=True).context["counts"] == {"waiting": 1, "serving": 0}


@pytest.mark.django_db
def test_transferred_visit_moves_to_recipient_snapshot_without_duplicate_counts(signed_agent):
    client, sender = signed_agent
    store = Location.objects.create(
        organization=Organization.objects.create(name="Fictional Stores"), name="Synthetic North"
    )
    LocationGrant.objects.create(user=sender, location=store, role=LocationGrant.Role.AGENT)
    recipient = User.objects.create_user(username="eligible-agent")
    recipient.set_password("Synthetic-sign-in-only-for-transfer-tests")
    recipient.save(update_fields=["password"])
    enroll(recipient)
    observer = User.objects.create_user(username="read-only-coordinator")
    LocationGrant.objects.create(user=recipient, location=store, role=LocationGrant.Role.AGENT)
    LocationGrant.objects.create(user=observer, location=store, role=LocationGrant.Role.COORDINATOR)
    path = f"/queue/{store.pk}/"
    selected = QueueEntry.objects.create(location=store, number=1, created_by=sender)
    QueueEntry.objects.create(location=store, number=2, created_by=sender)
    first = Interaction.objects.create(entry=selected, agent=sender)

    legacy = client.get(f"{path}snapshot/?lifecycle=1", secure=True)
    updated = client.get(f"{path}snapshot/?lifecycle=1&transfer=1", secure=True)
    assert 'value="transfer"' not in legacy.text
    resume = reverse("close-visit-details", args=[store.pk, selected.pk, first.pk])
    assert f'href="{resume}"' in legacy.text
    assert 'value="transfer"' in updated.text
    assert "eligible-agent" in updated.text
    assert "read-only-coordinator" not in updated.text
    assert (
        client.post(path, {"action": "transfer", "entry": selected.pk}, secure=True).status_code
        == 400
    )
    assert (
        client.post(
            path,
            {
                "action": "transfer",
                "entry": selected.pk,
                "interaction": first.pk,
                "recipient": recipient.pk,
            },
            secure=True,
        ).status_code
        == 302
    )

    snapshot = client.get(f"{path}snapshot/?lifecycle=1&transfer=1", secure=True)
    assert not list(snapshot.context["own"])
    assert snapshot.context["counts"] == {"waiting": 1, "serving": 1}
    assert [ticket.number for ticket in snapshot.context["page"]] == [1, 2]
    assert snapshot.context["page"][0].first_service_at == first.started_at
    assert (
        client.post(path, {"action": "finish", "entry": selected.pk}, secure=True).status_code
        == 409
    )


@pytest.mark.django_db
def test_queue_diagnostics_require_the_synthetic_flag_and_store_access(signed_agent, settings):
    client, actor = signed_agent
    parent = Organization.objects.create(name="Fictional Stores")
    store = Location.objects.create(organization=parent, name="Synthetic North")
    other = Location.objects.create(organization=parent, name="Synthetic South")
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    path = f"/queue/{store.pk}/"

    settings.QUEUE_DIAGNOSTICS = False
    assert b"data-queue-diagnostics" not in client.get(path, secure=True).content

    settings.QUEUE_DIAGNOSTICS = True
    assert b"data-queue-diagnostics" in client.get(path, secure=True).content
    assert b"data-queue-diagnostics" not in client.get(f"{path}snapshot/", secure=True).content
    assert client.get(f"/queue/{other.pk}/", secure=True).status_code == 403


@pytest.mark.django_db
def test_queue_shortcuts_and_long_wait_marker_follow_the_viewers_scope(signed_agent):
    client, actor = signed_agent
    organization = Organization.objects.create(name="Fictional Stores")
    store = Location.objects.create(organization=organization, name="Synthetic North")
    grant = LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    now = timezone.now()
    QueueEntry.objects.create(
        location=store, number=1, created_by=actor, arrived_at=now - timedelta(minutes=15)
    )
    QueueEntry.objects.create(
        location=store, number=2, created_by=actor, arrived_at=now - timedelta(minutes=14)
    )
    path = f"/queue/{store.pk}/"
    result = client.get(path, secure=True, HTTP_ACCEPT_LANGUAGE="es")
    assert result.content.count(b"Espera prolongada:") == 2  # Next ticket and board.
    assert b"Seguimientos pendientes" in result.content
    assert b'href="/queue/%d/visits/?pending=1"' % store.pk in result.content

    organization.hidden_visit_fields = ["follow_up"]
    organization.save(update_fields=["hidden_visit_fields"])
    snapshot = client.get(f"{path}snapshot/", secure=True)
    assert b"Pending follow-ups" not in snapshot.content
    assert b"Follow-ups pending:" not in snapshot.content

    grant.role = LocationGrant.Role.COORDINATOR
    grant.save(update_fields=["role"])
    snapshot = client.get(f"{path}snapshot/", secure=True)
    assert b"Follow-ups pending:" not in snapshot.content
    report_url = reverse("daily-report", args=[store.pk])
    queue = client.get(path, secure=True)
    assert any(link["href"] == report_url for link in queue.context["shell_links"])


@pytest.mark.django_db
@pytest.mark.parametrize("busy", [False, True])
def test_category_visibility_applies_to_every_queue_region_and_preserves_history(
    signed_agent, busy
):
    client, actor = signed_agent
    organization = Organization.objects.create(name="Fictional Stores")
    store = Location.objects.create(organization=organization, name="Synthetic North")
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    labels = ("Previous active label", "Previous waiting label", "Previous absent label")
    tickets = []
    for label in labels:
        category = ServiceCategory.objects.create(organization=organization, name=label)
        tickets.append(enqueue_synthetic(actor, store.pk, category=str(category.pk)))
        category.name = f"New {category.pk}"
        category.save(update_fields=["name"])
    active, _, absent = tickets
    if busy:
        start_synthetic(actor, store.pk, entry_id=active.pk)
    change_queue_disposition(actor, store.pk, entry_id=absent.pk, action="absent")
    path = f"/queue/{store.pk}/"

    def check_queue(*, visible):
        for suffix in ("", "snapshot/?lifecycle=1"):
            separator = "&" if "?" in suffix else "?"
            page = client.get(path + suffix, secure=True)
            assert page.status_code == 200
            # First ticket appears on the board and in the FIFO summary when free,
            # or only in the own-visit card when busy.
            assert page.content.count(labels[0].encode()) == (1 if busy else 2) * visible
            assert page.content.count(labels[1].encode()) == int(visible)
            assert (b'data-queue-focus="start-next"' in page.content) is not busy
            assert b'name="category"' in page.content
            absent_page = client.get(path + suffix + separator + "view=absent", secure=True)
            assert absent_page.status_code == 200
            assert absent_page.content.count(labels[2].encode()) == int(visible)

    check_queue(visible=True)
    organization.hidden_visit_fields = ["category"]
    organization.save(update_fields=["hidden_visit_fields"])
    check_queue(visible=False)

    for ticket, label in zip(tickets, labels, strict=True):
        category_id = ticket.service_category_id
        ticket.refresh_from_db()
        assert ticket.service_category_id == category_id
        assert ticket.category_label == label

    organization.hidden_visit_fields = []
    organization.save(update_fields=["hidden_visit_fields"])
    check_queue(visible=True)


@pytest.mark.django_db
def test_busy_agent_has_no_call_controls_and_direct_posts_are_rejected(signed_agent):
    client, actor = signed_agent
    store = Location.objects.create(
        organization=Organization.objects.create(name="Fictional Stores"), name="Synthetic North"
    )
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    path = reverse("location-queue", args=[store.pk])
    started = client.post(
        path,
        creation_command(client, path, queue_reason(store.pk), action="immediate"),
        secure=True,
    )
    assert started.status_code == 302
    assert (
        client.post(
            path, creation_command(client, path, queue_reason(store.pk)), secure=True
        ).status_code
        == 302
    )
    waiting = QueueEntry.objects.get(interactions__isnull=True)
    for route in (path, reverse("queue-snapshot", args=[store.pk])):
        page = client.get(route, secure=True)
        assert page.status_code == 200
        assert b'name="action" value="start"' not in page.content
        assert b'name="action" value="immediate"' not in page.content
        assert b'name="action" value="enqueue"' in page.content
    for command in (
        {"action": "start"},
        {"action": "start", "entry": waiting.pk},
        creation_command(client, path, queue_reason(store.pk), action="immediate"),
    ):
        assert client.post(path, command, secure=True).status_code == 409
    assert Interaction.objects.filter(agent=actor, ended_at__isnull=True).count() == 1
    assert not waiting.interactions.exists()


@pytest.mark.django_db
def test_rejoined_wait_and_service_clock_are_separate(signed_agent, monkeypatch):
    client, actor = signed_agent
    parent = Organization.objects.create(name="Fictional Stores")
    store = Location.objects.create(organization=parent, name="Synthetic North")
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    now = datetime(2026, 12, 12, 8, 30, tzinfo=UTC)
    monkeypatch.setattr("shift_manager.queue.views.timezone", SimpleNamespace(now=lambda: now))
    ticket = enqueue_synthetic(actor, store.pk)
    ticket.arrived_at = now - timedelta(minutes=40)
    ticket.rejoined_at = now - timedelta(minutes=10)
    ticket.save(update_fields=["arrived_at", "rejoined_at"])
    QueueEvent.objects.create(
        entry=ticket, actor=actor, action=QueueEvent.Action.ABSENT, at=now - timedelta(minutes=20)
    )
    path = reverse("location-queue", args=[store.pk])
    waiting = client.get(path, secure=True)
    assert "Initial wait: 20" in waiting.text
    assert "Wait after rejoining: 10" in waiting.text
    board = waiting.text.split('<ul class="ticket-list board-list">', 1)[1].split("</ul>", 1)[0]
    assert board.count('class="ticket-wait"') == 1
    assert "</span><br>" in board
    assert "Current service:" not in waiting.text
    Interaction.objects.create(entry=ticket, agent=actor, started_at=now - timedelta(minutes=3))
    serving = client.get(path, secure=True)
    assert "Initial wait: 20" in serving.text
    assert "Wait after rejoining: 7" in serving.text
    assert "Current service: 3" in serving.text


@pytest.mark.django_db
@pytest.mark.parametrize("action", ["enqueue", "immediate"])
def test_creation_retries_keep_the_first_result_and_new_forms_allow_new_intentions(
    signed_agent, action
):
    client, actor = signed_agent
    store = Location.objects.create(
        organization=Organization.objects.create(name="Synthetic"), name="North"
    )
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    path = reverse("location-queue", args=[store.pk])
    category = queue_reason(store.pk)
    command = creation_command(client, path, category, action=action)
    first = client.post(path, command, secure=True)
    assert first.status_code == 302
    ticket = QueueEntry.objects.get()
    assert ticket.creation_id
    assert command["operation"] not in first.url
    other = ServiceCategory.objects.create(organization=store.organization, name="Other")
    for change in (
        {"category": other.pk},
        {"action": "enqueue" if action == "immediate" else "immediate"},
    ):
        assert client.post(path, command | change, secure=True).status_code == 409
    ServiceCategory.objects.filter(pk=category).update(active=False)
    retry = client.post(path, command, secure=True)
    assert retry.status_code == 302 and retry.url == first.url
    assert QueueEntry.objects.count() == 1
    assert Interaction.objects.count() == (action == "immediate")
    if action == "immediate":
        from shift_manager.queue.service import complete_service

        complete_service(actor, store.pk, entry_id=ticket.pk, category_id=other.pk)
        assert client.post(path, command, secure=True).status_code == 409
    ServiceCategory.objects.filter(pk=category).update(active=True)
    new = creation_command(client, path, category, action=action)
    assert new["operation"] != command["operation"]
    assert client.post(path, new, secure=True).status_code == 302
    assert list(QueueEntry.objects.order_by("number").values_list("number", flat=True)) == [1, 2]


@pytest.mark.django_db(transaction=True)
def test_creation_operation_requires_current_scope_and_valid_form(signed_agent, monkeypatch):
    client, actor = signed_agent
    store = Location.objects.create(
        organization=Organization.objects.create(name="Synthetic"), name="North"
    )
    other = Location.objects.create(organization=store.organization, name="South")
    grant = LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    path = reverse("location-queue", args=[store.pk])
    command = creation_command(client, path, queue_reason(store.pk))
    with monkeypatch.context() as lost:

        def drop_response(*args, **kwargs):
            raise ConnectionError("Synthetic lost response after commit")

        lost.setattr("shift_manager.queue.views.redirect", drop_response)
        with pytest.raises(ConnectionError):
            client.post(path, command, secure=True)
    assert QueueEntry.objects.count() == 1
    assert client.post(path, command, secure=True).status_code == 302
    for invalid in ("", command["operation"] + "x"):
        assert client.post(path, command | {"operation": invalid}, secure=True).status_code == 400
    assert (
        client.post(reverse("location-queue", args=[other.pk]), command, secure=True).status_code
        == 403
    )
    grant.role = LocationGrant.Role.COORDINATOR
    grant.save(update_fields=["role"])
    assert client.post(path, command, secure=True).status_code == 403
    grant.role = LocationGrant.Role.AGENT
    grant.save(update_fields=["role"])
    with monkeypatch.context() as expired:
        expired.setattr(signing.TimestampSigner, "timestamp", lambda self: "0")
        stale = creation_command(client, path, command["category"])
    assert client.post(path, stale, secure=True).status_code == 400
    assert QueueEntry.objects.count() == 1


@pytest.mark.django_db
def test_same_live_session_can_retry_beyond_one_cookie_lifetime(signed_agent, monkeypatch):
    client, actor = signed_agent
    parent = Organization.objects.create(name="Synthetic", agent_absolute_minutes=24 * 60)
    store = Location.objects.create(organization=parent, name="North")
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    path = reverse("location-queue", args=[store.pk])
    session = client.session
    started = session_time() - 9 * 3600
    session[VERIFIED] = {**session[VERIFIED], "start": started}
    session.save()
    with monkeypatch.context() as earlier:
        earlier.setattr(
            signing.TimestampSigner, "timestamp", lambda self: signing.b62_encode(started)
        )
        command = creation_command(client, path, queue_reason(store.pk))

    assert client.post(path, command, secure=True).status_code == 302
    assert client.post(path, command, secure=True).status_code == 302
    assert QueueEntry.objects.count() == 1
    # Shortening the live session policy still takes effect before a replay.
    parent.agent_absolute_minutes = 8 * 60
    parent.save(update_fields=["agent_absolute_minutes"])
    response = client.post(path, command, secure=True)
    assert response.status_code == 302 and response.url.startswith(reverse("sign-in"))
    assert QueueEntry.objects.count() == 1


@pytest.mark.django_db
def test_unused_creation_operation_is_bound_to_actor_store_and_session(signed_agent):
    from test_visit_details import sign_in

    client, actor = signed_agent
    parent = Organization.objects.create(name="Synthetic")
    store = Location.objects.create(organization=parent, name="North")
    other = Location.objects.create(organization=parent, name="South")
    peer = User.objects.create_user(username="synthetic-peer")
    for user, location in ((actor, store), (actor, other), (peer, store)):
        LocationGrant.objects.create(
            user=user, location=location, role=LocationGrant.Role.LOCATION_ADMIN
        )
    path = reverse("location-queue", args=[store.pk])
    command = creation_command(client, path, queue_reason(store.pk))
    original = client.get(path, secure=True)
    fragment = client.get(reverse("queue-snapshot", args=[store.pk]), secure=True)
    scope = original.context["creation_scope"]
    assert scope and fragment.context["creation_scope"] == scope
    assert client.session.session_key not in original.text
    assert (
        client.post(reverse("location-queue", args=[other.pk]), command, secure=True).status_code
        == 400
    )
    assert sign_in(peer).post(path, command, secure=True).status_code == 400

    renewed = sign_in(actor)
    assert renewed.get(path, secure=True).context["creation_scope"] != scope
    assert renewed.post(path, command, secure=True).status_code == 400
    assert not QueueEntry.objects.exists()
    assert (
        renewed.post(
            path, creation_command(renewed, path, command["category"]), secure=True
        ).status_code
        == 302
    )


@pytest.mark.django_db
@pytest.mark.parametrize("action", ["enqueue", "immediate"])
@pytest.mark.parametrize("replacement", ["", "Fictional corrected", "Fictional arrival"])
def test_arrival_name_is_prefilled_only_for_the_active_agent(signed_agent, action, replacement):
    client, agent = signed_agent
    org = Organization.objects.create(name="Synthetic")
    store = Location.objects.create(organization=org, name="Synthetic North")
    LocationGrant.objects.create(user=agent, location=store, role=LocationGrant.Role.AGENT)
    reason = ServiceCategory.objects.create(organization=org, name="Synthetic reason")
    path = reverse("location-queue", args=[store.pk])
    command = creation_command(client, path, reason.pk, action=action)
    command["customer_name"] = "Fictional arrival"
    assert b'id="arrival-name"' in client.get(path, secure=True).content
    created = client.post(path, command, secure=True)
    assert created.status_code == 302
    ticket = store.queueentry_set.get()
    assert "Fictional" not in ticket.creation_request
    assert "Fictional" not in created.url
    assert VisitDetails.objects.get(entry=ticket).customer_name == "Fictional arrival"
    repeat = client.post(path, {**command, "customer_name": "Fictional retry"}, secure=True)
    assert repeat.status_code == 302 and repeat.url == created.url
    assert store.queueentry_set.count() == VisitDetails.objects.count() == 1
    assert VisitDetails.objects.get(entry=ticket).customer_name == "Fictional arrival"
    for url in (path, reverse("queue-snapshot", args=[store.pk])):
        assert b"Fictional arrival" not in client.get(url, secure=True).content
    detail = created.url
    if action == "enqueue":
        detail = client.post(path, {"action": "start"}, secure=True).url
    page = client.get(detail, secure=True)
    assert page.context["form"]["category"].value() == reason.pk
    assert page.context["form"]["customer_name"].value() == "Fictional arrival"
    assert "no-store" in page["Cache-Control"]
    assert (
        client.post(
            detail,
            {
                "category": reason.pk,
                "revision": page.context["revision"],
                "customer_name": replacement,
            },
            secure=True,
        ).status_code
        == 302
    )
    assert list(VisitDetails.objects.values_list("customer_name", flat=True)) == (
        [replacement] if replacement else []
    )
    client.post(path, command, secure=True)
    assert store.queueentry_set.count() == 1
    assert list(VisitDetails.objects.values_list("customer_name", flat=True)) == (
        [replacement] if replacement else []
    )


@pytest.mark.django_db
def test_arrival_submission_obeys_current_field_policy_and_omits_failed_values(signed_agent):
    client, agent = signed_agent
    org = Organization.objects.create(name="Synthetic")
    store = Location.objects.create(organization=org, name="Synthetic North")
    LocationGrant.objects.create(user=agent, location=store, role=LocationGrant.Role.AGENT)
    reason = ServiceCategory.objects.create(organization=org, name="Synthetic reason")
    path = reverse("location-queue", args=[store.pk])
    command = creation_command(client, path, reason.pk)
    for value in ("Fictional" + ("x" * 160), "Fictional\nname"):
        invalid = client.post(path, {**command, "customer_name": value}, secure=True)
        assert invalid.status_code == 400
        assert b"Fictional" not in invalid.content
    org.hidden_visit_fields = ["customer_name"]
    org.save(update_fields=["hidden_visit_fields"])
    assert b'id="arrival-name"' not in client.get(path, secure=True).content
    stale = client.post(path, {**command, "customer_name": "Fictional name"}, secure=True)
    assert stale.status_code == 400 and b"Fictional name" not in stale.content
    assert not store.queueentry_set.exists()
    assert client.post(path, command, secure=True).status_code == 302
    assert not VisitDetails.objects.exists()
