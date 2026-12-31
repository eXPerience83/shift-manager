"""Reconcile security state offline against a separately verified current reference."""

import re
import secrets
from hashlib import sha256
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.contrib.sessions.models import Session
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.models import F, Q
from django.db.models.functions import Least
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from psycopg import sql

from shift_manager.accounts.factors import mfa_configured
from shift_manager.accounts.models import (
    DEFAULT_AGENT_ABSOLUTE_MINUTES,
    DEFAULT_AGENT_IDLE_MINUTES,
    MAX_AGENT_ABSOLUTE_MINUTES,
    MAX_AGENT_IDLE_MINUTES,
    MAX_REPORT_MINUTES,
    Factor,
    InstanceIdentity,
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
    validate_display_name,
)
from shift_manager.queue import privacy_journal
from shift_manager.queue.follow_up import has_unresolved_assignment_work
from shift_manager.queue.models import StandaloneTask, VisitDetails
from shift_manager.queue.retention import expires_on


class RecoveryError(Exception):
    pass


CUTOVER_PREFIX = "Shift Manager recovery: "


def valid_id(value):
    return re.fullmatch(r"[a-f0-9]{32}", value) is not None


def fingerprint(value):
    return sha256(value.encode()).hexdigest()


def _database_comment():
    if connection.vendor != "postgresql":
        raise RecoveryError("Protected recovery requires PostgreSQL.")
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_catalog.shobj_description(oid, 'pg_database') "
            "FROM pg_catalog.pg_database WHERE datname = pg_catalog.current_database()"
        )
        return cursor.fetchone()[0] or ""


def _cutover(comment):
    line = comment.partition("\n")[0]
    recovery_id = line.removeprefix(CUTOVER_PREFIX)
    if line.startswith(CUTOVER_PREFIX) and valid_id(recovery_id):
        return recovery_id
    return ""


def cutover_current():
    if settings.RECOVERY_PROFILE == "synthetic":
        return not settings.RECOVERY_ID and not RecoveryCheckpoint.objects.exists()
    recovery_id = settings.RECOVERY_ID
    return (
        settings.RECOVERY_PROFILE == "protected"
        and valid_id(recovery_id)
        and mfa_configured()
        and RecoveryCheckpoint.objects.filter(pk=1, recovery_id=recovery_id).exists()
        and connection.vendor == "postgresql"
        and _cutover(_database_comment()) == recovery_id
    )


def _identity(user):
    return [user.username, user.date_joined.isoformat()]


def _factor_identity(factor):
    return [factor.generation.hex, fingerprint(factor.encrypted_seed)]


def _factor_reference(factor):
    return {
        "identity": _factor_identity(factor),
        "last_step": factor.last_step,
        "limit_window": factor.limit_window,
        "attempts": factor.attempts,
        "codes": sorted(factor.recoverycode_set.values_list("digest", flat=True)),
    }


def _rows(queryset, *fields):
    return list(queryset.order_by("pk").values(*fields))


EXPORT_FIELDS = (
    "id",
    "organization_id",
    "location_id",
    "user_id",
    "imposed_by_id",
    "imposed_at",
    "lifted_by_id",
    "lifted_at",
)


def _require_current_journal():
    if settings.RECOVERY_PROFILE != "protected" or not privacy_journal.current():
        raise RecoveryError("Use the protected profile and the verified current privacy journal.")
    if not mfa_configured():
        raise RecoveryError("Set the separately held MFA encryption key before recovery.")


def _uninitialized():
    return not (
        RecoveryCheckpoint.objects.exists()
        or User.objects.exists()
        or Organization.objects.exists()
    )


