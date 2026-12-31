"""Bounded expiry and fail-closed replay for visit details."""

from calendar import monthrange
from collections import Counter
from datetime import date
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef, Subquery
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_time

from shift_manager.accounts.models import Location, LocationGrant, LocationGrantEvent, Organization
from shift_manager.queue import privacy_journal
from shift_manager.queue.identifiers import normalize_document, normalize_phone
from shift_manager.queue.models import (
    VISIT_PERSONAL_FIELDS,
    Interaction,
    QueueEntry,
    StandaloneTask,
    StandaloneTaskDetails,
    StandaloneTaskEvent,
    VisitDetails,
    VisitPrivacyAudit,
    VisitPrivacyCheckpoint,
)

BATCH_SIZE = 200
Privacy = VisitDetails.Privacy
HELD_STATES = {"restrict": Privacy.RESTRICTED, "block": Privacy.BLOCKED}


def expires_on(closed, months):
    year, month = divmod(closed.year * 12 + closed.month - 1 + months, 12)
    if year > date.max.year:
        return date.max
    return date(year, month + 1, min(closed.day, monthrange(year, month + 1)[1]))


def _closed(location, through):
    interactions = Interaction.objects.filter(entry_id=OuterRef("pk"))
    return (
        QueueEntry.objects.filter(location=location)
        .alias(has_active=Exists(interactions.filter(ended_at__isnull=True)))
        .filter(has_active=False)
        .annotate(
            closed_at=Subquery(
                interactions.filter(transferred=False, ended_at__isnull=False)
                .order_by("-ended_at", "-pk")
                .values("ended_at")[:1]
            )
        )
        .filter(closed_at__lte=through)
    )


def _expired(location, through, months, after):
    zone = ZoneInfo(location.timezone_name)
    today = through.astimezone(zone).date()
    batch = list(
        _closed(location, through)
        .filter(pk__gt=after, details__privacy=Privacy.ORDINARY)
        .order_by("pk")[:BATCH_SIZE]
    )
    selected = [
        entry
        for entry in batch
        if expires_on(entry.closed_at.astimezone(zone).date(), months) <= today
    ]
    return (batch[-1].pk if batch else None), selected


def _expired_tasks(location, through, months, after):
    """Use the original civil date, even after scheduling, assignment or resolution."""
    zone = ZoneInfo(location.timezone_name)
    today = through.astimezone(zone).date()
    batch = list(
        StandaloneTask.objects.filter(
            location=location,
            pk__gt=after,
            created_at__lte=through,
            details__privacy=Privacy.ORDINARY,
        ).order_by("pk")[:BATCH_SIZE]
    )
    selected = []
    for task in batch:
        if (
            task.origin_zone != location.timezone_name
            or task.created_on != task.created_at.astimezone(zone).date()
        ):
            raise privacy_journal.JournalError("The task creation boundary cannot be verified.")
        if task.status in (StandaloneTask.Status.EXPIRED, StandaloneTask.Status.ERASED):
            raise privacy_journal.JournalError("A terminal task still has personal details.")
        if expires_on(task.created_on, months) <= today:
            selected.append(task)
    return (batch[-1].pk if batch else None), selected


def _require_checkpoint(db):
    checkpoint = VisitPrivacyCheckpoint.objects.select_for_update().filter(pk=1).first()
    if not privacy_journal.matched(checkpoint, privacy_journal.head(db)):
        raise privacy_journal.JournalError("Replay the current privacy journal before execution.")
    return checkpoint


def _original_grant(entry_id):
    # A rectification may reinstate the flag but cannot reinstate a withdrawn grant.
    final = Interaction.objects.filter(entry_id=entry_id, transferred=False)
    visits = list(final.select_related("entry")[:2])
    if len(visits) != 1:
        return None
    visit = visits[0]
    if visit.ended_at is None:
        return None
    scope = {"location_id": visit.entry.location_id, "role": LocationGrant.Role.AGENT}
    if LocationGrantEvent.objects.filter(
        **scope, subject_id=visit.agent_id, at__gte=visit.ended_at
    ).exists():
        return None
    return LocationGrant.objects.filter(
        **scope, user_id=visit.agent_id, user__is_active=True
    ).first()


