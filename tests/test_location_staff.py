"""Prove delegated staff management cannot cross a store or grant privileges."""

import secrets
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from cryptography.fernet import Fernet
from django.db import connections
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from django.views.debug import ExceptionReporter
from queue_support import enqueue_synthetic, start_synthetic
from test_follow_up import saved_follow_up
from test_visit_details import sign_in

from shift_manager.accounts.factors import enroll
from shift_manager.accounts.models import (
    Location,
    LocationGrant,
    LocationGrantEvent,
    Organization,
    User,
)
from shift_manager.accounts.sessions import VERIFIED, session_time
from shift_manager.queue.models import (
    FollowUpEvent,
    ServiceCategory,
    StandaloneTask,
    StandaloneTaskDetails,
    StandaloneTaskEvent,
    VisitDetails,
)
from shift_manager.queue.service import complete_service


@pytest.fixture
def local_admin(settings):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    actor = User.objects.create_user(username="synthetic-location-admin")
    enroll(actor)
    client = Client()
    client.force_login(actor)
    session = client.session
    now = session_time()
    session[VERIFIED] = {"start": now, "seen": now, "generation": str(actor.factor.generation)}
    session.save()
    return client, actor


@pytest.mark.django_db
def test_unassigned_inbox_is_store_scoped_and_exposes_only_ticket_numbers(local_admin):
    client, manager = local_admin
    organization = Organization.objects.create(name="Synthetic")
    store = Location.objects.create(organization=organization, name="Synthetic North")
    other = Location.objects.create(organization=organization, name="Synthetic South")
    LocationGrant.objects.create(
        location=store, user=manager, role=LocationGrant.Role.LOCATION_ADMIN
    )
    agent = User.objects.create_user(username="synthetic-withdrawn")
    grant = LocationGrant.objects.create(location=store, user=agent, role=LocationGrant.Role.AGENT)
    now = timezone.now()
    for _ in range(26):
        saved_follow_up(store, agent, now, follow_up=True, customer_name="Fictional private name")
    saved_follow_up(other, agent, now, follow_up=True)
    inbox = reverse("unassigned-follow-ups", args=[store.pk])
    roster = reverse("manage-staff", args=[store.pk])
    assert inbox in client.get(roster, secure=True).text
    agent_client = sign_in(agent)
    assert agent_client.get(inbox, secure=True).status_code == 403
    coordinator = User.objects.create_user(username="synthetic-coordinator")
    LocationGrant.objects.create(
        location=store, user=coordinator, role=LocationGrant.Role.COORDINATOR
    )
    assert sign_in(coordinator).get(inbox, secure=True).status_code == 403
    assert list(client.get(inbox, secure=True).context["page"]) == []
    assert (
        client.post(reverse("revoke-agent", args=[store.pk, grant.pk]), secure=True).status_code
        == 302
    )
    assert agent_client.get(inbox, secure=True).status_code == 403
    response = client.get(inbox, secure=True, headers={"Accept-Language": "es"})
    assert response.status_code == 200 and "no-store" in response.headers["Cache-Control"]
    assert "Seguimientos sin asignar" in response.text
    assert list(response.context["page"]) == list(range(1, 26))
    assert "Fictional private name" not in response.text
    assert "Confirm synthetic delivery" not in response.text
    assert "+12025550123" not in response.text and agent.username not in response.text
    assert list(client.get(inbox, {"page": 2}, secure=True).context["page"]) == [26]
    assert (
        FollowUpEvent.objects.filter(
            entry__location=store,
            actor=manager,
            subject=agent,
            action=FollowUpEvent.Action.WITHDRAWN,
        ).count()
        == 26
    )
    assert not VisitDetails.objects.filter(
        entry__location=store, follow_up_grant__isnull=False
    ).exists()
    LocationGrant.objects.create(location=store, user=agent, role=LocationGrant.Role.AGENT)
    assert list(client.get(inbox, secure=True).context["page"]) == list(range(1, 26))
    agent_client = sign_in(agent)
    pending = reverse("my-visits", args=[store.pk]) + "?pending=1"
    response = agent_client.get(pending, secure=True)
    assert response.status_code == 200 and not list(response.context["page"])
    args = [store.pk, store.queueentry_set.get(number=1).interactions.get().pk]
    task = reverse("my-follow-up", args=args)
    assert agent_client.post(task, {"action": "resolve"}, secure=True).status_code == 404
    visit = reverse("my-visit", args=args)
    assert agent_client.post(visit, {"action": "resolve"}, secure=True).status_code == 403
    assert (
        client.get(reverse("unassigned-follow-ups", args=[other.pk]), secure=True).status_code
        == 403
    )
    assert client.post(inbox, secure=True).status_code == 405
    organization.hidden_visit_fields = ["follow_up"]
    organization.save(update_fields=["hidden_visit_fields"])
    assert client.get(inbox, secure=True).status_code == 404
    assert inbox not in client.get(roster, secure=True).text


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("change", "expected"), [("grant", 403), ("policy", 403), ("journal", 503)]
)
def test_unassigned_inbox_rechecks_access_before_delivery(
    local_admin, monkeypatch, change, expected
):
    from shift_manager.queue import agenda

    client, manager = local_admin
    organization = Organization.objects.create(name="Synthetic")
    store = Location.objects.create(organization=organization, name="Synthetic North")
    grant = LocationGrant.objects.create(
        location=store, user=manager, role=LocationGrant.Role.LOCATION_ADMIN
    )
    agent = User.objects.create_user(username="synthetic-withdrawn")
    saved_follow_up(store, agent, timezone.now(), follow_up=True)
    inbox = reverse("unassigned-follow-ups", args=[store.pk])
    original = agenda.render

    def change_before_response(*args, **kwargs):
        response = original(*args, **kwargs)
        assert list(args[2]["page"]) == [1]
        if change == "grant":
            grant.delete()
        elif change == "policy":
            Organization.objects.filter(pk=organization.pk).update(
                hidden_visit_fields=["follow_up"]
            )
        else:
            monkeypatch.setattr(agenda.privacy_journal, "current", lambda: False)
        return response

    monkeypatch.setattr(agenda, "render", change_before_response)
    response = client.get(inbox, secure=True)
    assert response.status_code == expected
    assert b"Ticket 1" not in response.content


