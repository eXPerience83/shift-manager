"""Authorized queue operations. Serialize writes per store, never across stores."""

from zoneinfo import ZoneInfo

from django.contrib.auth.hashers import UNUSABLE_PASSWORD_PREFIX
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, OperationalError, connection, transaction
from django.db.models import Exists, Max, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce, TruncDate
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.debug import sensitive_variables

from shift_manager.accounts.factors import mfa_configured
from shift_manager.accounts.models import Location, LocationGrant, Organization, User
from shift_manager.accounts.permissions import locations_for
from shift_manager.accounts.sessions import password_only_accounts
from shift_manager.queue import privacy_journal, retention
from shift_manager.queue.field_policy import effective_hidden_fields
from shift_manager.queue.models import (
    BUILT_IN_CATEGORY_NAMES,
    Interaction,
    QueueEntry,
    QueueEvent,
    ServiceCategory,
    VisitDetails,
)

Role = LocationGrant.Role
QUEUE_READ_ROLES = (Role.AGENT, Role.LOCATION_ADMIN, Role.COORDINATOR)
QUEUE_CREATE_ROLES = (Role.AGENT, Role.LOCATION_ADMIN)
QUEUE_ORDER = Coalesce("queue_order", "number")


class QueueConflict(Exception):
    """The requested transition no longer applies to the queue."""


def _location(user, location_id, *, roles, lock=False):
    allowed = locations_for(user, roles=roles).values("pk")
    locations = Location.objects.filter(pk__in=allowed)
    if lock:
        # Serialize grant and queue writes without blocking foreign-key checks.
        locations = locations.select_for_update(no_key=True)
    try:
        location = locations.get(pk=location_id)
    except Location.DoesNotExist as error:
        raise PermissionDenied from error
    # The lock statement may have waited while a grant was revoked.
    if lock and not locations_for(user, roles=roles).filter(pk=location_id).exists():
        raise PermissionDenied
    return location


def _local_day(entries, location, now):
    zone = ZoneInfo(location.timezone_name)
    return entries.alias(arrival_day=TruncDate("arrived_at", tzinfo=zone)), now.astimezone(
        zone
    ).date()


@transaction.atomic
def expire_unserved_batch(location_id):
    """Complete one bounded pass under the same lock as claims and dispositions."""
    location = Location.objects.select_for_update(no_key=True).get(pk=location_id)
    unserved = QueueEntry.objects.filter(
        location=location,
        interactions__isnull=True,
        inactive_reason__in=("", QueueEntry.InactiveReason.ABSENT),
    )
    entries, day = _local_day(unserved, location, timezone.now())
    ids = list(
        entries.filter(arrival_day__lt=day).order_by("pk").values_list("pk", flat=True)[:200]
    )
    selected = unserved.filter(pk__in=ids)
    retention.erase_arrival_names(selected)
    return selected.update(inactive_reason=QueueEntry.InactiveReason.EXPIRED)


def entries_for(user, location_id, *, now=None):
    location = _location(user, location_id, roles=QUEUE_READ_ROLES)
    interactions = Interaction.objects.filter(entry=OuterRef("pk"))
    active = interactions.filter(ended_at__isnull=True)
    absences = QueueEvent.objects.filter(entry_id=OuterRef("pk"), action=QueueEvent.Action.ABSENT)
    entries, day = _local_day(
        QueueEntry.objects.filter(location=location), location, now or timezone.now()
    )
    return (
        entries.filter(Q(arrival_day=day) | Exists(interactions))
        .select_related("service_category")
        .annotate(
            first_service_at=Subquery(interactions.order_by("pk").values("started_at")[:1]),
            active_agent_id=Subquery(active.values("agent_id")[:1]),
            active_interaction_id=Subquery(active.values("pk")[:1]),
            active_started_at=Subquery(active.values("started_at")[:1]),
            first_absence_at=Subquery(absences.order_by("at", "pk").values("at")[:1]),
        )
        .order_by(QUEUE_ORDER, "number")
    )


