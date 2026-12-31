"""Synthetic fixture for the existing encrypted PostgreSQL restore rehearsal."""

import json
import os
import re
import secrets
import shutil
import sys
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from traceback import print_tb
from unittest.mock import patch
from uuid import UUID, uuid4

import django
import pyotp
from cryptography.fernet import Fernet
from django.conf import settings
from django.core.management import CommandError, call_command
from django.db import connection, transaction
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

django.setup()

from django.contrib.sessions.models import Session  # noqa: E402

from shift_manager.accounts.factors import enroll, reveal_setup_seed, verify_factor  # noqa: E402
from shift_manager.accounts.models import (  # noqa: E402
    Factor,
    Location,
    LocationGrant,
    Organization,
    RecoveryCheckpoint,
    ReportProof,
    StaffInvitation,
    Territory,
    TerritoryEvent,
    TerritoryGrant,
    TrustedDevice,
    User,
    VisitExportRestriction,
)
from shift_manager.accounts.recovery import CUTOVER_PREFIX, _cutover  # noqa: E402
from shift_manager.accounts.trusted_devices import new_device  # noqa: E402
from shift_manager.queue import privacy_journal, retention  # noqa: E402
from shift_manager.queue.models import (  # noqa: E402
    Carrier,
    Interaction,
    QueueEntry,
    ServiceCategory,
    StandaloneTask,
    StandaloneTaskDetails,
    VisitDetails,
)
from shift_manager.queue.service import enqueue  # noqa: E402
from shift_manager.queue.standalone import create_task  # noqa: E402

PASSWORD = "Synthetic-login-only-for-restore-19"  # noqa: S105
DIRECTORY = Path(os.environ.get("SHIFT_MANAGER_REHEARSAL_DIR", "/run/rehearsal"))
STATE = DIRECTORY / "synthetic.json"
REFERENCE = DIRECTORY / "security.json"
JOURNAL = DIRECTORY / "privacy.sqlite3"
OLDER_JOURNAL = DIRECTORY / "older.sqlite3"


def test_only_a_well_formed_cutover_prefix_identifies_a_receipt():
    recovery_id = "0" * 32
    assert _cutover(f"{CUTOVER_PREFIX}{recovery_id}\nExisting operator note") == recovery_id
    assert _cutover(f"{CUTOVER_PREFIX}Existing operator note") == ""
    assert _cutover(recovery_id) == ""


def config(state, *, baseline=False):
    return override_settings(
        RECOVERY_PROFILE="protected",
        RECOVERY_ID=state["baseline" if baseline else "recovery"],
        MFA_KEY=state["mfa_key"],
        VISIT_PRIVACY_JOURNAL=str(JOURNAL),
        VISIT_PRIVACY_JOURNAL_ID=state["journal"],
        VISIT_PRIVACY_MIN_REVISION=str(0 if baseline else state["revision"]),
        VISIT_PRIVACY_CORRECTION_KEY=state["correction_key"],
        VISIT_PRIVACY_DAILY_ENABLED=False,
    )


def user(name):
    return User.objects.get(username=f"synthetic-{name}")


def request(client, name, *args):
    return client.get(reverse(name, args=args), secure=True, headers={"host": "localhost"})


def sign_in(client, name):
    return client.post(
        reverse("sign-in"),
        {"username": f"synthetic-{name}", "password": PASSWORD},
        secure=True,
        headers={"host": "localhost"},
    )


def verify(client, code, *, recovery=False):
    return client.post(
        reverse("factor"),
        {"code": code, "recovery": recovery},
        secure=True,
        headers={"host": "localhost"},
    )


def closed_visit(location, agent, number):
    now = timezone.now() - timedelta(minutes=5)
    entry = QueueEntry.objects.create(
        location=location,
        number=number,
        created_by=agent,
        arrived_at=now - timedelta(minutes=10),
    )
    Interaction.objects.create(entry=entry, agent=agent, started_at=entry.arrived_at, ended_at=now)
    VisitDetails.objects.create(entry=entry, customer_name=f"Fictitious original {number}")
    return entry.pk


