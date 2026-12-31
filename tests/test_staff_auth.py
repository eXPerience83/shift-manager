"""Exercise the actual password/factor/session boundary with synthetic accounts."""

import secrets
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from threading import Barrier
from types import SimpleNamespace

import pyotp
import pytest
from cryptography.fernet import Fernet
from django.contrib.auth import SESSION_KEY
from django.core.management import CommandError, call_command
from django.db import close_old_connections, connection, connections
from django.test import Client
from django.utils import timezone
from django.views.debug import ExceptionReporter

from shift_manager.accounts.factors import enroll, verify_factor
from shift_manager.accounts.management.commands import enroll_factor
from shift_manager.accounts.models import (
    Factor,
    FactorEvent,
    Location,
    LocationGrant,
    Organization,
    RecoveryCode,
    TrustedDevice,
    User,
)
from shift_manager.accounts.sessions import (
    ABSOLUTE_SECONDS,
    IDLE_SECONDS,
    PENDING,
    VERIFIED,
    session_time,
)
from shift_manager.accounts.trusted_devices import DEVICE_COOKIE, new_device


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
def test_sign_in_exception_report_redacts_password_in_nested_django_frames(staff, monkeypatch):
    def fail_encoding(self, password, salt, iterations=None):
        raise RuntimeError("Synthetic password verification failure")

    monkeypatch.setattr("django.contrib.auth.hashers.PBKDF2PasswordHasher.encode", fail_encoding)
    response = begin(Client(raise_request_exception=False), staff)
    assert response.status_code == 500
    report = ExceptionReporter(response.wsgi_request, *response.exc_info)
    plain = report.get_traceback_text()
    assert "Synthetic password verification failure" in plain
    assert "password = '********************'" in plain
    assert staff[1] not in report.get_traceback_html()


@pytest.mark.django_db
def test_sign_in_exception_report_redacts_password_before_view_runs(staff, monkeypatch, settings):
    def fail_session_load(self):
        raise RuntimeError("Synthetic session load failure")

    monkeypatch.setattr("django.contrib.sessions.backends.db.SessionStore.load", fail_session_load)
    client = Client(raise_request_exception=False)
    client.cookies[settings.SESSION_COOKIE_NAME] = "a" * 32
    response = begin(client, staff)
    assert response.status_code == 500
    report = ExceptionReporter(response.wsgi_request, *response.exc_info)
    plain = report.get_traceback_text()
    assert "Synthetic session load failure" in plain
    assert "password = '********************'" in plain
    assert staff[1] not in report.get_traceback_html()


@pytest.mark.django_db
@pytest.mark.parametrize("recovery", [False, True])
def test_factor_exception_report_redacts_post_codes_and_decrypted_seed(
    staff, monkeypatch, recovery
):
    _, _, seed, recovery_codes = staff

    def fail_verification(*args, **kwargs):
        raise RuntimeError("Synthetic verification failure")

    client = Client(raise_request_exception=False)
    assert begin(client, staff).status_code == 302
    if recovery:
        code = recovery_codes[0]
        monkeypatch.setattr("shift_manager.accounts.factors._digest", fail_verification)
    else:
        code = "583071"
        monkeypatch.setattr("shift_manager.accounts.factors.pyotp.TOTP.verify", fail_verification)
    response = factor(client, code, recovery=recovery)
    assert response.status_code == 500
    report = ExceptionReporter(response.wsgi_request, *response.exc_info)
    assert "Synthetic verification failure" in report.get_traceback_text()
    assert "code = '********************'" in report.get_traceback_text()
    html = report.get_traceback_html()
    assert code not in html
    assert seed not in html


@pytest.mark.django_db
def test_authentication_responses_deny_framing():
    client = Client(enforce_csrf_checks=True)
    sign_in = client.get("/sign-in/", secure=True)
    factor_redirect = client.get("/sign-in/verify/", secure=True)
    rejected_post = client.post("/sign-in/", secure=True)
    assert [response.status_code for response in (sign_in, factor_redirect, rejected_post)] == [
        200,
        302,
        403,
    ]
    for response in (sign_in, factor_redirect, rejected_post):
        assert response.headers["X-Frame-Options"] == "DENY"


