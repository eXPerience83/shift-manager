"""Authorization, ordering and concurrency checks against PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier, Event
from unittest.mock import patch
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, close_old_connections, connection, connections, transaction
from django.test import RequestFactory
from django.utils import timezone, translation
from queue_support import enqueue_synthetic, start_synthetic

from shift_manager.accounts.factors import enroll
from shift_manager.accounts.grants import manage as assign_administrative_grant
from shift_manager.accounts.models import (
    Location,
    LocationGrant,
    LocationGrantEvent,
    Organization,
    User,
)
from shift_manager.accounts.permissions import locations_for
from shift_manager.accounts.sessions import VERIFIED, session_time
from shift_manager.accounts.staff import revoke_agent
from shift_manager.queue.models import (
    Interaction,
    QueueEntry,
    QueueEvent,
    ServiceCategory,
    VisitDetails,
)
from shift_manager.queue.reports import store_report
from shift_manager.queue.service import (
    QueueConflict,
    change_queue_disposition,
    complete_service,
    enqueue,
    entries_for,
    expire_unserved_batch,
    start_service,
    transfer_recipients,
    transfer_service,
)


@pytest.fixture
def stores():
    alpha = Organization.objects.create(name="Fictional Stores A")
    beta = Organization.objects.create(name="Fictional Stores B")
    for organization in (alpha, beta):
        ServiceCategory.objects.create(organization=organization, name="Synthetic completion")
    first = Location.objects.create(organization=alpha, name="North")
    second = Location.objects.create(organization=alpha, name="South")
    outside = Location.objects.create(organization=beta, name="North")
    return first, second, outside


def staff(username, store, role=LocationGrant.Role.AGENT, *, usable=False):
    user = User.objects.create_user(username=username)
    if usable:
        user.set_password("Synthetic-sign-in-only-for-transfer-tests")
        user.save(update_fields=["password"])
    LocationGrant.objects.create(user=user, location=store, role=role)
    return user


def finish_synthetic_visit(user, location_id, *, entry_id, interaction_id=None):
    reason = ServiceCategory.objects.get(
        organization__location__pk=location_id, name="Synthetic completion"
    )
    return complete_service(
        user, location_id, entry_id=entry_id, category_id=reason.pk, interaction_id=interaction_id
    )


@pytest.mark.django_db
def test_fifo_manual_immediate_and_completion(stores):
    store, _, _ = stores
    agent = staff("synthetic-agent", store)
    peer = staff("synthetic-peer", store)
    desk = staff("synthetic-desk", store, LocationGrant.Role.LOCATION_ADMIN)
    first = enqueue_synthetic(desk, store.pk)
    category = ServiceCategory.objects.create(organization=store.organization, name="General")
    second = enqueue_synthetic(agent, store.pk, category=str(category.pk))
    assert [first.number, second.number] == [1, 2]

    with pytest.raises(ValidationError):
        enqueue_synthetic(agent, store.pk, category="unsupported")
    with pytest.raises(ValidationError):
        enqueue(agent, store.pk)
    with pytest.raises(ValidationError):
        start_service(agent, store.pk, immediate=True)

    chosen = start_synthetic(agent, store.pk, entry_id=second.pk)
    assert chosen.out_of_order
    assert chosen.origin == Interaction.Origin.MANUAL_LATER
    assert chosen.started_at >= second.arrived_at
    with pytest.raises(QueueConflict):
        finish_synthetic_visit(peer, store.pk, entry_id=second.pk)
    with pytest.raises(ValidationError):
        complete_service(agent, store.pk, entry_id=second.pk)
    assert Interaction.objects.get(pk=chosen.pk).ended_at is None
    finished = complete_service(agent, store.pk, entry_id=second.pk, category_id=category.pk)
    assert finished.ended_at >= finished.started_at
    with pytest.raises(QueueConflict):
        finish_synthetic_visit(agent, store.pk, entry_id=second.pk)

    fifo = start_synthetic(peer, store.pk)
    assert fifo.entry == first
    assert not fifo.out_of_order
    assert fifo.origin == Interaction.Origin.FIFO

    walk_in = start_synthetic(agent, store.pk, immediate=True)
    assert walk_in.entry.number == 3
    assert walk_in.entry.service_category_id is not None
    assert walk_in.origin == Interaction.Origin.WALK_IN_EMPTY
    assert not walk_in.out_of_order
    assert list(entries_for(desk, store.pk)) == [first, second, walk_in.entry]


@pytest.mark.django_db
def test_walk_in_while_waiting_preserves_the_queue_and_reports_provenance(stores):
    store, _, other = stores
    agent = staff("synthetic-walk-in", store)
    peer = staff("synthetic-fifo", store)
    foreign = ServiceCategory.objects.create(organization=other.organization, name="Outside")
    waiting = [enqueue_synthetic(peer, store.pk) for _ in range(3)]
    before = list(
        QueueEntry.objects.order_by("number").values_list(
            "pk",
            "number",
            "queue_order",
            "arrived_at",
            "rejoined_at",
            "service_category_id",
        )
    )
    with pytest.raises(ValidationError):
        start_service(agent, store.pk, immediate=True, category=str(foreign.pk))
    assert QueueEntry.objects.count() == 3
    reason = waiting[0].service_category_id
    visit = start_service(agent, store.pk, immediate=True, category=str(reason))
    assert visit.origin == Interaction.Origin.WALK_IN_WAITING
    assert visit.out_of_order and visit.entry.number == 4
    with pytest.raises(QueueConflict):
        start_service(agent, store.pk)
    assert (
        list(
            QueueEntry.objects.filter(pk__in=[ticket.pk for ticket in waiting])
            .order_by("number")
            .values_list(
                "pk", "number", "queue_order", "arrived_at", "rejoined_at", "service_category_id"
            )
        )
        == before
    )
    assert start_service(peer, store.pk).entry_id == waiting[0].pk

    complete_service(
        agent, store.pk, entry_id=visit.entry_id, category_id=reason, interaction_id=visit.pk
    )
    stats = store_report(Interaction.objects.filter(ended_at__isnull=False))
    assert stats["completed"] == stats["walk_ins_with_wait"] == 1


@pytest.mark.django_db(transaction=True)
def test_postgresql_walk_in_and_fifo_keep_waiting_order(stores):
    store, _, _ = stores
    agent = staff("synthetic-walk-in-race", store)
    peer = staff("synthetic-fifo-race", store)
    waiting = [enqueue_synthetic(peer, store.pk) for _ in range(3)]
    gate = Barrier(2, timeout=10)
    category = str(waiting[0].service_category_id)

    def start(actor):
        close_old_connections()
        try:
            gate.wait()
            return start_service(actor, store.pk, immediate=actor == agent, category=category)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        walk_in, fifo = pool.map(start, (agent, peer))
    assert walk_in.origin == Interaction.Origin.WALK_IN_WAITING
    assert walk_in.entry.number == 4
    assert fifo.origin == Interaction.Origin.FIFO
    assert fifo.entry_id == waiting[0].pk
    remaining = QueueEntry.objects.filter(location=store, interactions__isnull=True)
    assert list(remaining.order_by("queue_order")) == waiting[1:]
    for original in waiting:
        persisted = QueueEntry.objects.get(pk=original.pk)
        assert (persisted.number, persisted.queue_order, persisted.arrived_at) == (
            original.number,
            original.queue_order,
            original.arrived_at,
        )


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("immediate", [False, True])
def test_postgresql_withdrawn_category_rejects_waiting_creation(stores, immediate):
    from shift_manager.queue import service

    store, _, _ = stores
    agent = staff("synthetic-withdrawal", store)
    waiting = enqueue_synthetic(agent, store.pk)
    reason = waiting.service_category
    reached_entry = Event()
    new_entry = service._new_entry

    def observed_new_entry(*args):
        reached_entry.set()
        return new_entry(*args)

    def create():
        close_old_connections()
        try:
            if immediate:
                return start_service(agent, store.pk, immediate=True, category=str(reason.pk))
            return enqueue(agent, store.pk, category=str(reason.pk))
        finally:
            connections.close_all()

    with patch.object(service, "_new_entry", side_effect=observed_new_entry):
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                # This is the same organization lock used by catalog withdrawal.
                Organization.objects.select_for_update(no_key=True).get(pk=store.organization_id)
                attempted = pool.submit(create)
                assert reached_entry.wait(10)
                ServiceCategory.objects.filter(pk=reason.pk).update(active=False)
            with pytest.raises(ValidationError):
                attempted.result(timeout=10)
    assert list(QueueEntry.objects.filter(location=store)) == [waiting]
    assert not Interaction.objects.exists()


@pytest.mark.django_db
def test_walk_in_rolls_back_entry_when_service_write_fails(stores):
    store, _, _ = stores
    agent = staff("synthetic-walk-in", store)
    waiting = enqueue_synthetic(agent, store.pk)
    with (
        patch("shift_manager.queue.service._create_interaction", side_effect=QueueConflict),
        pytest.raises(QueueConflict),
    ):
        start_service(agent, store.pk, immediate=True, category=str(waiting.service_category_id))
    assert list(QueueEntry.objects.filter(location=store)) == [waiting]
    assert not Interaction.objects.exists()


@pytest.mark.django_db
def test_cross_store_and_cross_organization_operations_are_denied(stores):
    store, sibling, outside = stores
    actor = staff("synthetic-agent", store)
    coordinator = staff("synthetic-coordinator", store, LocationGrant.Role.COORDINATOR)
    assert list(entries_for(coordinator, store.pk)) == []
    with pytest.raises(PermissionDenied):
        enqueue_synthetic(coordinator, store.pk)
    with pytest.raises(PermissionDenied):
        start_synthetic(coordinator, store.pk)
    for inaccessible in (sibling, outside):
        remote_agent = staff(f"synthetic-agent-{inaccessible.pk}", inaccessible)
        remote_entry = enqueue_synthetic(remote_agent, inaccessible.pk)
        with pytest.raises(PermissionDenied):
            entries_for(actor, inaccessible.pk)
        with pytest.raises(PermissionDenied):
            enqueue_synthetic(actor, inaccessible.pk)
        with pytest.raises(PermissionDenied):
            start_synthetic(actor, inaccessible.pk, entry_id=remote_entry.pk)
        with pytest.raises(PermissionDenied):
            finish_synthetic_visit(actor, inaccessible.pk, entry_id=remote_entry.pk)
        with pytest.raises(QueueConflict):
            start_synthetic(actor, store.pk, entry_id=remote_entry.pk)
        with pytest.raises(QueueConflict):
            finish_synthetic_visit(actor, store.pk, entry_id=remote_entry.pk)
        assert not Interaction.objects.filter(entry=remote_entry).exists()
        assert enqueue_synthetic(remote_agent, inaccessible.pk).number == 2


@pytest.mark.django_db(transaction=True)
def test_two_postgresql_connections_cannot_claim_the_same_ticket(stores):
    assert connection.vendor == "postgresql"
    store, _, _ = stores
    agents = [staff(f"synthetic-competitor-{number}", store) for number in range(2)]
    entry = enqueue_synthetic(agents[0], store.pk)
    ready = Barrier(2, timeout=10)

    def claim(agent):
        close_old_connections()
        try:
            ready.wait()
            return start_synthetic(agent, store.pk, entry_id=entry.pk).pk
        except QueueConflict:
            return None
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(claim, agents))
    assert results.count(None) == 1
    assert Interaction.objects.get(entry=entry).pk in results


@pytest.mark.django_db
def test_queue_write_rechecks_grant_after_location_lock(stores):
    store, _, _ = stores
    actor = staff("synthetic-agent", store)
    entry = enqueue_synthetic(actor, store.pk)
    allowed_before_lock = locations_for(actor, roles=[LocationGrant.Role.AGENT])
    with (
        patch(
            "shift_manager.queue.service.locations_for",
            side_effect=[allowed_before_lock, Location.objects.none()],
        ),
        pytest.raises(PermissionDenied),
    ):
        start_synthetic(actor, store.pk, entry_id=entry.pk)
    assert not Interaction.objects.filter(entry=entry).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("zone", "midnight"),
    [
        ("Europe/Madrid", datetime(2026, 3, 29, 22, tzinfo=UTC)),
        ("Europe/Madrid", datetime(2026, 10, 25, 23, tzinfo=UTC)),
        ("America/Los_Angeles", datetime(2026, 12, 31, 8, tzinfo=UTC)),
    ],
)
def test_unserved_expiry_at_store_midnight_without_losing_active_work(
    stores, monkeypatch, zone, midnight
):
    store, other, _ = stores
    store.timezone_name = zone
    store.save(update_fields=["timezone_name"])
    actor = staff("synthetic-agent", store)
    peer = staff("synthetic-peer", store)
    before = midnight - timedelta(seconds=1)
    operation = uuid4()
    reason = str(ServiceCategory.objects.get(organization=store.organization).pk)
    waiting = enqueue(actor, store.pk, category=reason, operation_id=operation)
    absent = enqueue_synthetic(actor, store.pk)
    serving = enqueue_synthetic(peer, store.pk)
    closed = enqueue_synthetic(actor, store.pk)
    QueueEntry.objects.filter(location=store).update(arrived_at=before)
    Interaction.objects.create(entry=serving, agent=peer, started_at=before)
    Interaction.objects.create(entry=closed, agent=actor, started_at=before, ended_at=before)
    VisitDetails.objects.create(entry=closed, follow_up=True, next_contact=midnight.date())
    other_ticket = QueueEntry.objects.create(
        number=1, location=other, created_by=actor, arrived_at=before
    )
    monkeypatch.setattr("django.utils.timezone.now", lambda: before)
    change_queue_disposition(actor, store.pk, entry_id=absent.pk, action=QueueEvent.Action.ABSENT)
    assert list(entries_for(actor, store.pk)) == [waiting, absent, serving, closed]
    assert expire_unserved_batch(store.pk) == 0
    monkeypatch.setattr("django.utils.timezone.now", lambda: midnight)
    assert list(entries_for(actor, store.pk)) == [serving, closed]
    with pytest.raises(QueueConflict):
        start_service(actor, store.pk, entry_id=waiting.pk)
    with pytest.raises(QueueConflict):
        start_service(actor, store.pk)
    with pytest.raises(QueueConflict):
        change_queue_disposition(
            actor, store.pk, entry_id=absent.pk, action=QueueEvent.Action.RESTORE
        )
    with pytest.raises(QueueConflict):
        enqueue(actor, store.pk, category=reason, operation_id=operation)
    assert expire_unserved_batch(store.pk) == 2
    assert expire_unserved_batch(store.pk) == 0
    for ticket in (waiting, absent):
        ticket.refresh_from_db()
        assert ticket.inactive_reason == QueueEntry.InactiveReason.EXPIRED
        assert ticket.arrived_at == before and not ticket.interactions.exists()
    assert QueueEntry.objects.get(creation_id=operation).pk == waiting.pk
    assert Interaction.objects.filter(entry=serving, ended_at__isnull=True).exists()
    assert VisitDetails.objects.get(entry=closed).follow_up
    other_ticket.refresh_from_db()
    assert not other_ticket.inactive_reason
    assert QueueEntry.objects.filter(location=store).count() == 4


@pytest.mark.django_db
def test_restored_tickets_keep_number_and_arrival_but_rejoin_at_tail(stores):
    store, _, _ = stores
    agent = staff("synthetic-agent", store)
    peer = staff("synthetic-peer", store)
    first, second, cancelled = [enqueue_synthetic(agent, store.pk) for _ in range(3)]
    arrived_at = first.arrived_at
    action = QueueEvent.Action
    change_queue_disposition(agent, store.pk, entry_id=first.pk, action=action.ABSENT)
    change_queue_disposition(peer, store.pk, entry_id=cancelled.pk, action=action.CANCEL)
    for entry in (first, cancelled):
        with pytest.raises(QueueConflict):
            start_synthetic(agent, store.pk, entry_id=entry.pk)
    with pytest.raises(QueueConflict):
        change_queue_disposition(agent, store.pk, entry_id=cancelled.pk, action=action.RESTORE)
    assert not Interaction.objects.exists()

    now = timezone.now()
    with patch("shift_manager.queue.service.timezone.now", return_value=now):
        change_queue_disposition(peer, store.pk, entry_id=first.pk, action=action.RESTORE)
    with pytest.raises(QueueConflict):
        change_queue_disposition(peer, store.pk, entry_id=first.pk, action=action.RESTORE)
    fourth = enqueue_synthetic(agent, store.pk)
    first.refresh_from_db()
    cancelled.refresh_from_db()
    assert first.number == 1
    assert fourth.number == 4
    assert cancelled.inactive_reason == QueueEntry.InactiveReason.CANCELLED
    assert first.arrived_at == arrived_at
    assert first.rejoined_at == now
    assert list(first.events.order_by("pk").values_list("action", "actor_id")) == [
        (action.ABSENT, agent.pk),
        (action.RESTORE, peer.pk),
    ]
    assert cancelled.events.get().action == action.CANCEL
    assert cancelled.events.get().actor == peer

    for entry in (second, first, fourth):
        service = start_synthetic(agent, store.pk)
        assert service.entry == entry
        for command in (action.ABSENT, action.CANCEL):
            with pytest.raises(QueueConflict):
                change_queue_disposition(peer, store.pk, entry_id=entry.pk, action=command)
        finish_synthetic_visit(agent, store.pk, entry_id=entry.pk)


@pytest.mark.django_db
def test_disposition_checks_agent_grant_and_ticket_store(stores):
    store, _, other = stores
    agent = staff("synthetic-agent", store)
    coordinator = staff("synthetic-coordinator", store, LocationGrant.Role.COORDINATOR)
    remote = staff("synthetic-remote", other)
    local_entry = enqueue_synthetic(agent, store.pk)
    remote_entry = enqueue_synthetic(remote, other.pk)
    for action in QueueEvent.Action.values:
        with pytest.raises(PermissionDenied):
            change_queue_disposition(coordinator, store.pk, entry_id=local_entry.pk, action=action)
        with pytest.raises(PermissionDenied):
            change_queue_disposition(agent, other.pk, entry_id=remote_entry.pk, action=action)
        with pytest.raises(QueueConflict):
            change_queue_disposition(agent, store.pk, entry_id=remote_entry.pk, action=action)
    assert not QueueEvent.objects.exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("action", [QueueEvent.Action.ABSENT, QueueEvent.Action.CANCEL])
def test_postgresql_serializes_claim_against_disposition(stores, action):
    assert connection.vendor == "postgresql"
    store, _, _ = stores
    agent = staff("synthetic-agent", store)
    peer = staff("synthetic-peer", store)
    entry = enqueue_synthetic(agent, store.pk)
    ready = Barrier(2, timeout=10)

    def attempt(operation, user, **kwargs):
        close_old_connections()
        try:
            ready.wait()
            operation(user, store.pk, entry_id=entry.pk, **kwargs)
            return True
        except QueueConflict:
            return False
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        claim = pool.submit(attempt, start_synthetic, agent)
        disposition = pool.submit(attempt, change_queue_disposition, peer, action=action)
        assert claim.result() != disposition.result()
    assert Interaction.objects.filter(entry=entry).exists() != entry.events.exists()


@pytest.mark.django_db
def test_transfers_keep_one_visit_with_successive_interventions(stores, settings):
    store, _, other = stores
    sender = staff("synthetic-sender", store, usable=True)
    recipient = staff("synthetic-recipient", store, usable=True)
    third = staff("synthetic-third", store)
    foreign = staff("synthetic-foreign", other)
    viewer = staff("synthetic-viewer", store, LocationGrant.Role.COORDINATOR)
    disabled = staff("synthetic-disabled", store)
    unenrolled = staff("synthetic-unenrolled", store)
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    for actor in (sender, recipient, foreign, viewer, disabled):
        enroll(actor)
    disabled.is_active = False
    disabled.save(update_fields=["is_active"])
    entry = enqueue_synthetic(sender, store.pk)
    original_number, original_arrival = entry.number, entry.arrived_at
    first = start_synthetic(sender, store.pk)

    for ineligible in (sender, foreign, viewer, disabled, unenrolled):
        with pytest.raises(QueueConflict):
            transfer_service(
                sender,
                store.pk,
                entry_id=entry.pk,
                interaction_id=first.pk,
                recipient_id=ineligible.pk,
            )
    with pytest.raises(QueueConflict):
        transfer_service(
            third, store.pk, entry_id=entry.pk, interaction_id=first.pk, recipient_id=recipient.pk
        )
    with pytest.raises(PermissionDenied):
        transfer_service(
            viewer, store.pk, entry_id=entry.pk, interaction_id=first.pk, recipient_id=recipient.pk
        )

    second = transfer_service(
        sender, store.pk, entry_id=entry.pk, interaction_id=first.pk, recipient_id=recipient.pk
    )
    first.refresh_from_db()
    assert first.transferred and first.ended_at == second.started_at
    assert second.origin == Interaction.Origin.TRANSFER
    assert (first.agent, second.agent) == (sender, recipient)
    with pytest.raises(QueueConflict):
        finish_synthetic_visit(sender, store.pk, entry_id=entry.pk)
    with pytest.raises(IntegrityError), transaction.atomic():
        Interaction.objects.create(entry=entry, agent=third)
    final = transfer_service(
        recipient, store.pk, entry_id=entry.pk, interaction_id=second.pk, recipient_id=sender.pk
    )
    for stale_id in (None, first.pk):
        with pytest.raises(QueueConflict):
            finish_synthetic_visit(sender, store.pk, entry_id=entry.pk, interaction_id=stale_id)
    with pytest.raises(QueueConflict):
        transfer_service(
            sender,
            store.pk,
            entry_id=entry.pk,
            interaction_id=first.pk,
            recipient_id=recipient.pk,
        )
    finish_synthetic_visit(sender, store.pk, entry_id=entry.pk, interaction_id=final.pk)
    second.refresh_from_db()
    final.refresh_from_db()
    entry.refresh_from_db()
    assert second.transferred and second.ended_at == final.started_at
    assert final.ended_at is not None and not final.transferred
    assert (entry.number, entry.arrived_at) == (original_number, original_arrival)
    assert entry.interactions.count() == 3
    assert entry.interactions.filter(ended_at__isnull=False, transferred=False).count() == 1
    assert not entry.interactions.filter(ended_at__isnull=True).exists()
    with pytest.raises(QueueConflict):
        start_synthetic(third, store.pk, entry_id=entry.pk)


@pytest.mark.django_db
def test_transfer_recipient_uses_effective_sign_in_policy(stores, settings):
    store, _, other = stores
    sender = staff("synthetic-sender", store)
    recipient = staff("synthetic-recipient", store, usable=True)
    no_password = staff("synthetic-no-password", store)
    mixed = staff("synthetic-mixed", store, usable=True)
    LocationGrant.objects.create(user=mixed, location=other, role=LocationGrant.Role.COORDINATOR)
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    enroll(no_password)
    original = start_synthetic(sender, store.pk, immediate=True)

    def transfer():
        return transfer_service(
            sender,
            store.pk,
            entry_id=original.entry_id,
            interaction_id=original.pk,
            recipient_id=recipient.pk,
        )

    assert not transfer_recipients(sender, store).exists()
    store.organization.agent_mfa_required = False
    store.organization.save(update_fields=["agent_mfa_required"])
    assert list(transfer_recipients(sender, store)) == [recipient]

    # Recheck the live policy after an earlier snapshot has offered the recipient.
    store.organization.agent_mfa_required = True
    store.organization.save(update_fields=["agent_mfa_required"])
    with pytest.raises(QueueConflict):
        transfer()
    original.refresh_from_db()
    assert original.ended_at is None and not original.transferred

    store.organization.agent_mfa_required = False
    store.organization.save(update_fields=["agent_mfa_required"])
    assert transfer().agent == recipient


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("change", ["account", "policy"])
def test_transfer_rejects_concurrent_recipient_policy_change(stores, settings, change):
    store, _, _ = stores
    sender = staff("synthetic-sender", store)
    recipient = staff("synthetic-recipient", store, usable=True)
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    Organization.objects.filter(pk=store.organization_id).update(agent_mfa_required=False)
    original = start_synthetic(sender, store.pk, immediate=True)
    assert list(transfer_recipients(sender, store)) == [recipient]
    updated = Event()
    finish = Event()

    def change_eligibility():
        close_old_connections()
        try:
            with transaction.atomic():
                if change == "account":
                    User.objects.filter(pk=recipient.pk).update(is_active=False)
                else:
                    Organization.objects.filter(pk=store.organization_id).update(
                        agent_mfa_required=True
                    )
                updated.set()
                assert finish.wait(timeout=10)
        finally:
            connections.close_all()

    def transfer():
        return transfer_service(
            sender,
            store.pk,
            entry_id=original.entry_id,
            interaction_id=original.pk,
            recipient_id=recipient.pk,
        )

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(change_eligibility)
        try:
            assert updated.wait(timeout=10)
            with pytest.raises(QueueConflict):
                transfer()
        finally:
            finish.set()
        future.result()
    assert not transfer_recipients(sender, store).exists()
    original.refresh_from_db()
    assert original.ended_at is None and not original.transferred
    assert original.entry.interactions.count() == 1


@pytest.mark.django_db(transaction=True)
def test_administrative_grant_cannot_change_transfer_eligibility_mid_write(stores, settings):
    from shift_manager.queue import service

    store, _, other = stores
    sender = staff("synthetic-sender", store)
    recipient = staff("synthetic-recipient", store, usable=True)
    platform = User.objects.create_user(username="synthetic-platform", is_superuser=True)
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    enroll(platform)
    Organization.objects.filter(pk=store.organization_id).update(agent_mfa_required=False)
    original = start_synthetic(sender, store.pk, immediate=True)
    after_check = Event()
    proceed = Event()
    create = service._create_interaction

    def paused_create(**fields):
        after_check.set()
        assert proceed.wait(timeout=10)
        return create(**fields)

    def transfer(active):
        return transfer_service(
            sender,
            store.pk,
            entry_id=active.entry_id,
            interaction_id=active.pk,
            recipient_id=recipient.pk,
        )

    def concurrent_transfer():
        close_old_connections()
        try:
            return transfer(original)
        finally:
            connections.close_all()

    def assign():
        request = RequestFactory().post(
            "/", {"username": recipient.username, "role": LocationGrant.Role.COORDINATOR}
        )
        request.user = platform
        request.session = {
            VERIFIED: {"start": session_time(), "generation": str(platform.factor.generation)}
        }
        return assign_administrative_grant(request, other.organization_id, other.pk)

    with (
        patch.object(service, "_create_interaction", side_effect=paused_create),
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        future = pool.submit(concurrent_transfer)
        try:
            assert after_check.wait(timeout=10)
            response = assign()
            assert response.status_code == 409
            assert b"This account is being updated. Try again." in response.content
            assert not LocationGrant.objects.filter(user=recipient, location=other).exists()
        finally:
            proceed.set()
        current = future.result()
    assert current.agent_id == recipient.pk
    assert assign().status_code == 302
    assert LocationGrant.objects.filter(
        user=recipient, location=other, role=LocationGrant.Role.COORDINATOR
    ).exists()

    finish_synthetic_visit(
        recipient, store.pk, entry_id=current.entry_id, interaction_id=current.pk
    )
    later = start_synthetic(sender, store.pk, immediate=True)
    with pytest.raises(QueueConflict):
        transfer(later)
    later.refresh_from_db()
    assert later.ended_at is None and not later.transferred


@pytest.mark.django_db(transaction=True)
def test_independent_transfers_share_the_same_organization_policy_lock(stores, settings):
    from shift_manager.queue import service

    first, second, _ = stores
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    Organization.objects.filter(pk=first.organization_id).update(agent_mfa_required=False)
    visits = []
    for location in (first, second):
        sender = staff(f"synthetic-sender-{location.pk}", location)
        recipient = staff(f"synthetic-recipient-{location.pk}", location, usable=True)
        visits.append(
            (sender, location, start_synthetic(sender, location.pk, immediate=True), recipient)
        )
    ready = Barrier(2, timeout=10)
    create = service._create_interaction

    def synchronized_create(**fields):
        ready.wait()
        return create(**fields)

    def transfer(visit):
        sender, location, original, recipient = visit
        close_old_connections()
        try:
            current = transfer_service(
                sender,
                location.pk,
                entry_id=original.entry_id,
                interaction_id=original.pk,
                recipient_id=recipient.pk,
            )
            assert current.agent_id == recipient.pk
        finally:
            connections.close_all()

    with (
        patch.object(service, "_create_interaction", side_effect=synchronized_create),
        ThreadPoolExecutor(max_workers=2) as pool,
    ):
        list(pool.map(transfer, visits))


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("action", ["claim", "restore", "absence", "cancel"])
def test_midnight_is_rechecked_after_waiting_for_store_lock(stores, monkeypatch, action):
    from shift_manager.queue import service

    store, _, _ = stores
    actor = staff("synthetic-worker", store)
    before = datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC)
    now = before
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    ticket = enqueue_synthetic(actor, store.pk)
    QueueEntry.objects.filter(pk=ticket.pk).update(arrived_at=before)
    if action == "restore":
        change_queue_disposition(
            actor, store.pk, entry_id=ticket.pk, action=QueueEvent.Action.ABSENT
        )
    attempted = Event()
    original = service._location

    def before_lock(*args, **kwargs):
        attempted.set()
        return original(*args, **kwargs)

    monkeypatch.setattr(service, "_location", before_lock)

    def try_action():
        close_old_connections()
        try:
            with pytest.raises(QueueConflict):
                if action == "claim":
                    start_service(actor, store.pk, entry_id=ticket.pk)
                else:
                    change_queue_disposition(
                        actor,
                        store.pk,
                        entry_id=ticket.pk,
                        action={
                            "restore": QueueEvent.Action.RESTORE,
                            "absence": QueueEvent.Action.ABSENT,
                            "cancel": QueueEvent.Action.CANCEL,
                        }[action],
                    )
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            Location.objects.select_for_update(no_key=True).get(pk=store.pk)
            pending = pool.submit(try_action)
            assert attempted.wait(timeout=10)
            now = before + timedelta(seconds=1)
        pending.result(timeout=10)
    assert not ticket.interactions.exists()
    assert ticket.events.count() == int(action == "restore")
    assert expire_unserved_batch(store.pk) == 1
    assert expire_unserved_batch(store.pk) == 0


@pytest.mark.django_db
def test_unserved_cleanup_batches_do_not_consume_current_day_or_rewrite_operations(stores):
    store, _, _ = stores
    actor = staff("synthetic-worker", store)
    expired_at = timezone.now() - timedelta(days=2)
    entries = QueueEntry.objects.bulk_create(
        QueueEntry(
            location=store,
            number=number,
            created_by=actor,
            arrived_at=expired_at,
            creation_id=uuid4(),
            creation_request="enqueue:1",
        )
        for number in range(1, 202)
    )
    current = enqueue_synthetic(actor, store.pk)
    assert expire_unserved_batch(store.pk) == 200
    assert expire_unserved_batch(store.pk) == 1
    assert expire_unserved_batch(store.pk) == 0
    assert list(entries_for(actor, store.pk)) == [current]
    assert set(
        QueueEntry.objects.filter(inactive_reason=QueueEntry.InactiveReason.EXPIRED).values_list(
            "creation_id", flat=True
        )
    ) == {entry.creation_id for entry in entries}


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("competitor", ["completion", "recipient_revocation", "sender_revocation"])
def test_postgresql_serializes_transfer_against_closure_and_revocation(
    stores, competitor, settings
):
    assert connection.vendor == "postgresql"
    store, _, _ = stores
    sender = staff("synthetic-sender", store)
    recipient = staff("synthetic-recipient", store, usable=True)
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    enroll(recipient)
    manager = staff("synthetic-manager", store, LocationGrant.Role.LOCATION_ADMIN)
    enroll(manager)
    manager_factor_generation = str(manager.factor.generation)
    subject = sender if competitor == "sender_revocation" else recipient
    grant = LocationGrant.objects.get(user=subject, location=store)
    entry = enqueue_synthetic(sender, store.pk)
    original = start_synthetic(sender, store.pk)
    ready = Barrier(2, timeout=10)

    def transfer():
        transfer_service(
            sender,
            store.pk,
            entry_id=entry.pk,
            interaction_id=original.pk,
            recipient_id=recipient.pk,
        )
        return True

    def compete():
        if competitor == "completion":
            finish_synthetic_visit(sender, store.pk, entry_id=entry.pk, interaction_id=original.pk)
            return True
        request = RequestFactory().post("/")
        request.user = manager
        request.session = {
            VERIFIED: {"start": session_time(), "generation": manager_factor_generation}
        }
        response = revoke_agent(request, store.pk, grant.pk)
        assert response.status_code in (302, 409)
        return response.status_code == 302

    def attempt(operation):
        close_old_connections()
        try:
            ready.wait()
            return operation()
        except QueueConflict:
            return False
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        transfer_future = pool.submit(attempt, transfer)
        competing_future = pool.submit(attempt, compete)
        transferred, competed = transfer_future.result(), competing_future.result()

    active = entry.interactions.filter(ended_at__isnull=True)
    if competitor == "sender_revocation":
        assert transferred
        assert active.get().agent == recipient
        assert LocationGrant.objects.filter(pk=grant.pk).exists() != competed
    elif competitor == "recipient_revocation":
        assert transferred != competed
        assert active.get().agent == (recipient if transferred else sender)
        assert LocationGrant.objects.filter(pk=grant.pk).exists() == transferred
    else:
        assert transferred != competed
        assert list(active.values_list("agent_id", flat=True)) == (
            [recipient.pk] if transferred else []
        )
    assert entry.interactions.count() == (2 if transferred else 1)
    if competitor != "completion":
        assert LocationGrantEvent.objects.filter(subject=subject).exists() == competed


@pytest.mark.django_db
def test_busy_agent_cannot_claim_or_receive_another_visit(stores, settings):
    store, _, _ = stores
    agent = staff("synthetic-busy", store, usable=True)
    peer = staff("synthetic-peer", store)
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    enroll(agent)
    first = start_synthetic(agent, store.pk, immediate=True)
    waiting = enqueue_synthetic(agent, store.pk)
    for command in ({}, {"entry_id": waiting.pk}, {"immediate": True}):
        with (
            translation.override("en"),
            pytest.raises(QueueConflict, match="already has an active visit"),
        ):
            start_synthetic(agent, store.pk, **command)
    assert QueueEntry.objects.filter(location=store).count() == 2
    assert not waiting.interactions.exists()
    second = start_synthetic(peer, store.pk)
    with pytest.raises(QueueConflict):
        transfer_service(
            peer,
            store.pk,
            entry_id=waiting.pk,
            interaction_id=second.pk,
            recipient_id=agent.pk,
        )
    second.refresh_from_db()
    assert second.ended_at is None and not second.transferred
    assert waiting.interactions.count() == 1
    finish_synthetic_visit(agent, store.pk, entry_id=first.entry_id)
    transferred = transfer_service(
        peer, store.pk, entry_id=waiting.pk, interaction_id=second.pk, recipient_id=agent.pk
    )
    assert transferred.agent == agent


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("separate_stores", [False, True])
def test_postgresql_prevents_same_agent_claiming_distinct_tickets(stores, separate_stores):
    assert connection.vendor == "postgresql"
    store, sibling, _ = stores
    agent = staff("synthetic-competitor", store)
    first = enqueue_synthetic(agent, store.pk)
    if separate_stores:
        other_agent = staff("synthetic-second-store", sibling)
        second = enqueue_synthetic(other_agent, sibling.pk)
    else:
        second = enqueue_synthetic(agent, store.pk)
    entries = (first, second)
    ready = Barrier(2, timeout=10)

    def claim(entry):
        close_old_connections()
        try:
            ready.wait()
            if separate_stores:
                # Independently exercise the global constraint below authorization.
                from shift_manager.queue.service import _create_interaction

                return _create_interaction(entry=entry, agent=agent).pk
            return start_synthetic(agent, entry.location_id, entry_id=entry.pk).pk
        except QueueConflict:
            return None
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(claim, entries))
    assert results.count(None) == 1
    assert Interaction.objects.get(agent=agent, ended_at__isnull=True).pk in results
    assert QueueEntry.objects.filter(pk__in=[entry.pk for entry in entries]).count() == 2


@pytest.mark.django_db(transaction=True)
def test_postgresql_serializes_transfer_against_cross_store_claim(stores, settings):
    from shift_manager.queue import service

    store, sibling, _ = stores
    sender = staff("synthetic-sender", store)
    recipient = staff("synthetic-recipient", store, usable=True)
    sibling_agent = staff("synthetic-second-store", sibling)
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    enroll(recipient)
    original = start_synthetic(sender, store.pk, immediate=True)
    waiting = enqueue_synthetic(sibling_agent, sibling.pk)
    ready = Barrier(2, timeout=10)
    create = service._create_interaction

    def synchronized_create(**fields):
        ready.wait()
        return create(**fields)

    def transfer():
        return transfer_service(
            sender,
            store.pk,
            entry_id=original.entry_id,
            interaction_id=original.pk,
            recipient_id=recipient.pk,
        )

    def claim():
        return service._create_interaction(entry=waiting, agent=recipient)

    def attempt(operation):
        close_old_connections()
        try:
            return operation()
        except QueueConflict:
            return None
        finally:
            connections.close_all()

    with (
        patch.object(service, "_create_interaction", side_effect=synchronized_create),
        ThreadPoolExecutor(max_workers=2) as pool,
    ):
        transferred, claimed = pool.map(attempt, (transfer, claim))

    assert (transferred is None) != (claimed is None)
    assert Interaction.objects.get(agent=recipient, ended_at__isnull=True) == (
        transferred or claimed
    )
    original.refresh_from_db()
    assert original.transferred == (transferred is not None)
    assert (original.ended_at is not None) == original.transferred
    assert original.entry.interactions.count() == (2 if transferred else 1)
    assert waiting.interactions.count() == (1 if claimed else 0)


@pytest.mark.django_db
def test_database_rejects_second_active_visit_for_same_agent(stores):
    store, sibling, _ = stores
    agent = staff("synthetic-busy", store)
    first = start_synthetic(agent, store.pk, immediate=True)
    other = QueueEntry.objects.create(location=sibling, number=1, created_by=agent)
    with pytest.raises(IntegrityError), transaction.atomic():
        Interaction.objects.create(entry=other, agent=agent)
    assert not other.interactions.exists()
    finish_synthetic_visit(agent, store.pk, entry_id=first.entry_id)
    Interaction.objects.create(entry=other, agent=agent)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("operation", ["immediate", "transfer"])
def test_postgresql_serializes_two_operations_for_one_agent(stores, settings, operation):
    assert connection.vendor == "postgresql"
    store, _, _ = stores
    agent = staff("synthetic-target", store, usable=True)
    waiting = enqueue_synthetic(agent, store.pk)
    originals = []
    if operation == "transfer":
        settings.MFA_KEY = Fernet.generate_key().decode("ascii")
        enroll(agent)
        for index in range(2):
            sender = staff(f"synthetic-source-{index}", store)
            originals.append(start_synthetic(sender, store.pk, immediate=True))

    def ticket_rows():
        return QueueEntry.objects.filter(location=store).order_by("number").values()

    before = list(ticket_rows())
    ready = Barrier(2, timeout=10)

    def attempt(original):
        close_old_connections()
        try:
            ready.wait()
            if original is None:
                return start_synthetic(agent, store.pk, immediate=True)
            return transfer_service(
                original.agent,
                store.pk,
                entry_id=original.entry_id,
                interaction_id=original.pk,
                recipient_id=agent.pk,
            )
        except QueueConflict:
            return None
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, originals or [None, None]))

    assert results.count(None) == 1
    winner = next(result for result in results if result is not None)
    assert Interaction.objects.get(agent=agent, ended_at__isnull=True) == winner
    assert not waiting.interactions.exists()
    assert not QueueEvent.objects.exists()
    assert not VisitDetails.objects.exists()

    if operation == "immediate":
        after = list(ticket_rows())
        assert len(after) == len(before) + 1
        assert after[:-1] == before
        assert after[-1]["id"] == winner.entry_id
        assert after[-1]["number"] == waiting.number + 1
        assert winner.origin == Interaction.Origin.WALK_IN_WAITING
        assert winner.out_of_order
        assert Interaction.objects.count() == 1
    else:
        assert list(ticket_rows()) == before
        assert winner.origin == Interaction.Origin.TRANSFER
        assert Interaction.objects.count() == 3
        for original in originals:
            updated = Interaction.objects.get(pk=original.pk)
            assert updated.agent_id == original.agent_id
            assert updated.started_at == original.started_at
            assert updated.entry_id == original.entry_id
            if original.entry_id == winner.entry_id:
                assert updated.transferred and updated.ended_at == winner.started_at
            else:
                assert not updated.transferred and updated.ended_at is None


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("immediate", [False, True])
def test_postgresql_serializes_creation_retries(stores, immediate):
    store, _, _ = stores
    actor = staff("synthetic-retry", store)
    category = str(ServiceCategory.objects.get(organization=store.organization).pk)
    operation_id = uuid4()
    gate = Barrier(2, timeout=10)

    def create():
        close_old_connections()
        try:
            gate.wait()
            if immediate:
                return start_service(
                    actor, store.pk, immediate=True, category=category, operation_id=operation_id
                )
            return enqueue(actor, store.pk, category=category, operation_id=operation_id)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(create) for _ in range(2)]
        first, retry = [attempt.result() for attempt in attempts]
    assert first.pk == retry.pk
    assert QueueEntry.objects.get().creation_id == operation_id
    assert Interaction.objects.count() == immediate


@pytest.mark.django_db
def test_replay_does_not_cross_actor_or_location_or_survive_grant_withdrawal(stores):
    store, sibling, outside = stores
    actor = staff("synthetic-original", store)
    peer = staff("synthetic-peer", store, LocationGrant.Role.LOCATION_ADMIN)
    LocationGrant.objects.create(
        user=peer, location=sibling, role=LocationGrant.Role.LOCATION_ADMIN
    )
    operation_id = uuid4()
    category = str(ServiceCategory.objects.get(organization=store.organization).pk)
    entry = enqueue(actor, store.pk, category=category, operation_id=operation_id)
    for location in (store, sibling):
        with pytest.raises(QueueConflict):
            enqueue(peer, location.pk, category=category, operation_id=operation_id)
    LocationGrant.objects.filter(user=actor).delete()
    for location in (store, outside):
        with pytest.raises(PermissionDenied):
            enqueue(actor, location.pk, category=category, operation_id=operation_id)
    assert QueueEntry.objects.get() == entry
