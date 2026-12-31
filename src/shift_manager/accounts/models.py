"""Authentication identities and explicit store grants."""

from unicodedata import category
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _

DEFAULT_AGENT_IDLE_MINUTES = 15
DEFAULT_AGENT_ABSOLUTE_MINUTES = 8 * 60
MAX_AGENT_IDLE_MINUTES = 8 * 60
MAX_AGENT_ABSOLUTE_MINUTES = 24 * 60
MAX_TRUSTED_DEVICE_DAYS = 30
DEFAULT_REPORT_MINUTES = 15
MAX_REPORT_MINUTES = 30


class User(AbstractUser):
    """Authentication identity, independent of operational permissions."""

    assignment_revision = models.PositiveBigIntegerField(default=0)
    # A missing or replaced factor must never silently undo a required login step.
    login_mfa_required = models.BooleanField(default=False)


class Palette(models.TextChoices):
    GREEN = "green", _("Green")
    BLUE = "blue", _("Blue")
    ORANGE = "orange", _("Orange")
    VIOLET = "violet", _("Violet")
    TEAL = "teal", _("Teal")
    GRAPHITE = "graphite", _("Graphite")


def validate_display_name(value):
    if (
        not isinstance(value, str)
        or len(value) > 80
        or any(category(char).startswith("C") for char in value)
    ):
        raise ValidationError(_("Use visible text without control characters."))


