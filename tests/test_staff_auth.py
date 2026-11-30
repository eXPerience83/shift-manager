"""Exercise the actual password/factor/session boundary with synthetic accounts."""

import secrets
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pyotp
import pytest
from cryptography.fernet import Fernet
from django.contrib.auth import SESSION_KEY
from django.db import close_old_connections, connection, connections
from django.test import Client
from django.utils import timezone

from shift_manager.accounts.factors import enroll, verify_factor
from shift_manager.accounts.models import Factor, RecoveryCode, User
from shift_manager.accounts.sessions import IDLE_SECONDS, PENDING, VERIFIED, session_time


@pytest.fixture
def staff(settings):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    credential = secrets.token_urlsafe(24)
    user = User.objects.create_user(username="synthetic-staff", password=credential)
    seed, recovery = enroll(user)
    return user, credential, seed, recovery


def begin(client, staff):
    user, credential, _, _ = staff
    return client.post(
        "/sign-in/", {"username": user.username, "password": credential}, secure=True
    )


def factor(client, code, *, recovery=False):
    return client.post(
        "/sign-in/verify/", {"code": code, "recovery": "on" if recovery else ""}, secure=True
    )


@pytest.mark.django_db
def test_login_requires_both_factors_and_sets_secure_browser_session(staff):
    user, _, seed, recovery = staff
    assert Factor.objects.get(user=user).encrypted_seed != seed
    assert not RecoveryCode.objects.filter(digest__in=recovery).exists()
    client = Client()
    assert factor(client, recovery[0], recovery=True).url == "/sign-in/"
    assert begin(client, staff).url == "/sign-in/verify/"
    assert PENDING in client.session
    assert SESSION_KEY not in client.session
    assert b"You are signed in" not in client.get("/", secure=True).content

    response = factor(client, pyotp.TOTP(seed).now())
    assert response.url == "/"
    assert response.cookies["sessionid"]["secure"]
    assert response.cookies["sessionid"]["httponly"]
    assert not response.cookies["sessionid"]["max-age"]
    assert "no-store" in client.get("/", secure=True).headers["Cache-Control"]
    assert SESSION_KEY in client.session and VERIFIED in client.session
    assert PENDING not in client.session

    other = Client()
    begin(other, staff)
    assert factor(other, pyotp.TOTP(seed).now()).status_code == 200
    assert SESSION_KEY not in other.session
    assert client.get("/sign-out/", secure=True).status_code == 405
    assert client.post("/sign-out/", secure=True).url == "/"
    assert SESSION_KEY not in client.session


@pytest.mark.django_db
def test_recovery_is_one_time_and_factor_reset_revokes_existing_session(staff):
    user, _, _, recovery = staff
    client, other = Client(), Client()
    begin(client, staff)
    begin(other, staff)
    assert factor(client, recovery[0], recovery=True).url == "/"
    assert factor(other, recovery[0], recovery=True).status_code == 200
    assert SESSION_KEY not in other.session

    enroll(user)
    assert b"You are signed in" not in client.get("/", secure=True).content
    assert SESSION_KEY not in client.session
    assert factor(other, recovery[1], recovery=True).status_code == 200


@pytest.mark.django_db
def test_password_only_expiration_csrf_and_idle_limit(staff, monkeypatch):
    user, _, _, recovery = staff
    client = Client()
    client.force_login(user)
    assert b"You are signed in" not in client.get("/", secure=True).content
    assert SESSION_KEY not in client.session
    assert begin(Client(enforce_csrf_checks=True), staff).status_code == 403

    begin(client, staff)
    pending = client.session
    pending[PENDING] = {**pending[PENDING], "until": session_time() - 1}
    pending.save()
    assert factor(client, recovery[0], recovery=True).url == "/sign-in/"

    begin(client, staff)
    assert factor(client, recovery[0], recovery=True).url == "/"
    now = session_time()
    monkeypatch.setattr("shift_manager.accounts.sessions.session_time", lambda: now + IDLE_SECONDS)
    assert b"You are signed in" not in client.get("/", secure=True).content


@pytest.mark.django_db
def test_factor_attempt_limit_applies_to_recovery(staff, monkeypatch):
    user, _, _, recovery = staff
    now = timezone.now()
    monkeypatch.setattr("shift_manager.accounts.factors.timezone.now", lambda: now)
    for _ in range(5):
        assert verify_factor(user, "invalid", recovery=True) is None
    assert verify_factor(user, recovery[0], recovery=True) is None
    assert RecoveryCode.objects.count() == 8


@pytest.mark.django_db(transaction=True)
def test_postgresql_serializes_two_attempts_using_the_same_recovery_code(staff):
    assert connection.vendor == "postgresql"
    user, _, _, recovery = staff
    ready = Barrier(2, timeout=10)

    def verify():
        close_old_connections()
        try:
            ready.wait()
            return verify_factor(user, recovery[0], recovery=True)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(verify) for _ in range(2)]
        assert sum(result.result() is not None for result in results) == 1