def _update_details(records, action, fields=None):
    if action == "erase":
        count, _ = records.delete()
        return count
    if action == "rectify":
        records = records.exclude(privacy=Privacy.BLOCKED)
        if "follow_up" in fields:
            current = records.values_list("entry_id", "follow_up_unverified").first()
            if current is None:
                return 0
            entry_id, unverified = current
            fields = {
                **fields,
                "follow_up_grant": (
                    _original_grant(entry_id) if fields["follow_up"] and not unverified else None
                ),
            }
        return records.update(**fields)
    if action == "release":
        return records.filter(privacy=Privacy.RESTRICTED).update(privacy=Privacy.ORDINARY)
    state = HELD_STATES[action]
    return records.filter(privacy__lt=state).update(privacy=state)


def _apply(db, checkpoint, organization_id, entries, action, fields=None):
    # Commit the independent intent before touching personal values. A crash or
    # DB rollback leaves a newer journal and closes personal-data routes until replay.
    privacy_journal.upgrade(db)
    revision = privacy_journal.append(db, organization_id, entries, action, fields=fields)
    count = _update_details(VisitDetails.objects.filter(entry__in=entries), action, fields)
    checkpoint.revision = revision
    checkpoint.save(update_fields=["revision"])
    return count


def erase_arrival_names(entries):
    """Erase name-only arrival rows while the caller holds the originating store lock."""
    identified = list(
        VisitDetails.objects.filter(entry__in=entries)
        .exclude(customer_name="")
        .select_related("entry")
    )
    if not identified:
        return
    if any(
        item.privacy != Privacy.ORDINARY
        or any(getattr(item, name) for name in VISIT_PERSONAL_FIELDS if name != "customer_name")
        for item in identified
    ):
        raise privacy_journal.JournalError("An arrival record requires separate review.")
    visits = [item.entry for item in identified]
    if not settings.VISIT_PRIVACY_JOURNAL and privacy_journal.current():
        # The isolated synthetic profile has no recovery journal.
        VisitDetails.objects.filter(entry__in=visits).delete()
        return
    with privacy_journal.journal(writing=True) as db:
        checkpoint = _require_checkpoint(db)
        _apply(db, checkpoint, visits[0].location.organization_id, visits, "erase")


@transaction.atomic
def _apply_batch(db, location_id, organization_id, audit, after):
    # Store, then organization, then checkpoint. Same store lock as closing,
    # editing follow-up, and CSV export.
    location = Location.objects.select_for_update().get(
        pk=location_id, organization_id=organization_id
    )
    organization = Organization.objects.select_for_update(no_key=True).get(pk=organization_id)
    if organization.visit_retention_months != audit.months:
        raise privacy_journal.JournalError("The retention policy changed. Start a new run.")
    checkpoint = _require_checkpoint(db)
    tasks = audit.action == "expire-tasks"
    select = _expired_tasks if tasks else _expired
    last, selected = select(location, audit.cutoff, audit.months, after)
    if selected:
        if tasks:
            checkpoint.revision = privacy_journal.append_tasks(
                db, organization_id, selected, "erase", expired=True
            )
            for task in selected:
                _erase_task(task, StandaloneTask.Status.EXPIRED)
            checkpoint.save(update_fields=["revision"])
        else:
            _apply(db, checkpoint, organization_id, selected, "erase")
        audit.count += len(selected)
        audit.save(update_fields=["count"])
    return last


def expire(organization, *, apply=False, expected_months=None, cutoff=None, tasks=False):
    months = organization.visit_retention_months
    if not months:
        raise privacy_journal.JournalError(
            "No retention period is configured for this organization."
        )
    now = timezone.now()
    cutoff = now if cutoff is None else cutoff
    if timezone.is_naive(cutoff) or cutoff > now:
        raise privacy_journal.JournalError("Use a cutoff with a time zone at or before now.")
    if apply and expected_months != months:
        raise privacy_journal.JournalError("Use the retention period from the reviewed preview.")
    count = 0
    stores = list(Location.objects.filter(organization=organization).order_by("pk"))
    if apply:
        with privacy_journal.journal(writing=True) as db:
            if not privacy_journal.matched(
                VisitPrivacyCheckpoint.objects.filter(pk=1).first(), privacy_journal.head(db)
            ):
                raise privacy_journal.JournalError(
                    "Replay the current privacy journal before execution."
                )
            audit = VisitPrivacyAudit.objects.create(
                organization=organization,
                action="expire-tasks" if tasks else "expire",
                months=months,
                cutoff=cutoff,
            )
            for store in stores:
                last = 0
                while last is not None:
                    last = _apply_batch(db, store.pk, organization.pk, audit, last)
            audit.finished_at = timezone.now()
            audit.save(update_fields=["finished_at"])
            count = audit.count
    else:
        for store in stores:
            last = 0
            while last is not None:
                select = _expired_tasks if tasks else _expired
                last, selected = select(store, cutoff, months, last)
                count += len(selected)
    return months, cutoff, count


