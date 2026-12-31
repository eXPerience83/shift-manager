"""A visit enters the queue once and may have successive service interactions."""

from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models
from django.db.models.functions import Length
from django.db.models.lookups import LessThanOrEqual
from django.utils import timezone
from django.utils.translation import gettext, gettext_noop
from django.utils.translation import gettext_lazy as _

from shift_manager.accounts.models import Location, LocationGrant, Organization

BUILT_IN_CATEGORY_NAMES = {
    "general": gettext_noop("General enquiry"),
    "collection": gettext_noop("Collection"),
}


class ServiceCategory(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    name = models.CharField(max_length=120, verbose_name=_("Name"))
    active = models.BooleanField(default=True, verbose_name=_("Active"))
    legacy_code = models.CharField(max_length=16, blank=True, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organization", "name"], name="unique_category_name"),
            models.UniqueConstraint(
                fields=["organization", "legacy_code"],
                condition=~models.Q(legacy_code=""),
                name="unique_legacy_category_code",
            ),
        ]

    def __str__(self):
        return self.name

    def display_label(self, label):
        if label == BUILT_IN_CATEGORY_NAMES.get(self.legacy_code):
            return gettext(label)
        return label

    def display_name(self):
        return self.display_label(self.name)

    def option_value(self):
        return self.legacy_code or self.pk


class Carrier(models.Model):
    """Optional telephone providers configured independently of service reasons."""

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    name = models.CharField(max_length=120, verbose_name=_("Name"))
    active = models.BooleanField(default=True, verbose_name=_("Active"))

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organization", "name"], name="unique_carrier_name"),
        ]

    def __str__(self):
        return self.name


class QueueEntry(models.Model):
    class InactiveReason(models.TextChoices):
        ABSENT = "absent", _("Absent")
        CANCELLED = "cancelled", _("Cancelled")
        EXPIRED = "expired", _("Expired")

    location = models.ForeignKey(Location, on_delete=models.PROTECT)
    number = models.PositiveBigIntegerField()
    service_category = models.ForeignKey(ServiceCategory, on_delete=models.PROTECT, null=True)
    category_label = models.CharField(max_length=120, blank=True, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    # Legacy rows have no operation. Keep the original request even if completion changes the reason.
    creation_id = models.UUIDField(unique=True, null=True, editable=False)
    creation_request = models.CharField(max_length=29, blank=True, default="", editable=False)
    arrived_at = models.DateTimeField(default=timezone.now, editable=False)
    inactive_reason = models.CharField(max_length=9, choices=InactiveReason.choices, blank=True)
    rejoined_at = models.DateTimeField(null=True, editable=False)
    # Tickets created before recovery was introduced keep their ticket number as position.
    queue_order = models.PositiveBigIntegerField(null=True, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["location", "number"], name="unique_queue_number"),
            models.CheckConstraint(
                condition=models.Q(inactive_reason__in=["", "absent", "cancelled", "expired"]),
                name="valid_queue_inactive_reason",
            ),
        ]

    def __str__(self):
        return f"Location {self.location_id}, ticket {self.number}"

    def get_category_display(self):
        if self.service_category_id:
            return self.service_category.display_label(self.category_label)
        return ""


class QueueEvent(models.Model):
    class Action(models.TextChoices):
        ABSENT = "absent", _("Mark absent")
        CANCEL = "cancel", _("Cancel ticket")
        RESTORE = "restore", _("Restore ticket")

    entry = models.ForeignKey(QueueEntry, on_delete=models.PROTECT, related_name="events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    action = models.CharField(max_length=7, choices=Action.choices)
    at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(action__in=["absent", "cancel", "restore"]),
                name="valid_queue_event_action",
            ),
        ]

    def __str__(self):
        return f"Ticket {self.entry_id}, {self.action}"


