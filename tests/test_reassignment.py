"""Protect commercial exclusivity, authorized moves and existing history."""

import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet
from django.contrib.auth import SESSION_KEY
from django.db import IntegrityError, close_old_connections, connection, connections, transaction
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from test_platform_admin import sign_in

from shift_manager.accounts.factors import enroll
from shift_manager.accounts.models import (
    Location,
    LocationGrant,
    LocationGrantEvent,
    Organization,
    User,
)
from shift_manager.accounts.trusted_devices import new_device
from shift_manager.queue.models import Interaction, QueueEntry, VisitDetails

pytestmark = pytest.mark.django_db
ROLE = LocationGrant.Role


@pytest.fixture
def assignments(settings):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    organization = Organization.objects.create(
        name="Synthetic", agent_trusted_device_days=1, report_mode=1
    )
    source = Location.objects.create(organization=organization, name="Source")
    target = Location.objects.create(organization=organization, name="Target")
    outside = Location.objects.create(
        organization=Organization.objects.create(name="Synthetic outside", report_mode=1),
        name="Target",
    )
    agent = User.objects.create_user(
        username="synthetic-commercial", password=secrets.token_urlsafe(24)
    )
    grant = LocationGrant.objects.create(user=agent, location=source, role=ROLE.AGENT)
    root = User.objects.create_user(username="synthetic-platform-admin", is_superuser=True)
    return source, target, outside, grant, root


def move_url(grant):
    return reverse(
        "reassign-agent", args=[grant.location.organization_id, grant.location_id, grant.pk]
    )


def test_exclusive_assignment_does_not_limit_admin_roles(assignments):
    source, target, outside, grant, _ = assignments
    for location in (target, outside):
        with pytest.raises(IntegrityError), transaction.atomic():
            LocationGrant.objects.create(user=grant.user, location=location, role=ROLE.AGENT)
    for location in (source, target, outside):
        LocationGrant.objects.create(user=grant.user, location=location, role=ROLE.COORDINATOR)
    assert LocationGrant.objects.filter(user=grant.user, role=ROLE.COORDINATOR).count() == 3


def test_reassignment_requires_platform_mfa_and_refuses_pending_work(assignments):
    source, target, _, grant, root = assignments
    client = sign_in(grant.user)
    url = move_url(grant)
    assert client.post(url, {"destination": target.pk}, secure=True).status_code == 404
    assert (
        sign_in(root, age=301).post(url, {"destination": target.pk}, secure=True).status_code == 403
    )
    operator = sign_in(root)
    assert operator.post(url, {"destination": source.pk}, secure=True).status_code == 400
    ticket = QueueEntry.objects.create(location=source, number=1, created_by=grant.user)
    visit = Interaction.objects.create(entry=ticket, agent=grant.user)
    assert operator.post(url, {"destination": target.pk}, secure=True).status_code == 409
    visit.ended_at = timezone.now()
    visit.save(update_fields=["ended_at"])
    details = VisitDetails.objects.create(entry=ticket, follow_up=True, follow_up_grant=grant)
    assert operator.post(url, {"destination": target.pk}, secure=True).status_code == 409
    details.follow_up_grant = None
    details.save(update_fields=["follow_up_grant"])
    assert operator.post(url, {"destination": target.pk}, secure=True).status_code == 302
    assert operator.post(url, {"destination": target.pk}, secure=True).status_code == 404
    assert VisitDetails.objects.get(entry=ticket).pk == details.pk
    assert VisitDetails.objects.get(entry=ticket).follow_up
    assert Interaction.objects.get(entry=ticket).agent_id == grant.user_id