@transaction.atomic
def capture(recovery_id, *, initialize=False):
    """Read the current, quiesced source. The operator verifies its provenance."""
    if connection.vendor != "postgresql" or not valid_id(recovery_id):
        raise RecoveryError("Use PostgreSQL and a fresh 32-character hexadecimal recovery ID.")
    with connection.cursor() as cursor:
        cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    _require_current_journal()
    if initialize:
        if not _uninitialized() or _cutover(_database_comment()):
            raise RecoveryError("Initialize recovery only on a fresh, empty database.")
    elif not cutover_current() or recovery_id == settings.RECOVERY_ID:
        raise RecoveryError("Capture from the admitted current source with a fresh target ID.")
    with privacy_journal.journal() as db:
        _, revision = privacy_journal.head(db)
    factors = {
        factor.user_id: _factor_reference(factor) for factor in Factor.objects.order_by("user_id")
    }
    restrictions = _rows(VisitExportRestriction.objects, *EXPORT_FIELDS)
    for row in restrictions:
        for field in ("imposed_at", "lifted_at"):
            if row[field] is not None:
                row[field] = row[field].isoformat()
    return {
        "version": 7,
        "initialize": initialize,
        "id": recovery_id,
        "journal": settings.VISIT_PRIVACY_JOURNAL_ID,
        "revision": revision,
        "mfa_key": fingerprint(settings.MFA_KEY),
        "users": {
            str(user.pk): {
                "identity": _identity(user),
                "active": user.is_active,
                "login_mfa_required": user.login_mfa_required,
                "staff": user.is_staff,
                "superuser": user.is_superuser,
                "password": fingerprint(user.password),
                "factor": factors.get(user.pk),
            }
            for user in User.objects.order_by("pk")
        },
        "instance_display_name": InstanceIdentity.objects.filter(pk=1)
        .values_list("display_name", flat=True)
        .first()
        or "",
        "organizations": _rows(
            Organization.objects,
            "id",
            "name",
            "display_name",
            "hidden_visit_fields",
            "visit_retention_months",
            "agent_idle_minutes",
            "agent_absolute_minutes",
            "report_mode",
            "report_minutes",
            "report_revision",
        ),
        "locations": _rows(
            Location.objects, "id", "name", "organization_id", "territory_id", "territory_revision"
        ),
        "territory_history": _territory_history(),
        "territories": _rows(Territory.objects, "id", "name", "organization_id", "revision"),
        "territory_grants": _rows(
            TerritoryGrant.objects, "id", "user_id", "organization_id", "territory_id"
        ),
        "grants": _rows(LocationGrant.objects, "user_id", "location_id", "role"),
        "restrictions": restrictions,
        "pending_invitations": _pending_invitation_reference(),
        "pending_follow_ups": sorted(_follow_up_proofs().values()),
        "standalone_tasks": _task_authority(),
    }


def _task_authority():
    """Bind standalone task lifetime and authority without exporting any contact values."""
    rows = []
    tasks = StandaloneTask.objects.select_related(
        "location__organization", "assignee__user", "details"
    )
    for task in tasks.order_by("pk").iterator():
        store = task.location
        try:
            local = task.created_at.astimezone(ZoneInfo(store.timezone_name)).date()
        except (ValueError, ZoneInfoNotFoundError) as error:
            raise RecoveryError("The task origin cannot be verified.") from error
        if task.origin_zone != store.timezone_name or task.created_on != local:
            raise RecoveryError("The task creation boundary cannot be verified.")
        grant = task.assignee
        if grant and (
            grant.location_id != store.pk
            or grant.role != LocationGrant.Role.AGENT
            or not grant.user.is_active
        ):
            raise RecoveryError("The task holder cannot be verified.")
        terminal = task.status in (StandaloneTask.Status.EXPIRED, StandaloneTask.Status.ERASED)
        details = getattr(task, "details", None)
        if terminal != (details is None):
            raise RecoveryError("The task and protected details do not agree.")
        rows.append(
            {
                "id": task.pk,
                "origin": fingerprint(
                    repr(
                        (
                            store.organization_id,
                            store.pk,
                            task.created_at.isoformat(),
                            task.created_on.isoformat(),
                            task.origin_zone,
                            task.created_by_id,
                        )
                    )
                ),
                "status": task.status,
                "revision": task.revision,
                "privacy": details.privacy if details is not None else None,
                "holder": [grant.pk, grant.user_id] if grant else None,
            }
        )
    return rows


