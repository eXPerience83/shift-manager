"""Explicit synthetic reasons for fixture creation."""

from shift_manager.accounts.models import Location
from shift_manager.queue.models import ServiceCategory
from shift_manager.queue.service import enqueue, start_service


def queue_reason(location_id):
    organization_id = Location.objects.values_list("organization_id", flat=True).get(pk=location_id)
    category, _ = ServiceCategory.objects.get_or_create(
        organization_id=organization_id, name="Synthetic queue reason"
    )
    return str(category.pk)


def enqueue_synthetic(user, location_id, *, category=None):
    if category is None:
        category = queue_reason(location_id)
    return enqueue(user, location_id, category=category)


def start_synthetic(user, location_id, *, entry_id=None, immediate=False, category=None):
    if immediate and category is None:
        category = queue_reason(location_id)
    return start_service(
        user, location_id, entry_id=entry_id, immediate=immediate, category=category or ""
    )


def creation_command(client, path, category, *, action="enqueue"):
    page = client.get(path, secure=True)
    return {
        "action": action,
        "category": category,
        "operation": page.context["creation_operation"],
    }
