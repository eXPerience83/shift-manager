"""Exercise optional closure and the personal-data boundary through the actual views."""

import re

import pytest
from cryptography.fernet import Fernet
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, connection
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from queue_support import creation_command, enqueue_synthetic, start_synthetic

from shift_manager.accounts.factors import enroll
from shift_manager.accounts.models import Location, LocationGrant, Organization, User
from shift_manager.accounts.sessions import VERIFIED, session_time
from shift_manager.queue.details import FIELD_LABELS, VisitForm
from shift_manager.queue.models import Carrier, FollowUpEvent, ServiceCategory, VisitDetails
from shift_manager.queue.service import QueueConflict, transfer_service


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
    parent = Organization.objects.create(name="Synthetic A", report_mode=1)
    outside = Organization.objects.create(name="Synthetic B", report_mode=1)
    store = Location.objects.create(organization=parent, name="Synthetic North")
    ServiceCategory.objects.create(organization=parent, name="Synthetic reason")
    other = Location.objects.create(organization=outside, name="Synthetic West")
    staff = [User.objects.create_user(username=f"synthetic-agent-{i}") for i in range(2)]
    for actor in staff:
        LocationGrant.objects.create(user=actor, location=store, role=LocationGrant.Role.AGENT)
    return store, other, *staff


def visit_reason(store):
    return ServiceCategory.objects.get(organization=store.organization, name="Synthetic reason")


def post_completion(client, store, path, data, **request_options):
    page = client.get(path, **request_options)
    revision = page.context.get("revision", "") if page.context else ""
    payload = {"category": visit_reason(store).pk, "revision": revision, **data}
    return client.post(path, payload, **request_options)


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
    visit = enqueue_synthetic(actor, store.pk)
    intervention = start_synthetic(actor, store.pk)
    path = reverse("close-visit-details", args=[store.pk, visit.pk, intervention.pk])

    assert unauthorized.get(path, secure=True).status_code == 404
    assert client.get(path, secure=True).status_code == 200
    invalid = {"customer_type": "residential", "document_type": "cif"}
    assert post_completion(client, store, path, invalid, secure=True).status_code == 400
    assert (
        post_completion(client, store, path, {"document_type": "cif"}, secure=True).status_code
        == 400
    )
    assert (
        post_completion(
            client, store, path, {"category": other_category.pk}, secure=True
        ).status_code
        == 400
    )
    intervention.refresh_from_db()
    assert intervention.ended_at is None
    assert post_completion(client, store, path, {}, secure=True).status_code == 302
    assert not VisitDetails.objects.exists()

    second = enqueue_synthetic(actor, store.pk)
    intervention = start_synthetic(actor, store.pk)
    path = reverse("close-visit-details", args=[store.pk, second.pk, intervention.pk])
    data = {
        "customer_type": "business",
        "category": category.pk,
        "customer_name": "Fictional Company",
        "document_type": "cif",
        "document_number": "A00000000",
        "phone": "+12025550123",
        "email": "fictional@example.invalid",
        "notes": "<b>Synthetic note</b>",
        "follow_up": "on",
        "next_contact": "2027-01-02",
    }
    assert post_completion(client, store, path, data, secure=True).status_code == 302
    assert post_completion(client, store, path, data, secure=True).status_code == 409
    assert VisitDetails.objects.count() == 1
    second.refresh_from_db()
    assert second.service_category == category
    assert second.details.document_number == "A00000000"
    assert second.details.next_contact.isoformat() == "2027-01-02"
    private = reverse("my-visit", args=[store.pk, intervention.pk])
    page = client.get(private, secure=True)
    assert b"fictional@example.invalid" in page.content
    assert b"&lt;b&gt;Synthetic note&lt;/b&gt;" in page.content
    assert "no-store" in page.headers["Cache-Control"]
    assert unauthorized.get(private, secure=True).status_code == 404
    snapshot = client.get(f"/queue/{store.pk}/snapshot/", secure=True)
    assert b"fictional@example.invalid" not in snapshot.content
    assert b"A00000000" not in snapshot.content
    assert b"Fictional Company" not in snapshot.content
    LocationGrant.objects.filter(user=actor, location=store).delete()
    assert client.get(private, secure=True).status_code == 403


@pytest.mark.django_db
def test_visit_notes_share_500_character_form_and_browser_limits(scenario):
    store, _, actor, _ = scenario
    client = sign_in(actor)
    empty_visit = enqueue_synthetic(actor, store.pk)
    interaction = start_synthetic(actor, store.pk)
    url = reverse("close-visit-details", args=[store.pk, empty_visit.pk, interaction.pk])

    page = client.get(url, secure=True)
    assert b'data-character-limit="500"' in page.content
    assert b'maxlength="500"' not in page.content
    assert b'id="id_notes-counter"' in page.content
    assert b"data-character-counter" in page.content
    assert b'aria-live="polite"' in page.content

    oversized = "📞" * 501
    invalid = post_completion(client, store, url, {"notes": oversized}, secure=True)
    assert invalid.status_code == 400
    assert invalid.context["form"]["notes"].value() == oversized
    assert not VisitDetails.objects.exists()
    interaction.refresh_from_db()
    assert interaction.ended_at is None

    accepted = post_completion(client, store, url, {"notes": "📞" * 500}, secure=True)
    assert accepted.status_code == 302
    saved = VisitDetails.objects.get(entry=empty_visit)
    assert len(saved.notes) == 500

    trailing_space_visit = enqueue_synthetic(actor, store.pk)
    trailing_space_interaction = start_synthetic(actor, store.pk)
    trailing_space_url = reverse(
        "close-visit-details",
        args=[store.pk, trailing_space_visit.pk, trailing_space_interaction.pk],
    )
    accepted_with_trailing_space = post_completion(
        client, store, trailing_space_url, {"notes": "x" * 500 + " "}, secure=True
    )
    assert accepted_with_trailing_space.status_code == 302
    saved_with_trailing_space = VisitDetails.objects.get(entry=trailing_space_visit)
    assert saved_with_trailing_space.notes == "x" * 500


