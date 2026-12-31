"""Verify that reminders and actions use the same synthetic visit eligibility."""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta

import pytest
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, connections
from django.urls import reverse
from django.views.debug import ExceptionReporter
from test_visit_details import scenario as scenario
from test_visit_details import sign_in, visit_reason
from test_visit_retention import saved_visit

from shift_manager.accounts.models import Location, LocationGrant, User
from shift_manager.accounts.recovery import RecoveryError, _follow_up_proofs, _reconcile_follow_ups
from shift_manager.queue.details import StandaloneTaskForm
from shift_manager.queue.follow_up import closure_expired_through, unassigned_follow_up_ids
from shift_manager.queue.models import FollowUpEvent, Interaction, VisitDetails
from shift_manager.queue.retention import expires_on
from shift_manager.queue.standalone import create_task


def saved_follow_up(*args, **fields):
    fields.setdefault("phone", "+12025550123")
    fields.setdefault("notes", "Confirm synthetic delivery")
    return saved_visit(*args, **fields)


@pytest.mark.django_db
def test_unassigned_follow_up_ids_apply_store_privacy_and_assignment_boundaries(scenario):
    store, outside, inactive, revoked = scenario
    organization = store.organization
    organization.visit_retention_months = 1
    organization.save(update_fields=["visit_retention_months"])
    same_org_store = Location.objects.create(organization=organization, name="Synthetic East")
    now = datetime(2028, 2, 29, 12, tzinfo=UTC)
    inactive.is_active = False
    inactive.save(update_fields=["is_active"])
    LocationGrant.objects.filter(
        location=store, user=revoked, role=LocationGrant.Role.AGENT
    ).delete()
    LocationGrant.objects.create(location=store, user=revoked, role=LocationGrant.Role.COORDINATOR)
    LocationGrant.objects.create(
        location=same_org_store, user=revoked, role=LocationGrant.Role.AGENT
    )
    assigned = User.objects.create_user(username="synthetic-assigned")
    LocationGrant.objects.create(location=store, user=assigned, role=LocationGrant.Role.AGENT)

    _, inactive_task = saved_follow_up(store, inactive, now, follow_up=True)
    _, historical_task = saved_follow_up(store, revoked, now, follow_up=True, phone="", notes="")
    saved_follow_up(store, assigned, now, follow_up=True)
    saved_follow_up(same_org_store, revoked, now, follow_up=True)
    saved_follow_up(outside, revoked, now, follow_up=True)
    saved_follow_up(store, revoked, now, follow_up=False)
    saved_follow_up(store, revoked, now - timedelta(days=29), follow_up=True)
    saved_follow_up(store, revoked, now + timedelta(days=1), follow_up=True)
    for privacy in (VisitDetails.Privacy.RESTRICTED, VisitDetails.Privacy.BLOCKED):
        saved_follow_up(store, revoked, now, follow_up=True, privacy=privacy)
    _, transfer = saved_follow_up(store, revoked, now, follow_up=True)
    transfer.transferred = True
    transfer.save(update_fields=["transferred"])
    _, open_task = saved_follow_up(store, revoked, now, follow_up=True)
    open_task.ended_at = None
    open_task.save(update_fields=["ended_at"])
    entry, previous = saved_follow_up(store, inactive, now, follow_up=True)
    Interaction.objects.create(entry=entry, agent=assigned, started_at=now)

    ids = unassigned_follow_up_ids(store, organization, now)
    assert set(ids) == {inactive_task.pk, historical_task.pk}
    assert previous.pk not in ids

    organization.hidden_visit_fields = ["follow_up"]
    organization.save(update_fields=["hidden_visit_fields"])
    assert not unassigned_follow_up_ids(store, organization, now).exists()


@pytest.mark.django_db
def test_recovery_keeps_only_proven_pending_assignments(scenario):
    store, _, actor, colleague = scenario
    first, _ = saved_follow_up(store, actor, datetime.now(UTC), follow_up=True)
    second, _ = saved_follow_up(store, colleague, datetime.now(UTC), follow_up=True)
    proofs = _follow_up_proofs()
    assert len(proofs) == 2
    reference = {"pending_follow_ups": list(proofs.values())}
    # The same commercial role can be re-issued after the database backup.
    second.details.follow_up_grant.delete()
    second.details.follow_up_grant = LocationGrant.objects.create(
        location=store, user=colleague, role=LocationGrant.Role.AGENT
    )
    second.details.save(update_fields=["follow_up_grant"])
    _reconcile_follow_ups(reference)
    first.details.refresh_from_db()
    second.details.refresh_from_db()
    assert first.details.follow_up_grant.user == actor
    assert second.details.follow_up and second.details.follow_up_grant_id is None
    with pytest.raises(RecoveryError):
        _reconcile_follow_ups({"pending_follow_ups": [None]})
    _reconcile_follow_ups({})
    first.details.refresh_from_db()
    assert first.details.follow_up and first.details.follow_up_grant_id is None


@pytest.mark.django_db
def test_reassigned_follow_up_is_operational_only(scenario):
    store, _, actor, colleague = scenario
    now = datetime.now(UTC)
    entry, final = saved_follow_up(
        store,
        actor,
        now,
        follow_up=True,
        next_contact=now.date(),
        customer_name="Fictional pseudonym",
        email="hidden@example.invalid",
        carrier="name:Private carrier",
    )
    recipient = LocationGrant.objects.get(user=colleague, location=store)
    VisitDetails.objects.filter(entry=entry).update(follow_up_grant=recipient)
    client = sign_in(colleague)
    original = sign_in(actor)
    history = reverse("my-visits", args=[store.pk])
    pending = history + "?pending=1"
    agenda = reverse("my-follow-up-agenda", args=[store.pk])
    detail = reverse("my-visit", args=[store.pk, final.pk])
    task = reverse("my-follow-up", args=[store.pk, final.pk])
    assert client.get(detail, secure=True).status_code == 404
    assert original.get(task, secure=True).status_code == 404
    assert original.post(detail, {"action": "resolve"}, secure=True).status_code == 404
    assert task.encode() not in client.get(history, secure=True).content
    assert task.encode() not in original.get(pending, secure=True).content
    for route in (pending, agenda):
        assert task.encode() in client.get(route, secure=True).content
        assert task.encode() in client.post(route, {"customer": "delivery"}, secure=True).content
        for term in ("pseudonym", "hidden@example.invalid"):
            result = client.post(route, {"customer": term}, secure=True)
            assert result.status_code == 200 and task.encode() not in result.content
    page = client.get(task, secure=True)
    assert page.status_code == 200
    assert "Confirm synthetic delivery" in page.text and "+12025550123" in page.text
    for private in ("Fictional pseudonym", "hidden@example.invalid", "Private carrier"):
        assert private not in page.text
    assert client.post(task, {"action": "resolve"}, secure=True).status_code == 302
    assert client.get(task, secure=True).status_code == 404
    assert FollowUpEvent.objects.get(entry=entry).actor == colleague
    assert Interaction.objects.get(pk=final.pk).agent == actor
    assert entry.created_by == actor


