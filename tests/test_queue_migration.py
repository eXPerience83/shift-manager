"""Preserve original interactions while enabling additional interventions."""

from datetime import timedelta

import pytest
from django.db import connection
from django.db.migrations.exceptions import IrreversibleError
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
        # A refused downgrade may already have removed later relations.
        MigrationExecutor(connection).migrate(leaf_targets)
        if created is not None:
            created.delete()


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
        created.refresh_from_db(fields=["carrier"])
        assert created.carrier == "unknown"
    finally:
        MigrationExecutor(connection).migrate(leaf_targets)
        if created is not None:
            created.delete()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("previous_recovery", [False, True])
def test_follow_up_assignment_upgrade_preserves_history_and_guards_pending_downgrade(
    previous_recovery,
):
    previous = ("queue", "0013_visit_carrier")
    latest = ("queue", "0014_follow_up_assignment")
    executor = MigrationExecutor(connection)
    leaf_targets = executor.loader.graph.leaf_nodes()
    old_targets = [previous, *(target for target in leaf_targets if target[0] != "queue")]
    details = None
    try:
        executor.migrate(old_targets)
        apps = executor.loader.project_state(old_targets).apps
        org = apps.get_model("accounts", "Organization").objects.create(name="Synthetic")
        locations = apps.get_model("accounts", "Location")
        store = locations.objects.create(organization=org, name="North")
        other = locations.objects.create(organization=org, name="South")
        users = apps.get_model("accounts", "User")
        grants = apps.get_model("accounts", "LocationGrant")
        grant_events = apps.get_model("accounts", "LocationGrantEvent")
        entries = apps.get_model("queue", "QueueEntry")
        interactions = apps.get_model("queue", "Interaction")
        details = apps.get_model("queue", "VisitDetails")
        closed = timezone.now() - timedelta(days=2)
        if previous_recovery:
            receipts = apps.get_model("accounts", "RecoveryCheckpoint")
            receipts.objects.create(pk=1, recovery_id="a" * 32, reference_digest="b" * 64)
            receipts.objects.filter(pk=1).update(completed_at=closed)
        expected = {}
        history = {}
        for number, scenario in enumerate(
            [
                "eligible",
                "after_recovery",
                "transfer_across_recovery",
                "absent",
                "other_store",
                "revoked_reissued",
                "inactive_user",
                "active_interaction",
                "multiple_finals",
                "no_interaction",
                "no_follow_up",
            ],
            start=1,
        ):
            agent = users.objects.create(username=f"synthetic-follow-up-{scenario}")
            if scenario == "inactive_user":
                agent.is_active = False
                agent.save(update_fields=["is_active"])
            grant = None
            if scenario != "absent":
                grant = grants.objects.create(
                    user=agent, location=other if scenario == "other_store" else store, role="agent"
                )
            entry = entries.objects.create(location=store, number=number, created_by=agent)
            detail = details.objects.create(
                entry=entry,
                follow_up=scenario != "no_follow_up",
                next_contact=closed.date(),
                notes=f"Synthetic {scenario}",
                carrier="other",
            )
            after_recovery = scenario in {"after_recovery", "transfer_across_recovery"}
            eligible = after_recovery or (scenario == "eligible" and not previous_recovery)
            expected[detail.pk] = grant.pk if eligible else None
            history[detail.pk] = (
                entry.pk,
                agent.pk,
                detail.follow_up,
                detail.next_contact,
                detail.notes,
                detail.carrier,
            )
            if scenario != "no_interaction":
                ended = closed + timedelta(days=1) if after_recovery else closed
                if scenario == "transfer_across_recovery":
                    sender = users.objects.create(username="synthetic-transfer-sender")
                    interactions.objects.create(
                        entry=entry,
                        agent=sender,
                        started_at=closed - timedelta(hours=1),
                        ended_at=closed,
                        transferred=True,
                    )
                interactions.objects.create(
                    entry=entry, agent=agent, started_at=closed, ended_at=ended
                )
            if scenario == "active_interaction":
                interactions.objects.create(entry=entry, agent=agent, started_at=closed)
            if scenario == "multiple_finals":
                interactions.objects.create(
                    entry=entry, agent=agent, started_at=closed, ended_at=closed
                )
            if scenario == "revoked_reissued":
                event = grant_events.objects.create(
                    location=store, actor=agent, subject=agent, role="agent", action="revoked"
                )
                grant_events.objects.filter(pk=event.pk).update(at=closed + timedelta(hours=1))
                grant_events.objects.create(
                    location=store, actor=agent, subject=agent, role="agent", action="assigned"
                )
        original_interactions = list(
            interactions.objects.order_by("pk").values_list(
                "pk", "entry_id", "agent_id", "started_at", "ended_at", "transferred", "origin"
            )
        )

        MigrationExecutor(connection).migrate([latest])
        new_apps = MigrationExecutor(connection).loader.project_state([latest]).apps
        new_details = new_apps.get_model("queue", "VisitDetails")
        assert dict(new_details.objects.values_list("pk", "follow_up_grant_id")) == expected
        for detail in new_details.objects.select_related("entry"):
            assert detail.follow_up_unverified == (
                previous_recovery
                and detail.notes
                not in {
                    "Synthetic after_recovery",
                    "Synthetic transfer_across_recovery",
                    "Synthetic no_interaction",
                }
            )
            assert (
                detail.entry_id,
                detail.entry.created_by_id,
                detail.follow_up,
                detail.next_contact,
                detail.notes,
                detail.carrier,
            ) == history[detail.pk]
        assert (
            list(
                new_apps.get_model("queue", "Interaction")
                .objects.order_by("pk")
                .values_list(
                    "pk", "entry_id", "agent_id", "started_at", "ended_at", "transferred", "origin"
                )
            )
            == original_interactions
        )
        with pytest.raises(IrreversibleError):
            MigrationExecutor(connection).migrate([previous])
        assert dict(new_details.objects.values_list("pk", "follow_up_grant_id")) == expected

        new_details.objects.update(follow_up=False, follow_up_grant=None)
        if previous_recovery:
            with pytest.raises(IrreversibleError):
                MigrationExecutor(connection).migrate(old_targets)
        else:
            MigrationExecutor(connection).migrate(old_targets)
        assert details.objects.count() == len(expected)
    finally:
        if details is not None:
            # Keep the synthetic rows from preventing restoration after a failed assertion.
            details.objects.update(follow_up=False)
        MigrationExecutor(connection).migrate(leaf_targets)


