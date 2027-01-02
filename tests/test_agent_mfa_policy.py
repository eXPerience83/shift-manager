"""Exercise the organization MFA policy through the actual sign-in boundary."""

import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import StringIO
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

import pyotp
import pytest
from cryptography.fernet import Fernet
from django.contrib.auth import SESSION_KEY
from django.core.exceptions import PermissionDenied
from django.core.management import CommandError, call_command
from django.db import DatabaseError, connections
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from shift_manager.accounts import sessions
from shift_manager.accounts.factors import enroll, enroll_report_factor
from shift_manager.accounts.management.commands import enroll_factor
from shift_manager.accounts.models import (
    AgentLoginPolicyEvent,
    AgentMFAPolicyEvent,
    AgentSessionPolicyEvent,
    Factor,
    FactorEvent,
    Location,
    LocationGrant,
    Organization,
    RecoveryCode,
    ReportPolicyEvent,
    ReportProof,
    TrustedDevice,
    User,
)
from shift_manager.accounts.recovery import (
    RecoveryError,
    _identity,
    _reconcile_report_policy,
    _reconcile_users,
    fingerprint,
)
from shift_manager.accounts.sessions import VERIFIED, session_limits, session_time
from shift_manager.accounts.trusted_devices import DEVICE_COOKIE
from shift_manager.queue.report_access import (
    ReportVerificationRequired,
    issue_report_proof,
    report_scope,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def agent(settings):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    credential = secrets.token_urlsafe(24)
    user = User.objects.create_user(username="synthetic-commercial", password=credential)
    organization = Organization.objects.create(name="Fictional Stores")
    store = Location.objects.create(organization=organization, name="Central")
    LocationGrant.objects.create(user=user, location=store, role=LocationGrant.Role.AGENT)
    return user, credential, store


def sign_in(client, user, credential):
    return client.post(
        reverse("sign-in"), {"username": user.username, "password": credential}, secure=True
    )


def verified_client(user, *, age=0):
    enroll(user)
    user.refresh_from_db()
    client = Client()
    client.force_login(user)
    session = client.session
    now = session_time()
    session[VERIFIED] = {
        "start": now - age,
        "seen": now,
        "generation": str(user.factor.generation),
    }
    session.save()
    return client


def test_only_platform_admin_with_recent_factor_can_change_policy(agent):
    user, _, store = agent
    organization = store.organization
    url = reverse("agent-mfa-policy", args=[organization.pk])
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    old = verified_client(root, age=301)
    assert old.get(url, secure=True).status_code == 200
    assert old.post(url, {"agent_mfa_required": "False"}, secure=True).status_code == 403
    agent_client = verified_client(user)
    for role in LocationGrant.Role:
        LocationGrant.objects.get_or_create(user=user, location=store, role=role)
        assert agent_client.get(url, secure=True).status_code == 404
        assert (
            agent_client.post(url, {"agent_mfa_required": "False"}, secure=True).status_code == 404
        )

    operator = verified_client(root)
    assert operator.post(url, {}, secure=True).status_code == 400
    assert operator.post(url, {"agent_mfa_required": "False"}, secure=True).status_code == 302
    assert operator.post(url, {"agent_mfa_required": "False"}, secure=True).status_code == 302
    organization.refresh_from_db()
    assert not organization.agent_mfa_required
    assert organization.agent_mfa_revision == 1
    event = AgentMFAPolicyEvent.objects.get(organization=organization)
    assert event.actor == root
    assert not event.required


def test_password_only_agent_session_is_revoked_across_policy_changes(agent):
    user, credential, store = agent
    organization = store.organization
    policy_url = reverse("agent-mfa-policy", args=[organization.pk])
    queue_url = reverse("location-queue", args=[store.pk])
    client = Client()
    assert sign_in(client, user, credential).url == reverse("factor")
    assert SESSION_KEY not in client.session
    root = verified_client(User.objects.create_user(username="synthetic-root", is_superuser=True))
    assert root.post(policy_url, {"agent_mfa_required": "False"}, secure=True).status_code == 302
    assert sign_in(client, user, credential).url == reverse("home")
    assert client.get(queue_url, secure=True).status_code == 200
    assert client.get(policy_url, secure=True).status_code == 404

    for value in ("True", "False"):
        assert root.post(policy_url, {"agent_mfa_required": value}, secure=True).status_code == 302
    assert client.get(queue_url, secure=True).status_code == 302
    assert SESSION_KEY not in client.session


@pytest.mark.parametrize(
    "role", [LocationGrant.Role.COORDINATOR, LocationGrant.Role.LOCATION_ADMIN]
)
def test_administrative_grant_prevents_password_only_session(agent, role):
    user, credential, store = agent
    Organization.objects.filter(pk=store.organization_id).update(agent_mfa_required=False)
    client = Client()
    assert sign_in(client, user, credential).url == reverse("home")
    LocationGrant.objects.create(user=user, location=store, role=role)
    assert client.get(reverse("location-queue", args=[store.pk]), secure=True).status_code == 302
    assert SESSION_KEY not in client.session
    assert sign_in(client, user, credential).url == reverse("factor")


def test_required_organization_and_enrollment_each_preserve_factor_challenge(agent):
    user, credential, store = agent
    client = Client()
    assert sign_in(client, user, credential).url == reverse("factor")
    Organization.objects.filter(pk=store.organization_id).update(agent_mfa_required=False)
    assert sign_in(client, user, credential).url == reverse("home")

    enroll(user)
    assert client.get(reverse("location-queue", args=[store.pk]), secure=True).status_code == 302
    assert sign_in(client, user, credential).url == reverse("factor")
    assert SESSION_KEY not in client.session


@pytest.mark.django_db(transaction=True)
def test_password_only_request_does_not_inherit_grants_added_after_session_check(
    agent, monkeypatch
):
    user, credential, store = agent
    Organization.objects.filter(pk=store.organization_id).update(agent_mfa_required=False)
    client = Client()
    assert sign_in(client, user, credential).url == reverse("home")

    check = sessions.session_factor_is_valid

    def change_grants(session_user, marker):
        # The session middleware races once. Delivery checks see the new state.
        monkeypatch.setattr(sessions, "session_factor_is_valid", check)
        valid = check(session_user, marker)
        LocationGrant.objects.create(user=user, location=store, role=LocationGrant.Role.COORDINATOR)
        return valid

    monkeypatch.setattr(sessions, "session_factor_is_valid", change_grants)
    report = client.get(reverse("daily-report", args=[store.pk]), secure=True)
    # A new privileged grant invalidates the previously valid login proof.
    assert report.status_code == 403
    assert b"Completed visits" not in report.content

    monkeypatch.setattr(sessions, "session_factor_is_valid", check)
    assert client.get(reverse("daily-report", args=[store.pk]), secure=True).status_code == 302


def test_only_recent_mfa_platform_admin_can_save_session_policy(agent):
    user, _, store = agent
    organization = store.organization
    url = reverse("agent-session-policy", args=[organization.pk])
    data = {
        "agent_idle_minutes": 30,
        "agent_absolute_minutes": 12 * 60,
        "agent_trusted_device_days": 0,
    }
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    old = verified_client(root, age=301)
    assert old.post(url, data, secure=True).status_code == 403
    assert verified_client(user).post(url, data, secure=True).status_code == 404

    operator = verified_client(root)
    assert (
        operator.post(url, {**data, "agent_absolute_minutes": 15}, secure=True).status_code == 400
    )
    assert operator.post(url, {**data, "agent_idle_minutes": 0}, secure=True).status_code == 400
    assert operator.post(url, data, secure=True).status_code == 302
    assert operator.post(url, data, secure=True).status_code == 302
    organization.refresh_from_db()
    assert organization.agent_idle_minutes == 30
    assert organization.agent_absolute_minutes == 12 * 60
    assert AgentSessionPolicyEvent.objects.get(organization=organization).actor == root


@pytest.mark.parametrize("second_factor", [False, True])
def test_new_duration_applies_to_running_agent_session(agent, second_factor):
    user, credential, store = agent
    organization = store.organization
    if second_factor:
        client = verified_client(user)
    else:
        Organization.objects.filter(pk=organization.pk).update(agent_mfa_required=False)
        client = Client()
        assert sign_in(client, user, credential).url == reverse("home")

    session = client.session
    marker = session[VERIFIED]
    session[VERIFIED] = {**marker, "start": session_time() - 3 * 60}
    session.save()
    queue = reverse("location-queue", args=[store.pk])
    assert client.get(queue, secure=True).status_code == 200
    Organization.objects.filter(pk=organization.pk).update(
        agent_idle_minutes=1, agent_absolute_minutes=2
    )
    assert client.get(queue, secure=True).status_code == 302
    assert SESSION_KEY not in client.session


def test_commercial_limits_and_fixed_administrative_defaults(agent):
    user, _, store = agent
    Organization.objects.filter(pk=store.organization_id).update(
        agent_idle_minutes=10, agent_absolute_minutes=600
    )
    other = Location.objects.create(
        organization=Organization.objects.create(
            name="Fictional Stores B", agent_idle_minutes=10, agent_absolute_minutes=600
        ),
        name="North",
    )
    assert session_limits(user) == (10 * 60, 600 * 60)
    LocationGrant.objects.create(user=user, location=other, role=LocationGrant.Role.COORDINATOR)
    assert session_limits(user) == (15 * 60, 480 * 60)


@pytest.fixture
def device_agent(agent):
    user, credential, store = agent
    Organization.objects.filter(pk=store.organization_id).update(agent_trusted_device_days=30)
    seed, recovery = enroll(user)
    user.refresh_from_db()
    return user, credential, store, seed, recovery


def verify_totp(client, seed, *, remember=False):
    now = timezone.now()
    data = {"code": pyotp.TOTP(seed).at(now)}
    if remember:
        data["remember_device"] = "on"
    with patch("shift_manager.accounts.factors.timezone.now", return_value=now):
        return client.post(reverse("factor"), data, secure=True)


def test_device_opt_in_rotates_token_without_extending_expiry_and_supports_revocation(device_agent):
    user, credential, _, seed, _ = device_agent
    client = Client()
    assert sign_in(client, user, credential).url == reverse("factor")
    response = verify_totp(client, seed, remember=True)
    assert response.url == reverse("home")
    cookie = response.cookies[DEVICE_COOKIE]
    assert cookie["secure"] and cookie["httponly"] and cookie["samesite"] == "Strict"
    assert cookie["path"] == "/" and 0 < cookie["max-age"] <= 30 * 24 * 60 * 60
    device = TrustedDevice.objects.get(user=user)
    assert cookie.value != device.token_digest
    expires = device.expires_at

    client.post(reverse("sign-out"), secure=True)
    response = sign_in(client, user, credential)
    assert response.url == reverse("home")
    assert response.cookies[DEVICE_COOKIE].value != cookie.value
    device.refresh_from_db()
    assert device.expires_at == expires
    assert "generation" not in client.session[VERIFIED]

    replay = Client()
    replay.cookies[DEVICE_COOKIE] = cookie.value
    assert sign_in(replay, user, credential).url == reverse("factor")

    revoke = reverse("revoke-trusted-device", args=[device.pk])
    other = User.objects.create_user(username="synthetic-other")
    assert verified_client(other).post(revoke, secure=True).status_code == 404
    assert client.post(revoke, secure=True).url == reverse("trusted-devices")
    assert not TrustedDevice.objects.filter(pk=device.pk).exists()
    assert client.get(reverse("trusted-devices"), secure=True).url.startswith(reverse("sign-in"))


@pytest.mark.parametrize("change", ["expired", "password", "policy", "factor", "role"])
def test_changed_device_binding_requires_actual_mfa(device_agent, change):
    user, credential, store, seed, _ = device_agent
    client = Client()
    assert sign_in(client, user, credential).url == reverse("factor")
    assert verify_totp(client, seed, remember=True).url == reverse("home")
    client.post(reverse("sign-out"), secure=True)
    if change == "expired":
        TrustedDevice.objects.filter(user=user).update(expires_at=timezone.now())
    elif change == "password":
        credential = secrets.token_urlsafe(24)
        user.set_password(credential)
        user.save(update_fields=["password"])
    elif change == "policy":
        Organization.objects.filter(pk=store.organization_id).update(agent_mfa_revision=1)
    elif change == "factor":
        enroll(user)
    elif change == "role":
        LocationGrant.objects.create(user=user, location=store, role=LocationGrant.Role.COORDINATOR)
    assert sign_in(client, user, credential).url == reverse("factor")
    assert SESSION_KEY not in client.session


def test_devices_default_to_disabled_and_recovery_cannot_create_one(agent):
    user, credential, store = agent
    seed, recovery = enroll(user)
    client = Client()
    assert sign_in(client, user, credential).url == reverse("factor")
    assert b"remember_device" not in client.get(reverse("factor"), secure=True).content
    assert DEVICE_COOKIE not in verify_totp(client, seed, remember=True).cookies
    client.post(reverse("sign-out"), secure=True)
    Organization.objects.filter(pk=store.organization_id).update(agent_trusted_device_days=30)
    assert sign_in(client, user, credential).url == reverse("factor")
    response = client.post(
        reverse("factor"),
        {"code": recovery[0], "recovery": "on", "remember_device": "on"},
        secure=True,
    )
    assert response.url == reverse("home")
    assert DEVICE_COOKIE not in response.cookies
    assert not TrustedDevice.objects.filter(user=user).exists()


@pytest.mark.django_db(transaction=True)
def test_trusted_request_does_not_inherit_grants_added_after_session_check(
    device_agent, monkeypatch
):
    user, credential, store, seed, _ = device_agent
    client = Client()
    assert sign_in(client, user, credential).url == reverse("factor")
    assert verify_totp(client, seed, remember=True).url == reverse("home")
    client.post(reverse("sign-out"), secure=True)
    assert sign_in(client, user, credential).url == reverse("home")

    check = sessions.session_factor_is_valid

    def change_grants(session_user, marker):
        # The session middleware races once. Delivery checks see the new state.
        monkeypatch.setattr(sessions, "session_factor_is_valid", check)
        valid = check(session_user, marker)
        LocationGrant.objects.create(user=user, location=store, role=LocationGrant.Role.COORDINATOR)
        return valid

    monkeypatch.setattr(sessions, "session_factor_is_valid", change_grants)
    report = client.get(reverse("daily-report", args=[store.pk]), secure=True)
    # A new privileged grant invalidates the previously valid login proof.
    assert report.status_code == 403
    assert b"Completed visits" not in report.content


def report_proof_valid(request, location_id):
    try:
        report_scope(request, location_id)
    except ReportVerificationRequired:
        return False
    return True


@pytest.mark.django_db(transaction=True)
def test_report_proof_requires_a_new_factor_step_and_has_fixed_lifetime(device_agent, monkeypatch):
    user, credential, store, seed, recovery = device_agent
    Organization.objects.filter(pk=store.organization_id).update(agent_idle_minutes=60)
    client = Client()
    now = timezone.now()
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    assert sign_in(client, user, credential).url == reverse("factor")
    assert verify_totp(client, seed).url == reverse("home")
    request = client.get(reverse("location-queue", args=[store.pk]), secure=True).wsgi_request
    assert not report_proof_valid(request, store.pk)
    assert not issue_report_proof(request, store.pk, pyotp.TOTP(seed).at(now))
    assert not issue_report_proof(request, store.pk, recovery[0])
    now += timedelta(seconds=30)
    assert issue_report_proof(request, store.pk, pyotp.TOTP(seed).at(now))
    evidence = ReportProof.objects.get(user=user)
    assert evidence.expires_at == now + timedelta(minutes=15)
    assert request.session.session_key != evidence.session_digest
    assert report_proof_valid(request, store.pk)
    now += timedelta(minutes=14, seconds=59)
    assert report_proof_valid(request, store.pk)
    now += timedelta(seconds=1)
    assert not report_proof_valid(request, store.pk)
    evidence.refresh_from_db()
    assert evidence.expires_at == now


@pytest.mark.django_db(transaction=True)
def test_failed_report_proof_write_does_not_restore_the_factor_step(device_agent, monkeypatch):
    user, credential, store, seed, recovery = device_agent
    client = Client()
    assert sign_in(client, user, credential).url == reverse("factor")
    assert client.post(
        reverse("factor"), {"code": recovery[0], "recovery": "on"}, secure=True
    ).url == reverse("home")
    request = client.get(reverse("location-queue", args=[store.pk]), secure=True).wsgi_request
    assert not report_proof_valid(request, store.pk)
    now = timezone.now()
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    code = pyotp.TOTP(seed).at(now)

    def fail(*args, **kwargs):
        raise DatabaseError("Synthetic proof write failure")

    with monkeypatch.context() as override:
        override.setattr(ReportProof.objects, "update_or_create", fail)
        with pytest.raises(DatabaseError):
            issue_report_proof(request, store.pk, code)
    assert not issue_report_proof(request, store.pk, code)
    assert not report_proof_valid(request, store.pk)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("change", ["grant", "policy", "session", "factor"])
def test_report_proof_does_not_survive_scope_changes(device_agent, monkeypatch, change):
    user, credential, store, seed, recovery = device_agent
    client = Client()
    assert sign_in(client, user, credential).url == reverse("factor")
    assert client.post(
        reverse("factor"), {"code": recovery[0], "recovery": "on"}, secure=True
    ).url == reverse("home")
    request = client.get(reverse("location-queue", args=[store.pk]), secure=True).wsgi_request
    now = timezone.now()
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    assert issue_report_proof(request, store.pk, pyotp.TOTP(seed).at(now))
    assert report_proof_valid(request, store.pk)
    if change == "factor":
        enroll(user)
        with pytest.raises(PermissionDenied):
            report_proof_valid(request, store.pk)
    elif change == "session":
        client.post(reverse("sign-out"), secure=True)
        with pytest.raises(PermissionDenied):
            report_proof_valid(request, store.pk)
    elif change == "policy":
        Organization.objects.filter(pk=store.organization_id).update(report_revision=1)
        assert not report_proof_valid(request, store.pk)
    else:
        LocationGrant.objects.filter(location=store, user=user).delete()
        LocationGrant.objects.create(location=store, user=user, role=LocationGrant.Role.AGENT)
        assert not report_proof_valid(request, store.pk)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("mode", [1, 2, 3])
def test_report_modes_gate_direct_routes_without_stopping_work(device_agent, monkeypatch, mode):
    user, credential, store, seed, recovery = device_agent
    Organization.objects.filter(pk=store.organization_id).update(report_mode=mode)
    client = Client()
    now = timezone.now()
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    assert sign_in(client, user, credential).url == reverse("factor")
    assert verify_totp(client, seed, remember=True).url == reverse("home")
    daily = reverse("daily-report", args=[store.pk])
    history = reverse("my-visits", args=[store.pk])
    download = reverse("export-my-visits", args=[store.pk])
    verification = reverse("verify-report", args=[store.pk])
    day = {"day": now.date().isoformat()}
    assert client.get(reverse("location-queue", args=[store.pk]), secure=True).status_code == 200
    assert client.get(history + "?pending=1", secure=True).status_code == 200
    assert (
        client.get(reverse("my-follow-up-agenda", args=[store.pk]), secure=True).status_code == 200
    )

    before = 403 if mode == 3 else 200
    assert client.get(daily, secure=True).status_code == before
    assert client.head(history, secure=True).status_code == before
    search = client.post(history, {"customer": "Synthetic term"}, secure=True)
    assert search.status_code == before
    if mode == 3:
        assert b"Synthetic term" not in search.content
        assert verification.encode() in search.content
        detail = reverse("my-visit", args=[store.pk, 999])
        assert client.get(detail + "?pending=1", secure=True).status_code == 403
        assert client.post(detail, {"pending": "1"}, secure=True).status_code == 403
    response = client.post(download, day, secure=True)
    if mode == 1:
        assert response.status_code == 200
        assert client.post(verification, {"code": "000000"}, secure=True).status_code == 403
        return
    assert response.status_code == 403
    assert "Content-Disposition" not in response
    assert "no-store" in response["Cache-Control"]
    assert client.get(verification, secure=True).status_code == 405
    assert client.post(verification, {"code": recovery[0]}, secure=True).status_code == 400
    assert (
        client.post(verification, {"code": pyotp.TOTP(seed).at(now)}, secure=True).status_code
        == 400
    )
    now += timedelta(seconds=30)
    assert (
        client.post(
            verification, {"code": pyotp.TOTP(seed).at(now), "next": "/untrusted/"}, secure=True
        ).url
        == daily
    )
    assert client.post(download, day, secure=True).status_code == 200
    assert client.get(history, secure=True).status_code == 200
    assert client.get(daily, secure=True).status_code == 200
    assert ReportProof.objects.count() == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("target", ["daily-report", "my-visits", "export-my-visits"])
def test_expiry_during_report_generation_discards_result(device_agent, monkeypatch, target):
    user, credential, store, seed, recovery = device_agent
    Organization.objects.filter(pk=store.organization_id).update(report_minutes=1)
    client = Client()
    now = timezone.now()
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    assert sign_in(client, user, credential).url == reverse("factor")
    assert client.post(
        reverse("factor"), {"code": recovery[0], "recovery": "on"}, secure=True
    ).url == reverse("home")
    assert (
        client.post(
            reverse("verify-report", args=[store.pk]),
            {"code": pyotp.TOTP(seed).at(now)},
            secure=True,
        ).status_code
        == 302
    )
    from shift_manager.queue import report_access

    original = report_access.report_scope

    def check_after_expiry(*args, **kwargs):
        nonlocal now
        now += timedelta(minutes=1)
        return original(*args, **kwargs)

    monkeypatch.setattr(report_access, "report_scope", check_after_expiry)
    url = reverse(target, args=[store.pk])
    if target == "export-my-visits":
        response = client.post(url, {"day": now.date().isoformat()}, secure=True)
    else:
        response = client.get(url, secure=True)
    assert response.status_code == 403
    assert "Content-Disposition" not in response
    assert b"Completed visits" not in response.content
    assert b"Verify access to reports" in response.content


def test_unenrolled_login_cannot_invoke_report_step_up_directly(agent):
    user, credential, store = agent
    Organization.objects.filter(pk=store.organization_id).update(agent_mfa_required=False)
    client = Client()
    assert sign_in(client, user, credential).url == reverse("home")
    response = client.get(reverse("daily-report", args=[store.pk]), secure=True)
    assert response.status_code == 403
    assert b"Contact your administrator" in response.content
    url = reverse("verify-report", args=[store.pk])
    assert client.post(url, {"code": "000000"}, secure=True).status_code == 403
    assert not ReportProof.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_report_policy_requires_superadmin_fresh_factor_and_current_revision(agent, monkeypatch):
    user, _, store = agent
    org = store.organization
    url = reverse("report-policy", args=[org.pk])
    data = {"mode": 2, "minutes": 10, "revision": 0, "code": "000000"}
    unauthorized = verified_client(user)
    assert unauthorized.get(url, secure=True).status_code == 404
    assert unauthorized.post(url, data, secure=True).status_code == 404
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    stale = verified_client(root, age=301)
    assert stale.post(url, data, secure=True).status_code == 403
    seed, recovery = enroll(root)
    client = Client()
    client.force_login(root)
    now = timezone.now()
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    session = client.session
    session[VERIFIED] = {
        "start": session_time(),
        "seen": session_time(),
        "generation": str(Factor.objects.get(user=root).generation),
    }
    session.save()
    assert client.get(url, secure=True).status_code == 200
    assert client.post(url, {**data, "code": recovery[0]}, secure=True).status_code == 400
    for invalid in [{"mode": 0}, {"mode": 4}, {"minutes": 0}, {"minutes": 31}]:
        assert client.post(url, {**data, **invalid}, secure=True).status_code == 400
    assert not ReportPolicyEvent.objects.exists()
    ReportProof.objects.create(
        user=user,
        organization=org,
        session_digest="a" * 64,
        scope_digest="b" * 64,
        issued_at=now,
        expires_at=now + timedelta(minutes=15),
    )
    data["code"] = pyotp.TOTP(seed).at(now)
    assert client.post(url, data, secure=True).url == url
    assert not ReportProof.objects.exists()
    org.refresh_from_db()
    assert (org.report_mode, org.report_minutes, org.report_revision) == (2, 10, 1)
    assert org.agent_mfa_required
    event = ReportPolicyEvent.objects.get(actor=root, organization=org)
    assert (event.previous_mode, event.previous_minutes) == (3, 15)
    assert (event.mode, event.minutes, event.revision) == (2, 10, 1)
    assert client.post(url, data, secure=True).status_code == 403
    assert client.post(url, {**data, "revision": 1}, secure=True).status_code == 400
    now += timedelta(seconds=30)
    data.update(revision=1, code=pyotp.TOTP(seed).at(now))
    assert client.post(url, data, secure=True).url == url
    assert ReportPolicyEvent.objects.count() == 1


@pytest.mark.parametrize(
    ("archived", "current", "expected"),
    [
        ((3, 15, 2), (1, 25, 4), (3, 15, 5)),
        ((1, 10, 4), (2, 20, 4), (2, 10, 5)),
        ((1, 30, 0), (3, 1, 1), (3, 1, 2)),
    ],
)
def test_restore_keeps_strictest_report_policy(archived, current, expected):
    organization = Organization(
        report_mode=archived[0], report_minutes=archived[1], report_revision=archived[2]
    )
    _reconcile_report_policy(
        organization,
        {"report_mode": current[0], "report_minutes": current[1], "report_revision": current[2]},
    )
    assert (
        organization.report_mode,
        organization.report_minutes,
        organization.report_revision,
    ) == expected


@pytest.mark.parametrize(
    "change",
    [
        {"report_mode": 0},
        {"report_mode": True},
        {"report_minutes": 31},
        {"report_minutes": None},
        {"report_revision": 1},
        {"report_revision": 2**63 - 1},
    ],
)
def test_restore_rejects_missing_or_older_report_policy(change):
    organization = Organization(report_revision=2)
    reference = {"report_mode": 3, "report_minutes": 15, "report_revision": 2}
    with pytest.raises(RecoveryError):
        _reconcile_report_policy(organization, {**reference, **change})


@pytest.mark.django_db(transaction=True)
def test_report_challenge_serializes_one_step_for_a_trusted_session(device_agent, monkeypatch):
    user, credential, store, seed, _ = device_agent
    now = timezone.now()
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    client = Client()
    assert sign_in(client, user, credential).url == reverse("factor")
    assert verify_totp(client, seed, remember=True).url == reverse("home")
    client.post(reverse("sign-out"), secure=True)
    assert sign_in(client, user, credential).url == reverse("home")
    assert "trusted_device" in client.session[VERIFIED]
    daily = reverse("daily-report", args=[store.pk])
    assert client.get(daily, secure=True).status_code == 403
    now += timedelta(seconds=30)
    verification = reverse("verify-report", args=[store.pk])
    code = pyotp.TOTP(seed).at(now)
    barrier = Barrier(2, timeout=10)

    def verify():
        browser = Client()
        browser.cookies.update(client.cookies)
        try:
            barrier.wait()
            return browser.post(verification, {"code": code}, secure=True).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(verify) for _ in range(2)]
        assert sorted(future.result(timeout=15) for future in futures) == [302, 400]
    assert ReportProof.objects.filter(user=user).count() == 1
    assert client.get(daily, secure=True).status_code == 200
    client.post(reverse("sign-out"), secure=True)
    assert sign_in(client, user, credential).url == reverse("home")
    assert client.get(daily, secure=True).status_code == 403


