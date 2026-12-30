"""Verify local date attribution, wait intervals and aggregate access."""

from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from test_visit_details import sign_in

from shift_manager.accounts.models import Location, LocationGrant, Organization, User
from shift_manager.queue.models import Interaction, QueueEntry, QueueEvent, VisitDetails


@pytest.mark.django_db(transaction=True)
def test_daily_report_counts_by_end_date_and_authorized_scope(settings):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    parent = Organization.objects.create(name="Synthetic A")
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
    assert b"Completed visits" in own_period.content
    assert b"Outgoing transfers" in own_period.content
    assert b"Average initial wait" not in own_period.content
    assert [(row["transfers"], row["visits"]) for _, row in own_period.context["daily"]] == [
        (1, 0),
        (0, 0),
        (0, 0),
    ]
    assert period.context["timings"]["closures"] == period.context["visits"]["completed"] == 1
    assert period.context["timings"]["transfers"] == 1
    received = sign_in(receiver).get(url, {"day": "2026-12-04"}, secure=True)
    assert received.context["timings"]["closures"] == 1
    assert received.context["timings"]["transfers"] == 0
    assert received.context["visits"] is None
    assert b"Synthetic PII sentinel" not in received.content
    LocationGrant.objects.filter(user=coordinator, location=store).delete()
    assert decoded.get(url, secure=True).status_code == 403


@pytest.mark.django_db
def test_queue_wait_excludes_both_walk_in_origins_and_keeps_legacy_duration():
    from shift_manager.queue.reports import store_report

    organization = Organization.objects.create(name="Synthetic")
    store = Location.objects.create(organization=organization, name="Synthetic North")
    agent = User.objects.create_user(username="synthetic-commercial")
    started = datetime(2026, 12, 4, 10, tzinfo=UTC)
    for number, (origin, minutes) in enumerate(
        [
            (Interaction.Origin.FIFO, 10),
            ("", 6),
            (Interaction.Origin.WALK_IN_WAITING, 0),
            (Interaction.Origin.WALK_IN_EMPTY, 0),
        ],
        start=1,
    ):
        entry = QueueEntry.objects.create(
            location=store,
            number=number,
            created_by=agent,
            arrived_at=started - timedelta(minutes=minutes),
        )
        Interaction.objects.create(
            entry=entry,
            agent=agent,
            origin=origin,
            started_at=started,
            ended_at=started + timedelta(minutes=2),
        )
    totals = store_report(Interaction.objects.all())
    assert totals["completed"] == 4 and totals["walk_ins_with_wait"] == 1
    assert totals["initial_wait"] == timedelta(minutes=8)
    only_walk_ins = Interaction.objects.filter(
        origin__in=[Interaction.Origin.WALK_IN_WAITING, Interaction.Origin.WALK_IN_EMPTY]
    )
    assert store_report(only_walk_ins)["initial_wait"] is None


@pytest.mark.django_db(transaction=True)
def test_report_uses_actual_local_date_when_clocks_move_back_across_midnight(settings):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    parent = Organization.objects.create(name="Synthetic A")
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