class Interaction(models.Model):
    class Origin(models.TextChoices):
        FIFO = "fifo", _("FIFO call")
        MANUAL_FIRST = "manual_first", _("Manual call of first waiting ticket")
        MANUAL_LATER = "manual_later", _("Manual call of a later ticket")
        WALK_IN_EMPTY = "walk_in_empty", _("Walk-in with an empty queue")
        WALK_IN_WAITING = "walk_in_waiting", _("Walk-in with tickets waiting")
        TRANSFER = "transfer", _("Transfer")

    entry = models.ForeignKey(QueueEntry, on_delete=models.PROTECT, related_name="interactions")
    agent = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    started_at = models.DateTimeField(default=timezone.now, editable=False)
    ended_at = models.DateTimeField(null=True, editable=False)
    transferred = models.BooleanField(default=False, editable=False)
    out_of_order = models.BooleanField(default=False)
    origin = models.CharField(max_length=15, choices=Origin.choices, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(ended_at__isnull=True)
                | models.Q(ended_at__gte=models.F("started_at")),
                name="interaction_end_after_start",
            ),
            models.CheckConstraint(
                condition=models.Q(transferred=False) | models.Q(ended_at__isnull=False),
                name="transferred_interaction_has_ended",
            ),
            models.UniqueConstraint(
                fields=["entry"],
                condition=models.Q(ended_at__isnull=True),
                name="one_active_interaction_per_entry",
            ),
            models.UniqueConstraint(
                fields=["agent"],
                condition=models.Q(ended_at__isnull=True),
                name="one_active_interaction_per_agent",
            ),
        ]

    def __str__(self):
        return f"Service interaction for entry {self.entry_id}"


validate_carrier_snapshot = RegexValidator(r"\A(?:unknown|other|name:.{1,120})\Z")
CARRIER_OPTIONS = (("unknown", _("Unknown carrier")), ("other", _("Other carrier")))

VISIT_PERSONAL_FIELDS = (
    "customer_type",
    "customer_name",
    "document_type",
    "document_number",
    "phone",
    "carrier",
    "email",
    "notes",
    "follow_up",
    "next_contact",
)

VISIT_NOTES_MAX_LENGTH = 500


class VisitDetails(models.Model):
    """Optional data that can be removed without deleting a visit or its interventions."""

    class CustomerType(models.TextChoices):
        RESIDENTIAL = "residential", _("Residential")
        BUSINESS = "business", _("Business")

    class DocumentType(models.TextChoices):
        DNI = "dni", _("Spanish DNI")
        NIE = "nie", "NIE"
        CIF = "cif", _("Spanish company NIF/CIF")
        PASSPORT = "passport", _("Passport")
        FOREIGN_ID = "foreign_id", _("Foreign national identity document")
        OTHER = "other", _("Other identity document")

    class Privacy(models.IntegerChoices):
        ORDINARY = 0, "Ordinary"
        RESTRICTED = 1, "Restricted"
        BLOCKED = 2, "Blocked"

    entry = models.OneToOneField(QueueEntry, on_delete=models.CASCADE, related_name="details")
    privacy = models.PositiveSmallIntegerField(choices=Privacy.choices, default=Privacy.ORDINARY)
    customer_type = models.CharField(max_length=11, choices=CustomerType.choices, blank=True)
    customer_name = models.CharField(max_length=160, blank=True)
    document_type = models.CharField(max_length=10, choices=DocumentType.choices, blank=True)
    document_number = models.CharField(max_length=40, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    # Store a label snapshot, not a live reference that changes on catalog edits.
    carrier = models.CharField(
        max_length=125,
        blank=True,
        validators=[validate_carrier_snapshot],
    )
    email = models.EmailField(blank=True)
    notes = models.TextField(max_length=VISIT_NOTES_MAX_LENGTH, blank=True)
    follow_up = models.BooleanField(default=False)
    # A recovered task without proof needs a deliberate assignment, even after correction.
    follow_up_unverified = models.BooleanField(default=False, editable=False)
    follow_up_grant = models.ForeignKey(
        LocationGrant, on_delete=models.SET_NULL, null=True, editable=False, related_name="+"
    )
    next_contact = models.DateField(null=True, blank=True)

    class Meta:
        db_table = "queue_visit_details"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(privacy__in=[0, 1, 2]), name="valid_visit_detail_privacy"
            ),
            models.CheckConstraint(
                condition=~models.Q(document_type="cif") | models.Q(customer_type="business"),
                name="visit_cif_only_for_business",
            ),
            models.CheckConstraint(
                condition=LessThanOrEqual(Length("notes"), VISIT_NOTES_MAX_LENGTH),
                name="visit_notes_max_500",
            ),
        ]

    def __str__(self):
        return f"Details for ticket {self.entry_id}"

    def carrier_label(self):
        return dict(CARRIER_OPTIONS).get(self.carrier, self.carrier.removeprefix("name:"))