@pytest.mark.django_db(transaction=True)
def test_report_policy_change_during_verification_does_not_issue_a_proof(device_agent, monkeypatch):
    user, credential, store, seed, recovery = device_agent
    client = Client()
    assert sign_in(client, user, credential).url == reverse("factor")
    assert client.post(
        reverse("factor"), {"code": recovery[0], "recovery": "on"}, secure=True
    ).url == reverse("home")
    from shift_manager.queue import report_access

    original = report_access.verify_factor
    now = timezone.now()
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)

    def change_after_factor(*args, **kwargs):
        generation = original(*args, **kwargs)
        Organization.objects.filter(pk=store.organization_id).update(
            report_revision=1, report_minutes=1
        )
        return generation

    url = reverse("verify-report", args=[store.pk])
    data = {"code": pyotp.TOTP(seed).at(now)}
    with monkeypatch.context() as override:
        override.setattr(report_access, "verify_factor", change_after_factor)
        assert client.post(url, data, secure=True).status_code == 403
    assert not ReportProof.objects.exists()
    assert client.post(url, data, secure=True).status_code == 400
    now += timedelta(seconds=30)
    assert client.post(url, {"code": pyotp.TOTP(seed).at(now)}, secure=True).status_code == 302
    assert ReportProof.objects.get().expires_at == now + timedelta(minutes=1)