@pytest.mark.django_db
def test_own_task_projection_stays_minimal_on_direct_and_invalid_requests(scenario):
    store, _, actor, _ = scenario
    _, final = saved_follow_up(
        store,
        actor,
        datetime.now(UTC),
        follow_up=True,
        customer_name="Synthetic family",
        email="private@example.invalid",
        carrier="name:Private carrier",
    )
    client = sign_in(actor)
    history = reverse("my-visit", args=[store.pk, final.pk])
    task = reverse("my-follow-up", args=[store.pk, final.pk])
    assert (
        task.encode()
        in client.get(reverse("my-visits", args=[store.pk]) + "?pending=1", secure=True).content
    )
    assert "private@example.invalid" in client.get(history, secure=True).text
    for response in (
        client.get(task + "?origin=history", secure=True),
        client.post(task, {"action": "reschedule", "next_contact": "invalid"}, secure=True),
    ):
        assert "Confirm synthetic delivery" in response.text
        assert "Synthetic family" not in response.text
        assert (
            "private@example.invalid" not in response.text
            and "Private carrier" not in response.text
        )
        assert response.context["return_url"].endswith("?pending=1")


@pytest.mark.django_db
def test_task_projection_revokes_access_when_details_become_hidden(scenario):
    store, _, actor, colleague = scenario
    entry, final = saved_follow_up(store, actor, datetime.now(UTC), follow_up=True)
    grant = LocationGrant.objects.get(user=colleague, location=store)
    VisitDetails.objects.filter(entry=entry).update(follow_up_grant=grant)
    client = sign_in(colleague)
    task = reverse("my-follow-up", args=[store.pk, final.pk])
    store.organization.hidden_visit_fields = ["phone"]
    store.organization.save(update_fields=["hidden_visit_fields"])
    page = client.get(task, secure=True)
    assert page.status_code == 200
    assert "Confirm synthetic delivery" not in page.text and "+12025550123" not in page.text
    assert client.post(task, {"action": "reschedule"}, secure=True).status_code == 400
    pending = reverse("my-visits", args=[store.pk]) + "?pending=1"
    listing = client.get(pending, secure=True)
    assert "review=1" in listing.text and task not in listing.text
    review = client.get(pending + "&review=1", secure=True)
    assert task in review.text and "Confirm synthetic delivery" not in review.text
    assert (
        client.post(pending + "&review=1", {"customer": "delivery"}, secure=True).status_code == 404
    )
    store.organization.hidden_visit_fields = ["follow_up"]
    store.organization.save(update_fields=["hidden_visit_fields"])
    assert client.get(task, secure=True).status_code == 404
    assert client.post(task, {"action": "resolve"}, secure=True).status_code == 404
    assert VisitDetails.objects.get(entry=entry).follow_up