def expire_daily():
    if not settings.VISIT_PRIVACY_DAILY_ENABLED:
        raise privacy_journal.JournalError("Automatic visit expiry is disabled.")
    cutoff = timezone.now()
    for organization in (
        Organization.objects.filter(visit_retention_months__isnull=False).order_by("pk").iterator()
    ):
        months, _, count = expire(
            organization,
            apply=True,
            expected_months=organization.visit_retention_months,
            cutoff=cutoff,
        )
        _, _, task_count = expire(
            organization, apply=True, expected_months=months, cutoff=cutoff, tasks=True
        )
        yield organization.pk, months, cutoff, count, task_count


def _locked_closed_visit(organization, entry_id):
    location = (
        Location.objects.select_for_update()
        .filter(
            organization=organization,
            pk=Subquery(QueueEntry.objects.filter(pk=entry_id).values("location_id")[:1]),
        )
        .first()
    )
    if location is None:
        raise privacy_journal.JournalError("No matching closed visit details.")
    Organization.objects.select_for_update(no_key=True).get(pk=organization.pk)
    entry = _closed(location, timezone.now()).filter(pk=entry_id).first()
    if entry is None:
        raise privacy_journal.JournalError("No matching closed visit details.")
    return entry


def _audit_right(organization, action):
    VisitPrivacyAudit.objects.create(
        organization=organization, action=action, count=1, finished_at=timezone.now()
    )


def _replay_missing_hold(entry, action):
    if action not in HELD_STATES:
        return False
    # A backup taken before closure can have the visit but no detail row.
    # Preserve the hold using an empty record, without restoring any values.
    _, created = VisitDetails.objects.get_or_create(
        entry=entry, defaults={"privacy": HELD_STATES[action]}
    )
    return created


@transaction.atomic
def access(organization, entry_id):
    entry = _locked_closed_visit(organization, entry_id)
    with privacy_journal.journal() as db:
        _require_checkpoint(db)
        details = VisitDetails.objects.filter(entry=entry).exclude(privacy=Privacy.BLOCKED).first()
        if details is None:
            raise privacy_journal.JournalError(
                "No visit details eligible for ordinary rights access."
            )
        _audit_right(organization, "access")
        return {
            "ticket": entry.number,
            "closed_at": entry.closed_at.isoformat(),
            "category": entry.category_label,
            "details": {field: getattr(details, field) for field in VISIT_PERSONAL_FIELDS},
        }


def _correction(details, proposed):
    task = isinstance(details, StandaloneTaskDetails)
    allowed = TASK_FIELDS if task else VISIT_PERSONAL_FIELDS
    if not isinstance(proposed, dict) or not proposed or proposed.keys() - set(allowed):
        raise privacy_journal.JournalError("Supply only supported visit details in the correction.")
    before = {field: getattr(details, field) for field in proposed}
    try:
        for field, value in proposed.items():
            if field == "follow_up":
                if not isinstance(value, bool):
                    raise ValueError
            elif field in ("next_contact", "contact_time"):
                if value is not None:
                    parse = parse_date if field == "next_contact" else parse_time
                    value = parse(value) if isinstance(value, str) else None
                    if value is None:
                        raise ValueError
            else:
                if not isinstance(value, str) or "\x00" in value:
                    raise ValueError
                value.encode("utf-8")
            setattr(details, field, value)
        if "phone" in proposed and details.phone:
            details.phone = normalize_phone(details.phone)
        if details.document_number and {"document_type", "document_number"}.intersection(proposed):
            if not details.document_type and "document_number" in proposed:
                raise ValueError
            if details.document_type:
                number = normalize_document(details.document_type, details.document_number)
                if "document_number" in proposed:
                    details.document_number = number
        details.full_clean(exclude={"task" if task else "entry", "privacy"}, validate_unique=False)
    except ValidationError, ValueError:
        raise privacy_journal.JournalError(
            "The correction contains invalid values or incompatible visit fields."
        ) from None
    return {
        field: getattr(details, field).isoformat()
        if field in ("next_contact", "contact_time") and getattr(details, field) is not None
        else getattr(details, field)
        for field in proposed
        if before[field] != getattr(details, field)
    }