@pytest.mark.django_db(transaction=True)
def test_report_enrollment_separates_login_from_fresh_report_proof(agent, monkeypatch):
    user, credential, store = agent
    org = store.organization
    org.agent_mfa_required = False
    org.save(update_fields=["agent_mfa_required"])
    now = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: now)
    client = Client()
    assert sign_in(client, user, credential).url == reverse("home")
    seed = pyotp.random_base32()
    code = pyotp.TOTP(seed).at(now)
    with pytest.raises(PermissionDenied):
        enroll_report_factor(user, password=credential, seed=seed, code="invalid")
    with pytest.raises(PermissionDenied):
        enroll_report_factor(user, password=secrets.token_urlsafe(24), seed=seed, code=code)
    assert not Factor.objects.filter(user=user).exists()
    assert not RecoveryCode.objects.filter(factor__user=user).exists()
    _, recovery = enroll_report_factor(user, password=credential, seed=seed, code=code)
    assert len(recovery) == 8
    denied = client.get(reverse("location-queue", args=[store.pk]), secure=True)
    assert denied.url.startswith(reverse("sign-in"))
    assert SESSION_KEY not in client.session
    assert sign_in(client, user, credential).url == reverse("home")
    assert "generation" not in client.session[VERIFIED]
    assert "password_only_policy" in client.session[VERIFIED]
    assert not TrustedDevice.objects.filter(user=user).exists()
    request = client.get(reverse("location-queue", args=[store.pk]), secure=True).wsgi_request
    assert not report_proof_valid(request, store.pk)
    assert not issue_report_proof(request, store.pk, code)
    now += timedelta(seconds=30)
    assert issue_report_proof(request, store.pk, pyotp.TOTP(seed).at(now))
    assert report_proof_valid(request, store.pk)
    with pytest.raises(PermissionDenied):
        enroll_report_factor(user, password=credential, seed=seed, code=pyotp.TOTP(seed).at(now))
    enroll(user)
    assert not ReportProof.objects.filter(user=user).exists()
    denied = client.get(reverse("location-queue", args=[store.pk]), secure=True)
    assert denied.url.startswith(reverse("sign-in"))
    assert SESSION_KEY not in client.session
    assert sign_in(client, user, credential).url == reverse("factor")
    assert list(FactorEvent.objects.filter(user=user).values_list("action", flat=True)) == [
        "reports",
        "reset",
    ]


