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

from shift_manager.accounts.models import Location, LocationGrant, User


@pytest.mark.django_db(transaction=True)
def test_scoped_store_cost(scenario, monkeypatch):
    store, outside, actor, _ = scenario
    now = datetime(2028, 2, 29, 11, tzinfo=UTC)
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    coordinator = User.objects.create_user(username="synthetic-coordinator")
    client = sign_in(coordinator)
    agent_client = sign_in(actor)
    day = {"day": now.date().isoformat()}
    counts = {}
    samples = {}
    for size in (1, 34):
        for index in range(1 if size == 1 else 2, size + 1):
            location = store
            agent = actor
            if index > 1:
                location = Location.objects.create(
                    name=f"Synthetic Store {index}", organization=store.organization
                )
                agent = User.objects.create_user(username=f"synthetic-agent-{index}")
                LocationGrant.objects.create(
                    user=agent, location=location, role=LocationGrant.Role.AGENT
                )
            LocationGrant.objects.create(
                user=coordinator, location=location, role=LocationGrant.Role.COORDINATOR
            )
            for _ in range(25):
                saved_follow_up(location, agent, now, follow_up=True, next_contact=now.date())
        locations = reverse("queue-locations")
        snapshot = reverse("queue-snapshot", args=[store.pk])
        report = reverse("daily-report", args=[store.pk])
        agenda = reverse("my-follow-up-agenda", args=[store.pk])
        search = {"customer": "delivery"}
        routes = [
            ("stores", client.get, locations, {}),
            ("poll", client.get, snapshot, {}),
            ("report", client.get, report, day),
            ("agenda-search", agent_client.post, agenda, search),
            (
                "pending-search",
                agent_client.post,
                reverse("my-visits", args=[store.pk]) + "?pending=1",
                search,
            ),
        ]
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
            if label == "stores":
                assert len(response.context["locations"]) == size
                assert outside.name.encode() not in response.content
            elif label == "report":
                assert response.context["visits"]["completed"] == 25
            elif label == "agenda-search":
                assert response.context["day_total"] == 25
            elif label == "pending-search":
                assert response.context["page"].paginator.count == 25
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
    for name in ("daily-report", "queue-snapshot", "location-queue"):
        response = client.get(reverse(name, args=[outside.pk]), secure=True)
        assert response.status_code in (403, 404)
    warnings.warn(f"PROFILE 1 vs 34 stores {samples}", stacklevel=1)
    for route, (one, total) in counts.items():
        assert total <= one, f"{route}: {one} queries for one store, {total} for 34"
