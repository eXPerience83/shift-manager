"""Capture optional visit data separately from the authorized queue workflow."""

from json import dumps
from zoneinfo import ZoneInfo

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import DatabaseError, transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.debug import SafeExceptionReporterFilter
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from shift_manager.accounts.models import LocationGrant, Organization, User, VisitExportRestriction
from shift_manager.accounts.permissions import grants_for
from shift_manager.accounts.platform import require_platform_admin, require_recent_platform_factor
from shift_manager.queue import privacy_journal, retention
from shift_manager.queue.field_policy import effective_hidden_fields, require_current_visit_policy
from shift_manager.queue.follow_up import (
    CONTACT_DATE,
    PENDING_PERIODS,
    has_action_note,
    ordinary_interventions,
    ordinary_tasks,
    pending_interventions,
    pending_tasks,
    resolvable_interventions,
    task_creation_allowed,
    visit_return,
)
from shift_manager.queue.identifiers import (
    normalize_document,
    normalize_phone,
    visible_document_types,
)
from shift_manager.queue.models import (
    CARRIER_OPTIONS,
    VISIT_NOTES_MAX_LENGTH,
    VISIT_PERSONAL_FIELDS,
    Carrier,
    FollowUpEvent,
    Interaction,
    ServiceCategory,
    VisitDetails,
    validate_carrier_snapshot,
)
from shift_manager.queue.report_access import (
    report_scope,
    require_same_report_scope,
    with_report_challenge,
)
from shift_manager.queue.retention import expires_on
from shift_manager.queue.search import filter_tasks, filter_visits
from shift_manager.queue.service import (
    QueueConflict,
    _location,
    complete_service,
    transfer_recipients,
    transfer_service,
)

FIELD_LABELS = {
    "customer_type": gettext_lazy("Customer type"),
    "category": gettext_lazy("Category"),
    "customer_name": gettext_lazy("Name or business name"),
    "document_type": gettext_lazy("Document type"),
    "document_number": gettext_lazy("Document number"),
    "phone": gettext_lazy("Phone"),
    "carrier": gettext_lazy("Telephone carrier"),
    "email": gettext_lazy("Email"),
    "notes": gettext_lazy("Notes"),
    "follow_up": gettext_lazy("Follow-up pending"),
    "next_contact": gettext_lazy("Next contact date"),
}


def contact_date_widget():
    return forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


class VisitCategoryField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return obj.display_name


class VisitNotesField(forms.CharField):
    def to_python(self, value):
        value = super().to_python(value)
        # Textarea values use LF; form submission encodes it as CRLF.
        return value.replace("\r\n", "\n").replace("\r", "\n")


class TaskContactValidation:
    def clean_identifiers(self, data):
        if (
            data.get("document_type") == VisitDetails.DocumentType.CIF
            and data.get("customer_type") != VisitDetails.CustomerType.BUSINESS
        ):
            self.add_error("document_type", _("CIF is available only for business customers."))
        kind, number = data.get("document_type"), data.get("document_number")
        if kind and not number:
            self.add_error("document_number", _("Enter the document number."))
        elif number and not kind:
            self.add_error("document_type", _("Select the document type."))
        elif kind and number:
            try:
                data["document_number"] = normalize_document(kind, number)
            except ValidationError as error:
                self.add_error("document_number", error)

    def clean_phone(self):
        return normalize_phone(self.cleaned_data["phone"])

    def require_action(self, data):
        if not data.get("phone") and not (
            data.get("document_type") and data.get("document_number")
        ):
            self.add_error(
                None, _("For follow-up, enter a valid phone or supported document number.")
            )
        if not has_action_note(data, self.hidden_visit_fields):
            self.add_error(None, _("For follow-up, describe the next action in Notes."))


