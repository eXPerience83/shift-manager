"""Measure request query growth on the same authorized synthetic visit fixtures."""

import warnings
from datetime import UTC, datetime

import pytest
from django.db import connection
from django.urls import reverse
from test_follow_up import saved_follow_up
from test_visit_details import scenario as scenario
from test_visit_details import sign_in


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("hidden", [[], ["carrier"], ["customer_type", "next_contact"]])
def test_visit_queries_by_page_size(scenario, monkeypatch, hidden):
    store, _, actor, _ = scenario
    store.organization.hidden_visit_fields = hidden
    store.organization.save(update_fields=["hidden_visit_fields"])
    now = datetime(2028, 2, 29, 11, tzinfo=UTC)
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    client = sign_in(actor)
    history = reverse("my-visits", args=[store.pk])
    agenda = reverse("my-follow-up-agenda", args=[store.pk])
    report = reverse("daily-report", args=[store.pk])
    export = reverse("export-my-visits", args=[store.pk])
    day = {"day": now.date().isoformat()}
    counts = {}
    for extra_visits in (1, 24):
        for _ in range(extra_visits):
            saved_follow_up(
                store, actor, now, follow_up=True, next_contact=now.date(), carrier="unknown"
            )
        routes = [
            ("history", client.get, history, {}),
            ("pending", client.get, history, {"pending": "1"}),
            ("search", client.post, history, {"customer": "5550123"}),
            ("report", client.get, report, day),
            ("export", client.post, export, day),
        ]
        if "next_contact" not in hidden:
            routes.append(("agenda", client.get, agenda, day))
            routes.append(("agenda-search", client.post, agenda, {"customer": "delivery"}))
        for label, method, url, params in routes:
            count = 0

            def measure(execute, sql, params, many, context):
                nonlocal count
                count += 1
                return execute(sql, params, many, context)

            with connection.execute_wrapper(measure):
                response = method(url, params, secure=True)
            assert response.status_code == 200
            counts.setdefault(label, []).append(count)
    # Compare identical routes under the same policy, not absolute middleware counts.
    warnings.warn(f"QUERY DELTA {hidden}: {counts}", stacklevel=1)
    for route, (one, full_page) in counts.items():
        assert full_page <= one, f"{route}: {one} queries for one visit, {full_page} for 25"