def _replay(user, location, operation_id, request):
    if operation_id is None:
        return None
    # The caller already holds the location lock. Read the committed result before
    # validating mutable categories or testing availability for a new walk-in.
    existing = QueueEntry.objects.filter(creation_id=operation_id).first()
    if existing is not None and (
        existing.location_id != location.pk
        or existing.created_by_id != user.pk
        or existing.creation_request != request
    ):
        raise QueueConflict(_("Check the form and try again."))
    return existing


@sensitive_variables("customer_name")
def _new_entry(user, location, category, operation_id, request, customer_name):
    if not category:
        raise ValidationError(_("Select a valid category."))
    organization = Organization.objects.select_for_update(no_key=True).get(
        pk=location.organization_id
    )
    if customer_name:
        if (
            "customer_name" in effective_hidden_fields(organization)
            or not privacy_journal.current()
            or any(not char.isprintable() for char in customer_name)
        ):
            raise ValidationError(_("Check the ticket and category, then try again."))
        customer_name = VisitDetails._meta.get_field("customer_name").clean(customer_name, None)
    categories = ServiceCategory.objects.select_for_update(no_key=True).filter(
        organization_id=location.organization_id, active=True
    )
    selected = None
    if category in BUILT_IN_CATEGORY_NAMES:
        # Keep valid categorized submissions from pages opened before this update.
        selected = categories.filter(legacy_code=category).first()
    elif (
        len(category) <= 19
        and category.isascii()
        and category.isdecimal()
        and int(category) <= 2**63 - 1
    ):
        selected = categories.filter(pk=int(category)).first()
    if selected is None:
        raise ValidationError(_("Select a valid category."))
    latest = QueueEntry.objects.filter(location=location).aggregate(
        latest_number=Max("number"), position=Max(QUEUE_ORDER)
    )
    entry = QueueEntry.objects.create(
        location=location,
        number=(latest["latest_number"] or 0) + 1,
        queue_order=(latest["position"] or 0) + 1,
        service_category=selected,
        category_label=selected.name,
        created_by=user,
        creation_id=operation_id,
        creation_request=request if operation_id is not None else "",
    )
    if customer_name:
        VisitDetails.objects.create(entry=entry, customer_name=customer_name)
    return entry


@sensitive_variables("customer_name")
@transaction.atomic
def enqueue(user, location_id, *, category="", operation_id=None, customer_name=""):
    location = _location(user, location_id, roles=QUEUE_CREATE_ROLES, lock=True)
    request = f"enqueue:{category}"
    existing = _replay(user, location, operation_id, request)
    if existing is not None:
        zone = ZoneInfo(location.timezone_name)
        if existing.inactive_reason == QueueEntry.InactiveReason.EXPIRED or (
            existing.inactive_reason in ("", QueueEntry.InactiveReason.ABSENT)
            and existing.arrived_at.astimezone(zone).date()
            != timezone.now().astimezone(zone).date()
            and not existing.interactions.exists()
        ):
            raise QueueConflict(_("That ticket is no longer waiting."))
        return existing
    return _new_entry(user, location, category, operation_id, request, customer_name)