@pytest.mark.parametrize("same_organization", [True, False])
def test_move_checks_the_current_assignee_and_keeps_origin_history(assignments, same_organization):
    source, target, outside, grant, root = assignments
    destination = target if same_organization else outside
    recipient = User.objects.create_user(username="synthetic-local-recipient")
    assigned = LocationGrant.objects.create(user=recipient, location=source, role=ROLE.AGENT)
    ticket = QueueEntry.objects.create(location=source, number=1, created_by=grant.user)
    interaction = Interaction.objects.create(
        entry=ticket, agent=grant.user, started_at=ticket.arrived_at, ended_at=timezone.now()
    )
    detail = VisitDetails.objects.create(
        entry=ticket,
        follow_up=True,
        follow_up_grant=assigned,
        phone="+12025550123",
        notes="Synthetic local task",
    )
    operator = sign_in(root)
    assert (
        operator.post(move_url(assigned), {"destination": destination.pk}, secure=True).status_code
        == 409
    )
    assert (
        operator.post(move_url(grant), {"destination": destination.pk}, secure=True).status_code
        == 302
    )
    detail.refresh_from_db()
    interaction.refresh_from_db()
    assert detail.follow_up and detail.follow_up_grant == assigned
    assert ticket.created_by_id == interaction.agent_id == grant.user_id
    assert ticket.location_id == source.pk
    task = reverse("my-follow-up", args=[source.pk, interaction.pk])
    assert sign_in(recipient).get(task, secure=True).status_code == 200
    updated = User.objects.get(pk=grant.user_id)
    password = secrets.token_urlsafe(24)
    updated.set_password(password)
    updated.save(update_fields=["password"])
    _, codes = enroll(updated)
    client = Client()
    assert client.post(
        reverse("sign-in"), {"username": updated.username, "password": password}, secure=True
    ).url == reverse("factor")
    assert client.post(
        reverse("factor"), {"code": codes[0], "recovery": "on"}, secure=True
    ).url == reverse("home")
    assert client.get(task, secure=True).status_code == 403
    assert (
        client.get(
            reverse("my-follow-up", args=[destination.pk, interaction.pk]), secure=True
        ).status_code
        == 404
    )


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("same_organization", [True, False])
def test_audited_move_revokes_sessions_and_detailed_old_scope(assignments, same_organization):
    source, target, outside, grant, root = assignments
    destination = target if same_organization else outside
    agent = grant.user
    old_session = sign_in(agent)
    device, _ = new_device(agent, agent.factor.generation)
    queue = reverse("location-queue", args=[source.pk])
    assert old_session.get(queue, secure=True).status_code == 200
    ticket = QueueEntry.objects.create(location=source, number=1, created_by=agent)
    closed = Interaction.objects.create(
        entry=ticket, agent=agent, started_at=ticket.arrived_at, ended_at=timezone.now()
    )
    VisitDetails.objects.create(entry=ticket, notes="Synthetic closed visit")
    history = reverse("my-visits", args=[source.pk])
    detail = reverse("my-visit", args=[source.pk, closed.pk])
    agenda = reverse("my-follow-up-agenda", args=[source.pk])
    search = {"customer": "Synthetic closed"}
    report = reverse("daily-report", args=[source.pk])
    export = reverse("export-my-visits", args=[source.pk])
    day = {"day": timezone.localdate(closed.ended_at).isoformat()}
    assert b"Synthetic closed visit" in old_session.get(detail, secure=True).content
    assert detail.encode() in old_session.post(history, search, secure=True).content
    assert old_session.get(report, day, secure=True).context["timings"]["count"] == 1
    assert b"Synthetic closed visit" in old_session.post(export, day, secure=True).content
    assert (
        sign_in(root)
        .post(move_url(grant), {"destination": destination.pk}, secure=True)
        .status_code
        == 302
    )
    assert not type(device).objects.filter(pk=device.pk).exists()
    assert old_session.get(queue, secure=True).status_code == 302
    assert SESSION_KEY not in old_session.session
    agent.refresh_from_db()
    password = secrets.token_urlsafe(24)
    agent.set_password(password)
    agent.save(update_fields=["password"])
    _, codes = enroll(agent)
    new_session = Client()
    response = new_session.post(
        reverse("sign-in"), {"username": agent.username, "password": password}, secure=True
    )
    assert response.url == reverse("factor")
    response = new_session.post(
        reverse("factor"), {"code": codes[0], "recovery": "on"}, secure=True
    )
    assert response.url == reverse("home")
    for url in (
        queue,
        history,
        history + "?pending=1",
        detail,
        agenda,
    ):
        assert new_session.get(url, secure=True).status_code == 403
    for url in (history, history + "?pending=1", agenda):
        denied = new_session.post(url, search, secure=True)
        assert denied.status_code == 403
        assert detail.encode() not in denied.content
    assert new_session.post(export, day, secure=True).status_code == 403
    assert new_session.get(report, day, secure=True).status_code == 403
    new_queue = reverse("location-queue", args=[destination.pk])
    assert new_session.get(new_queue, secure=True).status_code == 200
    new_history = reverse("my-visits", args=[destination.pk])
    results = new_session.post(new_history, search, secure=True)
    assert results.status_code == 200 and results.context["page"].paginator.count == 0
    new_report = new_session.get(reverse("daily-report", args=[destination.pk]), day, secure=True)
    assert new_report.context["timings"]["count"] == 0
    assert LocationGrant.objects.get(user=agent, role=ROLE.AGENT).location_id == destination.pk
    assert set(
        LocationGrantEvent.objects.filter(actor=root, subject=agent).values_list(
            "action", "location_id"
        )
    ) == {
        (LocationGrantEvent.Action.REVOKED, source.pk),
        (LocationGrantEvent.Action.ASSIGNED, destination.pk),
    }