@pytest.mark.django_db
def test_multiline_note_limit_matches_textarea_value_and_preserves_rejected_text(scenario):
    store, _, actor, _ = scenario
    client = sign_in(actor)
    accepted_visit = enqueue_synthetic(actor, store.pk)
    accepted_interaction = start_synthetic(actor, store.pk)
    accepted_url = reverse(
        "close-visit-details", args=[store.pk, accepted_visit.pk, accepted_interaction.pk]
    )
    submitted = "x" * 498 + "\r\n" + "y"
    assert len(submitted) == 501
    response = post_completion(client, store, accepted_url, {"notes": submitted}, secure=True)
    assert response.status_code == 302
    saved = VisitDetails.objects.get(entry=accepted_visit)
    assert saved.notes == "x" * 498 + "\n" + "y"
    assert len(saved.notes) == 500

    rejected_visit = enqueue_synthetic(actor, store.pk)
    rejected_interaction = start_synthetic(actor, store.pk)
    rejected_url = reverse(
        "close-visit-details", args=[store.pk, rejected_visit.pk, rejected_interaction.pk]
    )
    rejected_text = "x" * 499 + "\r\n" + "y"
    invalid = post_completion(client, store, rejected_url, {"notes": rejected_text}, secure=True)
    assert invalid.status_code == 400
    assert invalid.context["form"]["notes"].value() == rejected_text
    assert not VisitDetails.objects.filter(entry=rejected_visit).exists()
    rejected_interaction.refresh_from_db()
    assert rejected_interaction.ended_at is None


@pytest.mark.django_db(transaction=True)
def test_database_rejects_direct_visit_notes_over_500_characters(scenario):
    store, _, actor, _ = scenario
    entry = enqueue_synthetic(actor, store.pk)

    with pytest.raises(IntegrityError):
        VisitDetails.objects.create(entry=entry, notes="x" * 501)


@pytest.mark.django_db(transaction=True)
def test_notes_migration_refuses_overlong_existing_rows_without_truncating(scenario):
    store, _, actor, _ = scenario
    entry = enqueue_synthetic(actor, store.pk)
    previous = ("queue", "0006_visit_privacy")
    latest = ("queue", "0007_visit_notes_500")
    executor = MigrationExecutor(connection)
    executor.migrate([previous])
    old = executor.loader.project_state([previous]).apps.get_model("queue", "VisitDetails")
    oversized = "📞" * 501
    row = None
    try:
        row = old.objects.create(entry_id=entry.pk, notes=oversized)
        with pytest.raises(RuntimeError, match="1 existing rows exceed it"):
            MigrationExecutor(connection).migrate([latest])
        assert old.objects.get(pk=row.pk).notes == oversized
    finally:
        if row is not None:
            # Remove only this test's synthetic oversized fixture before restoring the schema.
            old.objects.filter(pk=row.pk).delete()
        restore = MigrationExecutor(connection)
        restore.migrate(restore.loader.graph.leaf_nodes())


@pytest.mark.django_db
def test_follow_up_accepts_500_unicode_note_characters(scenario):
    store, _, _, _ = scenario
    valid_note = "Confirmar 📞" + "x" * 489
    assert len(valid_note) == 500
    valid = VisitForm(
        data={
            "category": visit_reason(store).pk,
            "phone": "+34600000000",
            "notes": valid_note,
            "follow_up": "on",
        },
        organization=store.organization,
    )
    assert valid.is_valid(), valid.errors

    invalid = VisitForm(
        data={
            "category": visit_reason(store).pk,
            "phone": "+34600000000",
            "notes": valid_note + "x",
            "follow_up": "on",
        },
        organization=store.organization,
    )
    assert not invalid.is_valid()
    assert "notes" in invalid.errors


@pytest.mark.django_db
def test_transfer_keeps_old_intervention_without_exposing_closing_details(scenario):
    store, _, actor, colleague = scenario
    colleague.set_password("Synthetic-sign-in-only-for-transfer-tests")
    colleague.save(update_fields=["password"])
    first = sign_in(actor)
    second = sign_in(colleague)
    visit = enqueue_synthetic(actor, store.pk)
    old = start_synthetic(actor, store.pk)
    current = transfer_service(
        actor, store.pk, entry_id=visit.pk, interaction_id=old.pk, recipient_id=colleague.pk
    )
    old_close = reverse("close-visit-details", args=[store.pk, visit.pk, old.pk])
    assert first.post(old_close, {"notes": "Stale synthetic notes"}, secure=True).status_code == 409
    close = reverse("close-visit-details", args=[store.pk, visit.pk, current.pk])
    assert (
        post_completion(
            second,
            store,
            close,
            {"notes": "Private synthetic notes", "follow_up": "on", "phone": "+12025550123"},
            secure=True,
        ).status_code
        == 302
    )
    old_url = reverse("my-visit", args=[store.pk, old.pk])
    new_url = reverse("my-visit", args=[store.pk, current.pk])
    assert b"Private synthetic notes" not in first.get(old_url, secure=True).content
    assert first.get(new_url, secure=True).status_code == 404
    assert b"Private synthetic notes" in second.get(new_url, secure=True).content
    listed = reverse("my-visits", args=[store.pk]) + "?pending=1"
    task = reverse("my-follow-up", args=[store.pk, current.pk])
    assert task.encode() in second.get(listed, secure=True).content
    assert old_url.encode() not in first.get(listed, secure=True).content


