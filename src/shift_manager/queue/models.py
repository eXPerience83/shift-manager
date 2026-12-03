"""A visit enters the queue once and may have one service interaction in the pilot."""

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from shift_manager.accounts.models import Location


class QueueEntry(models.Model):
    class Category(models.TextChoices):
        GENERAL = "general", _("General enquiry")
        COLLECTION = "collection", _("Collection")

    location = models.ForeignKey(Location, on_delete=models.PROTECT)
    number = models.PositiveBigIntegerField()
    category = models.CharField(max_length=16, choices=Category.choices, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    arrived_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["location", "number"], name="unique_queue_number"),
            models.CheckConstraint(
                condition=models.Q(category__in=["", "general", "collection"]),
                name="valid_queue_category",
            ),
        ]

    def __str__(self):
        return f"Location {self.location_id}, ticket {self.number}"


class Interaction(models.Model):
    entry = models.OneToOneField(QueueEntry, on_delete=models.PROTECT)
    agent = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    started_at = models.DateTimeField(default=timezone.now, editable=False)
    completed_at = models.DateTimeField(null=True, editable=False)
    out_of_order = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(completed_at__isnull=True)
                | models.Q(completed_at__gte=models.F("started_at")),
                name="interaction_completion_after_start",
            ),
        ]

    def __str__(self):
        return f"Service interaction for entry {self.entry_id}"