@pytest.mark.django_db(transaction=True)
def test_postgresql_serializes_two_writers_for_exclusive_commercial_grant():
    organization = Organization.objects.create(name="Synthetic")
    locations = [
        Location.objects.create(organization=organization, name=name) for name in ("One", "Two")
    ]
    agent = User.objects.create_user(username="synthetic-competitor")
    start = Barrier(2, timeout=10)

    def assign(location):
        close_old_connections()
        try:
            start.wait()
            return LocationGrant.objects.create(user=agent, location=location, role=ROLE.AGENT).pk
        except IntegrityError as error:
            assert error.__cause__.diag.constraint_name == "one_commercial_store_per_user"
            return None
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(assign, locations))
    assert results.count(None) == 1
    assert LocationGrant.objects.get(user=agent, role=ROLE.AGENT).pk in results


@pytest.mark.django_db(transaction=True)
def test_migration_rejects_conflicting_assignments_and_guards_revocation_rollback(assignments):
    _, target, _, grant, _ = assignments
    old = ("accounts", "0015_staff_invitation")
    new = ("accounts", "0016_exclusive_commercial_grant")
    executor = MigrationExecutor(connection)
    historical = executor.loader.project_state([old]).apps.get_model("accounts", "LocationGrant")
    duplicate = None
    Organization.objects.update(report_mode=1)
    try:
        executor.migrate([old])
        duplicate = historical.objects.create(
            user_id=grant.user_id, location_id=target.pk, role=ROLE.AGENT
        )
        with pytest.raises(RuntimeError, match="1 accounts have multiple commercial assignments"):
            MigrationExecutor(connection).migrate([new])
        assert historical.objects.filter(user_id=grant.user_id, role=ROLE.AGENT).count() == 2
    finally:
        if duplicate:
            duplicate.delete()
        latest = MigrationExecutor(connection)
        latest.migrate(latest.loader.graph.leaf_nodes())
    # The catalog only needs the organization, not the later assignment migration.
    assert "queue_carrier" in connection.introspection.table_names()
    assert LocationGrant.objects.filter(pk=grant.pk).exists()
    User.objects.filter(pk=grant.user_id).update(assignment_revision=1)
    try:
        with pytest.raises(IrreversibleError, match="reassignment revocations"):
            MigrationExecutor(connection).migrate([old])
        assert "queue_carrier" in connection.introspection.table_names()
    finally:
        # The dependent queue migration can precede the refused accounts downgrade.
        MigrationExecutor(connection).migrate(executor.loader.graph.leaf_nodes())