@pytest.mark.parametrize("change", ["policy", "coordinator", "administrator"])
def test_login_promotion_survives_removal_of_the_trigger(agent, change):
    user, credential, store = agent
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    operator = verified_client(root)
    org = store.organization
    org.agent_mfa_required = False
    org.save(update_fields=["agent_mfa_required"])
    seed = pyotp.random_base32()
    now = timezone.now()
    with patch("shift_manager.accounts.factors.timezone.now", return_value=now):
        enroll_report_factor(user, password=credential, seed=seed, code=pyotp.TOTP(seed).at(now))
    client = Client()
    assert sign_in(client, user, credential).url == reverse("home")
    if change == "policy":
        path = reverse("agent-mfa-policy", args=[org.pk])
        for setting in ("True", "False"):
            assert (
                operator.post(path, {"agent_mfa_required": setting}, secure=True).status_code == 302
            )
    else:
        role = (
            LocationGrant.Role.COORDINATOR
            if change == "coordinator"
            else LocationGrant.Role.LOCATION_ADMIN
        )
        path = reverse("platform-roles", args=[org.pk, store.pk])
        assert (
            operator.post(path, {"username": user.username, "role": role}, secure=True).status_code
            == 302
        )
        grant = LocationGrant.objects.get(user=user, role=role)
        revoke = reverse("revoke-platform-role", args=[org.pk, store.pk, grant.pk])
        assert operator.post(revoke, secure=True).status_code == 302
    user.refresh_from_db()
    assert user.login_mfa_required
    assert FactorEvent.objects.filter(user=user, action="promoted").count() == 1
    denied = client.get(reverse("location-queue", args=[store.pk]), secure=True)
    assert denied.url.startswith(reverse("sign-in"))
    assert SESSION_KEY not in client.session
    assert sign_in(client, user, credential).url == reverse("factor")
    Factor.objects.filter(user=user).delete()
    assert sign_in(client, user, credential).url == reverse("factor")
    with pytest.raises(PermissionDenied):
        enroll_report_factor(user, password=credential, seed=seed, code=pyotp.TOTP(seed).now())