def _check_rights(state, action, dispose_block):
    if state is None:
        return "no-details"
    if dispose_block and state != Privacy.BLOCKED:
        raise privacy_journal.JournalError("Legal-block disposal requires a blocked record.")
    if action == "erase" and state == Privacy.BLOCKED and not dispose_block:
        raise privacy_journal.JournalError(
            "Held visit details require an approved disposal procedure."
        )
    if action == "release":
        if state == Privacy.BLOCKED:
            raise privacy_journal.JournalError("A legal block cannot be lifted as a restriction.")
        if state != Privacy.RESTRICTED:
            return "no-change"
    if action in HELD_STATES and state >= HELD_STATES[action]:
        return "already-protected"
    return None


@transaction.atomic
def protect(organization, entry_id, action, *, proposed=None, dispose_block=False):
    entry = _locked_closed_visit(organization, entry_id)
    with privacy_journal.journal(writing=True) as db:
        checkpoint = _require_checkpoint(db)
        records = VisitDetails.objects.filter(entry=entry)
        fields = None
        if action == "rectify":
            details = records.exclude(privacy=Privacy.BLOCKED).first()
            if details is None:
                raise privacy_journal.JournalError("No visit details eligible for rectification.")
            fields = _correction(details, proposed)
            if not fields:
                return "no-change"
        else:
            state = records.values_list("privacy", flat=True).first()
            if outcome := _check_rights(state, action, dispose_block):
                return outcome
        if _apply(db, checkpoint, organization.pk, [entry], action, fields):
            _audit_right(organization, "dispose" if dispose_block else action)
            return "applied"
        return "no-change"


TASK_FIELDS = frozenset(
    (
        "customer_type",
        "customer_name",
        "document_type",
        "document_number",
        "phone",
        "notes",
        "next_contact",
        "contact_time",
    )
)


def _locked_task(organization, task_id):
    task = StandaloneTask.objects.filter(pk=task_id, location__organization=organization).first()
    if task is None:
        raise privacy_journal.JournalError("No matching task in this organization.")
    store = Location.objects.select_for_update().get(pk=task.location_id, organization=organization)
    organization = Organization.objects.select_for_update(no_key=True).get(pk=organization.pk)
    task = StandaloneTask.objects.select_for_update().get(pk=task_id, location=store)
    task.location = store
    return task, organization


@transaction.atomic
def access_task(organization, task_id):
    task, organization = _locked_task(organization, task_id)
    with privacy_journal.journal() as db:
        _require_checkpoint(db)
        details = (
            StandaloneTaskDetails.objects.filter(task=task).exclude(privacy=Privacy.BLOCKED).first()
        )
        if details is None:
            raise privacy_journal.JournalError(
                "No task details eligible for ordinary rights access."
            )
        _audit_right(organization, "task-access")
        return {
            "task": task.pk,
            "created_on": task.created_on.isoformat(),
            "details": {field: getattr(details, field) for field in sorted(TASK_FIELDS)},
        }


@transaction.atomic
def protect_task(organization, task_id, action, *, proposed=None, dispose_block=False):
    task, organization = _locked_task(organization, task_id)
    with privacy_journal.journal(writing=True) as db:
        checkpoint = _require_checkpoint(db)
        details = StandaloneTaskDetails.objects.filter(task=task).first()
        if details is None:
            return "no-details"
        fields = None
        if action == "rectify":
            if details.privacy == Privacy.BLOCKED:
                raise privacy_journal.JournalError("No task details eligible for rectification.")
            fields = _correction(details, proposed)
            if not fields:
                return "no-change"
        elif outcome := _check_rights(details.privacy, action, dispose_block):
            return outcome
        if action == "release" and organization.visit_retention_months:
            day = timezone.localdate(timezone=ZoneInfo(task.origin_zone))
            if expires_on(task.created_on, organization.visit_retention_months) <= day:
                action = "erase"
        checkpoint.revision = privacy_journal.append_tasks(
            db, organization.pk, [task], action, fields=fields
        )
        if action == "erase":
            _erase_task(task, StandaloneTask.Status.ERASED)
        else:
            if action != "rectify":
                details.privacy = HELD_STATES.get(action, Privacy.ORDINARY)
            details.save()
            task.revision += 1
            task.save(update_fields=["revision"])
        checkpoint.save(update_fields=["revision"])
        _audit_right(organization, "task-dispose" if dispose_block else f"task-{action}")
        return "applied"