@pytest.mark.django_db
def test_active_visit_form_offers_one_finish_and_transfer_keeps_unsaved_details_local(scenario):
    store, other, actor, colleague = scenario
    client = sign_in(actor)
    colleague.set_password("Synthetic-sign-in-only-for-transfer-tests")
    colleague.save(update_fields=["password"])
    recipient_client = sign_in(colleague)
    outsider = User.objects.create_user(username="synthetic-outside-agent")
    outsider.set_password("Synthetic-outside-transfer-test")
    outsider.save(update_fields=["password"])
    LocationGrant.objects.create(user=outsider, location=other, role=LocationGrant.Role.AGENT)
    sign_in(outsider)
    ticket = enqueue_synthetic(actor, store.pk)
    interaction = start_synthetic(actor, store.pk)
    path = reverse("close-visit-details", args=[store.pk, ticket.pk, interaction.pk])

    page = client.get(path, secure=True)
    assert page.status_code == 200
    assert page.content.count(b">Finish</button>") == 1
    assert b'aria-controls="visit-transfer" aria-expanded="false"' in page.content
    assert b'name="recipient"' in page.content
    assert b'name="action" value="transfer"' in page.content
    assert b'name="action" value="finish"' in page.content
    assert b"synthetic-outside-agent" not in page.content
    revision = page.context["revision"]

    rejected = client.post(
        path,
        {
            "action": "transfer",
            "revision": revision,
            "recipient": outsider.pk,
            "category": visit_reason(store).pk,
            "customer_name": "Fictional unsaved name",
            "notes": "Fictional unsaved note",
        },
        secure=True,
    )
    assert rejected.status_code == 400
    assert rejected.context["form"]["customer_name"].value() == "Fictional unsaved name"
    assert rejected.context["form"]["notes"].value() == "Fictional unsaved note"
    interaction.refresh_from_db()
    assert interaction.ended_at is None
    assert not VisitDetails.objects.filter(entry=ticket).exists()

    transferred = client.post(
        path,
        {
            "action": "transfer",
            "revision": revision,
            "recipient": colleague.pk,
            "category": "",
            "email": "invalid-email",
            "customer_name": "Fictional unsaved name",
            "notes": "Fictional unsaved note",
        },
        secure=True,
    )
    assert transferred.status_code == 302
    interaction.refresh_from_db()
    current = ticket.interactions.get(ended_at__isnull=True)
    assert interaction.transferred and current.agent_id == colleague.pk
    assert not VisitDetails.objects.filter(entry=ticket).exists()
    assert client.get(path, secure=True).status_code == 409
    received = recipient_client.get(
        reverse("close-visit-details", args=[store.pk, ticket.pk, current.pk]), secure=True
    )
    assert received.status_code == 200
    assert b"Fictional unsaved" not in received.content
    assert b"invalid-email" not in received.content


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("error_type", "expected_status"), [(QueueConflict, 409), (ValidationError, 400)]
)
def test_transfer_errors_remain_visible_without_recipients(
    scenario, monkeypatch, error_type, expected_status
):
    store, _, actor, colleague = scenario
    client = sign_in(actor)
    colleague.set_password("Synthetic-sign-in-only-for-transfer-tests")
    colleague.save(update_fields=["password"])
    sign_in(colleague)
    ticket = enqueue_synthetic(actor, store.pk)
    interaction = start_synthetic(actor, store.pk)
    path = reverse("close-visit-details", args=[store.pk, ticket.pk, interaction.pk])
    revision = client.get(path, secure=True).context["revision"]
    message = "Synthetic transfer rejection"

    def reject(*args, **kwargs):
        raise error_type(message)

    data = {
        "action": "transfer",
        "revision": revision,
        "recipient": colleague.pk,
        "email": "invalid-email",
        "notes": "Fictional correctable draft",
    }
    with monkeypatch.context() as patch:
        patch.setattr("shift_manager.queue.details.transfer_service", reject)
        response = client.post(path, data, secure=True)
    assert response.status_code == expected_status
    assert message.encode() in response.content
    assert response.context["form"].errors["email"]
    assert response.context["form"]["notes"].value() == data["notes"]

    LocationGrant.objects.filter(user=colleague, location=store).delete()
    response = client.post(path, data, secure=True)
    assert response.status_code == 400
    assert not response.context["transfer_available"]
    assert response.context["transfer_form"].errors["recipient"][0] in response.content.decode()
    assert b'value="transfer"' not in response.content
    assert b'aria-controls="visit-transfer"' not in response.content
    assert response.context["form"]["notes"].value() == data["notes"]
    assert not VisitDetails.objects.filter(entry=ticket).exists()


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
    assert b'name="category"' in client.get(queue, secure=True).content
    category = ServiceCategory.objects.create(organization=store.organization, name="Synthetic")
    assert (
        client.post(queue, creation_command(client, queue, category.pk), secure=True).status_code
        == 302
    )
    ticket = store.queueentry_set.get(service_category=category)
    intervention = start_synthetic(actor, store.pk)
    close = reverse("close-visit-details", args=[store.pk, ticket.pk, intervention.pk])
    assert b'name="email"' not in client.get(close, secure=True).content
    assert b'name="category"' in client.get(close, secure=True).content
    assert (
        post_completion(
            client, store, close, {"email": "fictional@example.invalid"}, secure=True
        ).status_code
        == 302
    )
    assert not VisitDetails.objects.exists()