@pytest.mark.django_db
def test_staff_creation_exception_report_redacts_passwords(local_admin, monkeypatch):
    client, actor = local_admin
    client.raise_request_exception = False
    store = Location.objects.create(
        organization=Organization.objects.create(name="Fictional Stores"), name="Synthetic North"
    )
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.LOCATION_ADMIN)
    credential = secrets.token_urlsafe(24)

    def fail_save(self):
        raise RuntimeError("Synthetic staff creation failure")

    monkeypatch.setattr("shift_manager.accounts.staff.AgentForm.save", fail_save)
    response = client.post(
        f"/queue/{store.pk}/staff/",
        {"username": "synthetic-new-agent", "password1": credential, "password2": credential},
        secure=True,
    )
    assert response.status_code == 500
    report = ExceptionReporter(response.wsgi_request, *response.exc_info)
    plain = report.get_traceback_text()
    assert "Synthetic staff creation failure" in plain
    assert "password1 = '********************'" in plain
    assert "password2 = '********************'" in plain
    assert credential not in report.get_traceback_html()


@pytest.mark.django_db
def test_admin_creates_and_revokes_only_local_agent_roles(local_admin):
    client, actor = local_admin
    organization = Organization.objects.create(name="Fictional Stores A")
    own = Location.objects.create(organization=organization, name="Synthetic North")
    other_store = Location.objects.create(organization=organization, name="Synthetic South")
    other_org = Organization.objects.create(name="Fictional Stores B")
    other_location = Location.objects.create(organization=other_org, name="Synthetic Control")
    admin_role = LocationGrant.objects.create(
        user=actor, location=own, role=LocationGrant.Role.LOCATION_ADMIN
    )
    outsider = User.objects.create_user(username="synthetic-other")
    external_grant = LocationGrant.objects.create(
        user=outsider, location=other_location, role=LocationGrant.Role.AGENT
    )
    path = f"/queue/{own.pk}/staff/"
    credential = secrets.token_urlsafe(24)
    create = {
        "username": "synthetic-new-agent",
        "password1": credential,
        "password2": credential,
        "role": LocationGrant.Role.COORDINATOR,
        "is_superuser": "on",
        "location": other_location.pk,
    }
    for remote in (other_store, other_location):
        assert client.get(f"/queue/{remote.pk}/staff/", secure=True).status_code == 404
        assert client.post(f"/queue/{remote.pk}/staff/", create, secure=True).status_code == 404
    assert client.post(path, create, secure=True).status_code == 302
    agent = User.objects.get(username=create["username"])
    assert not agent.is_staff and not agent.is_superuser
    assert not hasattr(agent, "factor")
    grant = LocationGrant.objects.get(user=agent)
    assert (grant.location, grant.role) == (own, LocationGrant.Role.AGENT)
    assert (
        client.post(path, {**create, "username": outsider.username}, secure=True).status_code == 200
    )
    assert LocationGrant.objects.filter(user=outsider).count() == 1

    for blocked in (admin_role, external_grant):
        assert client.post(f"{path}{blocked.pk}/revoke/", secure=True).status_code == 404
    entry = enqueue_synthetic(agent, own.pk)
    start_synthetic(agent, own.pk, entry_id=entry.pk)
    conflict = client.post(
        f"{path}{grant.pk}/revoke/", secure=True, headers={"Accept-Language": "es"}
    )
    assert conflict.status_code == 409
    assert conflict.headers["Content-Language"] == "es"
    assert (
        "Finaliza las atenciones activas del comercial antes de retirar el acceso." in conflict.text
    )
    assert "Comerciales de Synthetic North" in conflict.text
    assert f'<form method="post" action="{path}"' in conflict.text
    assert f'name="next" value="{path}"' in conflict.text
    assert 'role="alert"' in conflict.text
    assert LocationGrant.objects.filter(pk=grant.pk).exists()
    category = ServiceCategory.objects.create(
        organization=own.organization, name="Synthetic reason"
    )
    complete_service(agent, own.pk, entry_id=entry.pk, category_id=category.pk)
    assert client.post(f"{path}{grant.pk}/revoke/", secure=True).status_code == 302
    assert not LocationGrant.objects.filter(pk=grant.pk).exists()
    assert User.objects.filter(pk=agent.pk).exists()
    assert list(LocationGrantEvent.objects.values_list("action", flat=True).order_by("pk")) == [
        LocationGrantEvent.Action.CREATED,
        LocationGrantEvent.Action.REVOKED,
    ]