def _reconcile_tasks(reference):
    rows = reference.get("standalone_tasks")
    if not isinstance(rows, list) or any(
        not isinstance(row, dict) or type(row.get("id")) is not int for row in rows
    ):
        raise RecoveryError("Supply the current standalone task authority.")
    current = {row["id"]: row for row in rows}
    if len(current) != len(rows):
        raise RecoveryError("Duplicate standalone task identity.")
    for row in _task_authority():
        proof = current.get(row["id"])
        if proof != row:
            raise RecoveryError("The restored task authority or state differs from the reference.")
    now = timezone.now()
    for task in (
        StandaloneTask.objects.filter(details__privacy=VisitDetails.Privacy.ORDINARY)
        .select_related("location__organization")
        .iterator()
    ):
        months = task.location.organization.visit_retention_months
        if (
            not months
            or expires_on(task.created_on, months)
            <= now.astimezone(ZoneInfo(task.origin_zone)).date()
        ):
            raise RecoveryError("Review task expiry before admitting the restored database.")


def _follow_up_proofs():
    # A store grant alone cannot prove that a pending assignment survived withdrawal.
    # Bind the original visit and exact grant without exporting customer data.
    assigned = VisitDetails.objects.filter(
        follow_up=True,
        follow_up_grant__role=LocationGrant.Role.AGENT,
        follow_up_grant__user__is_active=True,
        follow_up_grant__location_id=F("entry__location_id"),
    )
    bindings = assigned.values_list(
        "pk",
        "entry_id",
        "entry__arrived_at",
        "entry__location_id",
        "entry__location__organization_id",
        "follow_up_grant_id",
        "follow_up_grant__user_id",
    )
    return {
        pk: fingerprint(f"{entry}:{arrival.isoformat()}:{store}:{organization}:{grant}:{agent}")
        for pk, entry, arrival, store, organization, grant, agent in bindings.iterator()
    }


def _reconcile_follow_ups(reference):
    # Old references lack proofs. Keep those tasks unassigned in their original store.
    proofs = reference.get("pending_follow_ups", [])
    if not isinstance(proofs, list) or not all(
        isinstance(item, str) and re.fullmatch(r"[a-f0-9]{64}", item) for item in proofs
    ):
        raise RecoveryError("Invalid pending follow-up reference.")
    verified = set(proofs)
    keep = [pk for pk, proof in _follow_up_proofs().items() if proof in verified]
    # Even a non-pending restored visit can later be corrected to request follow-up.
    # A store grant alone cannot prove its continuity across the recovery boundary.
    VisitDetails.objects.exclude(pk__in=keep).filter(
        Q(follow_up_unverified=False) | Q(follow_up_grant__isnull=False)
    ).update(follow_up_grant=None, follow_up_unverified=True)


def _pending_invitation_reference():
    """Only explicit, currently scoped pending identities, never bearer credentials."""
    rows = []
    invitations = StaffInvitation.objects.filter(used_at__isnull=True).select_related("user")
    for invitation in invitations.order_by("pk"):
        user = invitation.user
        if (
            user.is_active
            or user.is_staff
            or user.is_superuser
            or user.has_usable_password()
            or Factor.objects.filter(user=user).exists()
        ):
            continue
        grants = list(LocationGrant.objects.filter(user=user).values_list("location_id", "role"))
        expected = (
            [] if invitation.recovery_reissue else [(invitation.store_id, LocationGrant.Role.AGENT)]
        )
        if grants != expected:
            continue
        if not LocationGrant.objects.filter(
            user_id=invitation.issuer_id,
            user__is_active=True,
            location_id=invitation.store_id,
            role=LocationGrant.Role.LOCATION_ADMIN,
        ).exists():
            continue
        rows.append(
            {"user_id": user.pk, "store_id": invitation.store_id, "issuer_id": invitation.issuer_id}
        )
    return rows