def prepare():
    state = {
        "mfa_key": Fernet.generate_key().decode(),
        "correction_key": Fernet.generate_key().decode(),
        "baseline": uuid4().hex,
        "recovery": uuid4().hex,
        "revision": 0,
    }
    with override_settings(VISIT_PRIVACY_JOURNAL=str(JOURNAL)):
        call_command("visit_privacy", "initialize-journal")
        with privacy_journal.journal() as db:
            state["journal"], _ = privacy_journal.head(db)
    with config(state, baseline=True):
        call_command(
            "visit_privacy", "replay", expected_revision=0, expected_journal=state["journal"]
        )
        baseline = DIRECTORY / "baseline.json"
        call_command(
            "recover_access",
            "capture",
            recovery_id=state["baseline"],
            output=baseline,
            initialize=True,
        )
        apply_reference(baseline, sha256(baseline.read_bytes()).hexdigest())
        connection.close()
        organization = Organization.objects.create(
            name="Fictitious organization",
            agent_mfa_required=False,
            visit_retention_months=1,
            agent_idle_minutes=30,
            agent_absolute_minutes=720,
            agent_trusted_device_days=7,
        )
        state["policy_cases"] = {}
        for label, idle, absolute in (("archive", 2, 90), ("defaults", 30, 720)):
            policy_org = Organization.objects.create(
                name=f"Fictitious policy {label}",
                agent_idle_minutes=idle,
                agent_absolute_minutes=absolute,
            )
            state["policy_cases"][label] = policy_org.pk
        store = Location.objects.create(organization=organization, name="Fictitious central")
        other = Location.objects.create(organization=organization, name="Fictitious branch")
        root = User.objects.create_user(username="synthetic-root", is_superuser=True)
        for label in ("current", "revoked", "factor", "changed-password", "disabled"):
            staff = User.objects.create_user(username=f"synthetic-{label}", password=PASSWORD)
            _, codes = enroll(staff)
            LocationGrant.objects.create(user=staff, location=store, role=LocationGrant.Role.AGENT)
            if label == "current":
                state["codes"] = codes[:3]
            if label in ("revoked", "factor"):
                state[f"{label}_code"] = codes[0]
        branch_agent = User.objects.create_user(username="synthetic-branch", password=PASSWORD)
        _, codes = enroll(branch_agent)
        state["branch_code"] = codes[0]
        LocationGrant.objects.create(
            user=branch_agent, location=other, role=LocationGrant.Role.AGENT
        )
        current_agent = user("current")
        assert new_device(current_agent, current_agent.factor.generation) is not None
        now = timezone.now()
        ReportProof.objects.create(
            user=current_agent,
            organization=organization,
            session_digest="a" * 64,
            scope_digest="b" * 64,
            issued_at=now,
            expires_at=now + timedelta(minutes=15),
        )
        inviter = User.objects.create_user(username="synthetic-inviter", password=PASSWORD)
        _, inviter_codes = enroll(inviter)
        state["inviter_code"] = inviter_codes[0]
        LocationGrant.objects.create(
            user=inviter, location=store, role=LocationGrant.Role.LOCATION_ADMIN
        )
        invitee = User.objects.create_user(username="synthetic-pending-invitee", is_active=False)
        LocationGrant.objects.create(user=invitee, location=store, role=LocationGrant.Role.AGENT)
        state["invite_token"] = secrets.token_urlsafe(32)
        StaffInvitation.objects.create(
            user=invitee,
            store=store,
            issuer=inviter,
            token_digest=sha256(state["invite_token"].encode("ascii")).hexdigest(),
            expires_at=timezone.now() + timedelta(hours=1),
        )
        state["store"], state["other"] = store.pk, other.pk
        contact = {"notes": "Synthetic independent action", "phone": "+12025550123"}
        # Isolate the follow-up move from the independent task holder's obligations.
        task_owner = user("changed-password")
        state["tasks"] = [create_task(task_owner, store.pk, contact)[0] for _ in range(3)]
        assert all(state["tasks"])
        territory = Territory.objects.create(organization=organization, name="Synthetic territory")
        store.territory = territory
        store.territory_revision = 1
        store.save(update_fields=["territory", "territory_revision"])
        TerritoryEvent.objects.create(
            organization=organization,
            actor=root,
            location=store,
            territory=territory,
            action="move",
        )
        TerritoryGrant.objects.create(organization=organization, territory=territory, user=inviter)
        TerritoryEvent.objects.create(
            organization=organization,
            actor=root,
            subject=inviter,
            territory=territory,
            action="grant",
        )
        state["visits"] = [closed_visit(store, user("current"), i) for i in range(1, 5)]
        state["follow_ups"] = {}
        for number, label in enumerate(("current", "revoked", "factor"), start=5):
            agent = user(label)
            entry_id = closed_visit(store, agent, number)
            grant = LocationGrant.objects.get(
                user=agent, location=store, role=LocationGrant.Role.AGENT
            )
            VisitDetails.objects.filter(entry_id=entry_id).update(
                follow_up=True, follow_up_grant=grant, phone="+12025550123", notes="Synthetic task"
            )
            state["follow_ups"][label] = entry_id
        carrier = Carrier.objects.create(organization=organization, name="Synthetic network")
        VisitDetails.objects.filter(entry_id__in=state["visits"]).update(
            carrier=f"name:{carrier.name}"
        )
        carrier.name = "Renamed network"
        carrier.active = False
        carrier.save(update_fields=["name", "active"])
        category = ServiceCategory.objects.create(
            organization=organization, name="Synthetic reason"
        )
        operation_id = uuid4()
        waiting = enqueue(
            current_agent, store.pk, category=str(category.pk), operation_id=operation_id
        )
        state["creation"] = {
            "id": operation_id.hex,
            "ticket": waiting.pk,
            "category": str(category.pk),
        }
        VisitExportRestriction.objects.create(
            organization=organization, location=other, imposed_by=root
        )
        client = Client()
        assert sign_in(client, "current").status_code == 302
        assert verify(client, state["codes"][2], recovery=True).status_code == 302
        assert request(client, "location-queue", store.pk).status_code == 200
        state["session"] = client.cookies[settings.SESSION_COOKIE_NAME].value
        pending = Client()
        assert sign_in(pending, "current").status_code == 302
        state["pending"] = pending.cookies[settings.SESSION_COOKIE_NAME].value
    shutil.copyfile(JOURNAL, OLDER_JOURNAL)
    OLDER_JOURNAL.chmod(0o600)
    STATE.write_text(json.dumps(state), encoding="utf-8")
    print("Prepared synthetic scope, factors, a valid session and four closed visits before dump.")