@pytest.mark.django_db
def test_staff_changes_require_recent_mfa(local_admin):
    client, actor = local_admin
    store = Location.objects.create(
        organization=Organization.objects.create(name="Fictional Stores"), name="Synthetic North"
    )
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.LOCATION_ADMIN)
    path = f"/queue/{store.pk}/staff/"
    session = client.session
    session[VERIFIED] = {**session[VERIFIED], "start": session_time() - 301}
    session.save()
    assert client.get(path, secure=True).status_code == 200
    assert client.post(path, {}, secure=True).status_code == 403
    assert not LocationGrantEvent.objects.exists()


@pytest.mark.django_db
def test_store_selector_links_only_to_scoped_staff_administration(local_admin):
    client, actor = local_admin
    org = Organization.objects.create(name="Fictional Stores")
    managed = Location.objects.create(organization=org, name="Synthetic North")
    read_only = Location.objects.create(organization=org, name="Synthetic South")
    unassigned = Location.objects.create(organization=org, name="Synthetic Control")
    LocationGrant.objects.create(
        user=actor, location=managed, role=LocationGrant.Role.LOCATION_ADMIN
    )
    LocationGrant.objects.create(
        user=actor, location=read_only, role=LocationGrant.Role.COORDINATOR
    )
    response = client.get("/queue/", secure=True, headers={"Accept-Language": "es"})
    assert response.status_code == 200
    assert f'href="/queue/{managed.pk}/staff/"' in response.text
    assert "Gestionar comerciales · Synthetic North" in response.text
    assert f'href="/queue/{read_only.pk}/"' in response.text
    assert f'href="/queue/{read_only.pk}/staff/"' not in response.text
    assert f'href="/queue/{unassigned.pk}/"' not in response.text


