"""Check the commercial activation flow across the real HTTP entry points."""

import re
import secrets
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

import pyotp
import pytest
from cryptography.fernet import Fernet
from django.contrib.auth import SESSION_KEY
from django.db import close_old_connections, connection, connections
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from test_agent_mfa_policy import sign_in, verified_client

from shift_manager.accounts.factors import enroll
from shift_manager.accounts.models import (
    Factor,
    Location,
    LocationGrant,
    LocationGrantEvent,
    Organization,
    StaffInvitation,
    User,
)
from shift_manager.accounts.recovery import _pending_invitation_reference, _reconcile_invitations

pytestmark = pytest.mark.django_db


@pytest.fixture
def store_and_issuer(settings):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    store = Location.objects.create(
        organization=Organization.objects.create(name="Fictional Stores"), name="Central"
    )
    issuer = User.objects.create_user(username="synthetic-store-admin")
    LocationGrant.objects.create(
        user=issuer, location=store, role=LocationGrant.Role.LOCATION_ADMIN
    )
    return store, issuer


def issue(client, store):
    response = client.post(
        reverse("invite-agent", args=[store.pk]), {"username": "synthetic-invitee"}, secure=True
    )
    assert response.status_code == 200
    assert "no-store" in response.headers["Cache-Control"]
    assert response.headers["Referrer-Policy"] == "no-referrer"
    token = re.search(rb"/activate/#([A-Za-z0-9_-]{43})", response.content).group(1).decode()
    invitation = StaffInvitation.objects.get(user__username="synthetic-invitee")
    assert not invitation.user.is_active
    assert not invitation.user.has_usable_password()
    assert token != invitation.token_digest
    return token, invitation


def start(client, token):
    return client.post(reverse("activate-staff"), {"token": token}, secure=True)


def test_https_invitation_forms_accept_only_same_origin_with_csrf(store_and_issuer):
    store, issuer = store_and_issuer
    admin = verified_client(issuer)
    admin.handler.enforce_csrf_checks = True
    agent = Client(enforce_csrf_checks=True)

    def submit(client, url, fields):
        page = client.get(url, secure=True)
        assert page.status_code == 200
        assert page.headers["Referrer-Policy"] == "same-origin"
        assert "no-store" in page.headers["Cache-Control"]
        token = page.cookies["csrftoken"].value
        for origin in ("null", "https://other.example.invalid"):
            denied = client.post(
                url, fields, secure=True, headers={"X-CSRFToken": token, "Origin": origin}
            )
            assert denied.status_code == 403
        same_origin = {"Origin": "https://testserver"}
        assert client.post(url, fields, secure=True, headers=same_origin).status_code == 403
        return client.post(url, fields, secure=True, headers={**same_origin, "X-CSRFToken": token})

    issued = submit(
        admin, reverse("invite-agent", args=[store.pk]), {"username": "synthetic-invitee"}
    )
    assert issued.status_code == 200
    assert issued.headers["Referrer-Policy"] == "no-referrer"
    token = re.search(rb"/activate/#([A-Za-z0-9_-]{43})", issued.content).group(1).decode()
    exchanged = submit(agent, reverse("activate-staff"), {"token": token})
    assert exchanged.url == reverse("activate-staff-setup")
    password = secrets.token_urlsafe(24)
    incomplete = submit(
        agent, exchanged.url, {"new_password1": password, "new_password2": password}
    )
    assert incomplete.status_code == 400
    assert incomplete.headers["Referrer-Policy"] == "same-origin"
    assert "code" in incomplete.context["password_form"].errors
    assert not StaffInvitation.objects.get().user.is_active