class FollowUpEvent(models.Model):
    class Action(models.TextChoices):
        ASSIGNED = "assigned", "Assigned"
        WITHDRAWN = "withdrawn", "Withdrawn"
        RESOLVED = "resolved", "Resolved"

    entry = models.ForeignKey(QueueEntry, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    subject = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    action = models.CharField(max_length=9, choices=Action.choices)
    at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Follow-up {self.action} for entry {self.entry_id}"


class StandaloneTask(models.Model):
    """Store-local work with its own lifetime and no queue or intervention identity."""

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        RESOLVED = "resolved", "Resolved"
        EXPIRED = "expired", "Expired"
        ERASED = "erased", "Erased"

    location = models.ForeignKey(Location, on_delete=models.PROTECT)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(editable=False)
    created_on = models.DateField(editable=False)
    origin_zone = models.CharField(max_length=128, editable=False)
    assignee = models.ForeignKey(
        LocationGrant, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.OPEN)
    revision = models.PositiveBigIntegerField(default=0)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status="open")
                | models.Q(status__in=["resolved", "expired", "erased"], assignee__isnull=True),
                name="standalone_task_valid_state",
            ),
        ]
        indexes = [models.Index(fields=["location", "created_on"], name="task_store_created")]

    def __str__(self):
        return f"Standalone task {self.pk}"


class StandaloneTaskDetails(models.Model):
    """Removable personal data, kept separate from the operational record."""

    task = models.OneToOneField(StandaloneTask, on_delete=models.PROTECT, related_name="details")
    privacy = models.PositiveSmallIntegerField(
        choices=VisitDetails.Privacy.choices, default=VisitDetails.Privacy.ORDINARY
    )
    customer_type = models.CharField(
        max_length=11, choices=VisitDetails.CustomerType.choices, blank=True
    )
    customer_name = models.CharField(max_length=160, blank=True)
    document_type = models.CharField(
        max_length=10, choices=VisitDetails.DocumentType.choices, blank=True
    )
    document_number = models.CharField(max_length=40, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    notes = models.TextField(max_length=VISIT_NOTES_MAX_LENGTH, blank=True)
    next_contact = models.DateField(null=True, blank=True)
    contact_time = models.TimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(privacy__in=[0, 1, 2]), name="valid_task_detail_privacy"
            ),
            models.CheckConstraint(
                condition=~models.Q(document_type="cif") | models.Q(customer_type="business"),
                name="task_cif_only_for_business",
            ),
            models.CheckConstraint(
                condition=LessThanOrEqual(Length("notes"), VISIT_NOTES_MAX_LENGTH),
                name="task_notes_max_500",
            ),
            models.CheckConstraint(
                condition=models.Q(contact_time__isnull=True)
                | models.Q(next_contact__isnull=False),
                name="task_time_requires_date",
            ),
        ]

    def __str__(self):
        return f"Details for task {self.task_id}"


class StandaloneTaskEvent(models.Model):
    class Action(models.TextChoices):
        CREATED = "created", "Created"
        ASSIGNED = "assigned", "Assigned"
        WITHDRAWN = "withdrawn", "Withdrawn"
        SCHEDULED = "scheduled", "Scheduled"
        RESOLVED = "resolved", "Resolved"
        EXPIRED = "expired", "Expired"
        ERASED = "erased", "Erased"

    task = models.ForeignKey(StandaloneTask, on_delete=models.PROTECT)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name="+"
    )
    subject = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name="+"
    )
    action = models.CharField(max_length=9, choices=Action.choices)
    at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Task {self.task_id} event {self.action}"


class VisitPrivacyAudit(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True)
    action = models.CharField(max_length=16)
    months = models.PositiveSmallIntegerField(null=True)
    cutoff = models.DateTimeField(null=True)
    count = models.PositiveBigIntegerField(default=0)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True)

    def __str__(self):
        return f"Visit privacy audit {self.pk}"


class VisitPrivacyCheckpoint(models.Model):
    """The last journal revision applied to this database."""

    journal_id = models.CharField(max_length=32)
    revision = models.PositiveBigIntegerField(default=0)

    def __str__(self):
        return "Visit privacy restore checkpoint"