@pytest.mark.django_db
def test_unassigned_follow_up_ids_deny_mismatched_organization(scenario):
    store, outside, actor, _ = scenario
    now = datetime(2028, 2, 29, 12, tzinfo=UTC)
    saved_follow_up(store, actor, now, follow_up=True)
    with pytest.raises(PermissionDenied):
        unassigned_follow_up_ids(store, outside.organization, now)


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
    due, final = saved_follow_up(
        store,
        actor,
        earlier,
        follow_up=True,
        next_contact=date(2028, 2, 29),
        notes="Private due note",
    )
    saved_follow_up(store, actor, earlier, follow_up=True, next_contact=date(2028, 2, 28))
    saved_follow_up(store, actor, earlier, follow_up=True, next_contact=date(2028, 3, 1))
    saved_follow_up(store, actor, earlier, follow_up=True)
    saved_follow_up(store, colleague, earlier, follow_up=True, next_contact=date(2028, 2, 29))
    for outside in (same_org_store, other_org_store):
        saved_follow_up(outside, actor, earlier, follow_up=True, next_contact=date(2028, 2, 29))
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
    assert snapshot.context["reminder"]["total"] == 4
    assert b"Follow-ups pending: 4" in snapshot.content
    detail = reverse("my-visit", args=[store.pk, final.pk])
    assert client.post(detail, {"action": "resolve"}, secure=True).status_code == 302
    assert client.post(detail, {"action": "resolve"}, secure=True).status_code == 404
    assert client.get(path, secure=True).context["reminder"]["total"] == 3
    assert (
        client.get(reverse("queue-snapshot", args=[store.pk]), secure=True).context["reminder"][
            "total"
        ]
        == 3
    )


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
        _, intervention = saved_follow_up(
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

    saved_follow_up(store, actor, now, follow_up=True, next_contact=now.date())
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
    assert b'name="action" value="enqueue"' in response.content
    snapshot = client.get(reverse("queue-snapshot", args=[store.pk]), secure=True)
    assert snapshot.status_code == 200
    assert snapshot.context["reminder"] is None
    assert b'name="action" value="enqueue"' in snapshot.content


@pytest.mark.django_db
def test_personal_week_uses_store_calendar_and_links_only_owned_tasks(scenario, monkeypatch):
    store, _, actor, colleague = scenario
    store.timezone_name = "America/Los_Angeles"
    store.save(update_fields=["timezone_name"])
    now = datetime(2029, 1, 1, 1, tzinfo=UTC)  # Sunday, December 31 in the store.
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    client = sign_in(actor)
    _, ending = saved_follow_up(store, actor, now, follow_up=True, next_contact=date(2028, 12, 31))
    _, following = saved_follow_up(store, actor, now, follow_up=True, next_contact=date(2029, 1, 1))
    saved_follow_up(store, actor, now, follow_up=True)
    saved_follow_up(store, colleague, now, follow_up=True, next_contact=date(2028, 12, 31))
    url = reverse("my-follow-up-agenda", args=[store.pk])
    response = client.get(url, secure=True)
    assert response.context["day"] == date(2028, 12, 31)
    days = response.context["days"]
    assert [day for day, _, _ in days] == [date(2028, 12, day) for day in range(25, 32)]
    assert [count for _, count, _ in days] == [0] * 6 + [1]
    assert list(response.context["contacts"]) == [(ending.pk, ending.entry.number)]
    next_week = client.get(response.context["next"], secure=True)
    assert next_week.context["days"][0][:2] == (date(2029, 1, 1), 1)
    assert next_week.context["days"][-1][0] == date(2029, 1, 7)
    monday = client.get(next_week.context["days"][0][2], secure=True)
    assert list(monday.context["contacts"]) == [(following.pk, following.entry.number)]
    assert client.get(next_week.context["today"], secure=True).context["day"] == date(2028, 12, 31)
    assert client.get(url, {"day": "2028-02-29"}, secure=True).context["day"] == date(2028, 2, 29)
    assert client.get(url, {"day": "2029-02-29"}, secure=True).status_code == 404
    assert b'type="date" id="agenda-day-input" name="day" value="2028-12-31"' in response.content
    assert b"period=today" in response.content
    assert b"period=upcoming" in response.content
    pending = reverse("my-visits", args=[store.pk])
    _, later = saved_follow_up(store, actor, now, follow_up=True, next_contact=date(2029, 1, 3))
    saved_follow_up(store, colleague, now, follow_up=True, next_contact=date(2029, 1, 2))
    upcoming = client.get(pending, {"pending": "1", "period": "upcoming"}, secure=True)
    assert [item.pk for item in upcoming.context["page"]] == [following.pk, later.pk]
    assert b"period=overdue" in response.content
    assert b"period=unscheduled" in response.content


@pytest.mark.django_db
def test_search_notes_only_in_authorized_visits_before_counts(scenario, monkeypatch):
    store, outside, actor, colleague = scenario
    now = datetime(2028, 2, 29, 11, tzinfo=UTC)
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    client = sign_in(actor)
    store.organization.visit_retention_months = 1
    store.organization.save(update_fields=["visit_retention_months"])
    data = {"notes": "Synthetic iPhone delivery", "follow_up": True, "next_contact": now.date()}
    _, final = saved_follow_up(store, actor, now, **data)
    saved_follow_up(store, actor, now, follow_up=True, next_contact=now.date())
    saved_follow_up(store, colleague, now, **data)
    saved_follow_up(outside, actor, now, **data)
    saved_follow_up(store, actor, now - timedelta(days=40), **data)
    for privacy in [VisitDetails.Privacy.BLOCKED, VisitDetails.Privacy.RESTRICTED]:
        saved_follow_up(store, actor, now, privacy=privacy, **data)

    history = reverse("my-visits", args=[store.pk])
    agenda = reverse("my-follow-up-agenda", args=[store.pk])
    payload = {"customer": "iphone"}
    for url in (history, history + "?pending=1&period=today", agenda):
        result = client.post(url, payload, secure=True)
        route = "my-visit" if url == history else "my-follow-up"
        address = reverse(route, args=[store.pk, final.pk]).encode()
        assert result.status_code == 200 and address in result.content
        assert b"Synthetic iPhone delivery" not in result.content
        assert "no-store" in result["Cache-Control"]
        assert result.wsgi_request.sensitive_post_parameters == "__ALL__"
        assert all(
            b"iphone" not in value
            for value in re.findall(rb'(?:href|action)="([^"]+)"', result.content)
        )
        if url == agenda:
            assert result.context["total"] == result.context["day_total"] == 1
            assert list(result.context["contacts"]) == [(final.pk, final.entry.number)]
        else:
            assert result.context["page"].paginator.count == 1

    assert (
        client.post(history + "?pending=1&period=overdue", payload, secure=True)
        .context["page"]
        .paginator.count
        == 0
    )
    assert client.post(agenda, {"customer": "x"}, secure=True).status_code == 400
    assert (
        client.post(
            reverse("my-follow-up-agenda", args=[outside.pk]), payload, secure=True
        ).status_code
        == 403
    )
    store.organization.hidden_visit_fields = ["notes"]
    store.organization.save(update_fields=["hidden_visit_fields"])
    for url in (history, history + "?pending=1", agenda):
        result = client.post(url, payload, secure=True)
        route = "my-visit" if url == history else "my-follow-up"
        address = reverse(route, args=[store.pk, final.pk]).encode()
        assert result.status_code == 200 and address not in result.content
        assert "Notes" not in result.context["search"].fields["customer"].label
        if url == agenda:
            assert result.context["total"] == 0
        else:
            assert result.context["page"].paginator.count == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("kind", "number"),
    [
        ("dni", "00000000T"),
        ("nie", "Z0000000M"),
        ("cif", "B00000000"),
        ("passport", "AB-00.01"),
        ("foreign_id", "識別 ０１"),
        ("other", "A/01"),
    ],
)
def test_document_search_respects_effective_visibility_on_all_personal_lists(
    scenario, monkeypatch, kind, number
):
    store, _, actor, colleague = scenario
    now = datetime(2028, 2, 29, 11, tzinfo=UTC)
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    client = sign_in(actor)
    organization = store.organization
    organization.visit_retention_months = 1
    organization.save(update_fields=["visit_retention_months"])
    data = {
        "document_type": kind,
        "document_number": number,
        "customer_type": "business" if kind == "cif" else "residential",
        "notes": "Synthetic follow-up",
        "follow_up": True,
        "next_contact": now.date(),
    }
    _, final = saved_visit(store, actor, now, **data)
    saved_visit(store, colleague, now, **data)
    saved_visit(store, actor, now - timedelta(days=40), **data)
    saved_visit(store, actor, now, privacy=VisitDetails.Privacy.RESTRICTED, **data)
    history = reverse("my-visits", args=[store.pk])
    agenda = reverse("my-follow-up-agenda", args=[store.pk])
    for hidden in ([], ["customer_type"], ["document_number"], ["document_type"]):
        organization.hidden_visit_fields = hidden
        organization.save(update_fields=["hidden_visit_fields"])
        visible = not hidden or (hidden == ["customer_type"] and kind != "cif")
        for url in (history, history + "?pending=1&period=today", agenda):
            result = client.post(url, {"customer": number}, secure=True)
            route = "my-visit" if url == history else "my-follow-up"
            detail = reverse(route, args=[store.pk, final.pk]).encode()
            assert result.status_code == 200 and (detail in result.content) == visible
            assert "no-store" in result["Cache-Control"]
            if url == agenda:
                assert result.context["total"] == result.context["day_total"] == int(visible)
            else:
                assert result.context["page"].paginator.count == int(visible)


