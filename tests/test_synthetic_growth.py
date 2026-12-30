"""One-off storage measurement for synthetic service operations."""

import warnings
from uuid import uuid4

import pytest
from django.db import connection
from test_queue_service import finish_synthetic_visit, staff
from test_queue_service import stores as stores

from shift_manager.queue.models import ServiceCategory, VisitDetails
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
def test_synthetic_growth(stores):
    store, _, _ = stores
    actor = staff("synthetic-storage", store)
    category = str(ServiceCategory.objects.get(organization=store.organization).pk)
    evidence = {0: sample()}
    for index in range(1, 1001):
        active = start_service(
            actor, store.pk, immediate=True, category=category, operation_id=uuid4()
        )
        finish_synthetic_visit(actor, store.pk, entry_id=active.entry_id, interaction_id=active.pk)
        VisitDetails.objects.create(
            entry_id=active.entry_id, notes="Synthetic note" if index % 2 else "Á" * 500
        )
        if index in (100, 1000):
            evidence[index] = sample()
    assert VisitDetails.objects.count() == 1000
    warnings.warn(f"Storage samples: {evidence}", stacklevel=1)