def _reconcile_invitations(reference, identities, locations):
    # All backup bearer credentials and exchanged sessions are invalidated.
    StaffInvitation.objects.filter(used_at__isnull=True).delete()
    for row in reference.get("pending_invitations", []):
        user_id, store_id, issuer_id = row["user_id"], row["store_id"], row["issuer_id"]
        if user_id not in identities or store_id not in locations or issuer_id not in identities:
            continue
        user = User.objects.get(pk=user_id)
        if (
            user.is_active
            or user.is_staff
            or user.is_superuser
            or user.has_usable_password()
            or Factor.objects.filter(user=user).exists()
            or LocationGrant.objects.filter(user=user).exists()
            or TerritoryGrant.objects.filter(user=user).exists()
            or StaffInvitation.objects.filter(user=user).exists()
        ):
            continue
        if not LocationGrant.objects.filter(
            user_id=issuer_id,
            user__is_active=True,
            location_id=store_id,
            role=LocationGrant.Role.LOCATION_ADMIN,
        ).exists():
            continue
        # This is a non-redeemable, scoped reissue marker, not a restored grant.
        StaffInvitation.objects.create(
            user=user,
            store_id=store_id,
            issuer_id=issuer_id,
            token_digest=secrets.token_hex(32),
            expires_at=timezone.now(),
            recovery_reissue=True,
        )


def _session_limits(current):
    idle = current.get("agent_idle_minutes")
    absolute = current.get("agent_absolute_minutes")
    if (
        type(idle) is not int
        or type(absolute) is not int
        or not 1 <= idle <= MAX_AGENT_IDLE_MINUTES
        or not idle <= absolute <= MAX_AGENT_ABSOLUTE_MINUTES
    ):
        raise RecoveryError("Capture a valid current organization session policy.")
    return idle, absolute


def _reconcile_report_policy(organization, current):
    mode, minutes, revision = (
        current.get(key) for key in ("report_mode", "report_minutes", "report_revision")
    )
    if (
        any(type(value) is not int for value in (mode, minutes, revision))
        or mode not in Organization.ReportMode.values
        or not 1 <= minutes <= MAX_REPORT_MINUTES
        or not organization.report_revision <= revision < 2**63 - 1
    ):
        raise RecoveryError("Capture a valid current report verification policy.")
    organization.report_mode = max(organization.report_mode, mode)
    organization.report_minutes = min(organization.report_minutes, minutes)
    organization.report_revision = revision + 1


def _territory_history():
    """Bind the entire ordered transition history, including moves back to a former scope."""
    previous = {}
    evidence = []
    for event in TerritoryEvent.objects.order_by("pk").iterator():
        organization = event.organization_id
        if organization in previous and event.at <= previous[organization]:
            raise RecoveryError("Ambiguous territory transition order.")
        previous[organization] = event.at
        identity = (
            event.pk,
            organization,
            event.action,
            event.location_id,
            event.previous_id,
            event.territory_id,
            event.subject_id,
            event.actor_id,
            event.at.isoformat(),
        )
        evidence.append(fingerprint(repr(identity)))
    return evidence