@pytest.mark.django_db
def test_staff_roster_does_not_autofocus_embedded_creation_form(local_admin):
    client, actor = local_admin
    store = Location.objects.create(
        organization=Organization.objects.create(name="Synthetic organization"),
        name="Synthetic store",
    )
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.LOCATION_ADMIN)
    path = f"/queue/{store.pk}/staff/"

    response = client.get(path, secure=True)
    assert response.status_code == 200
    assert not response.context["form"].is_bound
    assert "autofocus" not in response.context["form"]["username"].as_widget()
    assert '<details class="panel stack" id="new-agent">' in response.text

    response = client.post(path, {"username": ""}, secure=True)
    assert response.status_code == 200
    form = response.context["form"]
    assert form.is_bound and form.errors["username"]
    assert "autofocus" in form["username"].as_widget()
    assert '<details class="panel stack" id="new-agent" open>' in response.text
    assert not LocationGrant.objects.filter(location=store, role=LocationGrant.Role.AGENT).exists()


@pytest.mark.django_db
def test_staff_roster_presents_existing_actions_before_optional_direct_creation(local_admin):
    client, actor = local_admin
    organization = Organization.objects.create(name="Fictional Stores")
    store = Location.objects.create(organization=organization, name="Synthetic North")
    other = Location.objects.create(organization=organization, name="Synthetic South")
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.LOCATION_ADMIN)
    agent = User.objects.create_user(username="synthetic-" + "a" * 140)
    outsider = User.objects.create_user(username="synthetic-outside")
    grant = LocationGrant.objects.create(user=agent, location=store, role=LocationGrant.Role.AGENT)
    LocationGrant.objects.create(user=outsider, location=other, role=LocationGrant.Role.AGENT)
    path = f"/queue/{store.pk}/staff/"
    response = client.get(path, secure=True)
    assert response.status_code == 200
    content = response.text
    roster = content.index('class="ticket-list staff-roster"')
    creation = content.index('id="new-agent"')
    assert content.index(f'href="{path}invite/"') < roster
    assert content.index(agent.username) < creation
    assert outsider.username not in content
    assert "data-list-filter" not in content
    assert content.count("data-filter-name") == 1
    assert f'action="{path}{grant.pk}/revoke/"' in content
    assert f'<form method="post" action="{path}"' in content[creation:]
    assert '<details class="panel stack" id="new-agent">' in content
    assert not LocationGrantEvent.objects.exists()


@pytest.fixture
def assignment_case(local_admin):
    client, manager = local_admin
    org = Organization.objects.create(name="Synthetic assignment organization")
    store = Location.objects.create(organization=org, name="Synthetic assignment store")
    LocationGrant.objects.create(
        location=store, user=manager, role=LocationGrant.Role.LOCATION_ADMIN
    )
    former = User.objects.create_user(username="synthetic-former-agent")
    entries = [
        saved_follow_up(
            store, former, timezone.now(), follow_up=True, customer_name="Private name"
        )[0]
        for _ in range(3)
    ]
    recipient = User.objects.create_user(
        username="synthetic-recipient", password=secrets.token_urlsafe(24)
    )
    enroll(recipient)
    grant = LocationGrant.objects.create(
        location=store, user=recipient, role=LocationGrant.Role.AGENT
    )
    return client, manager, store, entries, grant


