"""Verify the shell offers only existing destinations within effective scope."""

import pytest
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