def _reconcile_territories(reference, active):
    """Retain proven assignments only. A changed store boundary needs separate review."""
    try:
        if reference["territory_history"] != _territory_history():
            raise RecoveryError("The territory history differs from the current reference.")
        scopes = reference["territories"]
        memberships = reference["locations"]
        grants = reference["territory_grants"]
        current = {row["id"]: row for row in scopes}
        stores = {row["id"]: row for row in memberships}
        proven = {
            (row["id"], row["organization_id"], row["territory_id"], row["user_id"])
            for row in grants
        }
        if (
            len(current) != len(scopes)
            or len(stores) != len(memberships)
            or len(proven) != len(grants)
        ):
            raise RecoveryError("Duplicate territory identity in recovery reference.")
        for row in scopes:
            if (
                any(type(row[key]) is not int for key in ("id", "organization_id", "revision"))
                or not 0 <= row["revision"] < 2**63 - 1
                or not row["name"]
            ):
                raise RecoveryError("Invalid territory in recovery reference.")
            validate_display_name(row["name"])
        for row in memberships:
            territory_id = row["territory_id"]
            if (
                any(
                    type(row[key]) is not int
                    for key in ("id", "organization_id", "territory_revision")
                )
                or not 0 <= row["territory_revision"] < 2**63 - 1
                or (
                    territory_id is not None
                    and (
                        type(territory_id) is not int
                        or current[territory_id]["organization_id"] != row["organization_id"]
                    )
                )
            ):
                raise RecoveryError("Invalid store territory in recovery reference.")
        for grant in proven:
            if (
                any(type(value) is not int for value in grant)
                or current[grant[2]]["organization_id"] != grant[1]
            ):
                raise RecoveryError("Invalid scope of a territory grant.")
        for territory in Territory.objects.all():
            row = current[territory.pk]
            if (
                territory.organization_id != row["organization_id"]
                or territory.name != row["name"]
                or territory.revision > row["revision"]
            ):
                raise RecoveryError("A territory cannot be reconciled.")
            territory.revision = row["revision"] + 1
            territory.save(update_fields=["revision"])
        for store in Location.objects.all():
            row = stores[store.pk]
            if (
                store.territory_id != row["territory_id"]
                or store.territory_revision > row["territory_revision"]
            ):
                raise RecoveryError("A store has changed territory since the archive.")
            store.territory_revision = row["territory_revision"] + 1
            store.save(update_fields=["territory_revision"])
        for grant in TerritoryGrant.objects.all():
            key = (grant.pk, grant.organization_id, grant.territory_id, grant.user_id)
            if key not in proven or grant.user_id not in active:
                grant.delete()
    except (KeyError, TypeError, ValidationError) as error:
        raise RecoveryError(
            "Supply the current territory authority and store memberships."
        ) from error


def _reconcile_scopes(reference):
    # Old references have no branding authority. Restore the generic fallback in that case.
    name = reference.get("instance_display_name", "")
    try:
        validate_display_name(name)
        for row in reference["organizations"]:
            validate_display_name(row.get("display_name", ""))
    except ValidationError as error:
        raise RecoveryError("Invalid display identity in the recovery reference.") from error
    if name or InstanceIdentity.objects.exists():
        InstanceIdentity.objects.update_or_create(pk=1, defaults={"display_name": name})
    organizations = {row["id"]: row for row in reference["organizations"]}
    for organization in Organization.objects.all():
        current = organizations.get(organization.pk)
        if current is None or organization.name != current["name"]:
            raise RecoveryError("An organization cannot be matched to the current source.")
        organization.display_name = current.get("display_name", "")
        organization.hidden_visit_fields = current["hidden_visit_fields"]
        organization.visit_retention_months = current["visit_retention_months"]
        idle, absolute = _session_limits(current)
        _reconcile_report_policy(organization, current)
        organization.agent_idle_minutes = min(
            organization.agent_idle_minutes, idle, DEFAULT_AGENT_IDLE_MINUTES
        )
        organization.agent_absolute_minutes = min(
            organization.agent_absolute_minutes, absolute, DEFAULT_AGENT_ABSOLUTE_MINUTES
        )
        organization.save(
            update_fields=[
                "display_name",
                "hidden_visit_fields",
                "visit_retention_months",
                "agent_idle_minutes",
                "agent_absolute_minutes",
                "report_mode",
                "report_minutes",
                "report_revision",
            ]
        )
    locations = {row["id"]: (row["organization_id"], row["name"]) for row in reference["locations"]}
    for location in Location.objects.all():
        if locations.get(location.pk) != (location.organization_id, location.name):
            raise RecoveryError("A store cannot be matched to the current source.")


def _reconcile_factor(user, proof):
    factor = Factor.objects.filter(user=user).first()
    if factor is None:
        return bool(proof)
    if not proof or proof["identity"] != _factor_identity(factor):
        factor.delete()
        return True
    codes = set(factor.recoverycode_set.values_list("digest", flat=True))
    if not codes.issuperset(proof["codes"]):
        factor.delete()
        return True
    factor.recoverycode_set.exclude(digest__in=proof["codes"]).delete()
    factor.last_step = max(factor.last_step, proof["last_step"])
    factor.limit_window, factor.attempts = max(
        (factor.limit_window, factor.attempts), (proof["limit_window"], proof["attempts"])
    )
    factor.save(update_fields=["last_step", "limit_window", "attempts"])
    return False