class VisitForm(TaskContactValidation, forms.ModelForm):
    category = VisitCategoryField(
        queryset=ServiceCategory.objects.none(), label=gettext_lazy("Service reason")
    )
    carrier = forms.ChoiceField(
        required=False,
        label=FIELD_LABELS["carrier"],
        error_messages={"invalid_choice": gettext_lazy("Choose an available carrier.")},
    )
    notes = VisitNotesField(
        max_length=VISIT_NOTES_MAX_LENGTH,
        required=False,
        label=FIELD_LABELS["notes"],
        widget=forms.Textarea(attrs={"rows": 3, "data-character-limit": VISIT_NOTES_MAX_LENGTH}),
    )

    class Meta:
        model = VisitDetails
        fields = VISIT_PERSONAL_FIELDS
        labels = FIELD_LABELS
        widgets = {
            "next_contact": contact_date_widget(),
        }

    def __init__(self, *args, organization, writing=False, reason_only=False, **kwargs):
        super().__init__(*args, **kwargs)
        # HTML maxlength counts UTF-16 units, unlike Python and PostgreSQL.
        # The notes field also normalizes textarea CRLF back to its visible LF.
        self.fields["notes"].widget.attrs.pop("maxlength", None)
        categories = ServiceCategory.objects.filter(organization=organization, active=True)
        if writing:
            categories = categories.select_for_update(no_key=True)
        self.fields["category"].queryset = categories.order_by("name")
        self.hidden_visit_fields = (
            VISIT_PERSONAL_FIELDS
            if reason_only
            else effective_hidden_fields(organization, self.instance)
        )
        self.reason_only = reason_only
        for name in self.hidden_visit_fields:
            if name != "category":
                self.fields.pop(name, None)
        if "carrier" in self.fields:
            names = Carrier.objects.filter(organization=organization, active=True)
            # A catalog predating snapshot validation may contain incompatible labels.
            labels = [
                name
                for name in names.order_by("name").values_list("name", flat=True)
                if validate_carrier_snapshot.regex.fullmatch(f"name:{name}")
            ]
            choices = [("", "—")]
            if labels or self.instance.carrier:
                choices.extend(CARRIER_OPTIONS)
                choices.extend((f"name:{name}", name) for name in labels)
                if self.instance.carrier and self.instance.carrier not in dict(choices):
                    choices.append((self.instance.carrier, self.instance.carrier_label()))
            if len(choices) > 1 or (self.is_bound and self.data.get("carrier")):
                self.fields["carrier"].choices = choices
            else:
                self.fields.pop("carrier")
        if "document_type" in self.fields and "customer_type" not in self.fields:
            allowed = visible_document_types(self.hidden_visit_fields)
            document_type = self.fields["document_type"]
            document_type.choices = [
                (value, label)
                for value, label in document_type.choices
                if not value or value in allowed
            ]
        self.follow_up_unavailable = "follow_up" in self.fields and (
            "notes" not in self.fields or not {"phone", "document_number"}.intersection(self.fields)
        )
        if "follow_up" not in self.fields or self.follow_up_unavailable:
            self.fields.pop("next_contact", None)
        self.order_fields(FIELD_LABELS)

    def clean(self):
        data = super().clean()
        if data.get("next_contact") and not data.get("follow_up"):
            self.add_error("next_contact", _("Select follow-up before choosing a contact date."))
        self.clean_identifiers(data)
        if data.get("follow_up") and self.follow_up_unavailable:
            self.add_error(
                None, _("Follow-up is unavailable with the current visit field settings.")
            )
        elif data.get("follow_up"):
            self.require_action(data)
        return data