@pytest.mark.django_db
def test_carrier_is_manual_scoped_and_keeps_the_label_after_catalog_changes(scenario):
    store, other, actor, _ = scenario
    client = sign_in(actor)
    carrier = Carrier.objects.create(organization=store.organization, name="Synthetic network")
    Carrier.objects.create(organization=other.organization, name="Outside network")
    Carrier.objects.create(organization=store.organization, name="Legacy\nnetwork")
    ticket = enqueue_synthetic(actor, store.pk)
    intervention = start_synthetic(actor, store.pk)
    close = reverse("close-visit-details", args=[store.pk, ticket.pk, intervention.pk])
    page = client.get(close, secure=True)
    assert not page.context["form"]["carrier"].value()
    assert b"Synthetic network" in page.content and b"Outside network" not in page.content
    assert b"Legacy" not in page.content
    for invalid in ("name:Outside network", "name:Invented network", "name:Legacy\nnetwork"):
        assert (
            post_completion(client, store, close, {"carrier": invalid}, secure=True).status_code
            == 400
        )
        assert not VisitDetails.objects.exists()
    assert (
        post_completion(
            client, store, close, {"carrier": "name:Synthetic network"}, secure=True
        ).status_code
        == 302
    )
    assert ticket.details.carrier_label() == "Synthetic network"
    carrier.name = "Renamed network"
    carrier.active = False
    carrier.save(update_fields=["name", "active"])

    detail = reverse("my-visit", args=[store.pk, intervention.pk])
    export = reverse("export-my-visits", args=[store.pk])
    day = {"day": timezone.localdate().isoformat()}
    for hidden in ([], ["carrier"]):
        store.organization.hidden_visit_fields = hidden
        store.organization.save(update_fields=["hidden_visit_fields"])
        for response in (client.get(detail, secure=True), client.post(export, day, secure=True)):
            assert response.status_code == 200
            assert (b"Synthetic network" in response.content) == (not hidden)
            assert b"Renamed network" not in response.content
            assert b"name:Synthetic network" not in response.content
    assert ticket.details.carrier_label() == "Synthetic network"


@pytest.mark.django_db
def test_optional_carrier_distinguishes_empty_other_and_unknown_and_rejects_stale_choices(scenario):
    store, _, actor, _ = scenario
    client = sign_in(actor)
    carrier = Carrier.objects.create(organization=store.organization, name="Synthetic carrier")
    for choice, label in (("", ""), ("other", "Other carrier"), ("unknown", "Unknown carrier")):
        ticket = enqueue_synthetic(actor, store.pk)
        intervention = start_synthetic(actor, store.pk)
        close = reverse("close-visit-details", args=[store.pk, ticket.pk, intervention.pk])
        assert (
            post_completion(
                client, store, close, {"carrier": choice, "phone": "+12025550123"}, secure=True
            ).status_code
            == 302
        )
        assert ticket.details.carrier == choice
        assert ticket.details.carrier_label() == label

    ticket = enqueue_synthetic(actor, store.pk)
    intervention = start_synthetic(actor, store.pk)
    close = reverse("close-visit-details", args=[store.pk, ticket.pk, intervention.pk])
    initial = client.get(close, secure=True)
    carrier.active = False
    carrier.save(update_fields=["active"])
    data = {
        "category": visit_reason(store).pk,
        "revision": initial.context["revision"],
        "carrier": "name:Synthetic carrier",
    }
    assert client.post(close, data, secure=True).status_code == 400
    assert not VisitDetails.objects.filter(entry=ticket).exists()
    carrier.active = True
    carrier.save(update_fields=["active"])
    store.organization.hidden_visit_fields = ["carrier"]
    store.organization.save(update_fields=["hidden_visit_fields"])
    assert b'name="carrier"' not in client.get(close, secure=True).content
    assert (
        post_completion(
            client, store, close, {"carrier": "name:Synthetic carrier"}, secure=True
        ).status_code
        == 302
    )
    assert not VisitDetails.objects.filter(entry=ticket).exists()