@transaction.atomic
def change_queue_disposition(user, location_id, *, entry_id, action):
    location = _location(user, location_id, roles=[Role.AGENT], lock=True)
    reason = QueueEntry.InactiveReason
    required, resulting = {
        QueueEvent.Action.ABSENT: ("", reason.ABSENT),
        QueueEvent.Action.CANCEL: ("", reason.CANCELLED),
        QueueEvent.Action.RESTORE: (reason.ABSENT, ""),
    }[action]
    at = timezone.now()
    entries, day = _local_day(QueueEntry.objects.filter(location=location), location, at)
    entry = entries.filter(
        pk=entry_id, inactive_reason=required, interactions__isnull=True, arrival_day=day
    ).first()
    if entry is None:
        raise QueueConflict(_("That ticket cannot be changed from its current state."))
    if action == QueueEvent.Action.CANCEL:
        try:
            retention.erase_arrival_names([entry])
        except privacy_journal.JournalError as error:
            raise QueueConflict(_("Visit details are temporarily unavailable.")) from error
    entry.inactive_reason = resulting
    fields = ["inactive_reason"]
    if action == QueueEvent.Action.RESTORE:
        last = entries.aggregate(position=Max(QUEUE_ORDER))["position"]
        entry.queue_order = last + 1
        entry.rejoined_at = at
        fields.extend(["queue_order", "rejoined_at"])
    entry.save(update_fields=fields)
    QueueEvent.objects.create(entry=entry, actor=user, action=action, at=at)


def agent_is_busy(agent_id):
    return Interaction.objects.filter(agent_id=agent_id, ended_at__isnull=True).exists()


def _create_interaction(**fields):
    # The partial unique index also protects against concurrent writes in another store.
    try:
        with transaction.atomic():
            return Interaction.objects.create(**fields)
    except IntegrityError as error:
        constraint = getattr(getattr(error.__cause__, "diag", None), "constraint_name", None)
        if constraint != "one_active_interaction_per_agent":
            raise
        raise QueueConflict(_("The agent already has an active visit.")) from error


@sensitive_variables("customer_name")
@transaction.atomic
def start_service(
    user,
    location_id,
    *,
    entry_id=None,
    immediate=False,
    category="",
    operation_id=None,
    customer_name="",
):
    location = _location(user, location_id, roles=[Role.AGENT], lock=True)
    if customer_name and not immediate:
        raise ValidationError(_("Check the ticket and category, then try again."))
    if immediate:
        if entry_id is not None:
            raise ValidationError(_("Select a valid category."))
        request = f"immediate:{category}"
        existing = _replay(user, location, operation_id, request)
        if existing is not None:
            # Only the original walk-in, never a later intervention after a transfer.
            original = Interaction.objects.filter(entry=existing).order_by("pk").first()
            if original is None:
                raise QueueConflict(_("That ticket has no active service assigned to you."))
            return _owned_interaction(user, location, existing.pk, original.pk)
    if agent_is_busy(user.pk):
        raise QueueConflict(_("The agent already has an active visit."))
    now = timezone.now()
    entries, day = _local_day(QueueEntry.objects.filter(location=location), location, now)
    waiting = entries.filter(
        arrival_day=day, inactive_reason="", interactions__isnull=True
    ).order_by(QUEUE_ORDER, "number")
    first = waiting.first()
    origin = Interaction.Origin
    if immediate:
        entry = _new_entry(user, location, category, operation_id, request, customer_name)
        source = origin.WALK_IN_WAITING if first else origin.WALK_IN_EMPTY
    elif entry_id is not None:
        entry = waiting.filter(pk=entry_id).first()
        source = origin.MANUAL_FIRST if entry == first else origin.MANUAL_LATER
    else:
        entry = first
        source = origin.FIFO
    if entry is None:
        raise QueueConflict(_("That ticket is no longer waiting."))
    return _create_interaction(
        entry=entry,
        agent=user,
        origin=source,
        out_of_order=first is not None and first.pk != entry.pk,
    )


def _owned_interaction(user, location, entry_id, interaction_id):
    active = Interaction.objects.filter(
        entry__location=location, entry_id=entry_id, agent=user, ended_at__isnull=True
    )
    if interaction_id is not None:
        active = active.filter(pk=interaction_id)
    interaction = active.first()
    if interaction is None:
        raise QueueConflict(_("That ticket has no active service assigned to you."))
    # Forms already open before the upgrade may identify only the original intervention.
    if (
        interaction_id is None
        and Interaction.objects.filter(entry_id=entry_id, pk__lt=interaction.pk).exists()
    ):
        raise QueueConflict(_("The active intervention changed. Update the queue and try again."))
    return interaction