def _reconcile_users(reference):
    active = set()
    identities = set()
    password_resets = factor_resets = 0
    same_key = reference["mfa_key"] == fingerprint(settings.MFA_KEY)
    for user in User.objects.all():
        current = reference["users"].get(str(user.pk))
        if current and current["identity"] == _identity(user):
            identities.add(user.pk)
        else:
            current = None
        if current and type(current.get("login_mfa_required")) is not bool:
            raise RecoveryError("A current login MFA requirement is necessary.")
        user.is_active = bool(current and current["active"])
        user.is_staff = user.is_active and current["staff"]
        user.is_superuser = user.is_active and current["superuser"]
        same_password = user.is_active and current["password"] == fingerprint(user.password)
        if not same_password and user.has_usable_password():
            user.set_unusable_password()
        user.save(update_fields=["is_active", "is_staff", "is_superuser", "password"])
        # Product permissions are explicit roles. Do not recover legacy Django grants.
        user.groups.clear()
        user.user_permissions.clear()
        proof = current["factor"] if same_key and same_password else None
        factor_reset = _reconcile_factor(user, proof)
        if user.is_active:
            # Offline recovery restores a mandatory login baseline. Losing the
            # matching factor must never convert that account to password only.
            user.login_mfa_required = True
            user.save(update_fields=["login_mfa_required"])
            active.add(user.pk)
            password_resets += int(not same_password or not user.has_usable_password())
            factor_resets += int(factor_reset or not Factor.objects.filter(user=user).exists())
    return identities, active, password_resets, factor_resets


def _reconcile_grants(reference, active, locations):
    approved = {
        (row["user_id"], row["location_id"], row["role"])
        for row in reference["grants"]
        if row["user_id"] in active and row["location_id"] in locations
    }
    destinations = {
        user: store for user, store, role in approved if role == LocationGrant.Role.AGENT
    }
    for grant in LocationGrant.objects.filter(
        user_id__in=destinations, role=LocationGrant.Role.AGENT
    ).select_related("location__organization"):
        if grant.location_id != destinations[grant.user_id] and has_unresolved_assignment_work(
            grant.user_id, grant.location
        ):
            raise RecoveryError("The backup has unresolved work for a commercial reassignment.")
    for grant in LocationGrant.objects.all():
        key = (grant.user_id, grant.location_id, grant.role)
        if key in approved:
            approved.remove(key)
        else:
            grant.delete()
    LocationGrant.objects.bulk_create(
        LocationGrant(user_id=user, location_id=location, role=role)
        for user, location, role in sorted(approved)
    )


def _export_scope(row):
    return row["organization_id"], row["location_id"], row["user_id"]


def _reconcile_exports(reference, identities, locations):
    current = {row["id"]: row for row in reference["restrictions"]}
    for row in _rows(VisitExportRestriction.objects.filter(lifted_at__isnull=True), *EXPORT_FIELDS):
        proof = current.get(row["id"])
        if (
            proof
            and proof["lifted_at"]
            and proof["lifted_by_id"] in identities
            and _export_scope(row) == _export_scope(proof)
            and row["imposed_by_id"] == proof["imposed_by_id"]
            and row["imposed_at"] == parse_datetime(proof["imposed_at"])
        ):
            VisitExportRestriction.objects.filter(pk=row["id"]).update(
                lifted_by_id=proof["lifted_by_id"], lifted_at=parse_datetime(proof["lifted_at"])
            )
    active = set(
        VisitExportRestriction.objects.filter(lifted_at__isnull=True).values_list(
            "organization_id", "location_id", "user_id"
        )
    )
    organizations = set(Organization.objects.values_list("pk", flat=True))
    for row in current.values():
        organization, location, user = scope = _export_scope(row)
        if (
            row["lifted_at"]
            or scope in active
            or organization not in organizations
            or (location is not None and location not in locations)
            or (user is not None and user not in identities)
        ):
            continue
        if row["imposed_by_id"] not in identities:
            raise RecoveryError(
                "An active export veto has no verifiable audit actor in the backup."
            )
        veto = VisitExportRestriction.objects.create(
            organization_id=organization,
            location_id=location,
            user_id=user,
            imposed_by_id=row["imposed_by_id"],
        )
        VisitExportRestriction.objects.filter(pk=veto.pk).update(
            imposed_at=parse_datetime(row["imposed_at"])
        )
        active.add(scope)