@pytest.mark.django_db(transaction=True)
def test_report_policy_migration_preserves_existing_defaults_and_guards_downgrade():
    previous = ("accounts", "0018_territory_scope")
    current = ("accounts", "0019_report_verification")
    executor = MigrationExecutor(connection)
    try:
        executor.migrate([previous])
        old_apps = executor.loader.project_state([previous]).apps
        old_organization = old_apps.get_model("accounts", "Organization").objects.create(
            name="Existing synthetic organization"
        )
        MigrationExecutor(connection).migrate([current])
        apps = MigrationExecutor(connection).loader.project_state([current]).apps
        organizations = apps.get_model("accounts", "Organization").objects
        proofs = apps.get_model("accounts", "ReportProof").objects
        user = apps.get_model("accounts", "User").objects.create(username="synthetic-proof")
        existing = organizations.get(pk=old_organization.pk)
        fresh = organizations.create(name="New synthetic organization")
        assert (existing.report_mode, existing.report_minutes, existing.report_revision) == (
            1,
            15,
            0,
        )
        assert (fresh.report_mode, fresh.report_minutes, fresh.report_revision) == (3, 15, 0)

        for field, invalid_values in (("report_mode", (0, 4)), ("report_minutes", (0, 31))):
            for value in invalid_values:
                with pytest.raises(IntegrityError), transaction.atomic():
                    organizations.filter(pk=existing.pk).update(**{field: value})
        for value in (1, 30):
            organizations.filter(pk=existing.pk).update(report_minutes=value)
            assert organizations.get(pk=existing.pk).report_minutes == value
        organizations.filter(pk=existing.pk).update(report_minutes=15)

        organizations.filter(pk=fresh.pk).update(report_mode=1)
        for changes in ({"report_mode": 2}, {"report_minutes": 14}, {"report_revision": 1}):
            organizations.filter(pk=existing.pk).update(**changes)
            with pytest.raises(IrreversibleError, match="report authorization policy or proofs"):
                MigrationExecutor(connection).migrate([previous])
            organizations.filter(pk=existing.pk).update(
                report_mode=1, report_minutes=15, report_revision=0
            )
        now = timezone.now()
        proof = proofs.create(
            organization_id=existing.pk,
            user_id=user.pk,
            session_digest="a" * 64,
            scope_digest="b" * 64,
            issued_at=now,
            expires_at=now + timedelta(minutes=15),
        )
        with pytest.raises(IrreversibleError, match="report authorization policy or proofs"):
            MigrationExecutor(connection).migrate([previous])
        assert proofs.filter(pk=proof.pk).exists()
        proof.delete()
        MigrationExecutor(connection).migrate([previous])
    finally:
        restore = MigrationExecutor(connection)
        restore.migrate(restore.loader.graph.leaf_nodes())


def test_in_flight_session_cannot_inherit_new_store(assignments, monkeypatch):
    from shift_manager.accounts import sessions

    _, target, _, grant, root = assignments
    old_session = sign_in(grant.user)
    operator = sign_in(root)
    check = sessions.session_factor_is_valid

    def move_after_authentication(user, marker):
        valid = check(user, marker)
        if user.pk == grant.user_id:
            response = operator.post(move_url(grant), {"destination": target.pk}, secure=True)
            assert response.status_code == 302
        return valid

    monkeypatch.setattr(sessions, "session_factor_is_valid", move_after_authentication)
    response = old_session.get(reverse("location-queue", args=[target.pk]), secure=True)
    assert response.status_code == 403


@pytest.mark.parametrize("policy", ["short", "changed", "held"])
def test_move_uses_live_retention_and_preserves_held_pending_work(assignments, monkeypatch, policy):
    from shift_manager.accounts import reassignment

    source, target, _, grant, root = assignments
    organization = source.organization
    organization.visit_retention_months = 1
    organization.save(update_fields=["visit_retention_months"])
    old = timezone.now() - timedelta(days=70)
    ticket = QueueEntry.objects.create(location=source, number=1, created_by=grant.user)
    Interaction.objects.create(entry=ticket, agent=grant.user, started_at=old, ended_at=old)
    privacy = VisitDetails.Privacy.RESTRICTED if policy == "held" else VisitDetails.Privacy.ORDINARY
    VisitDetails.objects.create(
        entry=ticket, follow_up=True, follow_up_grant=grant, privacy=privacy
    )
    if policy == "changed":
        move = reassignment._move

        def change_policy_then_move(*args):
            Organization.objects.filter(pk=organization.pk).update(visit_retention_months=None)
            return move(*args)

        monkeypatch.setattr(reassignment, "_move", change_policy_then_move)
    response = sign_in(root).post(move_url(grant), {"destination": target.pk}, secure=True)
    assert response.status_code == (302 if policy == "short" else 409)
    assert VisitDetails.objects.get(entry=ticket).follow_up