@pytest.mark.django_db
def test_hidden_reason_is_captured_but_omitted_from_history_and_export(scenario):
    store, _, actor, _ = scenario
    client = sign_in(actor)
    category = ServiceCategory.objects.create(
        organization=store.organization, name="Synthetic category to hide"
    )
    ticket = enqueue_synthetic(actor, store.pk, category=str(category.pk))
    intervention = start_synthetic(actor, store.pk)
    close = reverse("close-visit-details", args=[store.pk, ticket.pk, intervention.pk])
    history = reverse("my-visit", args=[store.pk, intervention.pk])
    label = category.name.encode()
    assert label in client.get(close, secure=True).content

    organization = store.organization
    organization.hidden_visit_fields = ["category"]
    organization.save(update_fields=["hidden_visit_fields"])
    hidden_close = client.get(close, secure=True)
    assert hidden_close.status_code == 200
    assert hidden_close.context["form"]["category"].value() == category.pk
    assert post_completion(client, store, close, {"category": ""}, secure=True).status_code == 400
    assert (
        post_completion(client, store, close, {"category": category.pk}, secure=True).status_code
        == 302
    )
    hidden_history = client.get(history, secure=True)
    assert hidden_history.status_code == 200
    assert label not in hidden_history.content
    result = client.post(
        reverse("my-visits", args=[store.pk]), {"customer": category.name}, secure=True
    )
    assert result.status_code == 200
    assert list(result.context["page"]) == []
    assert history.encode() not in result.content
    export = client.post(
        reverse("export-my-visits", args=[store.pk]),
        {"day": timezone.localdate().isoformat()},
        secure=True,
    )
    assert export.status_code == 200 and label not in export.content
    assert b'"Category"' not in export.content

    ticket.refresh_from_db()
    assert ticket.service_category_id == category.pk
    assert ticket.category_label == category.name
    organization.hidden_visit_fields = []
    organization.save(update_fields=["hidden_visit_fields"])
    assert label in client.get(history, secure=True).content


@pytest.mark.django_db
def test_finish_requires_replacement_for_an_inactive_reason(scenario):
    store, _, actor, _ = scenario
    client = sign_in(actor)
    original = ServiceCategory.objects.create(organization=store.organization, name="Old reason")
    ticket = enqueue_synthetic(actor, store.pk, category=str(original.pk))
    interaction = start_synthetic(actor, store.pk)
    close = reverse("close-visit-details", args=[store.pk, ticket.pk, interaction.pk])
    assert client.get(close, secure=True).context["form"]["category"].value() == original.pk
    original.active = False
    original.save(update_fields=["active"])
    form_response = client.get(close, secure=True)
    assert form_response.context["form"]["category"].value() is None
    assert b"Old reason" in form_response.content

    invalid = post_completion(
        client, store, close, {"category": original.pk, "notes": "Synthetic note"}, secure=True
    )
    assert invalid.status_code == 400
    assert invalid.context["form"]["notes"].value() == "Synthetic note"
    ticket.refresh_from_db()
    interaction.refresh_from_db()
    assert ticket.category_label == "Old reason" and interaction.ended_at is None

    finished = post_completion(client, store, close, {}, secure=True)
    assert finished.status_code == 302
    assert finished.url == reverse("location-queue", args=[store.pk])
    interaction.refresh_from_db()
    assert interaction.ended_at is not None
    ticket.refresh_from_db()
    assert ticket.service_category_id == visit_reason(store).pk
    assert ticket.category_label == visit_reason(store).name
    assert not VisitDetails.objects.filter(entry=ticket).exists()


@pytest.mark.django_db
def test_database_failure_rolls_back_closure_and_hides_submitted_values(scenario, monkeypatch):
    store, _, actor, _ = scenario
    client = sign_in(actor)
    ticket = enqueue_synthetic(actor, store.pk)
    intervention = start_synthetic(actor, store.pk)
    original_category = (ticket.service_category_id, ticket.category_label)
    url = reverse("close-visit-details", args=[store.pk, ticket.pk, intervention.pk])

    def fail(*args, **kwargs):
        raise DatabaseError("Rejected row contained PRIVATE-SYNTHETIC")

    monkeypatch.setattr(VisitDetails, "save", fail)
    response = post_completion(client, store, url, {"notes": "PRIVATE-SYNTHETIC"}, secure=True)
    assert response.status_code == 503
    assert b"PRIVATE-SYNTHETIC" not in response.content
    assert response.wsgi_request.sensitive_post_parameters == "__ALL__"
    assert not VisitDetails.objects.exists()
    intervention.refresh_from_db()
    assert intervention.ended_at is None
    ticket.refresh_from_db()
    assert (ticket.service_category_id, ticket.category_label) == original_category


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