def test_restore_never_downgrades_login_after_factor_loss(agent, settings):
    user, credential, store = agent
    org = store.organization
    org.agent_mfa_required = False
    org.save(update_fields=["agent_mfa_required"])
    seed = pyotp.random_base32()
    now = timezone.now()
    with patch("shift_manager.accounts.factors.timezone.now", return_value=now):
        enroll_report_factor(user, password=credential, seed=seed, code=pyotp.TOTP(seed).at(now))
    current = {
        "identity": _identity(user),
        "active": True,
        "staff": False,
        "superuser": False,
        "password": fingerprint(user.password),
        "login_mfa_required": False,
        "factor": None,
    }
    reference = {"users": {str(user.pk): current}, "mfa_key": fingerprint(settings.MFA_KEY)}
    for value in (None, 0, "false"):
        current["login_mfa_required"] = value
        with pytest.raises(RecoveryError, match="login MFA"):
            _reconcile_users(reference)
    current["login_mfa_required"] = False
    _reconcile_users(reference)
    user.refresh_from_db()
    assert user.login_mfa_required
    assert not Factor.objects.filter(user=user).exists()
    assert sign_in(Client(), user, credential).url == reverse("factor")


def test_report_only_terminal_requires_confirmation_and_fresh_factor(agent, monkeypatch):
    user, credential, store = agent
    Organization.objects.filter(pk=store.organization_id).update(agent_mfa_required=False)
    stream = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(enroll_factor, "sys", SimpleNamespace(stdin=stream, stdout=stream))
    monkeypatch.setattr("builtins.input", lambda prompt: "y")
    output = StringIO()
    monkeypatch.setattr(
        enroll_factor, "getpass", lambda prompt: credential if "password" in prompt else "invalid"
    )
    with pytest.raises(CommandError, match="denied"):
        call_command("enroll_factor", user.username, "--reports-only", stdout=output)
    assert not Factor.objects.filter(user=user).exists()
    assert "recovery codes" not in output.getvalue()
    output = StringIO()
    now = timezone.now()

    def confirm(prompt):
        if "password" in prompt:
            return credential
        seed = output.getvalue().splitlines()[0].rsplit(": ", 1)[1]
        return pyotp.TOTP(seed).at(now)

    monkeypatch.setattr(enroll_factor, "getpass", confirm)
    with patch("shift_manager.accounts.factors.timezone.now", return_value=now):
        call_command("enroll_factor", user.username, "--reports-only", stdout=output)
    assert credential not in output.getvalue()
    assert len(output.getvalue().splitlines()) == 10
    assert FactorEvent.objects.get(user=user).action == "reports"
    assert not User.objects.get(pk=user.pk).login_mfa_required