@pytest.mark.parametrize(("check", "status"), [("factor", 403), ("journal", 503)])
def test_move_rechecks_security_after_entering_transaction(assignments, monkeypatch, check, status):
    from shift_manager.accounts import platform, reassignment
    from shift_manager.accounts.sessions import VERIFIED

    _, target, _, grant, root = assignments
    operator = sign_in(root)
    factor_start = operator.session[VERIFIED]["start"]
    move = reassignment._move

    def change_state_before_locked_move(*args):
        if check == "factor":
            monkeypatch.setattr(platform, "session_time", lambda: factor_start + 300)
        else:
            monkeypatch.setattr(reassignment.privacy_journal, "current", lambda: False)
        return move(*args)

    monkeypatch.setattr(reassignment, "_move", change_state_before_locked_move)
    response = operator.post(move_url(grant), {"destination": target.pk}, secure=True)
    assert response.status_code == status
    assert LocationGrant.objects.filter(pk=grant.pk, location_id=grant.location_id).exists()
    assert not LocationGrantEvent.objects.filter(subject_id=grant.user_id).exists()


@pytest.mark.django_db(transaction=True)
def test_move_serializes_destination_policy_and_persists_promotion(assignments):
    import pyotp

    from shift_manager.accounts.factors import enroll_report_factor
    from shift_manager.accounts.models import FactorEvent

    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL row-lock semantics are required")
    source, _, destination, grant, root = assignments
    Organization.objects.filter(
        pk__in=[source.organization_id, destination.organization_id]
    ).update(agent_mfa_required=False)
    credential = secrets.token_urlsafe(24)
    grant.user.set_password(credential)
    grant.user.save(update_fields=["password"])
    seed = pyotp.random_base32()
    now = timezone.now()
    with patch("shift_manager.accounts.factors.timezone.now", return_value=now):
        enroll_report_factor(
            grant.user, password=credential, seed=seed, code=pyotp.TOTP(seed).at(now)
        )
    operator = sign_in(root)
    locks = []
    enabled = False

    def enable_destination():
        close_old_connections()
        try:
            Organization.objects.filter(pk=destination.organization_id).update(
                agent_mfa_required=True
            )
        finally:
            connections.close_all()

    def interleave(execute, sql, params, many, context):
        nonlocal enabled
        if "FOR NO KEY UPDATE" in sql.upper():
            for model in (Location, Organization, User):
                if f'"{model._meta.db_table}"' in sql:
                    locks.append((model, sql, tuple(params or ())))
                    break
            if not enabled and f'"{Organization._meta.db_table}"' in sql:
                enabled = True
                with ThreadPoolExecutor(max_workers=1) as pool:
                    pool.submit(enable_destination).result(timeout=10)
        return execute(sql, params, many, context)

    with connection.execute_wrapper(interleave):
        response = operator.post(move_url(grant), {"destination": destination.pk}, secure=True)
    assert enabled
    assert response.status_code == 302
    organization_locks = [(sql, params) for model, sql, params in locks if model is Organization]
    location_index = next(i for i, (model, _, _) in enumerate(locks) if model is Location)
    organization_index = next(i for i, (model, _, _) in enumerate(locks) if model is Organization)
    user_index = next(
        i
        for i, (model, _, params) in enumerate(locks)
        if model is User and grant.user_id in params and i > location_index
    )
    location_sql, location_params = locks[location_index][1:]
    assert "ORDER BY" in location_sql.upper()
    assert {source.pk, destination.pk}.issubset(set(location_params))
    assert location_index < organization_index < user_index
    assert len(organization_locks) == 1
    sql, params = organization_locks[0]
    assert "ORDER BY" in sql.upper()
    assert {source.organization_id, destination.organization_id}.issubset(set(params))
    Organization.objects.filter(pk=destination.organization_id).update(agent_mfa_required=False)
    grant.user.refresh_from_db()
    assert grant.user.login_mfa_required
    assert FactorEvent.objects.filter(user=grant.user, action="promoted").count() == 1
    assert LocationGrant.objects.filter(
        user=grant.user, location=destination, role=ROLE.AGENT
    ).exists()