class InstanceIdentity(models.Model):
    """The one public display name, independent of organization identifiers."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    display_name = models.CharField(max_length=80, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(pk=1), name="one_instance_identity")
        ]

    def __str__(self):
        return self.display_name or "Shift Manager"


class Organization(models.Model):
    class ReportMode(models.IntegerChoices):
        NONE = 1, _("No additional verification")
        FILES = 2, _("Downloads and exports")
        ALL = 3, _("Reports, history and exports")

    name = models.CharField(max_length=120, unique=True)
    display_name = models.CharField(max_length=80, blank=True)
    hidden_visit_fields = models.JSONField(default=list, blank=True)
    visit_retention_months = models.PositiveSmallIntegerField(null=True, blank=True)
    agent_mfa_required = models.BooleanField(default=True)
    agent_mfa_revision = models.PositiveBigIntegerField(default=0)
    report_mode = models.PositiveSmallIntegerField(
        choices=ReportMode.choices, default=ReportMode.ALL
    )
    report_minutes = models.PositiveSmallIntegerField(default=DEFAULT_REPORT_MINUTES)
    report_revision = models.PositiveBigIntegerField(default=0)
    agent_idle_minutes = models.PositiveSmallIntegerField(default=DEFAULT_AGENT_IDLE_MINUTES)
    agent_absolute_minutes = models.PositiveSmallIntegerField(
        default=DEFAULT_AGENT_ABSOLUTE_MINUTES
    )
    agent_trusted_device_days = models.PositiveSmallIntegerField(default=0)
    appearance_palette = models.CharField(
        max_length=8, choices=Palette.choices, default=Palette.GREEN
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(report_mode__in=[1, 2, 3]),
                name="organization_report_mode",
            ),
            models.CheckConstraint(
                condition=models.Q(report_minutes__gte=1, report_minutes__lte=MAX_REPORT_MINUTES),
                name="organization_report_duration",
            ),
            models.CheckConstraint(
                condition=models.Q(agent_trusted_device_days__lte=MAX_TRUSTED_DEVICE_DAYS),
                name="organization_trusted_device_days",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    agent_idle_minutes__gte=1,
                    agent_idle_minutes__lte=MAX_AGENT_IDLE_MINUTES,
                    agent_absolute_minutes__lte=MAX_AGENT_ABSOLUTE_MINUTES,
                    agent_absolute_minutes__gte=models.F("agent_idle_minutes"),
                ),
                name="organization_agent_session_limits",
            ),
            models.CheckConstraint(
                condition=models.Q(visit_retention_months__isnull=True)
                | models.Q(visit_retention_months__gt=0),
                name="organization_visit_retention_positive",
            ),
        ]

    def __str__(self):
        return self.name


class ReportProof(models.Model):
    """Short-lived server evidence. No session key, secret or code is stored."""

    user = models.ForeignKey(User, on_delete=models.CASCADE)
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE)
    session_digest = models.CharField(max_length=64)
    scope_digest = models.CharField(max_length=64)
    issued_at = models.DateTimeField()
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "organization", "session_digest"],
                name="one_report_proof_per_session",
            )
        ]

    def __str__(self):
        return f"Report proof for user {self.user_id} in organization {self.organization_id}"


class ReportPolicyEvent(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    previous_mode = models.PositiveSmallIntegerField()
    previous_minutes = models.PositiveSmallIntegerField()
    mode = models.PositiveSmallIntegerField()
    minutes = models.PositiveSmallIntegerField()
    revision = models.PositiveBigIntegerField()
    at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Report policy event for organization {self.organization_id}"


class AgentMFAPolicyEvent(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    required = models.BooleanField()
    at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Agent MFA policy event for organization {self.organization_id}"


class AgentLoginPolicyEvent(models.Model):
    """Explicit, verified return to ordinary login for a single enrolled agent."""

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    subject = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    assignment_revision = models.PositiveBigIntegerField()
    at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Login policy change for user {self.subject_id}"


class AgentSessionPolicyEvent(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    idle_minutes = models.PositiveSmallIntegerField()
    absolute_minutes = models.PositiveSmallIntegerField()
    trusted_device_days = models.PositiveSmallIntegerField(default=0)
    at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Agent session policy event for organization {self.organization_id}"


def validate_timezone(value):
    try:
        ZoneInfo(value)
    except (ValueError, ZoneInfoNotFoundError) as error:
        raise ValidationError(_("Enter a valid IANA time zone.")) from error


class Territory(models.Model):
    """One optional grouping level within an organization."""

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    name = models.CharField(max_length=80, validators=[validate_display_name])
    revision = models.PositiveBigIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organization", "name"], name="unique_territory_name"),
            models.UniqueConstraint(fields=["organization", "id"], name="territory_org_identity"),
        ]

    def __str__(self):
        return self.name


class Location(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    name = models.CharField(max_length=120)
    timezone_name = models.CharField(max_length=128, default="UTC", validators=[validate_timezone])
    # The migration supplies a composite database FK including organization_id.
    territory = models.ForeignKey(
        Territory, on_delete=models.PROTECT, null=True, blank=True, db_constraint=False
    )
    territory_revision = models.PositiveBigIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organization", "name"], name="unique_location_name"),
        ]

    def __str__(self):
        return self.name


class TerritoryGrant(models.Model):
    """Coordination only. Never include these records in operational store grants."""

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    territory = models.ForeignKey(Territory, on_delete=models.PROTECT, db_constraint=False)
    user = models.ForeignKey(User, on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "territory"], name="unique_territory_grant"),
        ]

    def __str__(self):
        return f"Territory {self.territory_id} grant for user {self.user_id}"


class TerritoryEvent(models.Model):
    class Action(models.TextChoices):
        CREATE = "create", "Create"
        RENAME = "rename", "Rename"
        MOVE = "move", "Move"
        GRANT = "grant", "Grant"
        REVOKE = "revoke", "Revoke"

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    actor = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    subject = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+", null=True)
    location = models.ForeignKey(Location, on_delete=models.PROTECT, null=True)
    previous = models.ForeignKey(Territory, on_delete=models.PROTECT, related_name="+", null=True)
    territory = models.ForeignKey(Territory, on_delete=models.PROTECT, related_name="+", null=True)
    action = models.CharField(max_length=6, choices=Action.choices)
    at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Territory event {self.action} in organization {self.organization_id}"


class LocationGrant(models.Model):
    class Role(models.TextChoices):
        COORDINATOR = "coordinator", _("Coordinator")
        LOCATION_ADMIN = "location_admin", _("Location administrator")
        AGENT = "agent", "Agent"

    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="grants")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    role = models.CharField(max_length=16, choices=Role.choices)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "location", "role"], name="unique_location_role"
            ),
            models.UniqueConstraint(
                fields=["user"],
                condition=models.Q(role="agent"),
                name="one_commercial_store_per_user",
            ),
            models.CheckConstraint(
                condition=models.Q(role__in=["coordinator", "location_admin", "agent"]),
                name="valid_location_role",
            ),
        ]

    def __str__(self):
        return f"{self.role} grant for user {self.user_id} at location {self.location_id}"


class StaffInvitation(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    store = models.ForeignKey(Location, on_delete=models.PROTECT)
    issuer = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    token_digest = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField(db_index=True)
    used_at = models.DateTimeField(null=True)
    recovery_reissue = models.BooleanField(default=False)

    def __str__(self):
        return f"Staff invitation {self.pk}"


class Factor(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    encrypted_seed = models.CharField(max_length=256)
    generation = models.UUIDField(editable=False)
    last_step = models.BigIntegerField(default=-1)
    limit_window = models.PositiveBigIntegerField(default=0)
    attempts = models.PositiveSmallIntegerField(default=0)
    enrolled_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Factor for user {self.user_id}"


class TrustedDevice(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    token_digest = models.CharField(max_length=64, unique=True)
    binding = models.CharField(max_length=64)
    factor_generation = models.UUIDField()
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)

    def __str__(self):
        return f"Trusted device {self.pk}"


class RecoveryCode(models.Model):
    factor = models.ForeignKey(Factor, on_delete=models.CASCADE)
    digest = models.CharField(max_length=64, unique=True)

    def __str__(self):
        return f"Recovery code {self.pk}"


class LoginWindow(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    minute = models.PositiveBigIntegerField(default=0, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)

    def __str__(self):
        return "Sign-in rate limit"


class RecoveryCheckpoint(models.Model):
    """Receipt for the operator-approved cutover of an isolated database."""

    recovery_id = models.CharField(max_length=32)
    reference_digest = models.CharField(max_length=64)
    completed_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return "Protected database recovery checkpoint"


class FactorEvent(models.Model):
    user = models.ForeignKey(User, on_delete=models.PROTECT)
    action = models.CharField(
        max_length=8,
        choices=[
            ("enrolled", "Enrolled"),
            ("reset", "Reset"),
            ("reports", "Reports only"),
            ("promoted", "Login required"),
        ],
    )
    at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Factor {self.action} for user {self.user_id}"


class LocationGrantEvent(models.Model):
    class Action(models.TextChoices):
        CREATED = "created", "Agent created"
        ASSIGNED = "assigned", "Role assigned"
        REVOKED = "revoked", "Role revoked"

    location = models.ForeignKey(Location, on_delete=models.PROTECT)
    actor = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    subject = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    role = models.CharField(
        max_length=16, choices=LocationGrant.Role.choices, default=LocationGrant.Role.AGENT
    )
    action = models.CharField(max_length=8, choices=Action.choices)
    at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.role} grant {self.action} at location {self.location_id}"


class VisitExportRestriction(models.Model):
    """An organization-wide, store-wide or user-specific export veto."""

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    location = models.ForeignKey(Location, null=True, blank=True, on_delete=models.PROTECT)
    user = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    imposed_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    imposed_at = models.DateTimeField(auto_now_add=True)
    lifted_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    lifted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(location__isnull=True) | models.Q(user__isnull=True),
                name="one_scope_per_visit_export_restriction",
            )
        ]
        indexes = [models.Index(fields=["organization", "lifted_at"])]

    def __str__(self):
        return f"Visit export restriction #{self.pk}"

    @classmethod
    def denies(cls, organization_id, location_id, user_id):
        return cls.objects.filter(
            models.Q(location__isnull=True, user__isnull=True)
            | models.Q(location_id=location_id)
            | models.Q(user_id=user_id),
            organization_id=organization_id,
            lifted_at__isnull=True,
        ).exists()
