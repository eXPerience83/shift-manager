"""Effective visit visibility shared by the queue, history, exports and agenda."""

from django.core.exceptions import PermissionDenied

from shift_manager.accounts.models import Organization
from shift_manager.queue.identifiers import visible_document_types


def effective_hidden_fields(organization, details=None):
    """Apply capture dependencies before reading, matching or exporting visit details."""
    hidden = set(organization.hidden_visit_fields)
    document = {"document_type", "document_number"}
    # Rectification can clear the type while preserving a former company number.
    # An empty document on a new form must remain available for capture.
    hidden_identifier = (
        "customer_type" in hidden
        and details is not None
        and (details.document_type or details.document_number)
        and details.document_type not in visible_document_types(hidden)
    )
    if hidden_identifier or hidden.intersection(document):
        hidden.update(document)
    if "follow_up" in hidden:
        hidden.add("next_contact")
    return hidden


def require_current_visit_policy(organization):
    """Discard results if an administrator changed visibility or retention during the read."""
    if not Organization.objects.filter(
        pk=organization.pk,
        hidden_visit_fields=organization.hidden_visit_fields,
        visit_retention_months=organization.visit_retention_months,
    ).exists():
        raise PermissionDenied