class TaskScheduleForm(forms.Form):
    """Use the original retention clock for both creation and rescheduling."""

    next_contact = forms.DateField(
        required=False,
        label=FIELD_LABELS["next_contact"],
        widget=contact_date_widget(),
    )
    contact_time = forms.TimeField(
        required=False,
        label=gettext_lazy("Local time"),
        input_formats=["%H:%M"],
        widget=forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
    )

    def __init__(self, *args, organization, created_on, today, **kwargs):
        super().__init__(*args, **kwargs)
        # Both dates are supplied by the originating store, never by the submitted form.
        self.today = today
        months = organization.visit_retention_months
        self.expiry = expires_on(created_on, months) if months else None
        self.hidden_visit_fields = effective_hidden_fields(organization)
        if "next_contact" in self.hidden_visit_fields:
            self.hidden_visit_fields.add("contact_time")
        for name in self.hidden_visit_fields:
            self.fields.pop(name, None)

    def clean(self):
        data = super().clean()
        if "follow_up" in self.hidden_visit_fields or any(
            self.data.get(name) for name in self.hidden_visit_fields
        ):
            raise ValidationError(
                _("Follow-up is unavailable with the current visit field settings.")
            )
        day = data.get("next_contact")
        if data.get("contact_time") and not day:
            self.add_error("contact_time", _("Choose a date before setting a time."))
        if self.expiry and self.today >= self.expiry:
            raise ValidationError(_("This task has expired."))
        if self.expiry and day and day >= self.expiry:
            confirmation = f"{day.isoformat()}:{self.expiry.isoformat()}"
            if self.data.get("confirm_expiry") != confirmation:
                self.fields["confirm_expiry"] = forms.ChoiceField(
                    choices=[(confirmation, _("Confirm date"))],
                    widget=forms.RadioSelect,
                    label=_("The task expires on %(day)s before this contact. Confirm to continue.")
                    % {"day": self.expiry.isoformat()},
                )
                self.add_error("confirm_expiry", _("Review the contact date."))
        return data