@pytest.mark.django_db
def test_login_requires_both_factors_and_sets_secure_browser_session(staff, monkeypatch):
    user, _, seed, recovery = staff
    now = timezone.now()
    monkeypatch.setattr("shift_manager.accounts.factors.timezone.now", lambda: now)
    code = pyotp.TOTP(seed).at(now)
    assert Factor.objects.get(user=user).encrypted_seed != seed
    assert not RecoveryCode.objects.filter(digest__in=recovery).exists()
    client = Client()
    assert factor(client, recovery[0], recovery=True).url == "/sign-in/"
    assert begin(client, staff).url == "/sign-in/verify/"
    assert PENDING in client.session
    assert SESSION_KEY not in client.session
    assert b"You are signed in" not in client.get("/", secure=True).content

    response = factor(client, code)
    assert response.url == "/"
    assert response.cookies["sessionid"]["secure"]
    assert response.cookies["sessionid"]["httponly"]
    assert not response.cookies["sessionid"]["max-age"]
    assert "no-store" in client.get("/", secure=True).headers["Cache-Control"]
    assert SESSION_KEY in client.session and VERIFIED in client.session
    assert PENDING not in client.session

    other = Client()
    begin(other, staff)
    assert factor(other, code).status_code == 200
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
    assert list(
        FactorEvent.objects.filter(user=user).order_by("pk").values_list("action", flat=True)
    ) == [
        "enrolled",
        "reset",
    ]
    assert b"You are signed in" not in client.get("/", secure=True).content
    assert SESSION_KEY not in client.session
    assert factor(other, recovery[1], recovery=True).status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("stdin", "stdout", "confirmation"), [(False, True, "y"), (True, False, "y"), (True, True, "")]
)
def test_operator_requires_private_terminal_and_explicit_confirmation(
    staff, monkeypatch, stdin, stdout, confirmation
):
    user, _, _, _ = staff
    generation = Factor.objects.get(user=user).generation
    source = SimpleNamespace(isatty=lambda: stdin)
    destination = SimpleNamespace(isatty=lambda: stdout)
    monkeypatch.setattr(enroll_factor, "sys", SimpleNamespace(stdin=source, stdout=destination))
    monkeypatch.setattr("builtins.input", lambda prompt: confirmation)
    output = StringIO()
    if stdin and stdout:
        call_command("enroll_factor", user.username, stdout=output)
    else:
        with pytest.raises(CommandError, match="interactive, private terminal"):
            call_command("enroll_factor", user.username, stdout=output)
    assert not output.getvalue()
    assert Factor.objects.get(user=user).generation == generation
    assert not FactorEvent.objects.filter(user=user, action="reset").exists()


@pytest.mark.django_db
def test_operator_reset_provisions_only_the_new_factor_and_recovery_codes(staff, monkeypatch):
    user, _, _, previous = staff
    stream = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(enroll_factor, "sys", SimpleNamespace(stdin=stream, stdout=stream))
    monkeypatch.setattr("builtins.input", lambda prompt: "y")
    output = StringIO()
    call_command("enroll_factor", user.username, stdout=output)
    lines = output.getvalue().splitlines()
    assert len(lines) == 10
    seed = lines[0].rsplit(": ", 1)[1]
    codes = lines[2:]
    assert len(set(codes)) == 8
    generation = Factor.objects.get(user=user).generation
    assert verify_factor(user, previous[0], recovery=True) is None
    now = timezone.now()
    monkeypatch.setattr("shift_manager.accounts.factors.timezone.now", lambda: now)
    assert verify_factor(user, pyotp.TOTP(seed).at(now)) == generation
    assert verify_factor(user, codes[0], recovery=True) == generation
    assert verify_factor(user, codes[0], recovery=True) is None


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


@pytest.mark.django_db
def test_password_limits_are_independent_of_address_and_do_not_disclose_account(staff, monkeypatch):
    user, _, _, _ = staff
    now = timezone.now()
    monkeypatch.setattr("shift_manager.accounts.factors.timezone.now", lambda: now)
    for username in (user.username, "unknown-synthetic-account"):
        for offset in range(8):
            response = Client().post(
                "/sign-in/",
                {"username": username},
                secure=True,
                REMOTE_ADDR=f"192.0.2.{offset + 1}",
            )
            assert response.status_code == 200
        response = Client().post(
            "/sign-in/", {"username": username}, secure=True, REMOTE_ADDR="192.0.2.9"
        )
        assert response.status_code == 429


@pytest.mark.django_db
def test_missing_invalid_or_replaced_encryption_material_fails_closed(staff, settings):
    _, _, _, recovery = staff
    client = Client()
    assert client.get("/sign-in/").status_code == 403
    assert begin(client, staff).url == "/sign-in/verify/"
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    assert factor(client, recovery[0], recovery=True).status_code == 200
    assert SESSION_KEY not in client.session
    settings.MFA_KEY = "invalid"
    assert begin(client, staff).status_code == 503
    assert factor(client, recovery[0], recovery=True).url == "/sign-in/"
    assert RecoveryCode.objects.count() == 8