@pytest.mark.django_db(transaction=True)
def test_individual_login_change_requires_fresh_totp_and_audits_revocation(agent, monkeypatch):
    user, credential, store = agent
    org = store.organization
    org.agent_mfa_required = False
    org.agent_trusted_device_days = 7
    org.save(update_fields=["agent_mfa_required", "agent_trusted_device_days"])
    root = User.objects.create_user(
        username="synthetic-root", is_superuser=True, password=credential
    )
    now = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: now)
    actor_seed, recovery = enroll(root)
    seed, _ = enroll(user)
    client = Client()
    assert sign_in(client, user, credential).url == reverse("factor")
    assert verify_totp(client, seed, remember=True).url == reverse("home")
    request = client.get(reverse("location-queue", args=[store.pk]), secure=True).wsgi_request
    now += timedelta(seconds=30)
    assert issue_report_proof(request, store.pk, pyotp.TOTP(seed).at(now))
    assert TrustedDevice.objects.filter(user=user).exists()
    assert ReportProof.objects.filter(user=user).exists()
    url = reverse("agent-login-policy", args=[org.pk])
    data = {"username": user.username, "confirm": "on", "code": pyotp.TOTP(actor_seed).at(now)}
    assert client.post(url, data, secure=True).status_code == 404
    operator = Client()
    assert sign_in(operator, root, credential).url == reverse("factor")
    assert (
        operator.post(
            reverse("factor"), {"code": recovery[0], "recovery": "on"}, secure=True
        ).status_code
        == 302
    )
    assert operator.post(url, data, secure=True).status_code == 403
    operator = Client()
    assert sign_in(operator, root, credential).url == reverse("factor")
    assert verify_totp(operator, actor_seed).url == reverse("home")
    assert operator.post(url, data, secure=True).status_code == 400
    now += timedelta(seconds=30)
    data["code"] = pyotp.TOTP(actor_seed).at(now)
    assert operator.post(url, {**data, "confirm": ""}, secure=True).status_code == 400
    outside = Organization.objects.create(name="Outside", agent_mfa_required=False)
    assert (
        operator.post(
            reverse("agent-login-policy", args=[outside.pk]), data, secure=True
        ).status_code
        == 404
    )
    role = LocationGrant.objects.create(
        user=user, location=store, role=LocationGrant.Role.COORDINATOR
    )
    assert operator.post(url, data, secure=True).status_code == 404
    role.delete()
    assert operator.post(url, data, secure=True).status_code == 302
    assert not TrustedDevice.objects.filter(user=user).exists()
    assert not ReportProof.objects.filter(user=user).exists()
    user.refresh_from_db()
    assert not user.login_mfa_required
    assert (
        AgentLoginPolicyEvent.objects.get(actor=root, subject=user).assignment_revision
        == user.assignment_revision
    )
    assert client.get(reverse("location-queue", args=[store.pk]), secure=True).url.startswith(
        reverse("sign-in")
    )
    assert sign_in(client, user, credential).url == reverse("home")
    assert client.get(reverse("daily-report", args=[store.pk]), secure=True).status_code == 403


