"""Verify the private terminal staff provisioning command."""

import secrets
from io import StringIO
from types import SimpleNamespace

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from shift_manager.accounts.management.commands import create_staff
from shift_manager.accounts.models import Factor, LocationGrant, User


@pytest.fixture
def private_terminal(monkeypatch):
    terminal = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(
        create_staff, "sys", SimpleNamespace(stdin=terminal, stdout=terminal)
    )

    def passwords(*values):
        supplied = iter(values)
        monkeypatch.setattr(create_staff, "getpass", lambda _prompt: next(supplied))

    return passwords


@pytest.mark.django_db
def test_create_staff_accepts_valid_password_without_granting_roles(private_terminal):
    credential = secrets.token_urlsafe(24)
    private_terminal(credential, credential)
    output = StringIO()
    call_command("create_staff", "synthetic-operator", stdout=output)
    user = User.objects.get(username="synthetic-operator")
    assert user.is_active
    assert not user.is_staff and not user.is_superuser
    assert user.password != credential and user.check_password(credential)
    assert not Factor.objects.filter(user=user).exists()
    assert not LocationGrant.objects.filter(user=user).exists()
    assert credential not in output.getvalue()


@pytest.mark.django_db
def test_create_staff_rejects_invalid_and_mismatched_passwords(private_terminal):
    weak = "1" * 4
    private_terminal(weak, weak)
    with pytest.raises(CommandError):
        call_command("create_staff", "synthetic-operator", stdout=StringIO())
    private_terminal(secrets.token_urlsafe(24), secrets.token_urlsafe(24))
    with pytest.raises(CommandError, match="Passwords differ"):
        call_command("create_staff", "synthetic-operator", stdout=StringIO())
    assert not User.objects.filter(username="synthetic-operator").exists()


@pytest.mark.django_db
def test_create_staff_does_not_replace_existing_identity(private_terminal):
    original = secrets.token_urlsafe(24)
    user = User.objects.create_user(username="synthetic-operator", password=original)
    replacement = secrets.token_urlsafe(24)
    private_terminal(replacement, replacement)
    with pytest.raises(CommandError):
        call_command("create_staff", user.username, stdout=StringIO())
    user.refresh_from_db()
    assert user.check_password(original)
    assert User.objects.filter(username=user.username).count() == 1