@pytest.mark.django_db
def test_absolute_expiration_with_recent_activity(staff):
    _, _, _, recovery = staff
    client = Client()
    begin(client, staff)
    assert factor(client, recovery[0], recovery=True).url == "/"
    session = client.session
    now = session_time()
    session[VERIFIED] = {**session[VERIFIED], "start": now - ABSOLUTE_SECONDS, "seen": now}
    session.save()
    assert b"You are signed in" not in client.get("/", secure=True).content


@pytest.mark.django_db
def test_https_sign_in_accepts_same_origin_referrer_and_denies_another_origin(staff):
    user, credential, _, _ = staff
    client = Client(enforce_csrf_checks=True)
    page = client.get("/sign-in/", secure=True)
    assert page.headers["Referrer-Policy"] == "same-origin"
    payload = {"username": user.username, "password": credential}
    token = page.cookies["csrftoken"].value
    denied = client.post(
        "/sign-in/",
        payload,
        secure=True,
        headers={"X-CSRFToken": token, "Origin": "https://other.example.invalid"},
    )
    assert denied.status_code == 403
    allowed = client.post(
        "/sign-in/",
        payload,
        secure=True,
        headers={"X-CSRFToken": token, "Referer": "https://testserver/sign-in/"},
    )
    assert allowed.url == "/sign-in/verify/"


@pytest.mark.django_db
def test_password_change_requires_recent_mfa_and_revokes_existing_sessions(staff):
    user, credential, _, recovery = staff
    client, peer = Client(), Client()
    for current, code in zip((client, peer), recovery, strict=False):
        assert begin(current, staff).status_code == 302
        assert factor(current, code, recovery=True).status_code == 302
    route = "/password/change/"
    replacement = secrets.token_urlsafe(24)
    payload = {
        "old_password": credential,
        "new_password1": replacement,
        "new_password2": replacement,
    }
    expired = client.session
    marker = expired[VERIFIED]
    expired[VERIFIED] = {**marker, "start": session_time() - 301}
    expired.save()
    assert client.post(route, payload, secure=True).status_code == 403
    assert Client().post(route, payload, secure=True).url.startswith("/sign-in/")

    expired[VERIFIED] = marker
    expired.save()
    page = client.get(route, secure=True, headers={"Accept-Language": "es"})
    assert "Cambiar contraseña" in page.content.decode()
    assert (
        client.post(route, {**payload, "old_password": "incorrect"}, secure=True).status_code == 400
    )
    assert client.post(route, payload, secure=True).status_code == 200
    user.refresh_from_db()
    assert user.check_password(replacement)
    assert SESSION_KEY not in client.session
    assert peer.get(route, secure=True).url.startswith("/sign-in/")
    assert SESSION_KEY not in peer.session


@pytest.mark.django_db(transaction=True)
def test_identity_lookup_failure_cannot_undo_password_change(staff):
    user, credential, _, recovery = staff
    organization = Organization.objects.create(
        name="Synthetic organization", agent_trusted_device_days=7
    )
    store = Location.objects.create(organization=organization, name="Synthetic store")
    LocationGrant.objects.create(user=user, location=store, role=LocationGrant.Role.AGENT)
    client = Client()
    assert begin(client, staff).status_code == 302
    assert factor(client, recovery[0], recovery=True).status_code == 302
    device, _ = new_device(user, user.factor.generation)
    replacement = secrets.token_urlsafe(24)
    failed = False

    def fail_identity_query(execute, sql, params, many, context):
        nonlocal failed
        if "accounts_instanceidentity" in sql:
            failed = True
            return execute("SELECT 1 / 0", (), False, context)
        return execute(sql, params, many, context)

    with connection.execute_wrapper(fail_identity_query):
        response = client.post(
            "/password/change/",
            {
                "old_password": credential,
                "new_password1": replacement,
                "new_password2": replacement,
            },
            secure=True,
        )
    assert failed and response.status_code == 200 and "Shift Manager" in response.text
    user.refresh_from_db()
    assert user.check_password(replacement)
    assert not TrustedDevice.objects.filter(pk=device.pk).exists()
    assert SESSION_KEY not in client.session