def _erase_task(task, status):
    StandaloneTaskDetails.objects.filter(task=task).delete()
    if task.status in (StandaloneTask.Status.EXPIRED, StandaloneTask.Status.ERASED):
        return 0
    task.assignee = None
    task.status = status
    task.revision += 1
    task.save(update_fields=["assignee", "status", "revision"])
    StandaloneTaskEvent.objects.create(
        task=task,
        action=status,
        subject=task.created_by,
    )
    return 1


def _replay_task(
    db, organization_id, location_id, task_id, created, action, payload, revision, expired
):
    task = StandaloneTask.objects.select_related("location").filter(pk=task_id).first()
    if task is None:
        return 0
    if (task.location.organization_id, task.location_id, task.created_at.isoformat()) != (
        organization_id,
        location_id,
        created,
    ):
        raise privacy_journal.JournalError("A restored task does not match the journal.")
    if action == "erase":
        status = StandaloneTask.Status.EXPIRED if expired else StandaloneTask.Status.ERASED
        return _erase_task(task, status)
    details = StandaloneTaskDetails.objects.filter(task=task).first()
    if details is None:
        raise privacy_journal.JournalError("The restored task has no protected details.")
    if action in HELD_STATES:
        details.privacy = max(details.privacy, HELD_STATES[action])
    elif action == "release" and details.privacy == Privacy.RESTRICTED:
        details.privacy = Privacy.ORDINARY
    elif action == "rectify" and details.privacy != Privacy.BLOCKED:
        if payload is None:
            superseded = db.execute(
                "SELECT 1 FROM privacy_operations WHERE kind='task' AND location=? "
                "AND organization=? AND entry=? AND arrived_at=? AND action='erase' AND revision>? LIMIT 1",
                (location_id, organization_id, task_id, created, revision),
            ).fetchone()
            if superseded:
                task.revision += 1
                task.save(update_fields=["revision"])
                return 0
            raise privacy_journal.JournalError("A required task correction is missing.")
        fields = privacy_journal.decrypt_patch(
            db, ("task", location_id, organization_id, task_id, created), payload
        )
        if not fields or fields.keys() - TASK_FIELDS:
            raise privacy_journal.JournalError("The task correction contains unknown fields.")
        _correction(details, fields)
    else:
        raise privacy_journal.JournalError("A task operation cannot be replayed safely.")
    details.save()
    task.revision += 1
    task.save(update_fields=["revision"])
    return 1


