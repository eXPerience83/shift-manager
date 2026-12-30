"""Measure request query growth on the same authorized synthetic visit fixtures."""

import tracemalloc
import warnings
from datetime import UTC, datetime
from statistics import median
from time import perf_counter_ns

import pytest
from django.db import connection
from django.urls import reverse
from test_follow_up import saved_follow_up
from test_visit_details import scenario as scenario
from test_visit_details import sign_in


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("hidden", [[], ["customer_type", "next_contact"]])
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
    samples = {}
    for extra_visits in (1, 24):
        for _ in range(extra_visits):
            saved_follow_up(store, actor, now, follow_up=True, next_contact=now.date())
        routes = [
            ("history", client.get, history, {}),
            ("pending", client.get, history, {"pending": "1"}),
            ("search", client.post, history, {"customer": "5550123"}),
            ("report", client.get, report, day),
            ("export", client.post, export, day),
        ]
        if "next_contact" not in hidden:
            routes.append(("agenda", client.get, agenda, day))
        for label, method, url, params in routes:
            count = 0
            locks = 0

            def measure(execute, sql, params, many, context):
                nonlocal count, locks
                if "FOR NO KEY UPDATE" in sql or "FOR UPDATE" in sql:
                    locks += 1
                count += 1
                return execute(sql, params, many, context)

            with connection.execute_wrapper(measure):
                response = method(url, params, secure=True)
            assert response.status_code == 200
            counts.setdefault(label, []).append(count)
            elapsed = []
            for _ in range(20):
                before = perf_counter_ns()
                response = method(url, params, secure=True)
                elapsed.append((perf_counter_ns() - before) / 1e6)
                assert response.status_code == 200
            tracemalloc.start()
            try:
                response = method(url, params, secure=True)
                peak = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
            assert response.status_code == 200
            samples.setdefault(label, []).append(
                (count, locks, round(median(elapsed), 2), round(sorted(elapsed)[18], 2), peak)
            )
    warnings.warn(f"PROFILE hidden={hidden}, results={samples}", stacklevel=1)
    # Compare identical routes under the same policy, not absolute middleware counts.
    for route, (one, full_page) in counts.items():
        assert full_page <= one, f"{route}: {one} queries for one visit, {full_page} for 25"
