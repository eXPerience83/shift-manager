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
    old_targets = [previous, ("accounts", "0005_location_timezone")]
    executor.migrate(old_targets)
    try:
        apps = executor.loader.project_state(old_targets).apps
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
        restore = MigrationExecutor(connection)
        restore.migrate(restore.loader.graph.leaf_nodes())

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


@pytest.mark.django_db(transaction=True)
def test_category_migration_retains_optional_labels_and_organization_identity():
    previous = ("queue", "0003_successive_interactions")
    latest = ("queue", "0004_organization_categories")
    executor = MigrationExecutor(connection)
    old_targets = [previous, ("accounts", "0005_location_timezone")]
    executor.migrate(old_targets)
    try:
        apps = executor.loader.project_state(old_targets).apps
        organizations = apps.get_model("accounts", "Organization")
        locations = apps.get_model("accounts", "Location")
        entries = apps.get_model("queue", "QueueEntry")
        actor = apps.get_model("accounts", "User").objects.create(username="synthetic-catalog")
        first = organizations.objects.create(name="Fictional Stores A")
        second = organizations.objects.create(name="Fictional Stores B")
        expected = {}
        for organization, store_name in [(first, "North"), (first, "South"), (second, "West")]:
            store = locations.objects.create(organization=organization, name=store_name)
            for number, (code, label) in enumerate(
                [("", ""), ("general", "General enquiry"), ("collection", "Collection")], start=1
            ):
                ticket = entries.objects.create(
                    location=store, number=number, created_by=actor, category=code
                )
                expected[ticket.pk] = (code, label, organization.pk, ticket.arrived_at)
    finally:
        restore = MigrationExecutor(connection)
        restore.migrate(restore.loader.graph.leaf_nodes())

    apps = MigrationExecutor(connection).loader.project_state([latest]).apps
    entries = apps.get_model("queue", "QueueEntry")
    categories = {}
    for ticket in entries.objects.select_related("service_category"):
        code, label, organization_id, arrived = expected[ticket.pk]
        assert ticket.arrived_at == arrived
        assert ticket.category_label == label
        if code:
            category = ticket.service_category
            assert (category.organization_id, category.legacy_code) == (organization_id, code)
            assert categories.setdefault((organization_id, code), category.pk) == category.pk
        else:
            assert ticket.service_category_id is None
    assert len(set(categories.values())) == 4

    executor = MigrationExecutor(connection)
    executor.migrate([previous])
    try:
        old_apps = executor.loader.project_state([previous]).apps
        assert dict(
            old_apps.get_model("queue", "QueueEntry").objects.values_list("pk", "category")
        ) == {pk: values[0] for pk, values in expected.items()}
    finally:
        restore = MigrationExecutor(connection)
        restore.migrate(restore.loader.graph.leaf_nodes())


