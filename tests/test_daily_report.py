"""Verify local date attribution, wait intervals and aggregate access."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from django.contrib.sessions.models import Session
from django.db import connections
from django.urls import reverse
from test_visit_details import sign_in

from shift_manager.accounts.factors import enroll
from shift_manager.accounts.models import Location, LocationGrant, Organization, User
from shift_manager.queue.models import Interaction, QueueEntry, QueueEvent, VisitDetails


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("retains_agent", [False, True])
def test_daily_report_counts_by_end_date_and_authorized_scope(settings, monkeypatch, retains_agent):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    parent = Organization.objects.create(name="Synthetic A", report_mode=1)
    other = Organization.objects.create(name="Synthetic B")
    store = Location.objects.create(
        organization=parent, name="Synthetic North", timezone_name="Europe/Madrid"
    )
    outside = Location.objects.create(organization=other, name="Synthetic West")
    actor = User.objects.create_user(username="synthetic-commercial")
    receiver = User.objects.create_user(username="synthetic-receiver")
    coordinator = User.objects.create_user(username="synthetic-coordinator")
    admin = User.objects.create_user(username="synthetic-store-admin")
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    for user, role in (
        (actor, LocationGrant.Role.AGENT),
        (receiver, LocationGrant.Role.AGENT),
        (coordinator, LocationGrant.Role.COORDINATOR),
        (admin, LocationGrant.Role.LOCATION_ADMIN),
    ):
        LocationGrant.objects.create(user=user, location=store, role=role)

    if retains_agent:
        LocationGrant.objects.create(
            user=coordinator, location=store, role=LocationGrant.Role.AGENT
        )

    midnight = datetime(2026, 12, 3, 23, tzinfo=UTC)  # 00:00 on Dec 4 in Madrid

    def time(minutes):
        return midnight + timedelta(minutes=minutes)

    visit = QueueEntry.objects.create(
        location=store, number=1, created_by=actor, arrived_at=time(-20), rejoined_at=time(-8)
    )
    QueueEvent.objects.create(
        entry=visit, actor=actor, action=QueueEvent.Action.ABSENT, at=time(-15)
    )
    QueueEvent.objects.create(
        entry=visit, actor=actor, action=QueueEvent.Action.RESTORE, at=time(-8)
    )
    Interaction.objects.create(
        entry=visit, agent=actor, started_at=time(-5), ended_at=time(-1), transferred=True
    )
    Interaction.objects.create(entry=visit, agent=receiver, started_at=time(-1), ended_at=time(6))
    VisitDetails.objects.create(entry=visit, notes="Synthetic PII sentinel")
    open_visit = QueueEntry.objects.create(
        location=store, number=2, created_by=actor, arrived_at=time(1)
    )
    Interaction.objects.create(entry=open_visit, agent=actor, started_at=time(2))
    QueueEntry.objects.create(
        location=store, number=3, created_by=actor, arrived_at=time(3), inactive_reason="cancelled"
    )
    external = QueueEntry.objects.create(
        location=outside, number=1, created_by=receiver, arrived_at=time(-4)
    )
    Interaction.objects.create(
        entry=external, agent=receiver, started_at=time(-3), ended_at=time(7)
    )

    url = f"/queue/{store.pk}/reports/"
    decoded = sign_in(coordinator)
    response = decoded.get(url, {"day": "2026-12-04"}, secure=True)
    assert response.context["visits"] == {
        "completed": 1,
        "walk_ins_with_wait": 0,
        "initial_wait": timedelta(minutes=5),
        "rejoin_wait": timedelta(minutes=3),
    }
    assert response.context["timings"] == {
        "count": 1,
        "duration": timedelta(minutes=7),
        "closures": 1,
        "transfers": 0,
    }
    assert b"Synthetic PII sentinel" not in response.content
    assert b"synthetic-receiver" not in response.content
    assert decoded.get(f"/queue/{outside.pk}/reports/", secure=True).status_code == 403
    period = decoded.get(url, {"day": "2026-12-03", "end_day": "2026-12-05"}, secure=True)
    assert period.context["timings"]["count"] == 2
    assert period.context["visits"]["completed"] == 1
    assert period.context["timings"]["transfers"] == period.context["timings"]["closures"] == 1
    assert [row["transfers"] for _, row in period.context["daily"]] == [1, 0, 0]
    assert [row["closures"] for _, row in period.context["daily"]] == [0, 1, 0]
    assert [(row["interventions"], row["visits"]) for _, row in period.context["daily"]] == [
        (1, 0),
        (1, 1),
        (0, 0),
    ]
    assert b"Synthetic PII sentinel" not in period.content
    assert b"synthetic-receiver" not in period.content
    for filters in (
        {"end_day": "2026-12-05"},
        {"day": "2026-12-05", "end_day": "2026-12-03"},
        {"day": "2026-12-03", "end_day": "2027-01-03"},
    ):
        assert decoded.get(url, filters, secure=True).status_code == 400
    assert decoded.get(url, {"day": "invalid"}, secure=True).status_code == 400
    assert sign_in(root).get(url, secure=True).status_code == 403
    assert (
        sign_in(admin).get(url, {"day": "2026-12-04"}, secure=True).context["visits"]["completed"]
        == 1
    )

    own = sign_in(actor)
    first_day = own.get(url, {"day": "2026-12-03"}, secure=True)
    assert first_day.context["timings"] == {
        "count": 1,
        "duration": timedelta(minutes=4),
        "closures": 0,
        "transfers": 1,
    }
    assert first_day.context["visits"] is None
    assert (
        own.get(url, {"day": "2026-12-04", "own": "0"}, secure=True).context["timings"]["count"]
        == 0
    )
    own_period = own.get(url, {"day": "2026-12-03", "end_day": "2026-12-05"}, secure=True)
    assert [row["interventions"] for _, row in own_period.context["daily"]] == [1, 0, 0]
    assert b"Completed visits" not in own_period.content
    assert b"Outgoing transfers" in own_period.content
    assert b"Final closures" in own_period.content
    assert [row["closures"] for _, row in own_period.context["daily"]] == [0, 0, 0]
    receiver_report = sign_in(receiver).get(url, {"day": "2026-12-04"}, secure=True)
    assert receiver_report.context["timings"]["transfers"] == 0
    assert receiver_report.context["timings"]["closures"] == 1
    # Observe a committed revocation between the read snapshot and the response.
    from shift_manager.queue import reports

    grant = LocationGrant.objects.get(
        user=coordinator, location=store, role=LocationGrant.Role.COORDINATOR
    )
    revoke = reverse("revoke-platform-role", args=[parent.pk, store.pk, grant.pk])
    operator = sign_in(root)
    original = reports.render

    def withdraw_grant():
        try:
            return operator.post(revoke, secure=True).status_code
        finally:
            connections.close_all()

    def before_render(*args, **kwargs):
        with ThreadPoolExecutor(max_workers=1) as pool:
            assert pool.submit(withdraw_grant).result(timeout=10) == 302
        return original(*args, **kwargs)

    monkeypatch.setattr(reports, "render", before_render)
    in_flight = decoded.get(url, {"day": "2026-12-04"}, secure=True)
    assert in_flight.status_code == 403
    assert b"Completed visits" not in in_flight.content
    assert not LocationGrant.objects.filter(pk=grant.pk).exists()
    monkeypatch.setattr(reports, "render", original)
    after = decoded.get(url, {"day": "2026-12-04"}, secure=True)
    if retains_agent:
        assert after.status_code == 200
        assert after.context["own"] and after.context["visits"] is None
        assert after.context["timings"]["count"] == 0
    else:
        assert after.status_code == 403


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("change", ["factor", "login", "grants", "policy"])
def test_report_checks_persisted_authorization_at_delivery(settings, monkeypatch, change):
    from shift_manager.queue import reports

    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    organization = Organization.objects.create(name="Synthetic", report_mode=1)
    store = Location.objects.create(organization=organization, name="Synthetic North")
    actor = User.objects.create_user(username="synthetic-commercial")
    grant = LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    client = sign_in(actor)
    original = reports.render

    def change_after_render(*args, **kwargs):
        response = original(*args, **kwargs)
        if change == "factor":
            enroll(actor)
        elif change == "login":
            Session.objects.filter(session_key=client.session.session_key).delete()
        elif change == "grants":
            grant.delete()
            LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
        else:
            Organization.objects.filter(pk=organization.pk).update(hidden_visit_fields=["notes"])
        return response

    monkeypatch.setattr(reports, "render", change_after_render)
    response = client.get(reverse("daily-report", args=[store.pk]), secure=True)
    assert response.status_code == 403
    assert b"Synthetic North" not in response.content


@pytest.mark.django_db(transaction=True)
def test_report_uses_actual_local_date_when_clocks_move_back_across_midnight(settings):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    parent = Organization.objects.create(name="Synthetic A", report_mode=1)
    store = Location.objects.create(
        organization=parent, name="Synthetic East", timezone_name="America/St_Johns"
    )
    actor = User.objects.create_user(username="synthetic-commercial")
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    ended = datetime(2010, 11, 7, 2, 32, tzinfo=UTC)  # 23:02 on November 6 after the clock change
    entry = QueueEntry.objects.create(
        location=store, number=1, created_by=actor, arrived_at=ended - timedelta(minutes=5)
    )
    Interaction.objects.create(
        entry=entry, agent=actor, started_at=ended - timedelta(minutes=1), ended_at=ended
    )

    client = sign_in(actor)
    route = f"/queue/{store.pk}/reports/"
    assert client.get(route, {"day": "2010-11-06"}, secure=True).context["timings"]["count"] == 1
    assert client.get(route, {"day": "2010-11-07"}, secure=True).context["timings"]["count"] == 0


@pytest.mark.parametrize(
    ("duration", "display"),
    [
        (None, "—"),
        (timedelta(0), "0 s"),
        (timedelta(seconds=5, microseconds=94030), "5 s"),
        (timedelta(minutes=6, seconds=12), "6 min 12 s"),
        (timedelta(hours=25, minutes=2, seconds=1), "25 h 2 min 1 s"),
    ],
)
def test_report_duration_display(duration, display):
    from shift_manager.queue.templatetags.queue_display import elapsed_time

    assert elapsed_time(duration) == display


@pytest.mark.django_db(transaction=True)
def test_report_does_not_expand_scope_for_transient_coordinator(settings, monkeypatch):
    from shift_manager.queue import reports

    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    organization = Organization.objects.create(name="Synthetic", report_mode=1)
    store = Location.objects.create(organization=organization, name="Synthetic North")
    actor = User.objects.create_user(username="synthetic-agent")
    other = User.objects.create_user(username="synthetic-other")
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    client = sign_in(actor)
    ended = datetime(2026, 12, 4, 12, tzinfo=UTC)
    for number, agent in enumerate((actor, other), start=1):
        entry = QueueEntry.objects.create(
            location=store, number=number, created_by=agent, arrived_at=ended - timedelta(minutes=5)
        )
        Interaction.objects.create(
            entry=entry, agent=agent, started_at=ended - timedelta(minutes=1), ended_at=ended
        )

    original_scope = reports.report_scope
    original_render = reports.render
    transient = None

    def grant_after_scope(*args, **kwargs):
        nonlocal transient
        scope = original_scope(*args, **kwargs)
        transient = LocationGrant.objects.create(
            user=actor, location=store, role=LocationGrant.Role.COORDINATOR
        )
        return scope

    def revoke_before_delivery(*args, **kwargs):
        response = original_render(*args, **kwargs)
        transient.delete()
        return response

    monkeypatch.setattr(reports, "report_scope", grant_after_scope)
    monkeypatch.setattr(reports, "render", revoke_before_delivery)
    response = client.get(
        reverse("daily-report", args=[store.pk]), {"day": "2026-12-04"}, secure=True
    )
    assert response.status_code == 200
    assert response.context["own"]
    assert response.context["timings"]["count"] == 1
    assert response.context["visits"] is None
    assert b"Completed visits" not in response.content


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("absolute_expired", [False, True])
def test_report_uses_refreshed_activity_but_enforces_absolute_limit(
    settings, monkeypatch, absolute_expired
):
    from django.utils import timezone

    from shift_manager.accounts import sessions
    from shift_manager.queue import reports

    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    organization = Organization.objects.create(
        name="Synthetic", report_mode=1, agent_idle_minutes=1, agent_absolute_minutes=2
    )
    store = Location.objects.create(organization=organization, name="Synthetic North")
    actor = User.objects.create_user(username="synthetic-agent")
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    client = sign_in(actor)
    session = client.session
    now = timezone.now()
    timestamp = int(now.timestamp())
    session[sessions.VERIFIED] = {
        **session[sessions.VERIFIED],
        "start": timestamp - (119 if absolute_expired else 60),
        "seen": timestamp - 59,
    }
    session.save()
    monkeypatch.setattr(timezone, "now", lambda: now)
    original_render = reports.render

    def advance_before_delivery(*args, **kwargs):
        nonlocal now
        response = original_render(*args, **kwargs)
        now += timedelta(seconds=2)
        return response

    monkeypatch.setattr(reports, "render", advance_before_delivery)
    response = client.get(reverse("daily-report", args=[store.pk]), secure=True)
    assert response.status_code == (403 if absolute_expired else 200)
    if absolute_expired:
        assert b"Synthetic North" not in response.content
    else:
        assert client.session[sessions.VERIFIED]["seen"] == timestamp


@pytest.mark.django_db(transaction=True)
def test_report_rechecks_session_after_final_privacy_check(settings, monkeypatch):
    from django.utils import timezone

    from shift_manager.queue import privacy_journal, reports

    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    organization = Organization.objects.create(
        name="Synthetic", report_mode=1, agent_idle_minutes=1, agent_absolute_minutes=2
    )
    store = Location.objects.create(organization=organization, name="Synthetic North")
    actor = User.objects.create_user(username="synthetic-agent")
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    now = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: now)
    client = sign_in(actor, age=119)
    render = reports.render
    current = privacy_journal.current

    def after_wait():
        nonlocal now
        now += timedelta(seconds=2)
        return current()

    def before_delivery(*args, **kwargs):
        response = render(*args, **kwargs)
        monkeypatch.setattr(privacy_journal, "current", after_wait)
        return response

    monkeypatch.setattr(reports, "render", before_delivery)
    response = client.get(reverse("daily-report", args=[store.pk]), secure=True)
    assert response.status_code == 403
    assert b"Synthetic North" not in response.content


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("route", ["daily-report", "my-visits", "export-my-visits"])
def test_report_returns_busy_when_user_is_locked(settings, route):
    from django.db import connection, transaction

    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    organization = Organization.objects.create(name="Synthetic", report_mode=1)
    store = Location.objects.create(organization=organization, name="Synthetic North")
    actor = User.objects.create_user(username="synthetic-agent")
    LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    client = sign_in(actor)
    url = reverse(route, args=[store.pk])

    def request_report():
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET statement_timeout = '2s'")
            if route == "export-my-visits":
                response = client.post(url, {"day": "2026-12-04"}, secure=True)
            else:
                response = client.get(url, secure=True)
            return response.status_code, response.content
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            User.objects.select_for_update().get(pk=actor.pk)
            status, content = pool.submit(request_report).result(timeout=10)
    assert status == 503
    assert b"Synthetic North" not in content


@pytest.mark.django_db
def test_immediate_starts_do_not_dilute_the_mean_queue_wait():
    from shift_manager.queue.reports import store_report

    organization = Organization.objects.create(name="Synthetic")
    store = Location.objects.create(organization=organization, name="Synthetic North")
    actor = User.objects.create_user(username="synthetic-commercial")
    started = datetime(2026, 12, 31, 12, tzinfo=UTC)
    for number, origin in enumerate(
        (
            Interaction.Origin.WALK_IN_WAITING,
            Interaction.Origin.WALK_IN_EMPTY,
            Interaction.Origin.FIFO,
        ),
        start=1,
    ):
        visit = QueueEntry.objects.create(
            location=store,
            number=number,
            created_by=actor,
            arrived_at=started - (timedelta(minutes=9) if number == 3 else timedelta()),
        )
        Interaction.objects.create(
            entry=visit,
            agent=actor,
            started_at=started,
            ended_at=started + timedelta(minutes=2),
            origin=origin,
        )
    completed = Interaction.objects.filter(entry__location=store)
    immediate = store_report(completed.exclude(origin=Interaction.Origin.FIFO))
    assert immediate["initial_wait"] is None
    stats = store_report(completed)
    assert stats["completed"] == 3
    assert stats["walk_ins_with_wait"] == 1
    assert stats["initial_wait"] == timedelta(minutes=9)