@pytest.mark.django_db
def test_search_failures_keep_personal_terms_out_of_logs_and_reports(scenario, monkeypatch, caplog):
    store, _, actor, _ = scenario
    client = sign_in(actor)
    client.raise_request_exception = False
    # HTML diagnostics include source lines around the exception.
    term = f"synthetic-private-search-{store.pk}"

    def unavailable(*args, **kwargs):
        raise DatabaseError(f"Failed lookup for {term}")

    def unexpected(*args, **kwargs):
        raise RuntimeError("Synthetic search failure")

    for route in ("my-visits", "my-follow-up-agenda"):
        url = reverse(route, args=[store.pk])
        monkeypatch.setattr("shift_manager.queue.search.VisitSearchForm.is_valid", unavailable)
        failed = client.post(url, {"customer": term}, secure=True)
        assert failed.status_code == 503
        assert term.encode() not in failed.content
        assert "no-store" in failed["Cache-Control"]

        monkeypatch.setattr("shift_manager.queue.search.VisitSearchForm.is_valid", unexpected)
        error = client.post(url, {"customer": term}, secure=True)
        assert error.status_code == 500
        reporter = ExceptionReporter(error.wsgi_request, *error.exc_info)
        assert term not in reporter.get_traceback_text()
        assert term not in reporter.get_traceback_html()
    assert any(record.name == "django.request" for record in caplog.records)
    assert term not in caplog.text


@pytest.mark.django_db
def test_personal_agenda_search_pages_use_post_and_keep_safe_day(scenario, monkeypatch):
    store, _, actor, _ = scenario
    now = datetime(2028, 2, 29, 11, tzinfo=UTC)
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    client = sign_in(actor)
    for _ in range(26):
        _, final = saved_follow_up(store, actor, now, follow_up=True, next_contact=now.date())
    url = reverse("my-follow-up-agenda", args=[store.pk]) + "?day=2028-02-29"
    payload = {"customer": "delivery"}
    first = client.post(url, payload, secure=True)
    assert first.context["contacts"].paginator.count == 26
    assert b'form="visit-search" name="page" value="2"' in first.content
    assert (
        f'type="submit" formaction="{first.context["base_url"]}">Search visits</button>'.encode()
        in first.content
    )
    second = client.post(url, payload | {"page": 2}, secure=True)
    assert list(second.context["contacts"]) == [(final.pk, final.entry.number)]
    assert b'origin=agenda&amp;day=2028-02-29"' in second.content
    assert second.context["list_url"] == url
    assert client.post(url, {"customer": "missing"}, secure=True).context["day_total"] == 0
    # The date control submits a POST without adding customer data to the URL.
    selected = client.post(
        reverse("my-follow-up-agenda", args=[store.pk]),
        {**payload, "day": "2028-02-29"},
        secure=True,
    )
    assert selected.context["day_total"] == 26 and selected.context["list_url"] == url
    assert b'form="visit-search" formaction=' in selected.content
    assert not any(
        b"delivery" in value
        for value in re.findall(rb'(?:href|action)="([^"]+)"', selected.content)
    )
    next_week = client.post(selected.context["next"], payload, secure=True)
    assert next_week.context["day_total"] == 0
    assert next_week.context["day"] == date(2028, 3, 7)
    assert (
        client.post(url, {**payload, "day": "2028-02-28"}, secure=True).context["day_total"] == 26
    )


@pytest.mark.django_db
def test_store_agenda_requires_explicit_admin_and_only_discloses_counts(scenario, monkeypatch):
    store, outside, actor, colleague = scenario
    admin = User.objects.create_user(username="synthetic-store-admin")
    coordinator = User.objects.create_user(username="synthetic-coordinator")
    root = User.objects.create_user(username="synthetic-platform-admin", is_superuser=True)
    LocationGrant.objects.create(
        location=store, user=coordinator, role=LocationGrant.Role.COORDINATOR
    )
    grant = LocationGrant.objects.create(
        location=store, user=admin, role=LocationGrant.Role.LOCATION_ADMIN
    )
    now = datetime(2028, 2, 29, 11, tzinfo=UTC)
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    staff = {"follow_up": True, "next_contact": now.date(), "notes": "Private synthetic team note"}
    _, final = saved_follow_up(store, actor, now, **staff)
    saved_follow_up(store, colleague, now, **staff)
    saved_follow_up(store, colleague, now, **staff, privacy=VisitDetails.Privacy.BLOCKED)
    saved_follow_up(outside, colleague, now, **staff)
    outside_agent = User.objects.create_user(username="synthetic-outside-only")
    LocationGrant.objects.create(
        location=outside, user=outside_agent, role=LocationGrant.Role.AGENT
    )
    saved_follow_up(outside, outside_agent, now, **staff)

    url = reverse("store-follow-up-agenda", args=[store.pk])
    response = sign_in(admin).get(url, secure=True)
    assert b'id="visit-search"' not in response.content
    assert response.context["agent_counts"] == [(actor.username, 1), (colleague.username, 1)]
    assert response.context["total"] == response.context["day_total"] == 2
    assert outside_agent.username.encode() not in response.content
    assert b"Private synthetic team note" not in response.content
    assert reverse("my-visit", args=[store.pk, final.pk]).encode() not in response.content
    client = sign_in(admin)
    assert client.post(url, {}, secure=True).status_code == 405
    personal = reverse("my-follow-up-agenda", args=[store.pk])
    assert client.get(personal, secure=True).status_code == 403
    selected = client.get(url, {"day": "2028-02-29", "agent": colleague.pk}, secure=True)
    assert selected.context["agent_counts"] == [(colleague.username, 1)]
    assert b'type="date" id="agenda-day-input" name="day" value="2028-02-29"' in selected.content
    assert f'<option value="{colleague.pk}" selected>'.encode() in selected.content
    assert client.get(selected.context["next"], secure=True).context["selected_agent"] == str(
        colleague.pk
    )
    assert client.get(url, {"agent": outside_agent.pk}, secure=True).status_code == 404
    other_store_url = reverse("store-follow-up-agenda", args=[outside.pk])
    assert client.get(other_store_url, secure=True).status_code == 403
    for denied in (actor, coordinator, root):
        assert sign_in(denied).get(url, secure=True).status_code == 403

    LocationGrant.objects.filter(location=store, user=colleague).delete()
    assert client.get(url, {"agent": colleague.pk}, secure=True).status_code == 404
    assert client.get(url, secure=True).context["total"] == 1
    organization = store.organization
    organization.hidden_visit_fields = ["next_contact"]
    organization.save(update_fields=["hidden_visit_fields"])
    assert client.get(url, secure=True).status_code == 404
    organization.hidden_visit_fields = []
    organization.save(update_fields=["hidden_visit_fields"])
    grant.delete()
    assert client.get(url, secure=True).status_code == 403