@pytest.mark.django_db(transaction=True)
def test_single_active_agent_migration_preserves_conflicting_visits():
    def active_index():
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT indisunique AND indisvalid AND indisready,
                       pg_get_indexdef(indexrelid, 1, true),
                       pg_get_expr(indpred, indrelid, true)
                FROM pg_index
                WHERE indexrelid = to_regclass('one_active_interaction_per_agent')
                  AND indrelid = 'queue_interaction'::regclass
                """
            )
            return cursor.fetchone()

    installed = active_index()
    assert installed is not None
    valid, column, predicate = installed
    assert valid and column == "agent_id" and predicate.strip("()") == "ended_at IS NULL"
    previous = ("queue", "0007_visit_notes_500")
    latest = ("queue", "0008_single_active_agent")
    executor = MigrationExecutor(connection)
    leaf_targets = executor.loader.graph.leaf_nodes()
    # Keep the historical model state aligned with unrelated apps still at their leaves.
    old_targets = [previous, *(target for target in leaf_targets if target[0] != "queue")]
    ids = []
    try:
        executor.migrate(old_targets)
        assert active_index() is None
        apps = executor.loader.project_state(old_targets).apps
        org = apps.get_model("accounts", "Organization").objects.create(name="Synthetic")
        store = apps.get_model("accounts", "Location").objects.create(
            organization=org, name="North"
        )
        user = apps.get_model("accounts", "User").objects.create(username="synthetic-agent")
        entries = apps.get_model("queue", "QueueEntry")
        interactions = apps.get_model("queue", "Interaction")
        for number in (1, 2):
            entry = entries.objects.create(location=store, number=number, created_by=user)
            ids.append(interactions.objects.create(entry=entry, agent=user).pk)
        with pytest.raises(RuntimeError, match="1 conflicting agent identities"):
            MigrationExecutor(connection).migrate([latest])
        assert active_index() is None
        assert interactions.objects.filter(pk__in=ids, ended_at__isnull=True).count() == 2
    finally:
        try:
            # Explicitly finish only a synthetic fixture so the test schema can be restored.
            if len(ids) == 2:
                interactions.objects.filter(pk=ids[1]).update(ended_at=timezone.now())
        finally:
            MigrationExecutor(connection).migrate(leaf_targets)
    assert active_index() == installed
    assert interactions.objects.filter(pk__in=ids).count() == 2
    assert interactions.objects.filter(pk__in=ids, ended_at__isnull=True).count() == 1


@pytest.mark.django_db(transaction=True)
def test_international_document_upgrade_preserves_history_and_guards_downgrade():
    from shift_manager.accounts.models import Location, Organization, User
    from shift_manager.queue.models import VisitDetails

    previous = ("queue", "0008_single_active_agent")
    executor = MigrationExecutor(connection)
    leaf_targets = executor.loader.graph.leaf_nodes()
    created = None
    try:
        executor.migrate([previous])
        organization = Organization.objects.create(name="Synthetic")
        store = Location.objects.create(organization=organization, name="Synthetic North")
        agent = User.objects.create(username="synthetic-document-migration")
        old_apps = executor.loader.project_state([previous]).apps
        old_entry = old_apps.get_model("queue", "QueueEntry")
        old_details = old_apps.get_model("queue", "VisitDetails")
        old_visit = old_entry.objects.create(location_id=store.pk, number=1, created_by_id=agent.pk)
        new_visit = old_entry.objects.create(location_id=store.pk, number=2, created_by_id=agent.pk)
        historical = old_details.objects.create(
            entry_id=old_visit.pk, document_type="dni", document_number="00000000A"
        )

        MigrationExecutor(connection).migrate(leaf_targets)
        assert VisitDetails.objects.get(pk=historical.pk).document_number == "00000000A"
        created = VisitDetails.objects.create(
            entry_id=new_visit.pk, document_type="foreign_id", document_number="識別 ０１"
        )
        with pytest.raises(RuntimeError, match="visits use international document types"):
            MigrationExecutor(connection).migrate([previous])
        # A failed downgrade can already have removed later, unrelated columns.
        remaining = old_details.objects.get(pk=created.pk)
        assert remaining.document_type == "foreign_id" and remaining.document_number == "識別 ０１"

        # Remove only the new synthetic fixture so the reversible path can be checked.
        old_details.objects.filter(pk=created.pk).delete()
        created = None
        MigrationExecutor(connection).migrate([previous])
        historical.refresh_from_db()
        assert historical.document_type == "dni" and historical.document_number == "00000000A"
    finally:
        if created is not None:
            old_details.objects.filter(pk=created.pk).delete()
        MigrationExecutor(connection).migrate(leaf_targets)


@pytest.mark.django_db(transaction=True)
def test_origin_migration_keeps_unknown_history_and_guards_recorded_provenance():
    from shift_manager.accounts.models import Location, Organization, User
    from shift_manager.queue.models import Interaction, QueueEntry

    previous = ("queue", "0009_international_identifiers")
    executor = MigrationExecutor(connection)
    leaf_targets = executor.loader.graph.leaf_nodes()
    created = None
    try:
        executor.migrate([previous])
        old_interaction = executor.loader.project_state([previous]).apps.get_model(
            "queue", "Interaction"
        )
        organization = Organization.objects.create(name="Synthetic")
        store = Location.objects.create(organization=organization, name="Synthetic store")
        agent = User.objects.create(username="synthetic-origin")
        old_entry = executor.loader.project_state([previous]).apps.get_model("queue", "QueueEntry")
        entry = old_entry.objects.create(location_id=store.pk, number=1, created_by_id=agent.pk)
        historical = old_interaction.objects.create(entry_id=entry.pk, agent_id=agent.pk)
        MigrationExecutor(connection).migrate(leaf_targets)
        assert Interaction.objects.get(pk=historical.pk).origin == ""

        second = QueueEntry.objects.create(location=store, number=2, created_by=agent)
        closed_at = timezone.now()
        created = Interaction.objects.create(
            entry=second,
            agent=agent,
            started_at=closed_at,
            ended_at=closed_at,
            origin=Interaction.Origin.WALK_IN_WAITING,
        )
        with pytest.raises(RuntimeError, match="recorded interaction origins"):
            MigrationExecutor(connection).migrate([previous])
        created.refresh_from_db()
        assert created.origin == Interaction.Origin.WALK_IN_WAITING
    finally:
        if created is not None:
            created.delete()
        MigrationExecutor(connection).migrate(leaf_targets)


@pytest.mark.django_db(transaction=True)
def test_creation_upgrade_preserves_legacy_tickets_and_blocks_loss_of_operations():
    from uuid import uuid4

    from shift_manager.accounts.models import Location, Organization, User
    from shift_manager.queue.models import QueueEntry

    previous = ("queue", "0010_interaction_origin")
    executor = MigrationExecutor(connection)
    leaf_targets = executor.loader.graph.leaf_nodes()
    created = None
    try:
        executor.migrate([previous])
        old_entry = executor.loader.project_state([previous]).apps.get_model("queue", "QueueEntry")
        store = Location.objects.create(
            organization=Organization.objects.create(name="Synthetic"), name="North"
        )
        actor = User.objects.create(username="synthetic-operation")
        for number in (1, 2):
            old_entry.objects.create(location_id=store.pk, number=number, created_by_id=actor.pk)
        MigrationExecutor(connection).migrate(leaf_targets)
        assert QueueEntry.objects.filter(creation_id=None, creation_request="").count() == 2
        created = QueueEntry.objects.create(
            location=store,
            number=3,
            created_by=actor,
            creation_id=uuid4(),
            creation_request="enqueue:1",
        )
        with pytest.raises(RuntimeError, match="recorded creation operations"):
            MigrationExecutor(connection).migrate([previous])
        created.refresh_from_db()
        assert created.creation_request == "enqueue:1"
    finally:
        if created is not None:
            created.delete()
        MigrationExecutor(connection).migrate(leaf_targets)


@pytest.mark.django_db(transaction=True)
def test_carrier_upgrade_keeps_existing_categories_and_guards_catalog_downgrade():
    from shift_manager.accounts.models import Organization
    from shift_manager.queue.models import Carrier, ServiceCategory

    previous = ("queue", "0011_creation_operation")
    executor = MigrationExecutor(connection)
    leaf_targets = executor.loader.graph.leaf_nodes()
    created = None
    try:
        executor.migrate([previous])
        parent = Organization.objects.create(name="Synthetic")
        reason = ServiceCategory.objects.create(organization=parent, name="Synthetic reason")
        MigrationExecutor(connection).migrate(leaf_targets)
        assert not Carrier.objects.exists()
        assert ServiceCategory.objects.get(organization=parent) == reason
        created = Carrier.objects.create(
            organization=parent, name="Synthetic provider", active=False
        )
        with pytest.raises(RuntimeError, match="carrier catalog"):
            MigrationExecutor(connection).migrate([previous])
        created.refresh_from_db()
        assert not created.active
    finally:
        if created is not None:
            created.delete()
        MigrationExecutor(connection).migrate(leaf_targets)


@pytest.mark.django_db(transaction=True)
def test_carrier_snapshot_upgrade_keeps_legacy_details_and_blocks_loss():
    from shift_manager.accounts.models import Location, Organization, User
    from shift_manager.queue.models import QueueEntry, VisitDetails

    previous = ("queue", "0012_carrier")
    executor = MigrationExecutor(connection)
    leaf_targets = executor.loader.graph.leaf_nodes()
    created = None
    try:
        executor.migrate([previous])
        old = executor.loader.project_state([previous]).apps.get_model("queue", "VisitDetails")
        store = Location.objects.create(
            organization=Organization.objects.create(name="Synthetic"), name="North"
        )
        actor = User.objects.create(username="synthetic-operation")
        entry = QueueEntry.objects.create(location=store, number=1, created_by=actor)
        old.objects.create(entry_id=entry.pk, notes="Legacy")
        MigrationExecutor(connection).migrate(leaf_targets)
        created = VisitDetails.objects.get(entry=entry)
        assert created.carrier == "" and created.notes == "Legacy"
        created.carrier = "unknown"
        created.save(update_fields=["carrier"])
        with pytest.raises(RuntimeError, match="carrier snapshots"):
            MigrationExecutor(connection).migrate([previous])
        created.refresh_from_db()
        assert created.carrier == "unknown"
    finally:
        if created is not None:
            created.delete()
        MigrationExecutor(connection).migrate(leaf_targets)


@pytest.mark.django_db(transaction=True)
def test_unserved_expiry_upgrade_and_downgrade_preserve_queue_history():
    from django.db.migrations.exceptions import IrreversibleError

    from shift_manager.accounts.models import Location, Organization, User
    from shift_manager.queue.models import QueueEntry

    previous = ("queue", "0013_visit_carrier")
    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes()
    executor.migrate([previous])
    try:
        org = Organization.objects.create(name="Synthetic")
        store = Location.objects.create(organization=org, name="Synthetic North")
        actor = User.objects.create(username="synthetic-agent")
        old = executor.loader.project_state([previous]).apps.get_model("queue", "QueueEntry")
        states = ["", "absent", "cancelled"]
        for number, state in enumerate(states, 1):
            old.objects.create(
                location_id=store.pk, created_by_id=actor.pk, number=number, inactive_reason=state
            )
        MigrationExecutor(connection).migrate(latest)
        entries = QueueEntry.objects.filter(location=store).order_by("number")
        assert list(entries.values_list("inactive_reason", flat=True)) == states
        entries.filter(number=1).update(inactive_reason=QueueEntry.InactiveReason.EXPIRED)
        with pytest.raises(IrreversibleError, match="unserved expiry"):
            MigrationExecutor(connection).migrate([previous])
        assert entries.get(number=1).inactive_reason == QueueEntry.InactiveReason.EXPIRED
        entries.filter(number=1).update(inactive_reason="")
        MigrationExecutor(connection).migrate([previous])
        assert (
            list(old.objects.order_by("number").values_list("inactive_reason", flat=True)) == states
        )
    finally:
        MigrationExecutor(connection).migrate(latest)