@pytest.mark.parametrize("required", [False, True])
def test_invitation_activates_once_with_effective_mfa_policy(store_and_issuer, required):
    store, issuer = store_and_issuer
    Organization.objects.filter(pk=store.organization_id).update(agent_mfa_required=required)
    token, invitation = issue(verified_client(issuer), store)
    client = Client()
    assert start(client, token).url == reverse("activate-staff-setup")
    page = client.get(reverse("activate-staff-setup"), secure=True)
    assert page.status_code == 200
    assert token.encode() not in page.content
    assert "no-store" in page.headers["Cache-Control"]
    seed = page.context["seed"]
    assert bool(seed) == required
    credential = secrets.token_urlsafe(24)
    payload = {"new_password1": credential, "new_password2": credential}
    fixed_now = timezone.now()
    setup = reverse("activate-staff-setup")
    with patch("shift_manager.accounts.invitations.timezone.now", return_value=fixed_now):
        if seed:
            assert client.post(setup, payload, secure=True).status_code == 400
            code = pyotp.TOTP(seed).at(fixed_now)
            invalid_code = "000000" if code != "000000" else "000001"
            invalid = client.post(setup, {**payload, "code": invalid_code}, secure=True)
            assert invalid.status_code == 400
            invitation.refresh_from_db()
            assert not invitation.used_at and not invitation.user.is_active
            assert not Factor.objects.filter(user=invitation.user).exists()
            payload["code"] = code
        response = client.post(setup, payload, secure=True)
    assert response.status_code == 200
    assert response.context["activated"]
    invitation.refresh_from_db()
    assert invitation.used_at and invitation.user.is_active
    assert invitation.user.check_password(credential)
    assert Factor.objects.filter(user=invitation.user).exists() == required
    assert "no-store" in response.headers["Cache-Control"]
    assert response.headers["Referrer-Policy"] == "no-referrer"
    codes = response.context["recovery_codes"]
    assert len(codes) == (8 if required else 0)
    if seed:
        assert seed.encode() not in response.content
    assert start(Client(), token).status_code == 400
    for replay in (client.get(setup, secure=True), client.post(setup, payload, secure=True)):
        assert replay.url == reverse("activate-staff")
        assert "no-store" in replay.headers["Cache-Control"]
        assert not any(code.encode() in replay.content for code in codes)
    assert sign_in(client, invitation.user, credential).url == reverse(
        "factor" if required else "home"
    )
    if seed:
        # The step used for enrollment must not authenticate a second request.
        with patch("shift_manager.accounts.factors.timezone.now", return_value=fixed_now):
            replay = client.post(reverse("factor"), {"code": payload["code"]}, secure=True)
        assert replay.status_code == 200
        assert SESSION_KEY not in client.session
        recovery = {"code": codes[0], "recovery": "on"}
        assert client.post(reverse("factor"), recovery, secure=True).url == reverse("home")
        assert SESSION_KEY in client.session


@pytest.mark.parametrize("revoked", ["expired", "grant", "issuer"])
def test_activation_rechecks_expiry_and_grants(store_and_issuer, revoked):
    store, issuer = store_and_issuer
    token, invitation = issue(verified_client(issuer), store)
    client = Client()
    assert start(client, token).url == reverse("activate-staff-setup")
    if revoked == "expired":
        StaffInvitation.objects.filter(pk=invitation.pk).update(expires_at=timezone.now())
    else:
        LocationGrant.objects.filter(
            user=issuer if revoked == "issuer" else invitation.user
        ).delete()
    assert client.get(reverse("activate-staff-setup"), secure=True).status_code == 400
    assert start(Client(), token).status_code == 400


def test_only_store_admin_with_real_recent_factor_can_issue_invitation(store_and_issuer):
    store, issuer = store_and_issuer
    route = reverse("invite-agent", args=[store.pk])
    data = {"username": "synthetic-invitee"}
    assert verified_client(issuer, age=301).post(route, data, secure=True).status_code == 403
    agent = User.objects.create_user(username="synthetic-agent")
    LocationGrant.objects.create(user=agent, location=store, role=LocationGrant.Role.AGENT)
    assert verified_client(agent).post(route, data, secure=True).status_code == 404
    assert not StaffInvitation.objects.exists()


def test_invitation_rechecks_factor_after_authentication_middleware(store_and_issuer):
    store, issuer = store_and_issuer
    client = verified_client(issuer)
    enroll(issuer)
    # Model the factor reset occurring after session middleware validated the old
    # marker but before the protected view acquired the issuer lock.
    with patch("shift_manager.accounts.sessions.session_factor_is_valid", return_value=True):
        response = client.post(
            reverse("invite-agent", args=[store.pk]),
            {"username": "synthetic-invitee"},
            secure=True,
        )
    assert response.status_code == 403
    assert not StaffInvitation.objects.exists()