@pytest.mark.django_db
def test_assign_individual_and_batch_with_private_inbox_and_audit(assignment_case):
    client, manager, store, entries, grant = assignment_case
    inbox = reverse("unassigned-follow-ups", args=[store.pk])
    path = reverse("assign-follow-ups", args=[store.pk])
    # The recovery restriction prevents automatic reattachment, while an explicit
    # manager choice may still assign the unowned work in its original store.
    VisitDetails.objects.filter(entry=entries[0]).update(follow_up_unverified=True)
    response = client.get(inbox, secure=True)
    assert list(response.context["page"]) == [1, 2, 3]
    assert list(response.context["recipients"]) == [grant]
    assert "Private name" not in response.text
    assert "Confirm synthetic delivery" not in response.text
    assert "+12025550123" not in response.text
    for numbers in ([1], [2, 3]):
        response = client.post(path, {"tickets": numbers, "recipient": grant.pk}, secure=True)
        assert response.status_code == 302 and response.url == inbox
    assert not list(client.get(inbox, secure=True).context["page"])
    assert set(
        VisitDetails.objects.filter(entry__in=entries).values_list("follow_up_grant_id", flat=True)
    ) == {grant.pk}
    assert VisitDetails.objects.get(entry=entries[0]).follow_up_unverified
    events = FollowUpEvent.objects.filter(action=FollowUpEvent.Action.ASSIGNED)
    assert set(events.values_list("entry_id", flat=True)) == {entry.pk for entry in entries}
    assert events.count() == 3
    assert all(
        event.actor_id == manager.pk and event.subject_id == grant.user_id for event in events
    )


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ["tickets", "tasks"])
def test_withdrawal_and_assignment_serialize_on_the_original_store(assignment_case, kind):
    client, _, store, entries, grant = assignment_case
    selected = [1, 2]
    if kind == "tasks":
        now = timezone.now()
        selected = []
        for _ in range(2):
            task = StandaloneTask.objects.create(
                location=store,
                created_by=entries[0].created_by,
                created_at=now,
                created_on=now.date(),
                origin_zone=store.timezone_name,
            )
            StandaloneTaskDetails.objects.create(task=task, notes="Synthetic task")
            selected.append(task.pk)
    manager = User.objects.create_user(username="synthetic-second-manager")
    LocationGrant.objects.create(
        location=store, user=manager, role=LocationGrant.Role.LOCATION_ADMIN
    )
    second = sign_in(manager)
    start = Barrier(2, timeout=10)

    def send(browser, path, data):
        try:
            start.wait()
            return browser.post(path, data, secure=True).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assign = pool.submit(
            send,
            client,
            reverse("assign-follow-ups", args=[store.pk]),
            {kind: selected, "recipient": grant.pk},
        )
        revoke = pool.submit(send, second, reverse("revoke-agent", args=[store.pk, grant.pk]), {})
        result = assign.result()
        assert result in (302, 404)
        assert revoke.result() == 302
    assert not LocationGrant.objects.filter(pk=grant.pk).exists()
    assert (
        VisitDetails.objects.filter(
            entry__in=entries, follow_up=True, follow_up_grant__isnull=True
        ).count()
        == 3
    )
    if kind == "tasks":
        assert (
            StandaloneTask.objects.filter(
                pk__in=selected, status=StandaloneTask.Status.OPEN, assignee=None
            ).count()
            == 2
        )
        events = StandaloneTaskEvent.objects.all()
        assert not FollowUpEvent.objects.exists()
    else:
        events = FollowUpEvent.objects.all()
    actions = list(events.order_by("pk").values_list("action", flat=True))
    assert actions == (["assigned", "assigned", "withdrawn", "withdrawn"] if result == 302 else [])


@pytest.mark.django_db
def test_assignment_rejects_stale_batch_atomically(assignment_case):
    client, _, store, entries, grant = assignment_case
    path = reverse("assign-follow-ups", args=[store.pk])
    assert (
        client.post(path, {"tickets": [1], "recipient": grant.pk}, secure=True).status_code == 302
    )
    assert (
        client.post(path, {"tickets": [1, 2], "recipient": grant.pk}, secure=True).status_code
        == 409
    )
    assert (
        client.post(path, {"tickets": [2, 999], "recipient": grant.pk}, secure=True).status_code
        == 409
    )
    assert list(
        VisitDetails.objects.filter(entry__in=entries)
        .order_by("entry__number")
        .values_list("follow_up_grant_id", flat=True)
    ) == [grant.pk, None, None]
    assert FollowUpEvent.objects.filter(action=FollowUpEvent.Action.ASSIGNED).count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("invalid", ["missing", "outside", "inactive", "wrong_role", "unusable"])