class StandaloneTaskForm(TaskContactValidation, TaskScheduleForm):
    """Validate an independent task without creating a visit or intervention."""

    field_order = [
        "customer_type",
        "customer_name",
        "document_type",
        "document_number",
        "phone",
        "notes",
        "next_contact",
        "contact_time",
    ]
    customer_type = VisitDetails._meta.get_field("customer_type").formfield(
        label=FIELD_LABELS["customer_type"]
    )
    customer_name = VisitDetails._meta.get_field("customer_name").formfield(
        label=FIELD_LABELS["customer_name"]
    )
    document_type = VisitDetails._meta.get_field("document_type").formfield(
        label=FIELD_LABELS["document_type"]
    )
    document_number = VisitDetails._meta.get_field("document_number").formfield(
        label=FIELD_LABELS["document_number"]
    )
    phone = VisitDetails._meta.get_field("phone").formfield(label=FIELD_LABELS["phone"])
    notes = VisitNotesField(
        max_length=VISIT_NOTES_MAX_LENGTH,
        label=FIELD_LABELS["notes"],
        widget=forms.Textarea(attrs={"rows": 3, "data-character-limit": VISIT_NOTES_MAX_LENGTH}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "notes" in self.fields:
            self.fields["notes"].widget.attrs.pop("maxlength", None)
        if "document_type" in self.fields:
            allowed = visible_document_types(self.hidden_visit_fields)
            self.fields["document_type"].choices = [
                (value, label)
                for value, label in self.fields["document_type"].choices
                if not value or value in allowed
            ]

    def clean(self):
        data = super().clean()
        self.clean_identifiers(data)
        self.require_action(data)
        return data


class VisitTransferForm(forms.Form):
    recipient = forms.ModelChoiceField(
        queryset=User.objects.none(),
        required=False,
        label=gettext_lazy("Transfer to"),
    )

    def __init__(self, *args, user, location, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["recipient"].queryset = transfer_recipients(user, location)

    def clean_recipient(self):
        recipient = self.cleaned_data.get("recipient")
        if recipient is None:
            raise ValidationError(_("Choose an agent"))
        return recipient


class FollowUpForm(forms.Form):
    next_contact = forms.DateField(
        label=FIELD_LABELS["next_contact"],
        required=False,
        widget=contact_date_widget(),
    )

    def __init__(self, *args, hidden, **kwargs):
        super().__init__(*args, **kwargs)
        if "next_contact" in hidden:
            self.fields.pop("next_contact")


class ExportDateForm(forms.Form):
    day = forms.DateField(
        label=gettext_lazy("Closure date"), widget=forms.DateInput(attrs={"type": "date"})
    )


class FieldSettingsForm(forms.Form):
    visible = forms.MultipleChoiceField(
        choices=tuple(
            (name, gettext_lazy("Service reason after completion") if name == "category" else label)
            for name, label in FIELD_LABELS.items()
        ),
        widget=forms.CheckboxSelectMultiple,
        label=gettext_lazy("Visit field visibility"),
        required=False,
    )


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required
@transaction.atomic
def configure_fields(request, organization_id):
    writing = request.method == "POST"
    require_platform_admin(request, writing=writing)
    organizations = Organization.objects.all()
    if writing:
        organizations = organizations.select_for_update(no_key=True)
    organization = get_object_or_404(organizations, pk=organization_id)
    if writing:
        require_recent_platform_factor(request)
    visible = [name for name in FIELD_LABELS if name not in organization.hidden_visit_fields]
    form = FieldSettingsForm(request.POST if writing else None, initial={"visible": visible})
    if writing and form.is_valid():
        organization.hidden_visit_fields = [
            name for name in FIELD_LABELS if name not in form.cleaned_data["visible"]
        ]
        organization.save(update_fields=["hidden_visit_fields"])
        return redirect("visit-fields", organization_id=organization.pk)
    return render(
        request,
        "queue/visit_fields.html",
        {"organization": organization, "form": form},
        status=400 if writing else 200,
    )


class PrivateVisitReporter(SafeExceptionReporterFilter):
    def get_traceback_frame_variables(self, request, tb_frame):
        # ORM exception frames may hold parameter values as well as request.POST.
        return ()


@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required
def close_with_details(request, location_id, entry_id, interaction_id):
    request.exception_reporter_filter = PrivateVisitReporter()
    try:
        return _close_with_details(request, location_id, entry_id, interaction_id)
    except DatabaseError, privacy_journal.JournalError:
        # Database exceptions can include a copy of the rejected row.
        return HttpResponse(_("The visit could not be saved. Try again."), status=503)


def _completion_revision(request, active, organization, details):
    values = [
        request.session.session_key,
        request.user.pk,
        active.pk,
        active.entry.service_category_id,
        sorted(organization.hidden_visit_fields),
        tuple(getattr(details, name) for name in ("pk", "privacy", *VISIT_PERSONAL_FIELDS))
        if details is not None
        else None,
    ]
    # Only the keyed digest leaves the server, never the existing personal values.
    return salted_hmac(
        "queue.visit-completion", dumps(values, default=str), algorithm="sha256"
    ).hexdigest()


@transaction.atomic
def _close_with_details(request, location_id, entry_id, interaction_id):
    writing = request.method == "POST"
    browser_finish = request.headers.get("X-Visit-Completion") == "1"
    store = _location(request.user, location_id, roles=[LocationGrant.Role.AGENT], lock=writing)
    if not privacy_journal.current():
        return render(
            request,
            "queue/visit_detail_form.html",
            {"store": store, "problem": _("Visit details are temporarily unavailable.")},
            status=503,
        )
    active = (
        Interaction.objects.select_related("entry")
        .filter(pk=interaction_id, entry_id=entry_id, entry__location=store, agent=request.user)
        .first()
    )
    if active is None:
        raise Http404
    if active.ended_at is not None:
        return render(
            request,
            "queue/visit_detail_form.html",
            {"store": store, "problem": _("This intervention is no longer active.")},
            status=409,
        )

    details = VisitDetails.objects.filter(entry_id=entry_id).first()
    original_name = details.customer_name if details else ""
    protected = details is not None and details.privacy != VisitDetails.Privacy.ORDINARY
    if protected and writing and any(name in request.POST for name in VISIT_PERSONAL_FIELDS):
        return render(
            request,
            "queue/visit_detail_form.html",
            {"store": store, "problem": _("Visit details are temporarily unavailable.")},
            status=409,
        )

    organizations = Organization.objects.all()
    if writing:
        organizations = organizations.select_for_update(no_key=True)
    organization = organizations.get(pk=store.organization_id)
    revision = _completion_revision(request, active, organization, details)
    if browser_finish and request.method == "HEAD":
        return HttpResponse(status=204, headers={"X-Visit-Revision": revision})
    if writing and not constant_time_compare(revision, request.POST.get("revision", "")):
        return render(
            request,
            "queue/visit_detail_form.html",
            {
                "store": store,
                "problem": _("This form is out of date. Reopen the active visit to continue."),
            },
            status=409,
        )
    form = VisitForm(
        request.POST if writing else None,
        instance=None if protected else details,
        reason_only=protected,
        initial={
            "category": active.entry.service_category_id
            if active.entry.service_category_id and active.entry.service_category.active
            else None
        },
        organization=organization,
        writing=writing,
    )
    action = request.POST.get("action", "finish") if writing else "finish"
    transfer_form = VisitTransferForm(
        request.POST if writing and action == "transfer" else None,
        user=request.user,
        location=store,
    )
    transfer_available = transfer_form.fields["recipient"].queryset.exists()
    status = 200
    if writing and action == "transfer":
        if transfer_form.is_valid():
            try:
                transfer_service(
                    request.user,
                    store.pk,
                    entry_id=entry_id,
                    interaction_id=interaction_id,
                    recipient_id=transfer_form.cleaned_data["recipient"].pk,
                )
            except QueueConflict as error:
                transfer_form.add_error("recipient", error)
                status = 409
            except ValidationError as error:
                transfer_form.add_error(None, error)
                status = 400
            else:
                return redirect("location-queue", location_id)
        else:
            status = 400
    elif writing and action == "finish" and form.is_valid():
        try:
            complete_service(
                request.user,
                store.pk,
                entry_id=entry_id,
                interaction_id=interaction_id,
                category_id=form.cleaned_data["category"].pk,
            )
        except QueueConflict:
            form.add_error(None, _("This intervention is no longer active."))
            if browser_finish:
                return HttpResponse(status=409)
        except ValidationError as error:
            form.add_error("category", error)
        else:
            visit = active.entry
            if (
                original_name
                and form.cleaned_data.get("customer_name", original_name) != original_name
            ):
                retention.erase_arrival_names([visit])
                form.instance.pk = None
            if any(value for name, value in form.cleaned_data.items() if name != "category"):
                form.instance.entry = visit
                if form.instance.follow_up:
                    form.instance.follow_up_grant = LocationGrant.objects.get(
                        location=store, user=request.user, role=LocationGrant.Role.AGENT
                    )
                form.save()
            if browser_finish:
                return HttpResponse(status=204, headers={"X-Visit-Completion": "finished"})
            return redirect("location-queue", location_id)
    elif writing:
        form.add_error(None, _("Check the form and try again."))
        status = 400
    return render(
        request,
        "queue/visit_detail_form.html",
        {
            "store": store,
            "ticket": active.entry,
            "interaction": active,
            "form": form,
            "transfer_form": transfer_form,
            "transfer_available": transfer_available,
            "revision": revision,
            "captured_at": timezone.now(),
            "language_return_url": reverse(
                "close-visit-details", args=[location_id, entry_id, interaction_id]
            ),
        },
        status=400 if writing and action == "finish" and form.errors else status,
    )


@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required
@with_report_challenge
def my_visits(request, location_id, interaction_id=None, *, task_only=False):
    request.exception_reporter_filter = PrivateVisitReporter()
    try:
        pending = interaction_id is None and request.GET.get("pending") == "1"
        initial = None
        if not pending and not task_only:
            # Wait for any privacy mutation under the store lock, then release
            # the short authorization locks before rendering personal history.
            with transaction.atomic():
                _location(request.user, location_id, roles=[LocationGrant.Role.AGENT], lock=True)
                if not privacy_journal.current():
                    return HttpResponse(_("Visit details are temporarily unavailable."), status=503)
                initial = report_scope(request, location_id, personal=True)
        response = _my_visits(request, location_id, interaction_id, task_only=task_only)
        if initial is not None and response.status_code in (200, 400):
            require_same_report_scope(request, location_id, initial, personal=True)
        return response
    except DatabaseError:
        return HttpResponse(_("The visit could not be loaded or updated. Try again."), status=503)


@transaction.atomic
def _my_visits(request, location_id, interaction_id, *, task_only):
    writing = interaction_id is not None and request.method == "POST"
    reads_details = (
        interaction_id is not None or request.method == "POST" or request.GET.get("pending") == "1"
    )
    store = _location(
        request.user, location_id, roles=[LocationGrant.Role.AGENT], lock=reads_details
    )
    if reads_details and not privacy_journal.current():
        return HttpResponse(_("Visit details are temporarily unavailable."), status=503)
    organization = (
        Organization.objects.select_for_update(no_key=True).get(pk=store.organization_id)
        if writing
        else store.organization
    )
    hidden = effective_hidden_fields(organization)
    interventions = Interaction.objects.filter(
        entry__location=store, ended_at__isnull=False
    ).select_related("entry__service_category")
    context = {"store": store, "store_timezone": ZoneInfo(store.timezone_name)}
    now = timezone.now()
    pending = interaction_id is None and request.GET.get("pending") == "1"
    if not pending and not task_only:
        interventions = interventions.filter(agent=request.user)
    if interaction_id is None:
        if pending and "follow_up" in hidden:
            raise Http404
        review = pending and request.GET.get("review") == "1"
        show_next_contact = pending and not review and "next_contact" not in hidden
        period = request.GET.get("period", "") if show_next_contact else ""
        if period not in PENDING_PERIODS:
            period = ""
        today = now.astimezone(context["store_timezone"]).date()
        date_filters = {
            "today": {CONTACT_DATE: today},
            "overdue": {f"{CONTACT_DATE}__lt": today},
            "upcoming": {f"{CONTACT_DATE}__gt": today},
            "unscheduled": {f"{CONTACT_DATE}__isnull": True},
        }
        if pending:
            assigned = interventions.filter(entry__details__follow_up_grant__user=request.user)
            actionable = pending_interventions(assigned, store, organization, now)
            # Keep incomplete tasks resolvable without requesting historical access.
            # They remain outside operational counts and date filters.
            incomplete = resolvable_interventions(assigned, store, organization, now).exclude(
                pk__in=actionable.values("pk")
            )
            if review:
                if request.method == "POST":
                    raise Http404
                interventions = incomplete
            else:
                context["needs_review"] = incomplete.exists()
                interventions = actionable.select_related("entry__details")
            if period in date_filters:
                interventions = interventions.filter(**date_filters[period])
        searching = request.method == "POST"
        if searching and not pending:
            interventions = ordinary_interventions(interventions, store, organization, now)
        search = None
        if not review:
            interventions, search = filter_visits(request, interventions, hidden, tasks=pending)
        if pending:
            tasks = pending_tasks(store, organization, now, user=request.user)
            incomplete_tasks = (
                ordinary_tasks(store, organization, now)
                .filter(assignee__in=grants_for(request.user))
                .exclude(pk__in=tasks.values("pk"))
            )
            if review:
                tasks = incomplete_tasks
            else:
                context["needs_review"] |= incomplete_tasks.exists()
                context["can_create_task"] = task_creation_allowed(organization)
                if show_next_contact:
                    if period in date_filters:
                        tasks = tasks.filter(
                            **{
                                key.removeprefix("entry__"): value
                                for key, value in date_filters[period].items()
                            }
                        )
                    else:
                        tasks = tasks.filter(details__next_contact__isnull=True)
                tasks = filter_tasks(tasks, search, hidden)
            task_rows = tasks.order_by("pk")
            if show_next_contact:
                task_rows = task_rows.values_list(
                    "pk", "details__next_contact", "details__contact_time"
                )
            else:
                task_rows = task_rows.values_list("pk")
            context["task_page"] = Paginator(task_rows, 25).get_page(
                (request.POST if searching else request.GET).get("task_page")
            )
        invalid = searching and not search.is_valid()
        if searching:
            interventions = interventions.select_related("entry__details")
        order = (CONTACT_DATE, "-ended_at", "-pk") if period == "upcoming" else ("-ended_at", "-pk")
        pages = Paginator(interventions.order_by(*order), 25)
        list_url = reverse("my-visits", args=[store.pk])
        if pending:
            list_url += "?pending=1"
        if review:
            list_url += "&review=1"
        if period in date_filters:
            list_url += f"&period={period}"
        context.update(
            page=pages.get_page((request.POST if searching else request.GET).get("page")),
            pending=pending,
            review=review,
            show_follow_up="follow_up" not in hidden,
            search=search,
            searching=searching,
            show_customer_name=searching and "customer_name" not in hidden,
            show_category="category" not in hidden,
            show_next_contact=show_next_contact,
            period=period,
            today=today,
            report_url=reverse("daily-report", args=[store.pk]),
            list_url=list_url,
            export_form=(
                None
                if pending
                or VisitExportRestriction.denies(store.organization_id, store.pk, request.user.pk)
                else ExportDateForm(
                    initial={
                        "day": timezone.localdate(timezone=context["store_timezone"]).isoformat()
                    }
                )
            ),
        )
        response = render(request, "queue/my_visits.html", context, status=400 if invalid else 200)
        require_current_visit_policy(organization)
        return response

    origin, return_url = visit_return(store, hidden, request.GET)
    if task_only:
        if origin not in ("agenda", "pending"):
            origin, return_url = visit_return(store, hidden, {"origin": "pending"})
        interventions = resolvable_interventions(
            interventions.filter(entry__details__follow_up_grant__user=request.user),
            store,
            organization,
            now,
        )
    selected = get_object_or_404(interventions, pk=interaction_id)
    values = []
    details = None
    selected_query = interventions.filter(pk=selected.pk)
    visible = ordinary_interventions(selected_query, store, organization, now)
    assigned = selected_query.filter(entry__details__follow_up_grant__user=request.user)
    resolvable = resolvable_interventions(assigned, store, organization, now)
    eligible = pending_interventions(assigned, store, organization, now)
    if (resolvable if writing else visible).exists():
        records = VisitDetails.objects.filter(entry_id=selected.entry_id)
        if writing:
            records = records.select_for_update(no_key=True)
        details = records.first()
    follow_up_form = None
    legacy_follow_up = False
    status = 200
    if details and (writing or resolvable.exists()):
        legacy_follow_up = not eligible.exists()
        form_hidden = {*hidden, "next_contact"} if legacy_follow_up else hidden
        follow_up_form = FollowUpForm(
            request.POST if writing else None,
            hidden=form_hidden,
            initial={"next_contact": details.next_contact},
        )
        if writing:
            action = request.POST.get("action")
            updates = {}
            if action == "resolve":
                updates["follow_up"] = False
                updates["follow_up_grant"] = None
                FollowUpEvent.objects.create(
                    entry_id=selected.entry_id,
                    actor=request.user,
                    subject=request.user,
                    action=FollowUpEvent.Action.RESOLVED,
                )
                if "next_contact" not in hidden:
                    updates["next_contact"] = None
            elif action == "reschedule" and "next_contact" in follow_up_form.fields:
                if follow_up_form.is_valid():
                    updates["next_contact"] = follow_up_form.cleaned_data["next_contact"]
            if updates:
                for name, value in updates.items():
                    setattr(details, name, value)
                details.save(update_fields=updates.keys())
                if origin:
                    return redirect(return_url)
                return redirect("my-visit", location_id, interaction_id)
            status = 400
    elif writing:
        raise Http404

    if details:
        hidden = effective_hidden_fields(organization, details)
        if task_only:
            hidden.update({"customer_type", "customer_name", "email", "carrier"})
            if legacy_follow_up:
                hidden.update(
                    {"document_type", "document_number", "phone", "notes", "next_contact"}
                )
        fields = {
            "customer_type": details.get_customer_type_display(),
            "customer_name": details.customer_name,
            "document_type": details.get_document_type_display(),
            "document_number": details.document_number,
            "phone": details.phone,
            "carrier": details.carrier_label(),
            "email": details.email,
            "notes": details.notes,
            "follow_up": _("Yes") if details.follow_up else "",
            "next_contact": details.next_contact,
        }
        values = [
            (FIELD_LABELS[name], value)
            for name, value in fields.items()
            if name not in hidden and value
        ]
    context.update(
        intervention=selected,
        task_only=task_only,
        return_url=return_url,
        origin=origin,
        detail_values=values,
        follow_up_form=follow_up_form,
        legacy_follow_up=legacy_follow_up,
        show_category="category" not in hidden,
    )
    response = render(request, "queue/my_visit.html", context, status=status)
    require_current_visit_policy(organization)
    return response