@pytest.mark.django_db(transaction=True)
def test_follow_up_assignment_downgrade_blocks_event_history():
    previous = ("queue", "0013_visit_carrier")
    latest = ("queue", "0014_follow_up_assignment")
    executor = MigrationExecutor(connection)
    leaf_targets = executor.loader.graph.leaf_nodes()
    old_targets = [previous, *(target for target in leaf_targets if target[0] != "queue")]
    events = None
    event_id = None
    try:
        executor.migrate(old_targets)
        apps = executor.loader.project_state(old_targets).apps
        org = apps.get_model("accounts", "Organization").objects.create(name="Synthetic")
        store = apps.get_model("accounts", "Location").objects.create(
            organization=org, name="North"
        )
        actor = apps.get_model("accounts", "User").objects.create(username="synthetic-event")
        entry = apps.get_model("queue", "QueueEntry").objects.create(
            location=store, number=1, created_by=actor
        )
        MigrationExecutor(connection).migrate([latest])
        new_apps = MigrationExecutor(connection).loader.project_state([latest]).apps
        events = new_apps.get_model("queue", "FollowUpEvent")
        event = events.objects.create(
            entry_id=entry.pk, actor_id=actor.pk, subject_id=actor.pk, action="resolved"
        )
        event_id = event.pk
        with pytest.raises(IrreversibleError):
            MigrationExecutor(connection).migrate([previous])
        assert events.objects.filter(
            pk=event_id,
            entry_id=entry.pk,
            actor_id=actor.pk,
            subject_id=actor.pk,
            action="resolved",
        ).exists()
        events.objects.filter(pk=event_id).delete()
        event_id = None
        MigrationExecutor(connection).migrate(old_targets)
    finally:
        if events is not None and event_id is not None:
            events.objects.filter(pk=event_id).delete()
        MigrationExecutor(connection).migrate(leaf_targets)


@pytest.mark.django_db(transaction=True)
def test_unserved_expiry_upgrade_and_downgrade_preserve_queue_history():
    from django.db.migrations.exceptions import IrreversibleError

    from shift_manager.accounts.models import Location, Organization, User
    from shift_manager.queue.models import QueueEntry

    previous = ("queue", "0014_follow_up_assignment")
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