def advance(state):
    with config(state, baseline=True):
        root = user("root")
        store = Location.objects.get(pk=state["store"])
        other = Location.objects.get(pk=state["other"])
        organization = store.organization
        organization.agent_mfa_required = True
        organization.agent_idle_minutes = 1
        organization.agent_absolute_minutes = 60
        organization.save(
            update_fields=["agent_mfa_required", "agent_idle_minutes", "agent_absolute_minutes"]
        )
        Organization.objects.filter(pk__in=state["policy_cases"].values()).update(
            agent_idle_minutes=45, agent_absolute_minutes=900
        )
        LocationGrant.objects.filter(user=user("revoked")).delete()
        # A reissued grant with the same role and location cannot revive the old assignment.
        LocationGrant.objects.filter(user=user("factor")).delete()
        LocationGrant.objects.create(
            user=user("factor"), location=store, role=LocationGrant.Role.AGENT
        )
        LocationGrant.objects.create(
            user=user("current"), location=other, role=LocationGrant.Role.COORDINATOR
        )
        enroll(user("factor"))
        changed = user("changed-password")
        changed.set_password("Synthetic-new-value-only-for-restore-19")
        changed.save(update_fields=["password"])
        User.objects.filter(pk=user("disabled").pk).update(is_active=False, is_superuser=True)
        assert verify_factor(user("current"), state["codes"][0], recovery=True)
        organization.hidden_visit_fields = ["email"]
        organization.save(update_fields=["hidden_visit_fields"])
        VisitExportRestriction.objects.filter(location=other).update(
            lifted_by=root, lifted_at=timezone.now()
        )
        VisitExportRestriction.objects.create(
            organization=organization, location=store, imposed_by=root
        )
        rectified, restricted, blocked, erased = state["visits"]
        assert (
            retention.protect(
                organization,
                rectified,
                "rectify",
                proposed={"customer_name": "Fictitious corrected", "carrier": "unknown"},
            )
            == "applied"
        )
        for entry, action in ((restricted, "restrict"), (blocked, "block"), (erased, "erase")):
            assert retention.protect(organization, entry, action) == "applied"
        corrected_task, restricted_task, erased_task = state["tasks"]
        assert (
            retention.protect_task(
                organization,
                corrected_task,
                "rectify",
                proposed={"notes": "Synthetic corrected action"},
            )
            == "applied"
        )
        assert retention.protect_task(organization, restricted_task, "restrict") == "applied"
        assert retention.protect_task(organization, erased_task, "erase") == "applied"
        with privacy_journal.journal() as db:
            _, state["revision"] = privacy_journal.head(db)
        call_command("recover_access", "capture", recovery_id=state["recovery"], output=REFERENCE)
    state["digest"] = sha256(REFERENCE.read_bytes()).hexdigest()
    with config(state):
        rejection = require_error(
            "recover_access",
            "apply",
            input=REFERENCE,
            expected_sha256=state["digest"],
            isolated=True,
        )
    assert "already has a recovery approval" in rejection
    assert RecoveryCheckpoint.objects.get(pk=1).recovery_id == state["baseline"]
    assert Session.objects.filter(session_key=state["session"]).exists()
    STATE.write_text(json.dumps(state), encoding="utf-8")
    print("Recorded the current security reference and independent privacy changes after the dump.")


