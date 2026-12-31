"""Verify the shell offers only existing destinations within effective scope."""

import pytest
from django.template.loader import render_to_string
from django.test import RequestFactory
from django.urls import resolve, reverse

from shift_manager.accounts.models import Location, LocationGrant, Organization, User
from shift_manager.shell import home, navigation

pytestmark = pytest.mark.django_db
Role = LocationGrant.Role


@pytest.fixture
def scope():
    organization = Organization.objects.create(name="Synthetic organization")
    store = Location.objects.create(organization=organization, name="Synthetic store")
    other = Location.objects.create(organization=organization, name="Other store")
    return User.objects.create_user(username="synthetic-navigation"), store, other


def shell_context(user, path):
    request = RequestFactory().get(path)
    request.user = user
    request.resolver_match = resolve(request.path)
    return navigation(request)


@pytest.mark.parametrize(
    ("role", "routes"),
    [
        (Role.AGENT, ["location-queue", "my-follow-up-agenda", "my-visits", "daily-report"]),
        (
            Role.LOCATION_ADMIN,
            [
                "location-queue",
                "manage-staff",
                "store-follow-up-agenda",
                "daily-report",
                "queue-locations",
            ],
        ),
        (Role.COORDINATOR, ["location-queue", "daily-report", "queue-locations"]),
    ],
)
def test_location_navigation(scope, role, routes):
    user, store, other = scope
    LocationGrant.objects.create(user=user, location=store, role=role)
    queue = reverse("location-queue", args=[store.pk])
    context = shell_context(user, queue)
    assert context["shell_agent"] == (role == Role.AGENT)
    assert context["shell_agenda_visible"] == (role in {Role.AGENT, Role.LOCATION_ADMIN})
    assert context["shell_pending_visible"] == (role == Role.AGENT)
    assert context["shell_store"] == store
    assert [
        resolve(link["href"].split("?")[0]).url_name for link in context["shell_links"]
    ] == routes
    assert [link["href"] for link in context["shell_links"] if link["current"]] == [queue]
    assert shell_context(user, reverse("location-queue", args=[other.pk]))["shell_store"] is None


def test_single_agent_home_and_pending_visibility(scope):
    user, store, _ = scope
    LocationGrant.objects.create(user=user, location=store, role=Role.AGENT)
    request = RequestFactory().get("/")
    request.user = user
    assert home(request)["Location"] == reverse("location-queue", args=[store.pk])

    pending = reverse("my-visits", args=[store.pk]) + "?pending=1"
    assert [
        link["href"] for link in shell_context(user, pending)["shell_links"] if link["current"]
    ] == [pending]

    store.organization.hidden_visit_fields = ["next_contact"]
    store.organization.save()
    context = shell_context(user, pending)
    links = context["shell_links"]
    assert not context["shell_agenda_visible"]
    assert context["shell_pending_visible"]
    assert pending in {link["href"] for link in links}
    assert reverse("my-follow-up-agenda", args=[store.pk]) not in {link["href"] for link in links}
    store.organization.hidden_visit_fields = ["follow_up"]
    store.organization.save()
    context = shell_context(user, pending)
    assert not context["shell_agenda_visible"]
    assert not context["shell_pending_visible"]


def test_handover_navigation_keeps_operational_and_staff_context(scope):
    user, store, _ = scope
    for role in (Role.AGENT, Role.LOCATION_ADMIN):
        LocationGrant.objects.create(user=user, location=store, role=role)
    task = reverse("my-follow-up", args=[store.pk, 1])
    pending = reverse("my-visits", args=[store.pk]) + "?pending=1"
    staff = reverse("manage-staff", args=[store.pk])
    agenda = reverse("my-follow-up-agenda", args=[store.pk])
    for path, target in (
        (task, pending),
        (task + "?origin=agenda&day=2026-12-31", agenda),
        (reverse("unassigned-follow-ups", args=[store.pk]), staff),
    ):
        links = shell_context(user, path)["shell_links"]
        assert [link["href"] for link in links if link["current"]] == [target]


def test_platform_and_mixed_scopes_follow_effective_grants(scope):
    user, store, other = scope
    assert shell_context(user, "/")["shell_links"] == []
    user.is_superuser = True
    assert [link["href"] for link in shell_context(user, "/")["shell_links"]] == [
        reverse("platform-organizations")
    ]
    user.is_superuser = False
    agent = LocationGrant.objects.create(user=user, location=store, role=Role.AGENT)
    LocationGrant.objects.create(user=user, location=other, role=Role.LOCATION_ADMIN)
    queue = reverse("location-queue", args=[store.pk])
    context = shell_context(user, queue)
    assert context["shell_choose_scope"]
    assert not context["shell_team_link"]
    user._session_agent_grants = {agent.pk}
    context = shell_context(user, queue)
    assert not context["shell_choose_scope"]
    assert not context["shell_team_link"]
    assert shell_context(user, reverse("manage-staff", args=[other.pk]))["shell_store"] is None


@pytest.mark.parametrize(
    ("roles", "route", "expected_primary", "expected_personal"),
    [
        ((Role.LOCATION_ADMIN,), "location-queue", True, False),
        ((Role.LOCATION_ADMIN,), "manage-staff", True, False),
        ((Role.AGENT,), "location-queue", False, False),
        ((Role.COORDINATOR,), "location-queue", False, False),
        ((Role.AGENT, Role.LOCATION_ADMIN), "location-queue", False, True),
        ((Role.AGENT, Role.LOCATION_ADMIN), "manage-staff", True, False),
    ],
)
def test_staff_destination_is_not_duplicated(
    scope, roles, route, expected_primary, expected_personal
):
    user, store, _ = scope
    for role in roles:
        LocationGrant.objects.create(user=user, location=store, role=role)
    path = reverse(route, args=[store.pk])
    staff = reverse("manage-staff", args=[store.pk])
    request = RequestFactory().get(path)
    request.user = user
    request.resolver_match = resolve(path)
    context = navigation(request)
    content = render_to_string("shell.html", {**context, "user": user, "request": request})
    assert (staff in {link["href"] for link in context["shell_links"]}) == expected_primary
    assert content.count(f'href="{staff}"') == int(expected_primary or expected_personal)
    if expected_personal:
        assert staff in content.split('class="menu-panel"', 1)[1]


@pytest.mark.parametrize("role", [Role.LOCATION_ADMIN, Role.COORDINATOR])
def test_single_administrative_grant_home_opens_authorized_queue(scope, role):
    user, store, other = scope
    grant = LocationGrant.objects.create(user=user, location=store, role=role)
    request = RequestFactory().get("/")
    request.user = user
    response = home(request)
    assert response.status_code == 302
    assert response["Location"] == reverse("location-queue", args=[store.pk])
    assert "no-store" in response.headers["Cache-Control"]

    second = LocationGrant.objects.create(user=user, location=other, role=role)
    assert home(request).status_code == 200
    second.delete()
    mixed = LocationGrant.objects.create(user=user, location=store, role=Role.AGENT)
    assert home(request).status_code == 200
    mixed.delete()
    user.is_superuser = True
    assert home(request).status_code == 200
    user.is_superuser = False
    user._session_agent_grants = set()
    assert home(request).status_code == 200
    del user._session_agent_grants
    grant.delete()
    assert home(request).status_code == 200