@pytest.mark.django_db
def test_search_uses_only_visible_customer_details_on_own_closures(scenario):
    store, _, actor, colleague = scenario
    client = sign_in(actor)
    other_client = sign_in(colleague)
    visits = []
    for user, browser in [(actor, client), (colleague, other_client)]:
        visit = enqueue_synthetic(user, store.pk)
        intervention = start_synthetic(user, store.pk)
        close = reverse("close-visit-details", args=[store.pk, visit.pk, intervention.pk])
        data = {
            "customer_name": "Synthetic Example",
            "document_type": "other",
            "document_number": "FICTICIO-42",
            "phone": "+12025550123",
            "email": "lookup@example.invalid",
        }
        assert post_completion(browser, store, close, data, secure=True).status_code == 302
        visits.append(intervention)
    path = reverse("my-visits", args=[store.pk])
    own, other = (reverse("my-visit", args=[store.pk, visit.pk]).encode() for visit in visits)
    for term in ("synthetic example", "FICTICIO-42", "5550123", "lookup@example.invalid"):
        result = client.post(path, {"customer": term}, secure=True)
        assert result.status_code == 200
        assert own in result.content
        assert other not in result.content
        assert "no-store" in result.headers["Cache-Control"]
        assert not result.wsgi_request.GET
    assert b"Synthetic Example" not in client.get(path, secure=True).content
    assert client.post(path, {"customer": "x"}, secure=True).status_code == 400
    organization = store.organization
    organization.hidden_visit_fields = ["email"]
    organization.save(update_fields=["hidden_visit_fields"])
    assert own not in client.post(path, {"customer": "lookup@"}, secure=True).content
    organization.hidden_visit_fields = [
        "customer_name",
        "document_number",
        "phone",
        "email",
        "notes",
    ]
    organization.save(update_fields=["hidden_visit_fields"])
    assert client.post(path, {"customer": "Synthetic"}, secure=True).status_code == 404


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("hidden", "blocked"),
    [
        ("document_type", {"document_type", "document_number"}),
        ("document_number", {"document_type", "document_number"}),
        ("follow_up", {"follow_up", "next_contact"}),
        ("next_contact", {"next_contact"}),
    ],
)
def test_dependent_fields_are_hidden_before_lookup_detail_and_export(scenario, hidden, blocked):
    store, _, actor, _ = scenario
    client = sign_in(actor)
    ticket = enqueue_synthetic(actor, store.pk)
    intervention = start_synthetic(actor, store.pk)
    close = reverse("close-visit-details", args=[store.pk, ticket.pk, intervention.pk])
    data = {
        "document_type": "passport",
        "document_number": "SYNTH-42",
        "phone": "+12025550123",
        "follow_up": "on",
        "notes": "Synthetic action",
        "next_contact": "2028-02-29",
    }
    assert post_completion(client, store, close, data, secure=True).status_code == 302
    detail = reverse("my-visit", args=[store.pk, intervention.pk])
    history = reverse("my-visits", args=[store.pk])
    export = reverse("export-my-visits", args=[store.pk])
    organization = store.organization
    organization.hidden_visit_fields = [hidden]
    organization.save(update_fields=["hidden_visit_fields"])

    lookup = client.post(history, {"customer": "SYNTH-42"}, secure=True)
    assert lookup.status_code == 200
    assert (detail.encode() in lookup.content) == ("document_number" not in blocked)
    page = client.get(detail, secure=True)
    report = client.post(export, {"day": timezone.localdate().isoformat()}, secure=True)
    assert page.status_code == report.status_code == 200
    for response in (page, report):
        assert b"Synthetic action" in response.content
        for field in blocked:
            assert str(FIELD_LABELS[field]).encode() not in response.content
        if "document_number" in blocked:
            assert b"SYNTH-42" not in response.content
        if "next_contact" in blocked:
            assert b"2028" not in response.content

    ticket.details.refresh_from_db()
    assert ticket.details.document_number == "SYNTH-42"
    assert ticket.details.next_contact.isoformat() == "2028-02-29"


@pytest.mark.django_db
def test_hidden_customer_type_cannot_be_inferred_from_company_document(scenario):
    store, _, actor, _ = scenario
    client = sign_in(actor)
    paths = {}
    for kind, number in (("cif", "A00000000"), ("passport", "SYNTH-42")):
        ticket = enqueue_synthetic(actor, store.pk)
        intervention = start_synthetic(actor, store.pk)
        close = reverse("close-visit-details", args=[store.pk, ticket.pk, intervention.pk])
        data = {"document_type": kind, "document_number": number}
        if kind == "cif":
            data["customer_type"] = "business"
        assert post_completion(client, store, close, data, secure=True).status_code == 302
        paths[kind] = reverse("my-visit", args=[store.pk, intervention.pk])

    organization = store.organization
    organization.hidden_visit_fields = ["customer_type"]
    organization.save(update_fields=["hidden_visit_fields"])
    history = reverse("my-visits", args=[store.pk])
    export = reverse("export-my-visits", args=[store.pk])
    report = client.post(export, {"day": timezone.localdate().isoformat()}, secure=True)
    assert report.status_code == 200
    for kind, number in (("cif", "A00000000"), ("passport", "SYNTH-42")):
        detail = client.get(paths[kind], secure=True)
        result = client.post(history, {"customer": number}, secure=True)
        assert detail.status_code == result.status_code == 200
        assert (paths[kind].encode() in result.content) == (kind == "passport")
        for response in (detail, report):
            assert (number.encode() in response.content) == (kind == "passport")
        # A masked CSRF token can contain the same three letters as the document label.
        markup = re.sub(
            rb'(?<=name="csrfmiddlewaretoken" value=")[a-zA-Z0-9]{64}(?=")', b"", detail.content
        )
        assert b"CIF" not in markup
    assert b"CIF" not in report.content
    assert VisitDetails.objects.filter(document_number="A00000000").exists()
    new = enqueue_synthetic(actor, store.pk)
    current = start_synthetic(actor, store.pk)
    form = client.get(
        reverse("close-visit-details", args=[store.pk, new.pk, current.pk]), secure=True
    ).context["form"]
    assert {value for value, _ in form.fields["document_type"].choices} == {
        "",
        "dni",
        "nie",
        "passport",
        "foreign_id",
        "other",
    }