@pytest.mark.django_db(transaction=True)
def test_login_policy_rechecks_role_after_user_lock_snapshot(agent, monkeypatch):
    from django.db import close_old_connections, connection

    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL row-lock semantics are required")
    user, _, store = agent
    Organization.objects.filter(pk=store.organization_id).update(agent_mfa_required=False)
    enroll(user)
    root = User.objects.create_user(username="synthetic-policy-root", is_superuser=True)
    now = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: now)
    actor_seed, _ = enroll(root)
    operator = Client()
    operator.force_login(root)
    session = operator.session
    session[VERIFIED] = {
        "start": session_time(),
        "seen": session_time(),
        "generation": str(root.factor.generation),
        "method": "totp",
    }
    session.save()
    inserted = False

    def insert_role():
        close_old_connections()
        try:
            LocationGrant.objects.create(
                user_id=user.pk, location_id=store.pk, role=LocationGrant.Role.COORDINATOR
            )
        finally:
            connections.close_all()

    def interleave(execute, sql, params, many, context):
        nonlocal inserted
        result = execute(sql, params, many, context)
        if (
            not inserted
            and "FOR NO KEY UPDATE" in sql.upper()
            and User._meta.db_table in sql
            and user.username in (params or ())
        ):
            inserted = True
            # Model the snapshot of a locking statement started before the role commits.
            # The later eligibility statement must see the newly committed role.
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(insert_role).result(timeout=10)
        return result

    with connection.execute_wrapper(interleave):
        response = operator.post(
            reverse("agent-login-policy", args=[store.organization_id]),
            {"username": user.username, "confirm": "on", "code": pyotp.TOTP(actor_seed).at(now)},
            secure=True,
        )
    assert inserted
    assert response.status_code == 404
    user.refresh_from_db()
    assert user.login_mfa_required
    assert not AgentLoginPolicyEvent.objects.filter(subject=user).exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("stage", ["enable", "before_code", "after_code"])