@pytest.mark.django_db
def test_hidden_company_identifier_cannot_reappear_through_follow_up_counts(scenario, monkeypatch):
    store, outside, actor, colleague = scenario
    now = datetime(2028, 2, 29, 11, tzinfo=UTC)
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    client = sign_in(actor)
    data = {
        "customer_type": "business",
        "document_type": "cif",
        "document_number": "A00000000",
        "notes": "Synthetic next action",
        "next_contact": now.date(),
        "follow_up": True,
    }
    ticket, intervention = saved_visit(store, actor, now, **data)
    saved_visit(store, colleague, now, **data)
    saved_visit(outside, actor, now, **data)
    queue = reverse("location-queue", args=[store.pk])
    agenda = reverse("my-follow-up-agenda", args=[store.pk])
    history = reverse("my-visits", args=[store.pk])
    detail = reverse("my-visit", args=[store.pk, intervention.pk])

    for hidden, expected in (([], 1), (["customer_type"], 0), ([], 1)):
        store.organization.hidden_visit_fields = hidden
        store.organization.save(update_fields=["hidden_visit_fields"])
        assert client.get(queue, secure=True).context["reminder"]["total"] == expected
        assert client.get(agenda, secure=True).context["day_total"] == expected
        pending = client.get(history, {"pending": "1", "period": "today"}, secure=True)
        assert pending.context["page"].paginator.count == expected
        task = reverse("my-follow-up", args=[store.pk, intervention.pk])
        assert (task.encode() in pending.content) == bool(expected)
        result = client.post(history, {"customer": "A00000000"}, secure=True)
        assert result.context["page"].paginator.count == expected
        assert (b"A00000000" in client.get(detail, secure=True).content) == bool(expected)
        assert ticket.details.follow_up

    assert client.get(reverse("my-visits", args=[outside.pk]), secure=True).status_code == 403
    assert sign_in(colleague).get(detail, secure=True).status_code == 404


@pytest.mark.django_db
@pytest.mark.parametrize("hidden", ["phone", "notes", "follow_up", "next_contact"])
def test_hidden_fields_cannot_restore_pending_matches_or_date_filters(
    scenario, monkeypatch, hidden
):
    store, _, actor, _ = scenario
    now = datetime(2028, 2, 29, 11, tzinfo=UTC)
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    client = sign_in(actor)
    ticket, final = saved_follow_up(
        store,
        actor,
        now,
        next_contact=now.date(),
        follow_up=True,
        customer_name="Synthetic contact",
    )
    history = reverse("my-visits", args=[store.pk])
    payload = {"customer": "Synthetic contact"}
    today = history + "?pending=1&period=today"
    visible = client.post(today, payload, secure=True)
    assert visible.context["page"].paginator.count == 1

    store.organization.hidden_visit_fields = [hidden]
    store.organization.save(update_fields=["hidden_visit_fields"])
    queue = client.get(reverse("location-queue", args=[store.pk]), secure=True)
    reminder = queue.context["reminder"]
    agenda = client.get(reverse("my-follow-up-agenda", args=[store.pk]), secure=True)
    # A hidden date must ignore the filter. With visible dates, the filter must
    # include the fixture so a policy bypass cannot hide behind an empty period.
    target = history + "?pending=1&period=overdue" if hidden == "next_contact" else today
    pending = client.post(target, payload, secure=True)
    if hidden in {"follow_up", "next_contact"}:
        assert agenda.status_code == 404
        assert not queue.context["shell_agenda_visible"]
        if hidden == "follow_up":
            assert reminder is None and pending.status_code == 404
            assert not queue.context["shell_pending_visible"]
        else:
            assert reminder == {"total": 1, "show_notice": False}
            assert pending.context["page"].paginator.count == 1
            assert not pending.context["period"] and not pending.context["show_next_contact"]
    else:
        assert reminder["total"] == agenda.context["day_total"] == 0
        assert pending.context["period"] == "today"
        assert pending.context["page"].paginator.count == 0
    detail = reverse("my-visit", args=[store.pk, final.pk])
    assert client.post(
        detail, {"action": "reschedule", "next_contact": "2028-03-01"}, secure=True
    ).status_code == (404 if hidden == "follow_up" else 400)
    ticket.details.refresh_from_db()
    assert ticket.details.next_contact == now.date() and ticket.details.follow_up


