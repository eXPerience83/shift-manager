"""Bounded expiry and fail-closed replay for visit details."""

from calendar import monthrange
from collections import Counter
from datetime import date
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Exists, OuterRef, Subquery
from django.utils import timezone

from shift_manager.accounts.models import Location, Organization
from shift_manager.queue import privacy_journal
from shift_manager.queue.models import (
    Interaction,
    QueueEntry,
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


def _require_checkpoint(db):
    checkpoint = VisitPrivacyCheckpoint.objects.select_for_update().filter(pk=1).first()
    if not privacy_journal.matched(checkpoint, privacy_journal.head(db)):
        raise privacy_journal.JournalError("Replay the current privacy journal before execution.")
    return checkpoint


def _update_details(records, action):
    if action == "erase":
        count, _ = records.delete()
        return count
    state = HELD_STATES[action]
    return records.filter(privacy__lt=state).update(privacy=state)


def _apply(db, checkpoint, organization_id, entries, action):
    # Commit the independent intent before touching personal values. A crash or
    # DB rollback leaves a newer journal and closes personal-data routes until replay.
    revision = privacy_journal.append(db, organization_id, entries, action)
    _update_details(VisitDetails.objects.filter(entry__in=entries), action)
    checkpoint.revision = revision
    checkpoint.save(update_fields=["revision"])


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
    last, selected = _expired(location, audit.cutoff, audit.months, after)
    if selected:
        _apply(db, checkpoint, organization_id, selected, "erase")
        audit.count += len(selected)
        audit.save(update_fields=["count"])
    return last


def expire(organization, *, apply=False, expected_months=None, cutoff=None):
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
                organization=organization, action="expire", months=months, cutoff=cutoff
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
                last, selected = _expired(store, cutoff, months, last)
                count += len(selected)
    return months, cutoff, count


@transaction.atomic
def protect(organization, entry_id, action):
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
    with privacy_journal.journal(writing=True) as db:
        checkpoint = _require_checkpoint(db)
        state = VisitDetails.objects.filter(entry=entry).values_list("privacy", flat=True).first()
        if state is None:
            return "no-details"
        if action == "erase" and state != Privacy.ORDINARY:
            raise privacy_journal.JournalError(
                "Held visit details require an approved disposal procedure."
            )
        if action in HELD_STATES and state >= HELD_STATES[action]:
            return "already-protected"
        _apply(db, checkpoint, organization.pk, [entry], action)
    VisitPrivacyAudit.objects.create(
        organization=organization, action=action, count=1, finished_at=timezone.now()
    )
    return "applied"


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
def replay(expected_revision):
    """Replay only in isolation before enabling traffic on a restored database."""
    with privacy_journal.journal(writing=True) as db, db:
        db.execute("BEGIN")
        identity, latest = privacy_journal.head(db)
        if latest != expected_revision:
            raise privacy_journal.JournalError("The journal does not match the confirmed revision.")
        checkpoint, _ = VisitPrivacyCheckpoint.objects.select_for_update().get_or_create(
            pk=1, defaults={"journal_id": identity}
        )
        if checkpoint.journal_id != identity or checkpoint.revision > latest:
            raise privacy_journal.JournalError("The journal cannot account for this database.")
        pending = db.execute(
            "SELECT revision, organization, entry, arrived_at, action FROM operations "
            "WHERE revision > ? ORDER BY revision",
            (checkpoint.revision,),
        )
        counts = Counter()
        applied = checkpoint.revision
        for revision, organization_id, entry_id, arrived_at, action in pending:
            if revision != applied + 1:
                raise privacy_journal.JournalError("The replay journal has missing revisions.")
            applied = revision
            entry = QueueEntry.objects.filter(pk=entry_id).select_related("location").first()
            if entry is None:
                # The visit may have been created after this backup.
                continue
            if (entry.location.organization_id, entry.arrived_at.isoformat()) != (
                organization_id,
                arrived_at,
            ):
                raise privacy_journal.JournalError("A restored visit does not match the journal.")
            count = (
                1
                if _replay_missing_hold(entry, action)
                else _update_details(VisitDetails.objects.filter(entry=entry), action)
            )
            if count:
                counts[organization_id] += count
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