def test_required_policy_at_redemption_overrides_optional_policy_at_exchange(store_and_issuer):
    store, issuer = store_and_issuer
    Organization.objects.filter(pk=store.organization_id).update(agent_mfa_required=False)
    token, invitation = issue(verified_client(issuer), store)
    client = Client()
    setup = reverse("activate-staff-setup")
    locks = []

    def record_locks(execute, sql, params, many, context):
        if "FOR UPDATE" in sql or "FOR NO KEY UPDATE" in sql:
            for model in (Location, Organization, User, StaffInvitation):
                if f'FROM "{model._meta.db_table}"' in sql:
                    locks.append(model)
        return execute(sql, params, many, context)

    with connection.execute_wrapper(record_locks):
        assert start(client, token).url == setup
    assert locks == [Location, Organization, User, StaffInvitation]
    assert client.get(setup, secure=True).context["seed"] is None
    Organization.objects.filter(pk=store.organization_id).update(agent_mfa_required=True)
    credential = secrets.token_urlsafe(24)
    assert (
        client.post(
            setup, {"new_password1": credential, "new_password2": credential}, secure=True
        ).url
        == setup
    )
    assert client.get(setup, secure=True).context["seed"]
    invitation.refresh_from_db()
    assert not invitation.user.is_active


def test_reissue_invalidates_old_link_and_open_setup_without_duplicating_identity(store_and_issuer):
    store, issuer = store_and_issuer
    admin = verified_client(issuer)
    original, old_invitation = issue(admin, store)
    opened = Client()
    assert start(opened, original).url == reverse("activate-staff-setup")
    replacement, new_invitation = issue(admin, store)
    assert replacement != original
    assert new_invitation.user_id == old_invitation.user_id
    assert new_invitation.pk != old_invitation.pk
    assert opened.get(reverse("activate-staff-setup"), secure=True).status_code == 400
    assert start(Client(), original).status_code == 400
    assert start(Client(), replacement).url == reverse("activate-staff-setup")
    grant = LocationGrant.objects.get(user=new_invitation.user)
    assert (grant.location, grant.role) == (store, LocationGrant.Role.AGENT)
    event = LocationGrantEvent.objects.get(subject=new_invitation.user)
    assert (event.actor, event.location, event.role, event.action) == (
        issuer,
        store,
        LocationGrant.Role.AGENT,
        LocationGrantEvent.Action.CREATED,
    )


@pytest.mark.django_db(transaction=True)
def test_concurrent_activation_has_one_winner(store_and_issuer):
    assert connection.vendor == "postgresql"
    store, issuer = store_and_issuer
    Organization.objects.filter(pk=store.organization_id).update(agent_mfa_required=False)
    token, invitation = issue(verified_client(issuer), store)
    clients = [Client(), Client()]
    for client in clients:
        assert start(client, token).url == reverse("activate-staff-setup")
    ready = Barrier(2, timeout=10)
    credentials = [secrets.token_urlsafe(24), secrets.token_urlsafe(24)]

    def complete(index):
        close_old_connections()
        try:
            ready.wait()
            password = credentials[index]
            response = clients[index].post(
                reverse("activate-staff-setup"),
                {"new_password1": password, "new_password2": password},
                secure=True,
                REMOTE_ADDR=f"192.0.2.{index + 1}",
            )
            return response.status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(complete, range(2)))
    assert sorted(results) == [200, 400]
    invitation.refresh_from_db()
    assert invitation.used_at
    assert invitation.user.is_active
    assert invitation.user.check_password(credentials[results.index(200)])
    assert not invitation.user.check_password(credentials[results.index(400)])