@pytest.mark.django_db
def test_incomplete_follow_ups_are_not_counted_but_can_be_resolved(scenario, monkeypatch):
    store, _, actor, colleague = scenario
    now = datetime(2028, 2, 29, 11, tzinfo=UTC)
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    client = sign_in(actor)
    valid, valid_intervention = saved_follow_up(
        store, actor, now, follow_up=True, next_contact=now.date()
    )
    old, old_intervention = saved_visit(
        store, actor, now, follow_up=True, next_contact=now.date(), notes="___..."
    )
    queue = reverse("location-queue", args=[store.pk])
    pending = reverse("my-visits", args=[store.pk]) + "?pending=1"
    agenda = reverse("my-follow-up-agenda", args=[store.pk])
    detail = reverse("my-visit", args=[store.pk, old_intervention.pk])
    assert client.get(queue, secure=True).context["reminder"]["total"] == 1
    assert detail.encode() not in client.get(pending, secure=True).content
    task = reverse("my-follow-up", args=[store.pk, old_intervention.pk])
    assert task.encode() in client.get(pending + "&review=1", secure=True).content
    assert list(client.get(agenda, secure=True).context["contacts"]) == [
        (valid_intervention.pk, valid.number)
    ]
    assert sign_in(colleague).post(detail, {"action": "resolve"}, secure=True).status_code == 404
    assert b'name="next_contact"' not in client.get(detail, secure=True).content
    assert (
        client.post(
            detail, {"action": "reschedule", "next_contact": "2028-03-01"}, secure=True
        ).status_code
        == 400
    )
    assert client.post(detail, {"action": "resolve"}, secure=True).status_code == 302
    old.details.refresh_from_db()
    assert not old.details.follow_up
    assert old.details.notes == "___..."
    organization = store.organization
    organization.hidden_visit_fields = ["phone"]
    organization.save(update_fields=["hidden_visit_fields"])
    assert client.get(queue, secure=True).context["reminder"]["total"] == 0
    assert client.get(agenda, secure=True).context["total"] == 0
    assert valid.details.follow_up
    organization.hidden_visit_fields = ["follow_up"]
    organization.save(update_fields=["hidden_visit_fields"])
    valid_detail = reverse("my-visit", args=[store.pk, valid_intervention.pk])
    assert client.post(valid_detail, {"action": "resolve"}, secure=True).status_code == 404
    valid.details.refresh_from_db()
    assert valid.details.follow_up


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("fields", "eligible"),
    [
        ({"phone": "+34 000 000 000", "notes": "Confirmar"}, True),
        ({"phone": "letters", "notes": "Confirmar"}, False),
        ({"phone": "000000000", "notes": "Confirmar"}, False),
        ({"phone": "+12025550123", "notes": "_ !!!"}, False),
        ({"document_type": "dni", "document_number": "00000000T", "notes": "Revisar"}, True),
        ({"document_type": "nie", "document_number": "Z0000000M", "notes": "Revisar"}, True),
        (
            {
                "customer_type": "business",
                "document_type": "cif",
                "document_number": "A00000000",
                "notes": "Revisar",
            },
            True,
        ),
        ({"document_type": "dni", "document_number": "ABC", "notes": "Revisar"}, False),
        ({"email": "fictional@example.invalid", "notes": "Revisar"}, False),
        ({"document_type": "passport", "document_number": "AB-01", "notes": "Revisar"}, True),
        ({"document_type": "foreign_id", "document_number": "識別 ０１", "notes": "Revisar"}, True),
        ({"document_type": "other", "document_number": "A/01", "notes": "Revisar"}, True),
        ({"phone": "+12025550123", "notes": "É"}, True),
        ({"phone": "+12025550123", "notes": "確認"}, True),
        ({"phone": "+12025550123", "notes": "— … _"}, False),
        ({"phone": "+12025550123", "notes": "📞"}, False),
    ],
)
def test_form_and_persisted_task_eligibility_agree(scenario, monkeypatch, fields, eligible):
    from shift_manager.queue.details import VisitForm

    store, _, actor, _ = scenario
    now = datetime(2028, 2, 29, 11, tzinfo=UTC)
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    category = visit_reason(store)
    form = VisitForm(
        data={**fields, "follow_up": True, "category": category.pk}, organization=store.organization
    )
    assert form.is_valid() is eligible
    saved_visit(store, actor, now, follow_up=True, next_contact=now.date(), **fields)
    response = sign_in(actor).get(reverse("location-queue", args=[store.pk]), secure=True)
    assert response.context["reminder"]["total"] == int(eligible)


@pytest.mark.django_db
def test_existing_shape_valid_document_remains_resolvable_without_rewriting(scenario, monkeypatch):
    from shift_manager.queue.details import VisitForm

    store, _, actor, _ = scenario
    now = datetime(2028, 2, 29, 11, tzinfo=UTC)
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    data = {"document_type": "dni", "document_number": "00000000A", "notes": "Synthetic action"}
    task, intervention = saved_visit(store, actor, now, follow_up=True, **data)
    client = sign_in(actor)
    form = VisitForm(
        data={**data, "follow_up": True, "category": visit_reason(store).pk},
        organization=store.organization,
    )
    assert not form.is_valid()
    assert "document_number" in form.errors
    url = reverse("my-visit", args=[store.pk, intervention.pk])
    assert client.post(url, {"action": "resolve"}, secure=True).status_code == 302
    assert VisitDetails.objects.get(entry=task).document_number == "00000000A"


@pytest.mark.django_db
def test_follow_up_return_is_canonical_and_preserves_day_period_and_page(scenario, monkeypatch):
    store, outside, actor, _ = scenario
    now = datetime(2028, 2, 29, 11, tzinfo=UTC)
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    client = sign_in(actor)
    _, final = saved_follow_up(store, actor, now, follow_up=True, next_contact=now.date())
    args = [store.pk]
    detail = reverse("my-visit", args=[*args, final.pk])
    agenda = reverse("my-follow-up-agenda", args=args)
    visits = reverse("my-visits", args=args)
    from_agenda = detail + "?origin=agenda&day=2028-02-29&page=2"
    assert client.get(from_agenda, secure=True).context["return_url"] == (
        agenda + "?day=2028-02-29&page=2"
    )
    rejected = client.post(
        from_agenda, {"action": "reschedule", "next_contact": "invalid"}, secure=True
    )
    assert rejected.status_code == 400
    assert rejected.context["return_url"] == agenda + "?day=2028-02-29&page=2"
    result = client.post(
        from_agenda, {"action": "reschedule", "next_contact": "2028-03-01"}, secure=True
    )
    assert result.url == agenda + "?day=2028-02-29&page=2"
    assert client.get(agenda, {"day": "2028-03-01"}, secure=True).context["day_total"] == 1

    from_pending = detail + "?origin=pending&period=upcoming&page=3&return=https://example.test/"
    response = client.get(from_pending, secure=True)
    assert response.context["return_url"] == visits + "?pending=1&period=upcoming&page=3"
    assert client.post(from_pending, {"action": "resolve"}, secure=True).url == (
        visits + "?pending=1&period=upcoming&page=3"
    )
    assert (
        client.get(detail + "?origin=agenda&day=//example.test", secure=True).context["return_url"]
        == visits
    )
    outside_detail = reverse("my-visit", args=[outside.pk, final.pk])
    assert client.get(outside_detail + "?origin=agenda", secure=True).status_code == 403
    LocationGrant.objects.filter(location=store, user=actor).delete()
    assert client.get(from_agenda, secure=True).status_code == 403