@transaction.atomic
def complete_service(user, location_id, *, entry_id, category_id=None, interaction_id=None):
    location = _location(user, location_id, roles=[Role.AGENT], lock=True)
    interaction = _owned_interaction(user, location, entry_id, interaction_id)
    # Catalog writers acquire this organization lock before changing active categories.
    Organization.objects.select_for_update(no_key=True).get(pk=location.organization_id)
    category = ServiceCategory.objects.filter(
        organization_id=location.organization_id, pk=category_id, active=True
    ).first()
    if category is None:
        raise ValidationError(_("Select a valid category."))
    entry = interaction.entry
    if entry.service_category_id != category.pk:
        entry.service_category = category
        entry.category_label = category.name
        entry.save(update_fields=["service_category", "category_label"])
    interaction.ended_at = max(timezone.now(), interaction.started_at)
    interaction.save(update_fields=["ended_at"])
    return interaction


def eligible_agents(user, location):
    """Same-store agents able to sign in, regardless of current service load."""
    if not mfa_configured():
        return User.objects.none()
    return (
        User.objects.filter(
            Q(factor__isnull=False) | Q(pk__in=password_only_accounts()),
            is_active=True,
            locationgrant__location=location,
            locationgrant__role=Role.AGENT,
        )
        .exclude(pk=user.pk)
        .exclude(password__startswith=UNUSABLE_PASSWORD_PREFIX)
        .exclude(password="")
        .order_by("username")
    )


def transfer_recipients(user, location):
    return eligible_agents(user, location).exclude(
        pk__in=Interaction.objects.filter(ended_at__isnull=True).values("agent_id")
    )


@transaction.atomic
def transfer_service(user, location_id, *, entry_id, interaction_id, recipient_id):
    location = _location(user, location_id, roles=[Role.AGENT], lock=True)
    if interaction_id is None:
        raise ValidationError("Select an active intervention.")
    interaction = _owned_interaction(user, location, entry_id, interaction_id)
    try:
        # Match invitation writes: location, recipient, then organization policy.
        # Fail fast on a concurrent account update. A no-key lock leaves
        # cross-store claims free to reach the unique interaction index.
        recipient = (
            User.objects.select_for_update(no_key=True, nowait=True, of=("self",))
            .filter(
                pk=recipient_id,
                is_active=True,
                locationgrant__location=location,
                locationgrant__role=Role.AGENT,
            )
            .exclude(pk=user.pk)
            .first()
        )
        if recipient is None:
            raise QueueConflict(_("That agent is no longer available for transfer."))
        # Before A04, password-only sign-in can depend on several organizations.
        if not hasattr(recipient, "factor"):
            # Shared row locks prevent policy edits without serializing transfers
            # in separate stores in the same organization.
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT org.id
                    FROM accounts_organization AS org
                    WHERE org.id IN (
                        SELECT location.organization_id
                        FROM accounts_locationgrant AS assignment
                        JOIN accounts_location AS location ON location.id = assignment.location_id
                        WHERE assignment.user_id = %s
                    )
                    ORDER BY org.id
                    FOR SHARE OF org NOWAIT
                    """,
                    [recipient.pk],
                )
    except OperationalError as error:
        if getattr(error.__cause__, "sqlstate", None) != "55P03":
            raise
        raise QueueConflict(_("That agent is no longer available for transfer.")) from error
    if not transfer_recipients(user, location).filter(pk=recipient_id).exists():
        raise QueueConflict(_("That agent is no longer available for transfer."))
    at = max(timezone.now(), interaction.started_at)
    interaction.ended_at = at
    interaction.transferred = True
    interaction.save(update_fields=["ended_at", "transferred"])
    return _create_interaction(
        entry_id=entry_id, agent_id=recipient_id, started_at=at, origin=Interaction.Origin.TRANSFER
    )
