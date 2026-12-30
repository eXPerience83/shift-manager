"""One-off storage measurement for synthetic service operations."""

import warnings
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from statistics import median
from threading import Barrier
from time import perf_counter_ns
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from django.db import connection, connections
from django.urls import reverse
from django.utils import timezone
from test_platform_admin import sign_in
from test_queue_service import finish_synthetic_visit, staff
from test_queue_service import stores as stores

from shift_manager.accounts.models import Location
from shift_manager.queue.models import (
    Carrier,
    Interaction,
    QueueEntry,
    ServiceCategory,
    VisitDetails,
)
from shift_manager.queue.service import start_service


def sample():
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_stat_force_next_flush()")
        cursor.execute("SELECT pg_stat_clear_snapshot()")
        cursor.execute("""
            SELECT c.relname, pg_relation_size(c.oid), pg_indexes_size(c.oid),
                COALESCE(pg_total_relation_size(NULLIF(c.reltoastrelid, 0)), 0),
                pg_total_relation_size(c.oid), s.n_live_tup, s.n_dead_tup,
                s.autovacuum_count, s.autoanalyze_count
            FROM pg_class c JOIN pg_stat_user_tables s ON s.relid = c.oid
            WHERE c.relname IN ('queue_queueentry', 'queue_interaction', 'queue_visit_details')
            ORDER BY c.relname
        """)
        rows = cursor.fetchall()
        assert len(rows) == 3
        cursor.execute("SELECT pg_database_size(current_database())")
        size = cursor.fetchone()[0]
        cursor.execute(
            "SELECT pg_column_compression(notes), count(*) FROM queue_visit_details GROUP BY 1"
        )
        notes = cursor.fetchall()
        return size, rows, notes


@pytest.mark.django_db(transaction=True)
def test_synthetic_growth(stores, settings):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    store, second, _ = stores
    org = store.organization
    locations = [store, second]
    for name in ("East", "West"):
        locations.append(Location.objects.create(organization=org, name=name))
    category = str(ServiceCategory.objects.get(organization=org).pk)
    Carrier.objects.create(organization=org, name="Synthetic network")
    clients = [
        (location, staff(f"synthetic-agent-{i}", location)) for i, location in enumerate(locations)
    ]
    evidence = {0: sample()}
    times = []
    for batch in (25, 225):
        start = Barrier(4, timeout=15)

        def create(pair, start=start, batch=batch):
            location, actor = pair
            durations = []
            try:
                start.wait()
                for index in range(batch):
                    before = perf_counter_ns()
                    active = start_service(
                        actor, location.pk, immediate=True, category=category, operation_id=uuid4()
                    )
                    finish_synthetic_visit(
                        actor, location.pk, entry_id=active.entry_id, interaction_id=active.pk
                    )
                    VisitDetails.objects.create(
                        entry_id=active.entry_id,
                        notes="Synthetic note" if index % 2 else "Á" * 500,
                        phone="+12025550123",
                        follow_up=True,
                        carrier="name:Synthetic network",
                    )
                    durations.append((perf_counter_ns() - before) / 1e6)
                return durations
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=4) as pool:
            for durations in pool.map(create, clients):
                times.extend(durations)
        evidence[len(times)] = sample()
    assert QueueEntry.objects.count() == Interaction.objects.count() == 1000
    assert QueueEntry.objects.values("creation_id").distinct().count() == 1000
    assert not Interaction.objects.filter(ended_at=None).exists()
    assert VisitDetails.objects.count() == 1000
    next_day = (timezone.localdate() + timedelta(days=1)).isoformat()
    sessions = [(location, actor, sign_in(actor)) for location, actor in clients]
    edits = []
    for action in ("reschedule", "resolve"):
        for location, actor, client in sessions:
            items = Interaction.objects.filter(entry__location=location, agent=actor).order_by("pk")
            assert items.count() == 250
            for visit in items[:25]:
                url = reverse("my-visit", args=[location.pk, visit.pk])
                payload = {"action": action}
                if action == "reschedule":
                    payload["next_contact"] = next_day
                before = perf_counter_ns()
                response = client.post(url, payload, secure=True)
                edits.append((perf_counter_ns() - before) / 1e6)
                assert response.status_code == 302
        evidence[action] = sample()
        assert VisitDetails.objects.filter(next_contact=next_day).count() == (
            100 if action == "reschedule" else 0
        )
    assert VisitDetails.objects.filter(follow_up=True).count() == 900
    for name, durations in (("service", times), ("edit", edits)):
        p95 = sorted(durations)[len(durations) * 95 // 100 - 1]
        warnings.warn(
            f"Timings {name}: n={len(durations)} median={median(durations):.2f} p95={p95:.2f}",
            stacklevel=1,
        )
    warnings.warn(f"Storage samples: {evidence}", stacklevel=1)