def require_error(command, action, *args, **kwargs):
    try:
        call_command(command, action, *args, **kwargs)
    except CommandError as error:
        return str(error)
    raise AssertionError(f"{command} {action} must fail")


def apply_reference(path, digest):
    try:
        call_command("recover_access", "apply", input=path, expected_sha256=digest, isolated=True)
    except CommandError as error:
        if error.__context__ is not None:
            print_tb(error.__context__.__traceback__)
        raise


def verify_restore(state):
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT indisunique AND indisvalid AND indisready
            FROM pg_index
            WHERE indexrelid = to_regclass('one_active_interaction_per_agent')
              AND indrelid = 'queue_interaction'::regclass
            """
        )
        assert cursor.fetchone() == (True,)
    client = Client()
    session = state["session"]
    assert Session.objects.filter(session_key=session).exists()
    assert Session.objects.filter(session_key=state["pending"]).exists()
    assert RecoveryCheckpoint.objects.get(pk=1).recovery_id == state["baseline"]
    assert request(client, "ready").status_code == 503
    assert request(client, "sign-in").status_code == 503
    # A logical dump must not carry the PostgreSQL-side approval to the new database.
    with config(state, baseline=True), override_settings(VISIT_PRIVACY_JOURNAL=str(OLDER_JOURNAL)):
        assert privacy_journal.current()
        assert request(client, "ready").status_code == 503
        assert request(client, "sign-in").status_code == 503
        require_error(
            "visit_privacy",
            "access",
            str(Location.objects.get(pk=state["store"]).organization_id),
            str(state["visits"][0]),
            output=DIRECTORY / "private-copy.json",
        )
    with config(state):
        assert request(client, "live").status_code == 200
        assert request(client, "ready").status_code == 503
        assert sign_in(client, "current").status_code == 503
        assert not privacy_journal.current()
        with override_settings(VISIT_PRIVACY_JOURNAL=str(OLDER_JOURNAL)):
            assert not privacy_journal.current()
        require_error(
            "visit_privacy", "replay", expected_revision=0, expected_journal=state["journal"]
        )
        require_error(
            "visit_privacy",
            "replay",
            expected_revision=state["revision"],
            expected_journal=uuid4().hex,
        )
        call_command(
            "visit_privacy",
            "replay",
            expected_revision=state["revision"],
            expected_journal=state["journal"],
        )
        assert privacy_journal.current()
        assert request(client, "ready").status_code == 503
        require_error(
            "recover_access",
            "capture",
            recovery_id=uuid4().hex,
            output=DIRECTORY / "wrong-source.json",
        )
        require_error(
            "recover_access",
            "capture",
            recovery_id=uuid4().hex,
            output=DIRECTORY / "wrong-initialization.json",
            initialize=True,
        )
        require_error(
            "recover_access", "apply", input=REFERENCE, expected_sha256="0" * 64, isolated=True
        )
        assert request(client, "sign-in").status_code == 503
        # A legacy or invalid current policy must not open a newly restored database.
        for index, bad_policy in enumerate(
            ("legacy", "missing", "boolean", "reversed", "identity", "territory_history", "login")
        ):
            invalid = json.loads(REFERENCE.read_bytes())
            current = next(
                row for row in invalid["organizations"] if row["agent_idle_minutes"] == 1
            )
            if bad_policy == "legacy":
                invalid["version"] = 1
            elif bad_policy == "missing":
                del current["agent_idle_minutes"]
            elif bad_policy == "boolean":
                current["agent_idle_minutes"] = True
            elif bad_policy == "identity":
                invalid["id"] = uuid4().hex
            elif bad_policy == "login":
                del invalid["users"][str(user("current").pk)]["login_mfa_required"]
            elif bad_policy == "territory_history":
                assert len(invalid["territory_history"]) == 2
                invalid["territory_history"].reverse()
            else:
                current["agent_idle_minutes"] = 120
                current["agent_absolute_minutes"] = 60
            invalid_path = DIRECTORY / f"invalid-session-policy-{index}.json"
            invalid_data = json.dumps(invalid).encode()
            invalid_path.write_bytes(invalid_data)
            require_error(
                "recover_access",
                "apply",
                input=invalid_path,
                expected_sha256=sha256(invalid_data).hexdigest(),
                isolated=True,
            )
            assert request(client, "ready").status_code == 503
            assert Session.objects.filter(session_key=session).exists()
            invalid_path.unlink()
        incompatible = json.loads(REFERENCE.read_bytes())
        current_id = user("current").pk
        incompatible["grants"].append(
            {"user_id": current_id, "location_id": state["other"], "role": LocationGrant.Role.AGENT}
        )
        incompatible_path = DIRECTORY / "incompatible-commercial-grants.json"
        incompatible_data = json.dumps(incompatible).encode()
        incompatible_path.write_bytes(incompatible_data)
        rejected = require_error(
            "recover_access",
            "apply",
            input=incompatible_path,
            expected_sha256=sha256(incompatible_data).hexdigest(),
            isolated=True,
        )
        assert "incompatible commercial assignments" in rejected
        assert request(client, "ready").status_code == 503
        assert Session.objects.filter(session_key=session).exists()
        assert (
            LocationGrant.objects.filter(user_id=current_id, role=LocationGrant.Role.AGENT).count()
            == 1
        )
        incompatible_path.unlink()
        moved = json.loads(REFERENCE.read_bytes())
        moved_grant = next(
            row
            for row in moved["grants"]
            if row["user_id"] == current_id and row["role"] == LocationGrant.Role.AGENT
        )
        moved_grant["location_id"] = state["other"]
        moved_path = DIRECTORY / "unresolved-commercial-move.json"
        moved_data = json.dumps(moved).encode()
        moved_path.write_bytes(moved_data)
        with transaction.atomic():
            Interaction.objects.filter(entry_id=state["visits"][0], agent_id=current_id).update(
                ended_at=None
            )
            rejected = require_error(
                "recover_access",
                "apply",
                input=moved_path,
                expected_sha256=sha256(moved_data).hexdigest(),
                isolated=True,
            )
            assert "unresolved work for a commercial reassignment" in rejected
            assert (
                LocationGrant.objects.get(
                    user_id=current_id, role=LocationGrant.Role.AGENT
                ).location_id
                == state["store"]
            )
            assert RecoveryCheckpoint.objects.get(pk=1).recovery_id == state["baseline"]
            assert request(client, "ready").status_code == 503
            transaction.set_rollback(True)
        with transaction.atomic():
            # A matching live proof still blocks this proposed move without an active visit.
            rejected = require_error(
                "recover_access",
                "apply",
                input=moved_path,
                expected_sha256=sha256(moved_data).hexdigest(),
                isolated=True,
            )
            assert "unresolved work for a commercial reassignment" in rejected
            transaction.set_rollback(True)
        with transaction.atomic():
            # The older backup alone must not block a verified move after release.
            moved["pending_follow_ups"] = []
            moved_data = json.dumps(moved).encode()
            moved_path.write_bytes(moved_data)
            apply_reference(moved_path, sha256(moved_data).hexdigest())
            assigned = LocationGrant.objects.get(user_id=current_id, role=LocationGrant.Role.AGENT)
            assert assigned.location_id == state["other"]
            previous = VisitDetails.objects.get(entry_id=state["follow_ups"]["current"])
            assert previous.entry.location_id == state["store"]
            assert previous.follow_up and previous.follow_up_unverified
            assert previous.follow_up_grant_id is None
            transaction.set_rollback(True)
        moved_path.unlink()
        # Exercise a physically incompatible schema after reconciliation has started.
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(
                    "ALTER TABLE accounts_staffinvitation "
                    "RENAME COLUMN recovery_reissue TO rehearsal_incompatible"
                )
            rejection = require_error(
                "recover_access",
                "apply",
                input=REFERENCE,
                expected_sha256=state["digest"],
                isolated=True,
            )
            assert "42703" in rejection
            archived = Location.objects.get(pk=state["store"]).organization
            assert (archived.agent_idle_minutes, archived.agent_absolute_minutes) == (30, 720)
            assert not archived.agent_mfa_required
            assert LocationGrant.objects.filter(user=user("revoked")).exists()
            assert TrustedDevice.objects.exists()
            assert Session.objects.filter(session_key=session).exists()
            assert RecoveryCheckpoint.objects.get(pk=1).recovery_id == state["baseline"]
            assert request(client, "ready").status_code == 503
            transaction.set_rollback(True)
        apply_reference(REFERENCE, state["digest"])
        restored_organization = Location.objects.get(pk=state["store"]).organization
        assert restored_organization.agent_mfa_required
        assert user("current").login_mfa_required
        assert not ReportProof.objects.exists()
        assert TerritoryEvent.objects.count() == 2
        grant = TerritoryGrant.objects.get(user=user("inviter"))
        assert grant.territory_id == Location.objects.get(pk=state["store"]).territory_id
        corrected_task, restricted_task, erased_task = state["tasks"]
        details = StandaloneTaskDetails.objects.get(task_id=corrected_task)
        assert details.notes == "Synthetic corrected action"
        assert details.task.assignee.user == user("changed-password")
        assert (
            StandaloneTaskDetails.objects.get(task_id=restricted_task).privacy
            == VisitDetails.Privacy.RESTRICTED
        )
        assert not StandaloneTaskDetails.objects.filter(task_id=erased_task).exists()
        assert StandaloneTask.objects.get(pk=erased_task).status == StandaloneTask.Status.ERASED
        assert restored_organization.agent_idle_minutes == 1
        assert restored_organization.agent_absolute_minutes == 60
        for label, limits in (("archive", (2, 90)), ("defaults", (15, 480))):
            policy_org = Organization.objects.get(pk=state["policy_cases"][label])
            assert (policy_org.agent_idle_minutes, policy_org.agent_absolute_minutes) == limits
        assert restored_organization.agent_trusted_device_days == 0
        assert not TrustedDevice.objects.exists()
        invitee = user("pending-invitee")
        marker = StaffInvitation.objects.get(user=invitee)
        assert marker.recovery_reissue and marker.expires_at <= timezone.now()
        assert marker.token_digest != sha256(state["invite_token"].encode("ascii")).hexdigest()
        assert not invitee.is_active and not invitee.has_usable_password()
        assert not LocationGrant.objects.filter(user=invitee).exists()
        restored = RecoveryCheckpoint.objects.get(pk=1)
        apply_reference(REFERENCE, state["digest"])
        assert RecoveryCheckpoint.objects.get(pk=1).completed_at == restored.completed_at

        # Model a receipt already committed by a version-1 runtime.
        legacy = json.loads(REFERENCE.read_bytes())
        legacy["version"] = 1
        for row in legacy["organizations"]:
            del row["agent_idle_minutes"], row["agent_absolute_minutes"]
        data = json.dumps(legacy).encode()
        legacy_path = DIRECTORY / "legacy-retry.json"
        legacy_path.write_bytes(data)
        legacy_digest = sha256(data).hexdigest()
        with transaction.atomic():
            RecoveryCheckpoint.objects.filter(pk=1).update(reference_digest=legacy_digest)
            apply_reference(legacy_path, legacy_digest)
            assert RecoveryCheckpoint.objects.get(pk=1).completed_at == restored.completed_at
            assert request(client, "ready").status_code == 200
            transaction.set_rollback(True)
        legacy_path.unlink()

        for changes in (
            {"RECOVERY_ID": ""},
            {"RECOVERY_ID": uuid4().hex},
            {"VISIT_PRIVACY_JOURNAL": ""},
            {"VISIT_PRIVACY_JOURNAL": str(DIRECTORY / "missing.sqlite3")},
            {"VISIT_PRIVACY_JOURNAL_ID": ""},
            {"VISIT_PRIVACY_JOURNAL_ID": uuid4().hex},
            {"VISIT_PRIVACY_MIN_REVISION": ""},
            {"VISIT_PRIVACY_MIN_REVISION": str(state["revision"] + 1)},
            {"VISIT_PRIVACY_JOURNAL": str(OLDER_JOURNAL)},
        ):
            with override_settings(**changes):
                response = request(client, "ready")
                assert (
                    response.status_code == 503 and "no-store" in response.headers["Cache-Control"]
                )
                assert request(client, "sign-in").status_code == 503
        assert request(client, "ready").status_code == 200
        invite_client = Client()
        old_exchange = invite_client.post(
            reverse("activate-staff"),
            {"token": state["invite_token"]},
            secure=True,
            headers={"host": "localhost"},
        )
        assert old_exchange.status_code == 400
        inviter = Client()
        assert sign_in(inviter, "inviter").status_code == 302
        assert verify(inviter, state["inviter_code"], recovery=True).status_code == 302
        replacement = inviter.post(
            reverse("invite-agent", args=[state["store"]]),
            {"username": invitee.username},
            secure=True,
            headers={"host": "localhost"},
        )
        assert replacement.status_code == 200
        match = re.search(rb"/activate/#([A-Za-z0-9_-]{43})", replacement.content)
        assert match is not None
        new_token = match.group(1).decode("ascii")
        assert new_token != state["invite_token"]
        new_invitation = StaffInvitation.objects.get(user=invitee)
        assert not new_invitation.recovery_reissue and new_invitation.pk != marker.pk
        assert (
            LocationGrant.objects.filter(
                user=invitee, location_id=state["store"], role=LocationGrant.Role.AGENT
            ).count()
            == 1
        )
        assert not User.objects.get(pk=invitee.pk).is_active
        assert not Session.objects.filter(session_key=session).exists()
        assert not Session.objects.filter(session_key=state["pending"]).exists()
        client.cookies[settings.SESSION_COOKIE_NAME] = session
        assert request(client, "location-queue", state["store"]).status_code == 302
        assert sign_in(client, "current").status_code == 302
        assert verify(client, state["codes"][0], recovery=True).status_code == 200
        assert verify(client, state["codes"][1], recovery=True).status_code == 302
        assert request(client, "location-queue", state["store"]).status_code == 200
        assert request(client, "location-queue", state["other"]).status_code == 200
        report = client.post(
            reverse("export-my-visits", args=[state["store"]]),
            {"day": timezone.localdate().isoformat()},
            secure=True,
            headers={"host": "localhost"},
        )
        assert report.status_code == 403
        branch = Client()
        assert sign_in(branch, "branch").status_code == 302
        assert verify(branch, state["branch_code"], recovery=True).status_code == 302
        path = reverse("export-my-visits", args=[state["other"]])
        data = {"day": timezone.localdate().isoformat()}
        options = {"secure": True, "headers": {"host": "localhost"}}
        assert branch.post(path, data, **options).status_code == 403
        seed = reveal_setup_seed(user("branch").factor.encrypted_seed)
        challenge = branch.post(
            reverse("verify-report", args=[state["other"]]),
            {"code": pyotp.TOTP(seed).now()},
            **options,
        )
        assert challenge.status_code == 302
        allowed = branch.post(path, data, **options)
        assert allowed.status_code == 200 and allowed.headers["Content-Type"].startswith("text/csv")
        assert b"Email" not in allowed.content
        assert not LocationGrant.objects.filter(user=user("revoked")).exists()
        revoked = Client()
        assert sign_in(revoked, "revoked").status_code == 302
        assert verify(revoked, state["revoked_code"], recovery=True).status_code == 302
        assert request(revoked, "location-queue", state["store"]).status_code in (403, 404)
        assert not Factor.objects.filter(user=user("factor")).exists()
        assert not user("disabled").is_active and not user("disabled").is_superuser
        assert not user("changed-password").has_usable_password()
        assert sign_in(Client(), "changed-password").status_code == 200
        replaced = Client()
        assert sign_in(replaced, "factor").status_code == 302
        assert verify(replaced, state["factor_code"], recovery=True).status_code == 200
        seed, _ = enroll(user("factor"))
        new_session = Client()
        assert sign_in(new_session, "factor").status_code == 302
        now = timezone.now()
        with patch("shift_manager.accounts.factors.timezone.now", return_value=now):
            assert verify(new_session, pyotp.TOTP(seed).at(now)).status_code == 302
        assert request(new_session, "location-queue", state["store"]).status_code == 200

        store = Location.objects.get(pk=state["store"])
        assert store.organization.hidden_visit_fields == ["email"]
        assert not VisitExportRestriction.denies(
            store.organization_id, state["other"], user("current").pk
        )
        # Replay the stored service operation after authorization has been reconciled.
        creation = state["creation"]
        operation_id = UUID(creation["id"])
        waiting = QueueEntry.objects.get(pk=creation["ticket"])
        assert waiting.creation_id == operation_id
        assert waiting.creation_request == f"enqueue:{creation['category']}"
        assert waiting.location_id == store.pk and waiting.created_by_id == user("current").pk
        assert waiting.inactive_reason == ""
        assert not waiting.interactions.exists()
        replay = enqueue(
            user("current"), store.pk, category=creation["category"], operation_id=operation_id
        )
        assert replay == waiting
        assert QueueEntry.objects.filter(location=store).count() == (
            len(state["visits"]) + len(state["follow_ups"]) + 1
        )
        for label, entry_id in state["follow_ups"].items():
            task = VisitDetails.objects.select_related("follow_up_grant").get(entry_id=entry_id)
            assert task.follow_up and task.entry.location_id == store.pk
            assert task.entry.interactions.get().agent_id == user(label).pk
            if label == "current":
                assert task.follow_up_grant.user_id == user(label).pk
            else:
                assert task.follow_up_grant_id is None
                assert task.follow_up_unverified
        assert LocationGrant.objects.filter(user=user("factor"), location=store).exists()
        print("Verified pending work after unchanged, withdrawn and reissued assignments.")
        snapshot = request(client, "queue-snapshot", store.pk)
        assert (
            snapshot.status_code == 200 and b"<strong data-waiting>1</strong>" in snapshot.content
        )
        rectified, restricted, blocked, erased = state["visits"]
        assert (
            Carrier.objects.get(organization=store.organization, name="Renamed network").active
            is False
        )
        corrected = VisitDetails.objects.get(entry_id=rectified)
        assert corrected.customer_name == "Fictitious corrected" and corrected.carrier == "unknown"
        held = VisitDetails.objects.get(entry_id=restricted)
        assert held.privacy == VisitDetails.Privacy.RESTRICTED
        assert held.carrier_label() == "Synthetic network"
        assert VisitDetails.objects.get(entry_id=blocked).privacy == VisitDetails.Privacy.BLOCKED
        assert not VisitDetails.objects.filter(entry_id=erased).exists()
        require_error("visit_privacy", "expire-daily")
        call_command(
            "visit_privacy",
            "replay",
            expected_revision=state["revision"],
            expected_journal=state["journal"],
        )
        apply_reference(REFERENCE, state["digest"])
        assert request(new_session, "location-queue", state["store"]).status_code == 200
    print("Verified the restored creation operation and a single waiting ticket.")
    print(
        "Verified PostgreSQL restore, failed admissions, rights replay, authorization and safe retries."
    )


if __name__ == "__main__":
    os.umask(0o077)
    assert settings.RECOVERY_PROFILE == "synthetic" and not settings.VISIT_PRIVACY_DAILY_ENABLED
    if sys.argv[1] == "prepare":
        prepare()
    else:
        state = json.loads(STATE.read_text(encoding="utf-8"))
        if sys.argv[1] == "advance":
            advance(state)
        elif sys.argv[1] == "verify":
            verify_restore(state)
        else:
            raise SystemExit("Use prepare, advance or verify.")