@pytest.mark.django_db
def test_clearing_contact_date_returns_existing_follow_up_to_unscheduled(scenario, monkeypatch):
    store, _, actor, _ = scenario
    now = datetime(2028, 2, 29, 11, tzinfo=UTC)
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    client = sign_in(actor)
    entry, final = saved_follow_up(store, actor, now, follow_up=True, next_contact=now.date())
    detail = reverse("my-visit", args=[store.pk, final.pk])
    agenda = reverse("my-follow-up-agenda", args=[store.pk])
    visits = reverse("my-visits", args=[store.pk])
    record = VisitDetails.objects.filter(entry=entry)
    before = record.values().get()
    day = now.date().isoformat()
    assert client.get(agenda, {"day": day}, secure=True).context["day_total"] == 1

    cleared = client.post(
        detail + f"?origin=agenda&day={day}",
        {"action": "reschedule", "next_contact": ""},
        secure=True,
    )

    assert cleared.status_code == 302
    assert cleared.url == f"{agenda}?day={day}"
    assert record.values().get() == {**before, "next_contact": None}
    assert client.get(agenda, {"day": day}, secure=True).context["day_total"] == 0
    pending = client.get(visits, {"pending": "1", "period": "unscheduled"}, secure=True)
    assert final in pending.context["page"].object_list


@pytest.mark.django_db(transaction=True)
def test_pending_and_reports_keep_export_on_history_only(scenario, monkeypatch):
    store, _, actor, _ = scenario
    now = datetime(2028, 2, 29, 11, tzinfo=UTC)
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    client = sign_in(actor)
    _, item = saved_follow_up(store, actor, now, follow_up=True)
    history = reverse("my-visits", args=[store.pk])
    report = reverse("daily-report", args=[store.pk])
    export = reverse("export-my-visits", args=[store.pk])
    pending = client.get(history + "?pending=1&period=unscheduled", secure=True)
    assert b"<h1>Pending follow-ups" in pending.content
    assert b'?origin=pending&amp;period=unscheduled&amp;page=1"' in pending.content
    assert item in pending.context["page"].object_list
    assert export.encode() not in pending.content
    assert f'href="{history}">History</a>'.encode() in client.get(report, secure=True).content
    history_response = client.get(history, secure=True)
    assert f'action="{export}"'.encode() in history_response.content
    assert b"Transferred interventions are excluded." in history_response.content


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("route", ["my-visits", "my-follow-up-agenda", "pending", "my-visit"])
@pytest.mark.parametrize("change", ["notes", "retention"])
def test_visit_reads_reject_results_after_policy_change(scenario, monkeypatch, route, change):
    from shift_manager.queue import agenda, details

    store, _, actor, _ = scenario
    now = datetime(2028, 2, 29, 11, tzinfo=UTC)
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    admin = sign_in(User.objects.create_user(username="synthetic-root", is_superuser=True))
    client = sign_in(actor)
    _, final = saved_follow_up(
        store, actor, now - timedelta(days=40), follow_up=True, next_contact=now.date()
    )
    path = reverse("visit-fields", args=[store.organization_id])
    detail = reverse("my-visit", args=[store.pk, final.pk])
    if route == "my-visit":
        url, request, data = detail, client.get, {}
        marker = b"Confirm synthetic delivery"
    else:
        url = reverse("my-visits" if route == "pending" else route, args=[store.pk])
        if route == "pending":
            url += "?pending=1"
        request, data = client.post, {"customer": "delivery"}
        if route in {"pending", "my-follow-up-agenda"}:
            detail = reverse("my-follow-up", args=[store.pk, final.pk])
        marker = detail.encode()
    assert marker in request(url, data, secure=True).content

    def change_policy():
        try:
            if change == "retention":
                return admin.post(
                    reverse("visit-retention", args=[store.organization_id]),
                    {"visit_retention_months": "1"},
                    secure=True,
                ).status_code
            visible = [name for name in details.FIELD_LABELS if name != "notes"]
            return admin.post(path, {"visible": visible}, secure=True).status_code
        finally:
            connections.close_all()

    view = agenda if route == "my-follow-up-agenda" else details
    original = view.render

    def before_render(*args, **kwargs):
        with ThreadPoolExecutor(max_workers=1) as pool:
            assert pool.submit(change_policy).result(timeout=10) == 302
        return original(*args, **kwargs)

    monkeypatch.setattr(view, "render", before_render)
    actual = request(url, data, secure=True)
    assert actual.status_code == 403
    assert marker not in actual.content
    assert b"delivery" not in actual.content
    monkeypatch.setattr(view, "render", original)
    after = request(url, data, secure=True)
    assert after.status_code == 200 and marker not in after.content


@pytest.mark.django_db
@pytest.mark.parametrize(
    "identifier",
    [
        {"phone": "+1 (202) 555-0123"},
        {"document_type": "dni", "document_number": "00000000T"},
        {"document_type": "passport", "document_number": "SYNTH-42"},
    ],
)
@pytest.mark.parametrize(
    "schedule",
    [
        {},
        {"next_contact": "2028-02-29"},
        {"next_contact": "2028-02-29", "contact_time": "12:45"},
    ],
)
def test_standalone_task_validates_contact_and_schedule_without_a_visit(
    scenario, identifier, schedule
):
    store, _, _, _ = scenario
    form = StandaloneTaskForm(
        {**identifier, **schedule, "notes": "Confirmar entrega"},
        organization=store.organization,
        created_on=date(2028, 1, 31),
        today=date(2028, 1, 31),
    )
    assert form.is_valid(), form.errors
    assert bool(form.cleaned_data["next_contact"]) == bool(schedule)
    assert bool(form.cleaned_data["contact_time"]) == ("contact_time" in schedule)
    assert not form.cleaned_data["customer_name"]
    assert not store.queueentry_set.exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "override",
    [
        {"phone": ""},
        {"phone": "0000000"},
        {"document_type": "dni", "document_number": "00000000A"},
        {"document_type": "cif", "document_number": "A00000000"},
        {"notes": "?!…"},
        {"notes": "x" * 501},
        {"next_contact": "2027-02-29"},
        {"contact_time": "09:30"},
    ],
)
def test_standalone_task_rejects_invalid_contact_note_and_schedule(scenario, override):
    store, _, _, _ = scenario
    data = {"notes": "Confirmar entrega", "phone": "+12025550123", **override}
    assert not StandaloneTaskForm(
        data, organization=store.organization, created_on=date(2028, 1, 31), today=date(2028, 1, 31)
    ).is_valid()
    assert not store.queueentry_set.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("hidden", ["follow_up", "phone", "notes", "customer_name", "next_contact"])