@pytest.mark.django_db
def test_contact_date_validation_and_store_local_shortcuts(scenario):
    store, _, actor, _ = scenario
    store.timezone_name = "America/Los_Angeles"
    store.save(update_fields=["timezone_name"])
    client = sign_in(actor)
    ticket = enqueue_synthetic(actor, store.pk)
    intervention = start_synthetic(actor, store.pk)
    close = reverse("close-visit-details", args=[store.pk, ticket.pk, intervention.pk])
    page = client.get(close, secure=True)
    assert b'type="date" name="next_contact"' in page.content
    assert b'data-contact-date-choices="America/Los_Angeles"' in page.content
    for offset in (0, 1, 7, 15):
        assert b'data-contact-date="%d"' % offset in page.content
    assert (
        post_completion(
            client, store, close, {"next_contact": "2028-02-29"}, secure=True
        ).status_code
        == 400
    )
    assert (
        post_completion(
            client,
            store,
            close,
            {
                "follow_up": "on",
                "phone": "+12025550123",
                "notes": "Confirm synthetic delivery",
                "next_contact": "2027-02-29",
            },
            secure=True,
        ).status_code
        == 400
    )
    assert (
        post_completion(
            client,
            store,
            close,
            {
                "follow_up": "on",
                "phone": "+12025550123",
                "notes": "Confirm synthetic delivery",
                "next_contact": "2028-02-29",
            },
            secure=True,
        ).status_code
        == 302
    )
    assert ticket.details.next_contact.isoformat() == "2028-02-29"


@pytest.mark.django_db
def test_follow_up_can_be_rescheduled_and_resolved_only_by_its_authorized_owner(scenario):
    store, _, actor, colleague = scenario
    client = sign_in(actor)
    unauthorized = sign_in(colleague)
    ticket = enqueue_synthetic(actor, store.pk)
    intervention = start_synthetic(actor, store.pk)
    close = reverse("close-visit-details", args=[store.pk, ticket.pk, intervention.pk])
    assert (
        post_completion(
            client,
            store,
            close,
            {"follow_up": "on", "notes": "Synthetic", "phone": "+12025550123"},
            secure=True,
        ).status_code
        == 302
    )
    detail = reverse("my-follow-up", args=[store.pk, intervention.pk])
    pending = reverse("my-visits", args=[store.pk]) + "?pending=1"
    unscheduled = pending + "&period=unscheduled"
    assert detail.encode() in client.get(unscheduled, secure=True).content
    reschedule = {"action": "reschedule", "next_contact": "2027-01-19"}
    assert unauthorized.post(detail, reschedule, secure=True).status_code == 404
    assert client.post(detail, {**reschedule, "next_contact": "99"}, secure=True).status_code == 400
    assert client.post(detail, reschedule, secure=True).status_code == 302
    assert ticket.details.next_contact.isoformat() == "2027-01-19"
    assert detail.encode() in client.get(pending, secure=True).content
    assert detail.encode() not in client.get(unscheduled, secure=True).content

    organization = store.organization
    organization.hidden_visit_fields = ["next_contact"]
    organization.save(update_fields=["hidden_visit_fields"])
    assert client.post(detail, reschedule, secure=True).status_code == 400
    assert b'name="next_contact"' not in client.get(detail, secure=True).content
    organization.hidden_visit_fields = ["follow_up"]
    organization.save(update_fields=["hidden_visit_fields"])
    assert client.post(detail, {"action": "resolve"}, secure=True).status_code == 404
    organization.hidden_visit_fields = []
    organization.save(update_fields=["hidden_visit_fields"])
    assert client.post(detail, {"action": "resolve"}, secure=True).status_code == 302
    ticket.details.refresh_from_db()
    assert not ticket.details.follow_up
    assert ticket.details.next_contact is None
    assert ticket.details.notes == "Synthetic"
    assert ticket.details.follow_up_grant_id is None
    assert (
        FollowUpEvent.objects.filter(
            actor=actor, subject=actor, action=FollowUpEvent.Action.RESOLVED, entry=ticket
        ).count()
        == 1
    )
    assert detail.encode() not in client.get(pending, secure=True).content
    assert client.post(detail, reschedule, secure=True).status_code == 404
    LocationGrant.objects.filter(user=actor, location=store).delete()
    assert client.post(detail, reschedule, secure=True).status_code == 403


@pytest.mark.django_db
@pytest.mark.parametrize("hidden", [["phone", "document_number"], ["notes"]])
def test_follow_up_requires_visible_identifier_and_next_action_but_empty_closure_works(
    scenario, hidden
):
    store, _, actor, _ = scenario
    client = sign_in(actor)
    ticket = enqueue_synthetic(actor, store.pk)
    intervention = start_synthetic(actor, store.pk)
    close = reverse("close-visit-details", args=[store.pk, ticket.pk, intervention.pk])
    follow_up = {"follow_up": "on"}
    for fields in (
        {},
        {"phone": "+12025550123", "notes": " ___ ! "},
        {"notes": "Review delivery", "email": "fictional@example.invalid"},
        {"phone": "not-a-phone", "notes": "Review delivery"},
    ):
        assert (
            post_completion(client, store, close, {**follow_up, **fields}, secure=True).status_code
            == 400
        )
    organization = store.organization
    organization.hidden_visit_fields = hidden
    organization.save(update_fields=["hidden_visit_fields"])
    page = client.get(close, secure=True)
    message = b"Follow-up is unavailable with the current visit field settings."
    assert message in page.content
    assert b'name="follow_up"' not in page.content
    assert b'name="next_contact"' not in page.content
    rejected = post_completion(
        client,
        store,
        close,
        {
            **follow_up,
            "phone": "+12025550123",
            "notes": "Review delivery",
            "next_contact": "2028-02-29",
        },
        secure=True,
    )
    assert rejected.status_code == 400
    assert message in rejected.content
    intervention.refresh_from_db()
    assert intervention.ended_at is None
    assert post_completion(client, store, close, {}, secure=True).status_code == 302
    assert not VisitDetails.objects.filter(entry=ticket).exists()


