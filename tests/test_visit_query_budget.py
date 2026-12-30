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
def test_visit_queries_by_page_size(scenario, monkeypatch):
    store, _, actor, _ = scenario
    now = datetime(2028, 2, 29, 11, tzinfo=UTC)
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    client = sign_in(actor)
    history = reverse("my-visits", args=[store.pk])
    agenda = reverse("my-follow-up-agenda", args=[store.pk])
    report = reverse("daily-report", args=[store.pk])
    export = reverse("export-my-visits", args=[store.pk])
    day = {"day": now.date().isoformat()}
    counts = {}
    for total in (1, 25):
        for _ in range(total - (1 if total > 1 else 0)):
            saved_follow_up(store, actor, now, follow_up=True, next_contact=now.date())
        for label, method, url, params in (
            ("history", client.get, history, {}),
            ("pending", client.get, history, {"pending": "1"}),
            ("search", client.post, history, {"customer": "5550123"}),
            ("agenda", client.get, agenda, day),
            ("report", client.get, report, day),
            ("export", client.post, export, day),
        ):
            count = 0

            def measure(execute, sql, params, many, context):
                nonlocal count
                count += 1
                return execute(sql, params, many, context)

            with connection.execute_wrapper(measure):
                response = method(url, params, secure=True)
            assert response.status_code == 200
            counts.setdefault(label, []).append(count)
    warnings.warn(f"Query totals (1, 25 visits): {counts}", stacklevel=1)
