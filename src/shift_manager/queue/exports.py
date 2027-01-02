"""Export authorized visit fields without overriding organization restrictions."""

import csv
from zoneinfo import ZoneInfo

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from shift_manager.accounts.models import (
    Location,
    LocationGrant,
    Organization,
    User,
    VisitExportRestriction,
)
from shift_manager.accounts.platform import require_platform_admin, require_recent_platform_factor
from shift_manager.queue import privacy_journal
from shift_manager.queue.details import FIELD_LABELS, ExportDateForm, PrivateVisitReporter
from shift_manager.queue.field_policy import effective_hidden_fields
from shift_manager.queue.follow_up import closure_expired_through
from shift_manager.queue.models import Interaction, VisitDetails
from shift_manager.queue.report_access import (
    report_scope,
    require_same_report_scope,
    retry_busy_report,
    with_report_challenge,
)
from shift_manager.queue.reports import local_day_interventions
from shift_manager.queue.service import _location


class RestrictionForm(forms.Form):
    scope = forms.ChoiceField(
        label=gettext_lazy("Restriction scope"),
        choices=(
            ("organization", gettext_lazy("Entire organization")),
            ("location", gettext_lazy("Store")),
            ("user", gettext_lazy("User")),
        ),
    )
    location = forms.ModelChoiceField(
        queryset=Location.objects.none(), label=gettext_lazy("Store"), required=False
    )
    username = forms.CharField(
        max_length=150, label=gettext_lazy("Existing username"), required=False
    )

    def __init__(self, *args, organization, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        self.fields["location"].queryset = Location.objects.filter(
            organization=organization
        ).order_by("name")

    def clean(self):
        data = super().clean()
        scope, location, username = data.get("scope"), data.get("location"), data.get("username")
        if scope is None:
            return data
        if bool(location) != (scope == "location") or bool(username) != (scope == "user"):
            raise forms.ValidationError(
                _("Select only the store or username required by this scope.")
            )
        if username:
            target = (
                User.objects.filter(
                    username=username, locationgrant__location__organization=self.organization
                )
                .distinct()
                .first()
            )
            if target is None:
                self.add_error("username", _("No authorized account matches this username."))
            else:
                data["user"] = target
        return data


def _policy_organization(request, organization_id, *, writing):
    require_platform_admin(request, writing=writing)
    organizations = Organization.objects.all()
    if writing:
        organizations = organizations.select_for_update(no_key=True)
    organization = get_object_or_404(organizations, pk=organization_id)
    if writing:
        require_recent_platform_factor(request)
    return organization


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required
@transaction.atomic
def restrictions(request, organization_id):
    writing = request.method == "POST"
    organization = _policy_organization(request, organization_id, writing=writing)
    form = RestrictionForm(request.POST if writing else None, organization=organization)
    active = VisitExportRestriction.objects.filter(
        organization=organization, lifted_at__isnull=True
    )
    if writing and form.is_valid():
        active.get_or_create(
            location=form.cleaned_data.get("location"),
            user=form.cleaned_data.get("user"),
            defaults={"organization": organization, "imposed_by": request.user},
        )
        return redirect("export-restrictions", organization_id)
    return render(
        request,
        "queue/export_restrictions.html",
        {
            "organization": organization,
            "form": form,
            "restrictions": active.select_related("location", "user").order_by("pk"),
        },
        status=400 if writing else 200,
    )


@never_cache
@require_POST
@login_required
@transaction.atomic
def lift_restriction(request, organization_id, restriction_id):
    organization = _policy_organization(request, organization_id, writing=True)
    restriction = get_object_or_404(
        VisitExportRestriction, organization=organization, pk=restriction_id, lifted_at__isnull=True
    )
    restriction.lifted_at = timezone.now()
    restriction.lifted_by = request.user
    restriction.save(update_fields=["lifted_at", "lifted_by"])
    return redirect("export-restrictions", organization_id)


def _spreadsheet_text(value):
    text = "" if value is None else str(value)
    if text and (text[0] in "\t\r\n" or text.lstrip().startswith(tuple("=+-@＝＋－＠"))):
        return "'" + text
    return text


@never_cache
@require_POST
@login_required
@retry_busy_report
@with_report_challenge
def export_my_visits(request, location_id):
    request.exception_reporter_filter = PrivateVisitReporter()
    initial, response = _export_my_visits(request, location_id)
    if initial is not None:
        require_same_report_scope(request, location_id, initial, personal=True, export=True)
    return response


@transaction.atomic
def _export_my_visits(request, location_id):
    store = _location(request.user, location_id, roles=[LocationGrant.Role.AGENT], lock=True)
    organization = Organization.objects.select_for_update(no_key=True).get(pk=store.organization_id)
    if VisitExportRestriction.denies(organization.pk, store.pk, request.user.pk):
        raise PermissionDenied
    if not privacy_journal.current():
        return None, HttpResponse(_("Visit details are temporarily unavailable."), status=503)
    initial = report_scope(request, store.pk, personal=True, export=True)

    filters = ExportDateForm(request.POST)
    if not filters.is_valid():
        return initial, HttpResponse(_("Choose a valid closure date."), status=400)
    day = filters.cleaned_data["day"]
    zone = ZoneInfo(store.timezone_name)
    expired = (
        closure_expired_through(
            timezone.localdate(timezone=zone), organization.visit_retention_months
        )
        if organization.visit_retention_months
        else None
    )
    include_details = expired is None or day > expired
    visits = (
        local_day_interventions(
            Interaction.objects.filter(
                agent=request.user, entry__location=store, transferred=False
            ),
            day,
            zone,
        )
        .exclude(
            entry__details__privacy__in=[
                VisitDetails.Privacy.RESTRICTED,
                VisitDetails.Privacy.BLOCKED,
            ]
        )
        .select_related("entry__details" if include_details else "entry")
        .order_by("ended_at", "pk")
    )

    csv_response = HttpResponse(content_type="text/csv; charset=utf-8")
    csv_response["Content-Disposition"] = f'attachment; filename="my-visits-{day.isoformat()}.csv"'
    writer = csv.writer(csv_response, quoting=csv.QUOTE_ALL)
    hidden = effective_hidden_fields(organization)
    if "carrier" not in hidden and not organization.carrier_set.exists():
        # A rectification can record a snapshot without an organization catalog.
        if (
            not include_details
            or not visits.filter(entry__details__isnull=False)
            .exclude(entry__details__carrier="")
            .exists()
        ):
            hidden.add("carrier")
    fields = [name for name in FIELD_LABELS if name not in hidden]
    writer.writerow([_("Ticket"), _("Ended"), *(FIELD_LABELS[name] for name in fields)])
    for intervention in visits.iterator():
        entry = intervention.entry
        details = getattr(entry, "details", None) if include_details else None
        row_hidden = effective_hidden_fields(organization, details)
        values = {name: getattr(details, name, "") for name in fields if name not in row_hidden}
        if details:
            if "customer_type" in values:
                values["customer_type"] = details.get_customer_type_display()
            if "document_type" in values:
                values["document_type"] = details.get_document_type_display()
            if "carrier" in values:
                values["carrier"] = details.carrier_label()
        values["category"] = entry.category_label
        writer.writerow(
            [
                entry.number,
                intervention.ended_at.astimezone(zone).isoformat(),
                *(_spreadsheet_text(values.get(name)) for name in fields),
            ]
        )
    return initial, csv_response