def test_standalone_task_rejects_stale_forms_after_visibility_changes(scenario, hidden):
    store, _, _, _ = scenario
    org = store.organization
    org.hidden_visit_fields = [hidden]
    data = {
        "notes": "Confirmar entrega",
        "phone": "+12025550123",
        "customer_name": "Synthetic",
        "next_contact": "2028-02-29",
        "contact_time": "12:45",
    }
    form = StandaloneTaskForm(
        data, organization=org, created_on=date(2028, 1, 31), today=date(2028, 1, 31)
    )
    assert not form.is_valid()
    assert hidden not in form.fields
    if hidden == "next_contact":
        assert "contact_time" not in form.fields
    assert not store.queueentry_set.exists()


@pytest.mark.django_db
def test_standalone_task_warns_at_local_expiry_and_rechecks_period(scenario):
    store, _, _, _ = scenario
    organization = store.organization
    organization.visit_retention_months = 1
    data = {"notes": "Confirmar entrega", "phone": "+12025550123"}
    anchor = date(2028, 1, 31)

    def form(day, *, today=anchor, confirmation=""):
        return StandaloneTaskForm(
            {**data, "next_contact": day, "confirm_expiry": confirmation},
            organization=organization,
            created_on=anchor,
            today=today,
        )

    assert form("").is_valid()
    assert form("2028-02-28").is_valid()
    warning = form("2028-02-29")
    assert not warning.is_valid()
    assert "confirm_expiry" in warning.errors
    assert "2028-02-29" in warning.fields["confirm_expiry"].label
    confirmation = warning.fields["confirm_expiry"].choices[0][0]
    assert form("2028-02-29", confirmation=confirmation).is_valid()
    assert not form("2028-03-01", confirmation=confirmation).is_valid()
    assert not form("", today=date(2028, 2, 29)).is_valid()
    assert not form("2028-02-29", today=date(2028, 2, 29), confirmation=confirmation).is_valid()
    organization.visit_retention_months = 2
    assert not form("2028-03-31", confirmation=confirmation).is_valid()
    organization.visit_retention_months = None
    assert form("2028-03-31").is_valid()
    assert not store.queueentry_set.exists()


@pytest.mark.django_db
def test_independent_tasks_count_only_in_authorized_operational_views(scenario, monkeypatch):
    store, _, actor, other = scenario
    now = datetime(2028, 2, 29, 11, tzinfo=UTC)
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    client = sign_in(actor)
    data = {"notes": "Synthetic collection", "phone": "+12025550123"}
    scheduled = {**data, "next_contact": "2028-02-29", "contact_time": "12:45"}
    dated, _ = create_task(actor, store.pk, scheduled)
    pending, _ = create_task(actor, store.pk, data)
    create_task(other, store.pk, scheduled)
    agenda = reverse("my-follow-up-agenda", args=[store.pk])
    queue = reverse("my-visits", args=[store.pk]) + "?pending=1"
    result = client.get(agenda, secure=True)
    assert result.context["day_total"] == 1
    snapshot = reverse("queue-snapshot", args=[store.pk])
    assert client.get(snapshot, secure=True).context["reminder"] == {
        "total": 2,
        "due": 1,
        "overdue": 0,
        "show_notice": True,
    }
    assert [row[0] for row in result.context["task_page"]] == [dated]
    assert [row[0] for row in client.get(queue, secure=True).context["task_page"]] == [pending]
    assert client.post(agenda, {"customer": "collection"}, secure=True).context["day_total"] == 1
    assert client.post(agenda, {"customer": "missing"}, secure=True).context["day_total"] == 0
    store.organization.hidden_visit_fields = ["next_contact"]
    store.organization.save(update_fields=["hidden_visit_fields"])
    assert client.get(agenda, secure=True).status_code == 404
    assert list(client.get(queue, secure=True).context["task_page"]) == [(dated,), (pending,)]
    assert client.get(snapshot, secure=True).context["reminder"] == {
        "total": 2,
        "show_notice": False,
    }
    store.organization.hidden_visit_fields = ["phone"]
    store.organization.save(update_fields=["hidden_visit_fields"])
    assert client.get(agenda, secure=True).context["day_total"] == 0
    assert not list(client.get(queue, secure=True).context["task_page"])
    assert client.get(snapshot, secure=True).context["reminder"]["total"] == 0
    assert not Interaction.objects.exists()


@pytest.mark.django_db
def test_independent_task_routes_recheck_assignment_policy_and_stale_changes(scenario, monkeypatch):
    store, _, actor, other = scenario
    now = datetime(2028, 2, 29, 11, tzinfo=UTC)
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    client = sign_in(actor)
    agenda = reverse("my-follow-up-agenda", args=[store.pk])
    queue = reverse("my-visits", args=[store.pk]) + "?pending=1"
    new = reverse("new-task", args=[store.pk])
    for url in (agenda, queue):
        assert new.encode() in client.get(url, secure=True).content
    form = client.get(new, secure=True)
    assert b'id="id_notes-counter"' in form.content
    assert b'data-character-limit="500"' in form.content
    data = {
        "notes": "Synthetic collection",
        "phone": "+12025550123",
        "revision": form.context["revision"],
    }
    assert client.post(new, data, secure=True).url == queue
    task = client.get(queue, secure=True).context["task_page"][0][0]
    url = reverse("my-task", args=[store.pk, task])
    assert sign_in(other).get(url, secure=True).status_code == 403
    response = client.get(url, secure=True)
    assert b"Synthetic collection" in response.content
    payload = {
        "action": "reschedule",
        "revision": response.context["revision"],
        "next_contact": "2028-02-29",
    }
    assert client.post(url, payload, secure=True).url == queue
    assert client.post(url, payload, secure=True).status_code == 409
    assert url.encode() in client.get(agenda, secure=True).content
    store.organization.hidden_visit_fields = ["notes"]
    store.organization.save(update_fields=["hidden_visit_fields"])
    assert client.get(new, secure=True).status_code == 403
    response = client.get(url, secure=True)
    assert b"Synthetic collection" not in response.content
    assert (
        client.post(
            url, {"action": "resolve", "revision": response.context["revision"]}, secure=True
        ).url
        == queue
    )
    assert client.get(url, secure=True).status_code == 403
    assert not Interaction.objects.exists()