@pytest.mark.django_db
def test_password_change_rechecks_factor_age_after_user_lock(staff, monkeypatch):
    user, credential, _, recovery = staff
    client = Client()
    assert begin(client, staff).status_code == 302
    assert factor(client, recovery[0], recovery=True).status_code == 302
    start = client.session[VERIFIED]["start"]
    times = iter((start + 299, start + 300))
    monkeypatch.setattr("shift_manager.accounts.views.session_time", lambda: next(times))
    replacement = secrets.token_urlsafe(24)
    response = client.post(
        "/password/change/",
        {"old_password": credential, "new_password1": replacement, "new_password2": replacement},
        secure=True,
    )
    assert response.status_code == 403
    user.refresh_from_db()
    assert user.check_password(credential)


@pytest.mark.django_db
def test_password_change_revokes_real_trusted_device_and_denies_its_proof(staff):
    user, credential, _, recovery = staff
    organization = Organization.objects.create(
        name="Synthetic organization", agent_trusted_device_days=7
    )
    store = Location.objects.create(organization=organization, name="Synthetic store")
    LocationGrant.objects.create(user=user, location=store, role=LocationGrant.Role.AGENT)
    device, token = new_device(user, user.factor.generation)
    remembered = Client()
    remembered.cookies[DEVICE_COOKIE] = token
    assert begin(remembered, staff).url == "/"
    assert remembered.session[VERIFIED]["trusted_device"] == device.pk
    replacement = secrets.token_urlsafe(24)
    payload = {
        "old_password": credential,
        "new_password1": replacement,
        "new_password2": replacement,
    }
    route = "/password/change/"
    assert remembered.post(route, payload, secure=True).status_code == 403
    expired_session = remembered.session
    expired_session[VERIFIED] = {
        **expired_session[VERIFIED],
        "seen": session_time() - IDLE_SECONDS,
    }
    expired_session.save()
    response = remembered.post("/password/change/reauthenticate/", secure=True)
    assert response.url == "/sign-in/"
    assert response.cookies[DEVICE_COOKIE]["max-age"] == 0
    assert SESSION_KEY not in remembered.session
    assert TrustedDevice.objects.filter(pk=device.pk).exists()
    assert begin(remembered, staff).url == "/sign-in/verify/"
    assert factor(remembered, recovery[0], recovery=True).status_code == 302
    response = remembered.post(route, payload, secure=True)
    assert response.status_code == 200
    assert not TrustedDevice.objects.filter(user=user).exists()
    assert response.cookies[DEVICE_COOKIE]["max-age"] == 0
    assert remembered.get(route, secure=True).status_code == 302
    assert SESSION_KEY not in remembered.session


@pytest.mark.django_db
def test_password_only_agent_cannot_bypass_recent_factor_for_password_change(staff):
    _, credential, _, _ = staff
    user = User.objects.create_user(username="synthetic-unenrolled", password=credential)
    organization = Organization.objects.create(
        name="Synthetic optional MFA", agent_mfa_required=False
    )
    store = Location.objects.create(organization=organization, name="Synthetic store")
    LocationGrant.objects.create(user=user, location=store, role=LocationGrant.Role.AGENT)
    client = Client()
    assert begin(client, (user, credential, None, None)).url == "/"
    assert client.session[VERIFIED]["password_only_policy"]
    replacement = secrets.token_urlsafe(24)
    response = client.post(
        "/password/change/",
        {"old_password": credential, "new_password1": replacement, "new_password2": replacement},
        secure=True,
    )
    assert response.status_code == 403
    user.refresh_from_db()
    assert user.check_password(credential)


@pytest.mark.django_db(transaction=True)
def test_concurrent_password_changes_cannot_overwrite_the_winner(staff):
    assert connection.vendor == "postgresql"
    user, credential, _, recovery = staff
    clients = [Client(), Client()]
    for client, code in zip(clients, recovery, strict=False):
        assert begin(client, staff).status_code == 302
        assert factor(client, code, recovery=True).status_code == 302
    replacements = [secrets.token_urlsafe(24), secrets.token_urlsafe(24)]
    ready = Barrier(2, timeout=10)

    def change(index):
        close_old_connections()
        try:
            ready.wait()
            response = clients[index].post(
                "/password/change/",
                {
                    "old_password": credential,
                    "new_password1": replacements[index],
                    "new_password2": replacements[index],
                },
                secure=True,
            )
            return response.status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(change, range(2)))
    assert results.count(200) == 1
    assert all(result in (200, 302, 403) for result in results)
    user.refresh_from_db()
    assert user.check_password(replacements[results.index(200)])
    assert not user.check_password(credential)
