"""Exercise optional closure and the personal-data boundary through the actual views."""

import pytest
from cryptography.fernet import Fernet
from django.db import DatabaseError, connection
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.test import Client
from django.urls import reverse

from shift_manager.accounts.factors import enroll
from shift_manager.accounts.models import Location, LocationGrant, Organization, User
from shift_manager.accounts.sessions import VERIFIED, session_time
from shift_manager.queue.details import FIELD_LABELS
from shift_manager.queue.models import ServiceCategory, VisitDetails
from shift_manager.queue.service import enqueue, start_service, transfer_service


def sign_in(actor, *, age=0):
    enroll(actor)
    actor.refresh_from_db()
    client = Client()
    client.force_login(actor)
    session = client.session
    now = session_time()
    session[VERIFIED] = {
        "start": now - age,
        "seen": now,
        "generation": str(actor.factor.generation),
    }
    session.save()
    return client


@pytest.fixture
def scenario(settings):
    settings.MFA_KEY = Fernet.generate_key().decode("ascii")
    parent = Organization.objects.create(name="Synthetic A")
    outside = Organization.objects.create(name="Synthetic B")
    store = Location.objects.create(organization=parent, name="Synthetic North")
    other = Location.objects.create(organization=outside, name="Synthetic West")
    staff = [User.objects.create_user(username=f"synthetic-agent-{i}") for i in range(2)]
    for actor in staff:
        LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    return store, other, *staff


@pytest.mark.django_db
def test_empty_closure_and_business_validation_keep_visit_history(scenario):
    store, other, actor, colleague = scenario
    client = sign_in(actor)
    unauthorized = sign_in(colleague)
    other_category = ServiceCategory.objects.create(
        organization=other.organization, name="Synthetic outside"
    )
    category = ServiceCategory.objects.create(
        organization=store.organization, name="Synthetic sale"
    )
    visit = enqueue(actor, store.pk)
    intervention = start_service(actor, store.pk)
    path = reverse("close-visit-details", args=[store.pk, visit.pk, intervention.pk])

    assert unauthorized.get(path, secure=True).status_code == 404
    assert client.get(path, secure=True).status_code == 200
    invalid = {"customer_type": "residential", "document_type": "cif"}
    assert client.post(path, invalid, secure=True).status_code == 400
    assert client.post(path, {"document_type": "cif"}, secure=True).status_code == 400
    assert client.post(path, {"category": other_category.pk}, secure=True).status_code == 400
    intervention.refresh_from_db()
    assert intervention.ended_at is None
    assert client.post(path, {}, secure=True).status_code == 302
    assert not VisitDetails.objects.exists()

    second = enqueue(actor, store.pk)
    intervention = start_service(actor, store.pk)
    path = reverse("close-visit-details", args=[store.pk, second.pk, intervention.pk])
    data = {
        "customer_type": "business",
        "category": category.pk,
        "customer_name": "Fictional Company",
        "document_type": "cif",
        "document_number": "FICTICIO-11",
        "phone": "+000000000",
        "email": "fictional@example.invalid",
        "notes": "<b>Synthetic note</b>",
        "follow_up": "on",
        "next_contact": "2027-01-02",
    }
    assert client.post(path, data, secure=True).status_code == 302
    assert client.post(path, data, secure=True).status_code == 409
    assert VisitDetails.objects.count() == 1
    second.refresh_from_db()
    assert second.service_category == category
    assert second.details.document_number == "FICTICIO-11"
    assert second.details.next_contact.isoformat() == "2027-01-02"
    private = reverse("my-visit", args=[store.pk, intervention.pk])
    page = client.get(private, secure=True)
    assert b"fictional@example.invalid" in page.content
    assert b"&lt;b&gt;Synthetic note&lt;/b&gt;" in page.content
    assert "no-store" in page.headers["Cache-Control"]
    assert unauthorized.get(private, secure=True).status_code == 404
    snapshot = client.get(f"/queue/{store.pk}/snapshot/", secure=True)
    assert b"fictional@example.invalid" not in snapshot.content
    assert b"FICTICIO-11" not in snapshot.content
    assert b"Fictional Company" not in snapshot.content
    LocationGrant.objects.filter(user=actor, location=store).delete()
    assert client.get(private, secure=True).status_code == 403


