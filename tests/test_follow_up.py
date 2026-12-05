"""Verify that reminders and actions use the same synthetic visit eligibility."""

from datetime import UTC, date, datetime, timedelta

import pytest
from django.db import DatabaseError
from django.urls import reverse
from test_visit_details import scenario as scenario
from test_visit_details import sign_in
from test_visit_retention import saved_visit

from shift_manager.accounts.models import Location, LocationGrant
from shift_manager.queue.follow_up import closure_expired_through
from shift_manager.queue.models import VisitDetails
from shift_manager.queue.retention import expires_on


@pytest.mark.parametrize(
    ("today", "months"),
    [
        (date(2028, 2, 29), 1),
        (date(2027, 2, 28), 1),
        (date(2028, 3, 30), 1),
        (date(2028, 3, 15), 1),
        (date(2028, 1, 1), 13),
    ],
)
def test_query_cutoff_is_the_inverse_of_calendar_expiry(today, months):
    boundary = closure_expired_through(today, months)
    assert expires_on(boundary, months) <= today
    assert expires_on(boundary + timedelta(days=1), months) > today


@pytest.mark.django_db
def test_reminders_are_store_local_private_and_dismissal_only_hides_the_notice(
    scenario, monkeypatch
):
    store, other_org_store, actor, colleague = scenario
    same_org_store = Location.objects.create(organization=store.organization, name="Synthetic East")
    store.timezone_name = "America/Los_Angeles"
    store.save(update_fields=["timezone_name"])
    now = datetime(2028, 3, 1, 1, tzinfo=UTC)  # February 29 in the store.
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    client = sign_in(actor)
    earlier = now - timedelta(days=1)
    due, final = saved_visit(
        store,
        actor,
        earlier,
        follow_up=True,
        next_contact=date(2028, 2, 29),
        notes="Private due note",
    )
    saved_visit(store, actor, earlier, follow_up=True, next_contact=date(2028, 2, 28))
    saved_visit(store, actor, earlier, follow_up=True, next_contact=date(2028, 3, 1))
    saved_visit(store, actor, earlier, follow_up=True)
    saved_visit(store, colleague, earlier, follow_up=True, next_contact=date(2028, 2, 29))
    for outside in (same_org_store, other_org_store):
        saved_visit(outside, actor, earlier, follow_up=True, next_contact=date(2028, 2, 29))
        assert (
            client.get(reverse("location-queue", args=[outside.pk]), secure=True).status_code == 403
        )
    path = reverse("location-queue", args=[store.pk])
    dismiss = reverse("dismiss-follow-up-reminder", args=[store.pk])
    response = client.get(path, secure=True)
    assert response.context["reminder"] == {"total": 4, "due": 1, "overdue": 1, "show_notice": True}
    assert b"Private due note" not in response.content
    assert "no-store" in response["Cache-Control"]
    assert client.get(dismiss, secure=True).status_code == 405
    assert client.post(dismiss, secure=True).status_code == 302
    assert due.details.follow_up
    assert client.get(path, secure=True).context["reminder"]["show_notice"] is False
    assert client.get(path, secure=True).context["reminder"]["total"] == 4
    snapshot = client.get(reverse("queue-snapshot", args=[store.pk]), secure=True)
    assert "reminder" not in snapshot.context.flatten()
    detail = reverse("my-visit", args=[store.pk, final.pk])
    assert client.post(detail, {"action": "resolve"}, secure=True).status_code == 302
    assert client.post(detail, {"action": "resolve"}, secure=True).status_code == 404
    assert client.get(path, secure=True).context["reminder"]["total"] == 3


@pytest.mark.django_db
def test_privacy_and_hidden_fields_exclude_follow_ups_before_cleanup(scenario, monkeypatch):
    store, _, actor, _ = scenario
    organization = store.organization
    organization.visit_retention_months = 1
    organization.save(update_fields=["visit_retention_months"])
    now = datetime(2028, 2, 29, 0, tzinfo=UTC)
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    client = sign_in(actor)
    paths = []
    for closed, privacy in (
        (datetime(2028, 1, 31, 23, tzinfo=UTC), VisitDetails.Privacy.ORDINARY),
        (now, VisitDetails.Privacy.BLOCKED),
        (now, VisitDetails.Privacy.RESTRICTED),
    ):
        _, intervention = saved_visit(
            store,
            actor,
            closed,
            privacy=privacy,
            follow_up=True,
            next_contact=now.date(),
            notes="Private excluded note",
        )
        paths.append(reverse("my-visit", args=[store.pk, intervention.pk]))

    queue = reverse("location-queue", args=[store.pk])
    pending = reverse("my-visits", args=[store.pk]) + "?pending=1"
    assert client.get(queue, secure=True).context["reminder"]["total"] == 0
    pending_body = client.get(pending, secure=True).content
    for detail in paths:
        assert detail.encode() not in pending_body
        assert b"Private excluded note" not in client.get(detail, secure=True).content
        assert client.post(detail, {"action": "resolve"}, secure=True).status_code == 404
    export = client.post(
        reverse("export-my-visits", args=[store.pk]), {"day": "2028-01-31"}, secure=True
    )
    assert export.status_code == 200
    assert b"Private excluded note" not in export.content
    assert b"2028-02-29" not in export.content
    assert VisitDetails.objects.filter(follow_up=True).count() == 3

    saved_visit(store, actor, now, follow_up=True, next_contact=now.date())
    organization.hidden_visit_fields = ["next_contact"]
    organization.save(update_fields=["hidden_visit_fields"])
    assert client.get(queue, secure=True).context["reminder"] == {"total": 1, "show_notice": False}
    assert b"Next contact date" not in client.get(pending + "&period=overdue", secure=True).content
    organization.hidden_visit_fields = ["follow_up"]
    organization.save(update_fields=["hidden_visit_fields"])
    assert client.get(queue, secure=True).context["reminder"] is None
    assert client.get(pending, secure=True).status_code == 404
    LocationGrant.objects.filter(location=store, user=actor).delete()
    assert (
        client.post(reverse("dismiss-follow-up-reminder", args=[store.pk]), secure=True).status_code
        == 403
    )


@pytest.mark.django_db
def test_reminder_database_error_does_not_break_queue(scenario, monkeypatch):
    store, _, actor, _ = scenario
    client = sign_in(actor)

    def unavailable(*args):
        raise DatabaseError("Synthetic reminder count failure")

    monkeypatch.setattr("shift_manager.queue.views.reminder", unavailable)
    response = client.get(reverse("location-queue", args=[store.pk]), secure=True)
    assert response.status_code == 200
    assert response.context["reminder"] is None
    assert b"My active visits" in response.content