def test_recovery_allows_only_current_pending_identity_to_be_reissued(store_and_issuer):
    store, issuer = store_and_issuer
    admin = verified_client(issuer)
    original, invitation = issue(admin, store)
    opened = Client()
    assert start(opened, original).url == reverse("activate-staff-setup")
    reference = {"pending_invitations": _pending_invitation_reference()}
    assert reference["pending_invitations"] == [
        {"user_id": invitation.user_id, "store_id": store.pk, "issuer_id": issuer.pk}
    ]
    LocationGrant.objects.filter(user_id=invitation.user_id).delete()
    _reconcile_invitations(reference, {invitation.user_id, issuer.pk}, {store.pk})
    marker = StaffInvitation.objects.get(user_id=invitation.user_id)
    assert marker.recovery_reissue
    assert marker.token_digest != invitation.token_digest
    assert not LocationGrant.objects.filter(user_id=invitation.user_id).exists()
    assert start(Client(), original).status_code == 400
    assert opened.get(reverse("activate-staff-setup"), secure=True).status_code == 400
    outside = Location.objects.create(
        organization=Organization.objects.create(name="Synthetic outside"), name="Other"
    )
    outsider = User.objects.create_user(username="synthetic-other-admin")
    LocationGrant.objects.create(
        user=outsider, location=outside, role=LocationGrant.Role.LOCATION_ADMIN
    )
    other_admin = verified_client(outsider)
    for target, status in ((store, 404), (outside, 400)):
        denied = other_admin.post(
            reverse("invite-agent", args=[target.pk]),
            {"username": invitation.user.username},
            secure=True,
        )
        assert denied.status_code == status
    assert StaffInvitation.objects.get(user_id=invitation.user_id).pk == marker.pk
    assert not LocationGrant.objects.filter(user_id=invitation.user_id).exists()
    assert LocationGrantEvent.objects.filter(subject_id=invitation.user_id).count() == 1
    replacement, new = issue(admin, store)
    assert new.user_id == invitation.user_id
    assert not new.recovery_reissue
    grant = LocationGrant.objects.get(user=new.user)
    assert (grant.location, grant.role) == (store, LocationGrant.Role.AGENT)
    events = LocationGrantEvent.objects.filter(subject=new.user).values_list(
        "actor_id", "location_id", "role", "action"
    )
    expected = (issuer.pk, store.pk, LocationGrant.Role.AGENT, LocationGrantEvent.Action.CREATED)
    assert list(events) == [expected, expected]
    assert start(Client(), replacement).url == reverse("activate-staff-setup")


def test_recovery_does_not_make_revoked_or_unproven_accounts_reissuable(store_and_issuer):
    store, issuer = store_and_issuer
    admin = verified_client(issuer)
    _, invitation = issue(admin, store)
    LocationGrant.objects.filter(user_id=invitation.user_id).delete()
    reference = {"pending_invitations": _pending_invitation_reference()}
    assert reference["pending_invitations"] == []
    _reconcile_invitations(reference, {invitation.user_id, issuer.pk}, {store.pk})
    assert not StaffInvitation.objects.filter(user_id=invitation.user_id).exists()
    response = admin.post(
        reverse("invite-agent", args=[store.pk]),
        {"username": invitation.user.username},
        secure=True,
    )
    assert response.status_code == 400
    assert not LocationGrant.objects.filter(user_id=invitation.user_id).exists()


@pytest.mark.django_db(transaction=True)
def test_concurrent_reissue_and_completion_have_consistent_result(store_and_issuer):
    assert connection.vendor == "postgresql"
    store, issuer = store_and_issuer
    Organization.objects.filter(pk=store.organization_id).update(agent_mfa_required=False)
    admin = verified_client(issuer)
    token, invitation = issue(admin, store)
    opened = Client()
    assert start(opened, token).url == reverse("activate-staff-setup")
    ready = Barrier(2, timeout=10)
    password = secrets.token_urlsafe(24)

    def complete():
        close_old_connections()
        try:
            ready.wait()
            response = opened.post(
                reverse("activate-staff-setup"),
                {"new_password1": password, "new_password2": password},
                secure=True,
            )
            return response.status_code
        finally:
            connections.close_all()

    def replace():
        close_old_connections()
        try:
            ready.wait()
            response = admin.post(
                reverse("invite-agent", args=[store.pk]),
                {"username": invitation.user.username},
                secure=True,
            )
            return response.status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        completion = pool.submit(complete)
        replacement = pool.submit(replace)
        completed, replaced = completion.result(), replacement.result()
    assert sorted((completed, replaced)) == [200, 400]
    current = StaffInvitation.objects.get(user_id=invitation.user_id)
    assert LocationGrant.objects.filter(user_id=invitation.user_id).count() == 1
    if completed == 200:
        assert current.pk == invitation.pk
        assert current.used_at and current.user.is_active
        assert current.user.check_password(password)
    else:
        assert current.pk != invitation.pk
        assert current.used_at is None and not current.user.is_active
        assert not current.user.has_usable_password()


def test_invitation_return_link_is_issuer_only(store_and_issuer):
    store, issuer = store_and_issuer
    admin = verified_client(issuer)
    route = reverse("invite-agent", args=[store.pk])
    link = f'href="{reverse("manage-staff", args=[store.pk])}"'
    page = admin.get(route, secure=True)
    assert page.status_code == 200 and link in page.text
    invalid = admin.post(route, {"username": ""}, secure=True)
    assert invalid.status_code == 400 and link in invalid.text
    public = Client().get(reverse("activate-staff"), secure=True)
    assert public.status_code == 200 and link not in public.text
    assert not StaffInvitation.objects.exists()