@pytest.mark.django_db
def test_transfer_keeps_old_intervention_without_exposing_closing_details(scenario):
    store, _, actor, colleague = scenario
    first = sign_in(actor)
    second = sign_in(colleague)
    visit = enqueue(actor, store.pk)
    old = start_service(actor, store.pk)
    current = transfer_service(
        actor, store.pk, entry_id=visit.pk, interaction_id=old.pk, recipient_id=colleague.pk
    )
    old_close = reverse("close-visit-details", args=[store.pk, visit.pk, old.pk])
    assert first.post(old_close, {"notes": "Stale synthetic notes"}, secure=True).status_code == 409
    close = reverse("close-visit-details", args=[store.pk, visit.pk, current.pk])
    assert (
        second.post(
            close, {"notes": "Private synthetic notes", "follow_up": "on"}, secure=True
        ).status_code
        == 302
    )
    old_url = reverse("my-visit", args=[store.pk, old.pk])
    new_url = reverse("my-visit", args=[store.pk, current.pk])
    assert b"Private synthetic notes" not in first.get(old_url, secure=True).content
    assert first.get(new_url, secure=True).status_code == 404
    assert b"Private synthetic notes" in second.get(new_url, secure=True).content
    listed = reverse("my-visits", args=[store.pk]) + "?pending=1"
    assert new_url.encode() in second.get(listed, secure=True).content
    assert old_url.encode() not in first.get(listed, secure=True).content


@pytest.mark.django_db
def test_only_platform_admin_configures_fields_and_capture_obeys_current_configuration(scenario):
    store, other, actor, _ = scenario
    root = User.objects.create_user(username="synthetic-root", is_superuser=True)
    client = sign_in(actor)
    expired = sign_in(root, age=301)
    path = reverse("visit-fields", args=[store.organization_id])
    visible = {"visible": [name for name in FIELD_LABELS if name not in ("email", "category")]}
    assert client.post(path, visible, secure=True).status_code == 404
    assert expired.post(path, visible, secure=True).status_code == 403
    client_admin = sign_in(root)
    assert client_admin.post(path, {"visible": ["unknown"]}, secure=True).status_code == 400
    assert client_admin.post(path, visible, secure=True).status_code == 302
    assert not other.organization.hidden_visit_fields
    queue = f"/queue/{store.pk}/"
    assert b'name="category"' not in client.get(queue, secure=True).content
    category = ServiceCategory.objects.create(organization=store.organization, name="Synthetic")
    assert (
        client.post(queue, {"action": "enqueue", "category": category.pk}, secure=True).status_code
        == 400
    )
    ticket = enqueue(actor, store.pk)
    intervention = start_service(actor, store.pk)
    close = reverse("close-visit-details", args=[store.pk, ticket.pk, intervention.pk])
    assert b'name="email"' not in client.get(close, secure=True).content
    assert (
        client.post(close, {"email": "fictional@example.invalid"}, secure=True).status_code == 302
    )
    assert not VisitDetails.objects.exists()


@pytest.mark.django_db
def test_database_failure_rolls_back_closure_and_hides_submitted_values(scenario, monkeypatch):
    store, _, actor, _ = scenario
    client = sign_in(actor)
    ticket = enqueue(actor, store.pk)
    intervention = start_service(actor, store.pk)
    url = reverse("close-visit-details", args=[store.pk, ticket.pk, intervention.pk])

    def fail(*args, **kwargs):
        raise DatabaseError("Rejected row contained PRIVATE-SYNTHETIC")

    monkeypatch.setattr(VisitDetails, "save", fail)
    response = client.post(url, {"notes": "PRIVATE-SYNTHETIC"}, secure=True)
    assert response.status_code == 503
    assert b"PRIVATE-SYNTHETIC" not in response.content
    assert response.wsgi_request.sensitive_post_parameters == "__ALL__"
    assert not VisitDetails.objects.exists()
    intervention.refresh_from_db()
    assert intervention.ended_at is None


@pytest.mark.django_db(transaction=True)
def test_downgrade_preserves_field_visibility(scenario):
    store, _, _, _ = scenario
    organization = store.organization
    organization.hidden_visit_fields = ["email"]
    organization.save(update_fields=["hidden_visit_fields"])
    try:
        with pytest.raises(IrreversibleError, match="field visibility"):
            MigrationExecutor(connection).migrate([("accounts", "0006_audit_administrative_roles")])
    finally:
        restore = MigrationExecutor(connection)
        restore.migrate(restore.loader.graph.leaf_nodes())
    organization.refresh_from_db()
    assert organization.hidden_visit_fields == ["email"]