def test_busy_policy_rolls_back_without_waiting_for_staff(agent, monkeypatch, stage):
    from threading import Event

    from django.db import connection, transaction

    from shift_manager.accounts import platform

    user, credential, store = agent
    org = store.organization
    org.agent_mfa_required = False
    org.save(update_fields=["agent_mfa_required"])
    enroll(user)
    root = User.objects.create_user(
        username="synthetic-policy-root", is_superuser=True, password=credential
    )
    now = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: now)
    actor_seed, _ = enroll(root)
    client = Client()
    assert sign_in(client, root, credential).url == reverse("factor")
    assert verify_totp(client, actor_seed).url == reverse("home")
    now += timedelta(seconds=30)
    if stage == "enable":
        url = reverse("agent-mfa-policy", args=[org.pk])
        data = {"agent_mfa_required": "True"}
    else:
        url = reverse("agent-login-policy", args=[org.pk])
        data = {"username": user.username, "confirm": "on", "code": pyotp.TOTP(actor_seed).at(now)}

    acquired = Event()
    release = Event()

    def hold_user():
        try:
            with transaction.atomic():
                User.objects.select_for_update(no_key=True).get(pk=user.pk)
                acquired.set()
                assert release.wait(10)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool:

        def lock_user():
            pool.submit(hold_user)
            assert acquired.wait(10)

        if stage == "after_code":
            original = platform.verify_factor

            def lock_after_code(*args, **kwargs):
                generation = original(*args, **kwargs)
                if generation is not None:
                    lock_user()
                return generation

            monkeypatch.setattr(platform, "verify_factor", lock_after_code)
        else:
            lock_user()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET statement_timeout = '2s'")
            response = client.post(url, data, secure=True)
        finally:
            release.set()
            with connection.cursor() as cursor:
                cursor.execute("RESET statement_timeout")

    assert response.status_code == 409
    org.refresh_from_db()
    user.refresh_from_db()
    assert not org.agent_mfa_required and org.agent_mfa_revision == 0
    assert user.login_mfa_required
    assert not AgentMFAPolicyEvent.objects.filter(organization=org).exists()
    assert not AgentLoginPolicyEvent.objects.filter(subject=user).exists()
    if stage != "enable":
        assert b"new authenticator code" in response.content
    if stage == "after_code":
        assert client.post(url, data, secure=True).status_code == 400