@pytest.mark.django_db
def test_hidden_follow_up_does_not_offer_or_capture_a_contact_date(scenario):
    store, _, actor, _ = scenario
    organization = store.organization
    organization.hidden_visit_fields = ["follow_up"]
    organization.save(update_fields=["hidden_visit_fields"])
    client = sign_in(actor)
    ticket = enqueue_synthetic(actor, store.pk)
    intervention = start_synthetic(actor, store.pk)
    close = reverse("close-visit-details", args=[store.pk, ticket.pk, intervention.pk])
    page = client.get(close, secure=True)
    assert b'name="follow_up"' not in page.content
    assert b'name="next_contact"' not in page.content
    assert (
        post_completion(
            client,
            store,
            close,
            {"follow_up": "on", "next_contact": "2028-02-29", "notes": "Ordinary visit"},
            secure=True,
        ).status_code
        == 302
    )
    assert not ticket.details.follow_up
    assert ticket.details.next_contact is None
    assert ticket.details.notes == "Ordinary visit"


@pytest.mark.django_db
def test_finish_validates_each_supplied_identifier_and_keeps_invalid_values(scenario):
    store, _, actor, _ = scenario
    client = sign_in(actor)
    visit = enqueue_synthetic(actor, store.pk)
    current = start_synthetic(actor, store.pk)
    close = reverse("close-visit-details", args=[store.pk, visit.pk, current.pk])
    data = {
        "document_type": "passport",
        "document_number": "AB-01",
        "phone": "+44 7700 900123",
        "email": "fictional@example.invalid",
        "follow_up": "on",
        "notes": "Confirmar la entrega",
    }
    for field, invalid in (
        ("phone", "alphabetic"),
        ("document_number", "??"),
        ("document_number", "AB²3"),
        ("email", "invalid address"),
    ):
        rejected = post_completion(client, store, close, {**data, field: invalid}, secure=True)
        assert rejected.status_code == 400
        assert field in rejected.context["form"].errors
        assert rejected.context["form"][field].value() == invalid
        current.refresh_from_db()
        assert current.ended_at is None
        assert not VisitDetails.objects.filter(entry=visit).exists()

    assert post_completion(client, store, close, data, secure=True).status_code == 302
    assert visit.details.document_type == VisitDetails.DocumentType.PASSPORT
    assert visit.details.document_number == "AB-01"
    assert visit.details.phone == "+447700900123"
    assert visit.details.follow_up
    assert visit.details.next_contact is None

    history = reverse("my-visits", args=[store.pk])
    for term in (
        "+44 7700 900123",
        "00 44 7700 900123",
        "+44 7700 900",
        "7700 900",
        "7700900",
        "00 44 77",
        "00 900",
    ):
        result = client.post(history, {"customer": term}, secure=True)
        assert [row.pk for row in result.context["page"]] == [current.pk]

    organization = store.organization
    organization.hidden_visit_fields = ["phone"]
    organization.save(update_fields=["hidden_visit_fields"])
    hidden = client.post(history, {"customer": "00 44 77"}, secure=True)
    assert list(hidden.context["page"]) == []


@pytest.mark.django_db
def test_finish_draft_revision_is_session_bound_and_single_use(scenario):
    store, _, actor, _ = scenario
    first = sign_in(actor)
    second = Client()
    second.force_login(actor)
    session = second.session
    session[VERIFIED] = first.session[VERIFIED]
    session.save()
    ticket = enqueue_synthetic(actor, store.pk)
    visit = start_synthetic(actor, store.pk)
    url = reverse("close-visit-details", args=[store.pk, ticket.pk, visit.pk])
    revision = first.get(url, secure=True).context["revision"]
    form = {"category": visit_reason(store).pk, "notes": "Synthetic original note"}
    assert first.post(url, form, secure=True).status_code == 409
    assert second.post(url, {**form, "revision": revision}, secure=True).status_code == 409
    assert first.post(url, {**form, "revision": revision}, secure=True).status_code == 302
    assert (
        first.post(
            url, {**form, "notes": "Synthetic second submission", "revision": revision}, secure=True
        ).status_code
        == 409
    )
    assert VisitDetails.objects.get(entry=ticket).notes == "Synthetic original note"


@pytest.mark.django_db
def test_finish_draft_revision_rejects_changed_visibility_without_echoing_details(scenario):
    store, _, actor, _ = scenario
    client = sign_in(actor)
    ticket = enqueue_synthetic(actor, store.pk)
    visit = start_synthetic(actor, store.pk)
    url = reverse("close-visit-details", args=[store.pk, ticket.pk, visit.pk])
    revision = client.get(url, secure=True).context["revision"]
    organization = store.organization
    organization.hidden_visit_fields = ["notes"]
    organization.save(update_fields=["hidden_visit_fields"])
    response = client.post(
        url,
        {
            "category": visit_reason(store).pk,
            "notes": "Fictional former field",
            "revision": revision,
        },
        secure=True,
    )
    assert response.status_code == 409
    assert b"Fictional former field" not in response.content
    assert not VisitDetails.objects.filter(entry=ticket).exists()
    visit.refresh_from_db()
    assert visit.ended_at is None
    assert post_completion(client, store, url, {}, secure=True).status_code == 302