def test_assignment_rejects_ineligible_recipients(assignment_case, invalid):
    client, _, store, entries, grant = assignment_case
    other = Location.objects.create(organization=store.organization, name="Synthetic other store")
    if invalid == "missing":
        recipient = ""
    elif invalid == "outside":
        grant.location = other
        grant.save(update_fields=["location"])
        recipient = grant.pk
    elif invalid == "wrong_role":
        grant.role = LocationGrant.Role.COORDINATOR
        grant.save(update_fields=["role"])
        recipient = grant.pk
    else:
        user = grant.user
        if invalid == "inactive":
            user.is_active = False
            user.save(update_fields=["is_active"])
        else:
            user.set_unusable_password()
            user.save(update_fields=["password"])
        recipient = grant.pk
    inbox = client.get(reverse("unassigned-follow-ups", args=[store.pk]), secure=True)
    if invalid != "missing":
        assert not list(inbox.context["recipients"])
    response = client.post(
        reverse("assign-follow-ups", args=[store.pk]),
        {"tickets": [1, 2], "recipient": recipient},
        secure=True,
    )
    assert response.status_code == 404
    assert not VisitDetails.objects.filter(
        entry__in=entries, follow_up_grant__isnull=False
    ).exists()
    assert not FollowUpEvent.objects.filter(action=FollowUpEvent.Action.ASSIGNED).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("denial", ["role", "mfa", "hidden"])
def test_assignment_requires_authorization_recent_mfa_and_visible_field(assignment_case, denial):
    client, manager, store, entries, grant = assignment_case
    if denial == "role":
        LocationGrant.objects.filter(location=store, user=manager).update(
            role=LocationGrant.Role.COORDINATOR
        )
    elif denial == "mfa":
        session = client.session
        session[VERIFIED] = {**session[VERIFIED], "start": session_time() - 301}
        session.save()
    else:
        store.organization.hidden_visit_fields = ["follow_up"]
        store.organization.save(update_fields=["hidden_visit_fields"])
    response = client.post(
        reverse("assign-follow-ups", args=[store.pk]),
        {"tickets": [1, 2], "recipient": grant.pk},
        secure=True,
    )
    assert response.status_code == (403 if denial == "mfa" else 404)
    assert not VisitDetails.objects.filter(
        entry__in=entries, follow_up_grant__isnull=False
    ).exists()
    assert not FollowUpEvent.objects.filter(action=FollowUpEvent.Action.ASSIGNED).exists()


@pytest.mark.django_db
def test_independent_assignment_separates_ticket_numbers_and_preserves_task_ownership(
    assignment_case,
):
    client, manager, store, entries, grant = assignment_case
    inbox = reverse("unassigned-follow-ups", args=[store.pk])
    path = reverse("assign-follow-ups", args=[store.pk])
    former = entries[0].created_by
    instant = timezone.now()
    tasks = [
        StandaloneTask.objects.create(
            location=store,
            created_by=former,
            created_at=instant,
            created_on=instant.date(),
            origin_zone=store.timezone_name,
        )
        for _ in range(3)
    ]
    for task in tasks:
        StandaloneTaskDetails.objects.create(task=task, notes="Sensitive synthetic note")
    StandaloneTaskDetails.objects.filter(task=tasks[2]).update(privacy=VisitDetails.Privacy.BLOCKED)
    response = client.get(inbox, secure=True)
    ids = [task.pk for task in tasks[:2]]
    assert list(response.context["task_page"]) == ids
    assert "Sensitive synthetic note" not in response.text
    data = {"recipient": grant.pk, "tasks": ids}
    assert client.post(path, {**data, "tickets": [1]}, secure=True).status_code == 404
    assert client.post(path, {**data, "tasks": [*ids, tasks[2].pk]}, secure=True).status_code == 409
    assert not StandaloneTaskEvent.objects.exists()
    assert client.post(path, data, secure=True).url == inbox
    assert client.post(path, data, secure=True).status_code == 409
    assert not list(client.get(inbox, secure=True).context["task_page"])
    assert StandaloneTask.objects.filter(assignee=grant, created_by=former, revision=1).count() == 2
    assert (
        StandaloneTaskEvent.objects.filter(
            actor=manager, subject=grant.user, action=StandaloneTaskEvent.Action.ASSIGNED
        ).count()
        == 2
    )
    assert not FollowUpEvent.objects.filter(action=FollowUpEvent.Action.ASSIGNED).exists()
