"""Search only visits already scoped to the reader and eligible for the current view."""

from django import forms
from django.db.models import F, Q
from django.http import Http404
from django.utils.translation import gettext as _

from shift_manager.queue.identifiers import phone_search_fragments, visible_document_types


class VisitSearchForm(forms.Form):
    customer = forms.CharField(
        min_length=2,
        max_length=254,
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )


def filter_visits(request, visits, hidden, *, tasks=False):
    """Apply the same field policy before counting or paginating any personal search."""
    fields = {"customer_name", "document_number", "phone", "email", "notes"} - hidden
    searching = request.method == "POST"
    if not fields:
        if searching:
            raise Http404
        return visits, None

    form = VisitSearchForm(request.POST if searching else None)
    labels = []
    if fields - {"notes"}:
        labels.append(_("Find by customer details"))
    if "notes" in fields:
        labels.append(_("Notes"))
    form.fields["customer"].label = " · ".join(labels)
    if not searching:
        return visits, form
    if not form.is_valid():
        return visits.none(), form

    return _filtered(
        visits,
        form,
        hidden,
        fields,
        prefix="entry__details__",
        actor=request.user if tasks else None,
    ), form


def filter_tasks(tasks, search, hidden):
    if not search or not search.is_bound:
        return tasks
    if not search.is_valid():
        return tasks.none()
    fields = {"customer_name", "document_number", "phone", "notes"} - hidden
    if not fields:
        return tasks.none()
    return _filtered(tasks, search, hidden, fields, prefix="details__")


def _filtered(items, form, hidden, fields, *, prefix, actor=None):
    term = form.cleaned_data["customer"]
    matches = Q()
    for field in sorted(fields):
        match = Q(**{f"{prefix}{field}__icontains": term})
        if field == "document_number" and "customer_type" in hidden:
            match &= Q(**{f"{prefix}document_type__in": visible_document_types(hidden)})
        if prefix == "details__" and field == "customer_name":
            match &= Q(created_by_id=F("assignee__user_id"))
        if actor is not None and field in {"email", "customer_name"}:
            match &= Q(agent=actor)
        matches |= match
    if "phone" in fields:
        for fragment in phone_search_fragments(term):
            matches |= Q(**{f"{prefix}phone__contains": fragment})
    return items.filter(matches)