@transaction.atomic
def replay(expected_revision, expected_journal=None):
    """Replay only in isolation before enabling traffic on a restored database."""
    with privacy_journal.journal(writing=True) as db, db:
        privacy_journal.upgrade(db)
        db.execute("BEGIN")
        identity, latest = privacy_journal.head(db)
        if settings.RECOVERY_PROFILE == "protected" and (
            expected_journal is None or not privacy_journal.meets_protected_config(identity, latest)
        ):
            raise privacy_journal.JournalError(
                "Confirm the protected journal identity and revision."
            )
        if latest != expected_revision:
            raise privacy_journal.JournalError("The journal does not match the confirmed revision.")
        if expected_journal is not None and identity != expected_journal:
            raise privacy_journal.JournalError("The journal does not match the confirmed identity.")
        checkpoint, created = VisitPrivacyCheckpoint.objects.select_for_update().get_or_create(
            pk=1, defaults={"journal_id": identity}
        )
        if created and latest and expected_journal is None:
            raise privacy_journal.JournalError(
                "Confirm the independent journal identity before restoring an unbound database."
            )
        if checkpoint.journal_id != identity or checkpoint.revision > latest:
            raise privacy_journal.JournalError("The journal cannot account for this database.")
        pending = db.execute(
            "SELECT revision, organization, entry, arrived_at, action, payload, kind, location, expired "
            "FROM privacy_operations "
            "WHERE revision > ? ORDER BY revision",
            (checkpoint.revision,),
        )
        counts = Counter()
        replayed_placeholders = set()
        deferred_notes = {}
        applied = checkpoint.revision
        for (
            revision,
            organization_id,
            entry_id,
            arrived_at,
            action,
            payload,
            kind,
            location,
            expired,
        ) in pending:
            if revision != applied + 1:
                raise privacy_journal.JournalError("The replay journal has missing revisions.")
            applied = revision
            if kind == "task":
                count = _replay_task(
                    db,
                    organization_id,
                    location,
                    entry_id,
                    arrived_at,
                    action,
                    payload,
                    revision,
                    expired,
                )
                if count:
                    counts[organization_id] += count
                continue
            if kind != "visit" or location is not None:
                raise privacy_journal.JournalError("The journal record type is invalid.")
            entry = QueueEntry.objects.filter(pk=entry_id).select_related("location").first()
            if entry is None:
                # The visit may have been created after this backup.
                continue
            if (entry.location.organization_id, entry.arrived_at.isoformat()) != (
                organization_id,
                arrived_at,
            ):
                raise privacy_journal.JournalError("A restored visit does not match the journal.")
            fields = None
            if action == "rectify":
                reference = (organization_id, entry_id, arrived_at)
                if payload is None:
                    # Erasure scrubs prior ciphertext in the same journal transaction.
                    superseded = db.execute(
                        "SELECT 1 FROM privacy_operations WHERE organization = ? AND entry = ? "
                        "AND arrived_at = ? AND action = 'erase' AND revision > ? "
                        "AND kind = 'visit' AND location IS NULL LIMIT 1",
                        (*reference, revision),
                    ).fetchone()
                    if not superseded:
                        raise privacy_journal.JournalError("A required correction is missing.")
                    continue
                fields = privacy_journal.decrypt_patch(db, reference, payload)
                if not fields or fields.keys() - set(VISIT_PERSONAL_FIELDS):
                    raise privacy_journal.JournalError("The journal correction has unknown fields.")
                if entry_id in replayed_placeholders or not (
                    _closed(entry.location, timezone.now()).filter(pk=entry_id).exists()
                ):
                    raise privacy_journal.JournalError(
                        "The restored visit cannot receive its correction."
                    )
                if "notes" in fields:
                    if (
                        not VisitDetails.objects.filter(entry=entry)
                        .exclude(privacy=Privacy.BLOCKED)
                        .exists()
                    ):
                        raise privacy_journal.JournalError(
                            "The restored visit details cannot receive their correction."
                        )
                    deferred_notes[entry_id] = fields.pop("notes")
            if _replay_missing_hold(entry, action):
                replayed_placeholders.add(entry_id)
                count = 1
            else:
                if action == "erase":
                    deferred_notes.pop(entry_id, None)
                if action == "rectify" and not fields:
                    count = int(entry_id in deferred_notes)
                else:
                    count = _update_details(
                        VisitDetails.objects.filter(entry=entry), action, fields
                    )
            if action == "rectify" and not count and entry_id not in deferred_notes:
                raise privacy_journal.JournalError(
                    "The restored visit details cannot receive their correction."
                )
            if count:
                counts[organization_id] += count
        for entry_id, notes in deferred_notes.items():
            details = VisitDetails.objects.filter(entry_id=entry_id).first()
            if details is None:
                raise privacy_journal.JournalError(
                    "The restored visit details cannot receive their correction."
                )
            details.notes = notes
            try:
                VisitDetails._meta.get_field("notes").run_validators(notes)
            except ValidationError:
                raise privacy_journal.JournalError(
                    "The final journal correction is invalid for the restored visit."
                ) from None
            details.save(update_fields=["notes"])
        for organization_id, count in counts.items():
            VisitPrivacyAudit.objects.create(
                organization_id=organization_id,
                action="replay",
                count=count,
                finished_at=timezone.now(),
            )
        checkpoint.revision = latest
        checkpoint.save(update_fields=["revision"])
        return latest
