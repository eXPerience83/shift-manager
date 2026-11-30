"""Authentication identities and explicit store grants."""

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    """Authentication identity, independent of operational permissions."""


class Organization(models.Model):
    name = models.CharField(max_length=120, unique=True)

    def __str__(self):
        return self.name


class Location(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    name = models.CharField(max_length=120)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organization", "name"], name="unique_location_name"),
        ]

    def __str__(self):
        return self.name


class LocationGrant(models.Model):
    class Role(models.TextChoices):
        COORDINATOR = "coordinator", "Coordinator"
        LOCATION_ADMIN = "location_admin", "Location administrator"
        AGENT = "agent", "Agent"

    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="grants")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    role = models.CharField(max_length=16, choices=Role.choices)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "location", "role"], name="unique_location_role"
            ),
            models.CheckConstraint(
                condition=models.Q(role__in=["coordinator", "location_admin", "agent"]),
                name="valid_location_role",
            ),
        ]

    def __str__(self):
        return f"{self.role} grant for user {self.user_id} at location {self.location_id}"
