"""Preserve original interactions while enabling additional interventions."""

from datetime import timedelta

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone


@pytest.mark.django_db(transaction=True)
def test_successive_interactions_migration_preserves_existing_rows():
    previous = ("queue", "0002_inactive_tickets")
    latest = ("queue", "0003_successive_interactions")
    executor = MigrationExecutor(connection)
    executor.migrate([previous])
    try:
        apps = executor.loader.project_state([previous]).apps
        organization = apps.get_model("accounts", "Organization").objects.create(name="Synthetic")
        store = apps.get_model("accounts", "Location").objects.create(
            organization=organization, name="Synthetic North"
        )
        user = apps.get_model("accounts", "User").objects.create(username="synthetic-agent")
        entry_model = apps.get_model("queue", "QueueEntry")
        interaction_model = apps.get_model("queue", "Interaction")
        started = timezone.now()
        ended = started + timedelta(minutes=5)
        ids = []
        for number, completion in [(1, None), (2, ended)]:
            ticket = entry_model.objects.create(
                location=store, number=number, created_by=user, arrived_at=started
            )
            interaction = interaction_model.objects.create(
                entry=ticket,
                agent=user,
                started_at=started,
                completed_at=completion,
                out_of_order=number == 2,
            )
            ids.append((interaction.pk, ticket.pk))
    finally:
        MigrationExecutor(connection).migrate([latest])

    apps = MigrationExecutor(connection).loader.project_state([latest]).apps
    interactions = apps.get_model("queue", "Interaction")
    assert list(
        interactions.objects.order_by("pk").values_list(
            "pk", "entry_id", "agent_id", "started_at", "ended_at", "transferred", "out_of_order"
        )
    ) == [
        (*ids[0], user.pk, started, None, False, False),
        (*ids[1], user.pk, started, ended, False, True),
    ]
