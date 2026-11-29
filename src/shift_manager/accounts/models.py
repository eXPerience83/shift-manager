"""Minimal user model before the first application migration."""

from django.contrib.auth.models import AbstractUser


class User(AbstractUser):
    """Authentication identity; organization membership and MFA are separate future work."""
