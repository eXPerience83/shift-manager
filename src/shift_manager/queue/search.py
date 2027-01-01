"""Search only visits already scoped to the reader and eligible for the current view."""

from django import forms
from django.db.models import Q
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
    fields = {"document_number", "phone", "notes"}
    if not tasks:
        fields.update({"customer_name", "email"})
    fields.difference_update(hidden)
    searching = request.method == "POST"
    if not fields:
        if searching:
            raise Http404
        return visits, None

    form = VisitSearchForm(request.POST if searching else None)
    labels = []
    if tasks:
        if "phone" in fields:
            labels.append(_("Phone"))
        if "document_number" in fields:
            labels.append(_("Document number"))
    elif fields - {"notes"}:
        labels.append(_("Find by customer details"))
    if "notes" in fields:
        labels.append(_("Notes"))
    form.fields["customer"].label = " · ".join(labels)
    if not searching:
        return visits, form
    if not form.is_valid():
        return visits.none(), form

    term = form.cleaned_data["customer"]
    matches = Q()
    for field in sorted(fields):
        match = Q(**{f"entry__details__{field}__icontains": term})
        if field == "document_number" and "customer_type" in hidden:
            match &= Q(entry__details__document_type__in=visible_document_types(hidden))
        matches |= match
    if "phone" in fields:
        for fragment in phone_search_fragments(term):
            matches |= Q(entry__details__phone__contains=fragment)
    return visits.filter(matches), form