@transaction.atomic
def reconcile(reference, digest):
    """Keep admission closed until the complete local transaction commits."""
    _require_current_journal()
    recovery_id = settings.RECOVERY_ID
    if (
        not valid_id(recovery_id)
        or type(reference["version"]) is not int
        or reference["version"] not in (1, 2, 3, 4, 5, 6, 7)
        or reference["id"] != recovery_id
        or reference["journal"] != settings.VISIT_PRIVACY_JOURNAL_ID
        or reference["revision"] > int(settings.VISIT_PRIVACY_MIN_REVISION)
    ):
        raise RecoveryError("Reference, recovery ID and protected journal must match.")
    with connection.cursor() as cursor:
        # Serialize operator retries even if the backup predates the singleton receipt.
        cursor.execute("LOCK TABLE accounts_recoverycheckpoint IN EXCLUSIVE MODE")
    receipt = RecoveryCheckpoint.objects.filter(pk=1).first()
    comment = _database_comment()
    database_id = _cutover(comment)
    if receipt and receipt.recovery_id == recovery_id:
        if receipt.reference_digest != digest or database_id != recovery_id:
            raise RecoveryError("Use a fresh recovery ID for a separately restored database.")
        return None
    if database_id:
        raise RecoveryError("This database already has a recovery approval. Use a fresh target.")
    if reference["version"] != 7:
        raise RecoveryError(
            "Capture a new version 7 reference with current task, territory history, session, login and report policies."
        )
    if reference["initialize"] and not _uninitialized():
        raise RecoveryError("The initialization reference requires a fresh, empty database.")
    agents = set()
    for grant in reference["grants"]:
        if grant["role"] == LocationGrant.Role.AGENT:
            if grant["user_id"] in agents:
                raise RecoveryError("Resolve incompatible commercial assignments before recovery.")
            agents.add(grant["user_id"])
    _reconcile_scopes(reference)
    identities, active, passwords, factors = _reconcile_users(reference)
    locations = set(Location.objects.values_list("pk", flat=True))
    # Remove stale owners before checking moves. Active services and proven
    # assignments must still prevent a move out of their originating store.
    _reconcile_follow_ups(reference)
    _reconcile_grants(reference, active, locations)
    _reconcile_territories(reference, active)
    _reconcile_tasks(reference)
    _reconcile_exports(reference, identities, locations)
    # A backup can predate an operator tightening the sign-in policy.
    Organization.objects.filter(agent_mfa_required=False).update(
        agent_mfa_required=True, agent_mfa_revision=F("agent_mfa_revision") + 1
    )
    Organization.objects.update(
        agent_idle_minutes=Least("agent_idle_minutes", DEFAULT_AGENT_IDLE_MINUTES),
        agent_absolute_minutes=Least("agent_absolute_minutes", DEFAULT_AGENT_ABSOLUTE_MINUTES),
        agent_trusted_device_days=0,
    )
    _reconcile_invitations(reference, identities, locations)
    ReportProof.objects.all().delete()
    TrustedDevice.objects.all().delete()
    Session.objects.all().delete()
    RecoveryCheckpoint.objects.update_or_create(
        pk=1, defaults={"recovery_id": recovery_id, "reference_digest": digest}
    )
    # pg_restore without --create skips the database comment. Preserve any operator notes.
    notes = comment.partition("\n")[2] if database_id else comment
    marker = f"{CUTOVER_PREFIX}{recovery_id}"
    if notes:
        marker = f"{marker}\n{notes}"
    with connection.cursor() as cursor:
        cursor.execute(
            sql.SQL("COMMENT ON DATABASE {} IS {}").format(
                sql.Identifier(connection.settings_dict["NAME"]), sql.Literal(marker)
            )
        )
    return len(active), passwords, factors
