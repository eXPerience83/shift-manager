"""Platform administration for organizations and their stores."""

from functools import wraps
from zoneinfo import available_timezones

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, OperationalError, transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods

from shift_manager.accounts.factors import promote_login_mfa, verify_factor
from shift_manager.accounts.models import (
    MAX_AGENT_ABSOLUTE_MINUTES,
    MAX_AGENT_IDLE_MINUTES,
    MAX_REPORT_MINUTES,
    MAX_TRUSTED_DEVICE_DAYS,
    AgentLoginPolicyEvent,
    AgentMFAPolicyEvent,
    AgentSessionPolicyEvent,
    Factor,
    InstanceIdentity,
    Location,
    LocationGrant,
    Organization,
    ReportPolicyEvent,
    ReportProof,
    TrustedDevice,
    User,
    validate_display_name,
)
from shift_manager.accounts.permissions import ordinary_login_candidates
from shift_manager.accounts.sessions import VERIFIED, current_session_user, session_time
from shift_manager.queue.models import ServiceCategory, VisitPrivacyAudit


def require_platform_admin(request, *, writing=False):
    if not request.user.is_superuser:
        raise Http404
    if (
        writing
        and not User.objects.select_for_update(no_key=True)
        .filter(pk=request.user.pk, is_active=True, is_superuser=True)
        .exists()
    ):
        raise Http404


def require_recent_platform_factor(request):
    """Call under the user lock, after any organization lock has been acquired."""
    marker = request.session.get(VERIFIED)
    if (
        not marker
        or not marker.get("generation")
        or not 0 <= session_time() - marker["start"] < 300
        or not Factor.objects.filter(user=request.user, generation=marker["generation"]).exists()
    ):
        raise PermissionDenied(_("Sign out and sign back in to change platform settings."))


class DisplayNameForm(forms.Form):
    display_name = forms.CharField(
        label=gettext_lazy("Display name"), max_length=80, validators=[validate_display_name]
    )


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required
@transaction.atomic
def display_identity(request, organization_id=None):
    writing = request.method == "POST"
    require_platform_admin(request, writing=writing)
    records = (
        Organization.objects.all()
        if organization_id is not None
        else InstanceIdentity.objects.all()
    )
    if writing:
        records = records.select_for_update(no_key=True)
    if organization_id is not None:
        identity = get_object_or_404(records, pk=organization_id)
    else:
        identity = records.filter(pk=1).first() or InstanceIdentity()
    form = DisplayNameForm(initial={"display_name": identity.display_name})
    preview = None
    status = 200
    if writing:
        require_recent_platform_factor(request)
        action = request.POST.get("action")
        if action == "reset":
            identity.display_name = ""
        elif action in {"preview", "save"}:
            form = DisplayNameForm(request.POST)
            if not form.is_valid():
                status = 400
            elif action == "preview":
                preview = form.cleaned_data["display_name"]
            else:
                identity.display_name = form.cleaned_data["display_name"]
        else:
            raise Http404
        if status == 200 and action != "preview":
            if organization_id is None:
                InstanceIdentity.objects.update_or_create(
                    pk=1, defaults={"display_name": identity.display_name}
                )
            else:
                identity.save(update_fields=["display_name"])
            return redirect(request.path)
    return render(
        request,
        "accounts/display_identity.html",
        {
            "form": form,
            "preview": preview,
            "organization": identity if organization_id is not None else None,
        },
        status=status,
    )


class OrganizationForm(forms.ModelForm):
    class Meta:
        model = Organization
        fields = ["name"]
        labels = {"name": gettext_lazy("Name")}


class StoreForm(forms.ModelForm):
    timezone_name = forms.ChoiceField(
        label=gettext_lazy("Time zone"),
        help_text=gettext_lazy("Use an IANA time zone such as Europe/Madrid or UTC."),
    )

    class Meta:
        model = Location
        fields = ["name", "timezone_name"]
        labels = {"name": gettext_lazy("Name")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        zones = sorted(available_timezones() - {"UTC"})
        self.fields["timezone_name"].choices = [
            ("UTC", "UTC"),
            *((zone, zone.replace("_", " ")) for zone in zones),
        ]


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required
@transaction.atomic
def organizations(request):
    editing = request.method == "POST"
    require_platform_admin(request, writing=editing)
    if editing:
        require_recent_platform_factor(request)
    form = OrganizationForm(request.POST if editing else None)
    if editing and form.is_valid():
        try:
            with transaction.atomic():
                organization = form.save()
        except IntegrityError:
            if not Organization.objects.filter(name=form.cleaned_data["name"]).exists():
                raise
            form.add_error("name", _("An organization with this name already exists."))
        else:
            return redirect("platform-stores", organization_id=organization.pk)
    return render(
        request,
        "accounts/organizations.html",
        {"form": form, "organizations": Organization.objects.order_by("name")},
        status=400 if editing else 200,
    )


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required
@transaction.atomic
def stores(request, organization_id):
    editing = request.method == "POST"
    require_platform_admin(request, writing=editing)
    organizations = Organization.objects.all()
    if editing:
        organizations = organizations.select_for_update(no_key=True)
    organization = get_object_or_404(organizations, pk=organization_id)
    if editing:
        require_recent_platform_factor(request)

    locations = Location.objects.filter(organization=organization)
    form = StoreForm(
        request.POST if editing else None,
        instance=Location(organization=organization),
    )
    if editing and form.is_valid():
        if locations.filter(name=form.cleaned_data["name"]).exists():
            form.add_error("name", _("This organization already has a store with this name."))
        elif not ServiceCategory.objects.filter(organization=organization, active=True).exists():
            form.add_error(None, _("Activate a category before adding a store."))
        else:
            form.save()
            return redirect("platform-stores", organization_id=organization.pk)
    return render(
        request,
        "accounts/organization_stores.html",
        {
            "form": form,
            "organization": organization,
            "locations": locations.order_by("name"),
            "language_return_url": reverse("platform-stores", args=[organization.pk]),
        },
        status=400 if editing else 200,
    )


class RetentionForm(forms.ModelForm):
    visit_retention_months = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=32767,
        label=gettext_lazy("Retention in calendar months"),
        help_text=gettext_lazy("Leave blank to disable visit expiry."),
    )

    class Meta:
        model = Organization
        fields = ["visit_retention_months"]


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required
@transaction.atomic
def visit_retention(request, organization_id):
    writing = request.method == "POST"
    require_platform_admin(request, writing=writing)
    organizations = Organization.objects.all()
    if writing:
        organizations = organizations.select_for_update(no_key=True)
    organization = get_object_or_404(organizations, pk=organization_id)
    if writing:
        require_recent_platform_factor(request)
    form = RetentionForm(request.POST if writing else None, instance=organization)
    if writing and form.is_valid():
        if form.has_changed():
            form.save()
            VisitPrivacyAudit.objects.create(
                organization=organization,
                actor=request.user,
                action="policy",
                months=organization.visit_retention_months,
                finished_at=timezone.now(),
            )
        return redirect("visit-retention", organization_id=organization.pk)
    return render(
        request,
        "accounts/visit_retention.html",
        {"form": form, "organization": organization},
        status=400 if writing else 200,
    )


class AgentMFAPolicyForm(forms.Form):
    agent_mfa_required = forms.TypedChoiceField(
        choices=[("True", gettext_lazy("Required")), ("False", gettext_lazy("Optional"))],
        coerce=lambda value: value == "True",
        label=gettext_lazy("Agent MFA policy"),
        help_text=gettext_lazy("Administrators and accounts requiring login MFA always use it."),
    )


def _retry_busy_policy(view):
    @wraps(view)
    def checked(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except OperationalError as error:
            if getattr(error.__cause__, "sqlstate", None) != "55P03":
                raise
            message = _("This account is being updated. Try again.")
            if request.resolver_match.url_name == "agent-login-policy":
                message = _(
                    "This account is being updated. Try again with a new authenticator code."
                )
            return HttpResponse(message, status=409)

    return checked


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required
@_retry_busy_policy
@transaction.atomic
def agent_mfa_policy(request, organization_id):
    writing = request.method == "POST"
    require_platform_admin(request, writing=writing)
    organizations = Organization.objects.all()
    if writing:
        organizations = organizations.select_for_update(no_key=True)
    organization = get_object_or_404(organizations, pk=organization_id)
    if writing:
        require_recent_platform_factor(request)
    form = AgentMFAPolicyForm(
        request.POST if writing else None,
        initial={"agent_mfa_required": str(organization.agent_mfa_required)},
    )
    if writing and form.is_valid():
        required = form.cleaned_data["agent_mfa_required"]
        if required != organization.agent_mfa_required:
            organization.agent_mfa_required = required
            organization.agent_mfa_revision += 1
            organization.save(update_fields=["agent_mfa_required", "agent_mfa_revision"])
            if required:
                # Include in-flight enrollments before testing factor eligibility.
                subjects = (
                    User.objects.filter(
                        locationgrant__location__organization=organization,
                        locationgrant__role="agent",
                    )
                    .select_for_update(no_key=True, nowait=True, of=("self",))
                    .order_by("pk")
                )
                for subject in subjects:
                    promote_login_mfa(subject)
                require_recent_platform_factor(request)
            AgentMFAPolicyEvent.objects.create(
                organization=organization,
                actor=request.user,
                required=organization.agent_mfa_required,
            )
        return redirect("agent-mfa-policy", organization_id=organization.pk)
    return render(
        request,
        "accounts/agent_mfa_policy.html",
        {"form": form, "organization": organization},
        status=400 if writing else 200,
    )


class ReportPolicyForm(forms.Form):
    mode = forms.TypedChoiceField(
        label=gettext_lazy("Report verification"),
        choices=Organization.ReportMode.choices,
        coerce=int,
    )
    minutes = forms.IntegerField(
        label=gettext_lazy("Validity in minutes"), min_value=1, max_value=MAX_REPORT_MINUTES
    )
    revision = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    code = forms.RegexField(
        r"^[0-9]{6}$",
        label=gettext_lazy("New authenticator code"),
        widget=forms.PasswordInput(
            attrs={"autocomplete": "one-time-code", "inputmode": "numeric", "maxlength": 6}
        ),
    )


class AgentLoginForm(forms.Form):
    username = forms.CharField(max_length=150, label=gettext_lazy("Existing username"))
    confirm = forms.BooleanField(label=gettext_lazy("Allow password-only sign-in for this account"))
    code = ReportPolicyForm.base_fields["code"]


def _login_policy_subject(request, organization_id, username):
    actor = current_session_user(request)
    if not actor.is_superuser:
        raise Http404
    organization = get_object_or_404(
        Organization.objects.select_for_update(no_key=True), pk=organization_id
    )
    # Staff actions may already hold this user while waiting for the organization.
    # Fail fast and read eligibility in a fresh statement after acquiring the lock.
    locked = get_object_or_404(
        User.objects.select_for_update(no_key=True, nowait=True),
        username=username,
        is_active=True,
        is_staff=False,
        is_superuser=False,
    )
    require_recent_platform_factor(request)
    if request.session[VERIFIED].get("method") != "totp":
        raise PermissionDenied
    eligible = ordinary_login_candidates().filter(
        pk=locked.pk,
        login_mfa_required=True,
        factor__isnull=False,
        locationgrant__location__organization=organization,
        locationgrant__role=LocationGrant.Role.AGENT,
    )
    subject = get_object_or_404(eligible)
    if not subject.has_usable_password():
        raise PermissionDenied
    grant = LocationGrant.objects.get(user=subject, role=LocationGrant.Role.AGENT)
    scope = (
        actor.pk,
        subject.pk,
        subject.assignment_revision,
        subject.factor.generation,
        grant.pk,
        organization.agent_mfa_revision,
        organization.report_revision,
    )
    return subject, scope


@sensitive_variables()
def _allow_ordinary_login(request, organization_id, data):
    with transaction.atomic():
        _, initial = _login_policy_subject(request, organization_id, data["username"])
    generation = verify_factor(request.user, data["code"], recovery=False)
    if generation is None or str(generation) != request.session[VERIFIED]["generation"]:
        return False
    with transaction.atomic():
        subject, current = _login_policy_subject(request, organization_id, data["username"])
        if current != initial:
            raise PermissionDenied
        subject.login_mfa_required = False
        subject.assignment_revision += 1
        subject.save(update_fields=["login_mfa_required", "assignment_revision"])
        TrustedDevice.objects.filter(user=subject).delete()
        ReportProof.objects.filter(user=subject).delete()
        AgentLoginPolicyEvent.objects.create(
            organization_id=organization_id,
            actor=request.user,
            subject=subject,
            assignment_revision=subject.assignment_revision,
        )
    return True


@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required
@_retry_busy_policy
def agent_login_policy(request, organization_id):
    require_platform_admin(request)
    organization = get_object_or_404(Organization, pk=organization_id)
    writing = request.method == "POST"
    form = AgentLoginForm(request.POST if writing else None)
    if writing and form.is_valid():
        if _allow_ordinary_login(request, organization_id, form.cleaned_data):
            return redirect("agent-mfa-policy", organization_id=organization_id)
        form.add_error(None, _("The code could not be verified."))
    return render(
        request,
        "accounts/agent_login_policy.html",
        {
            "organization": organization,
            "form": form,
            "language_return_url": reverse("agent-login-policy", args=[organization.pk]),
        },
        status=400 if writing else 200,
    )


def _locked_report_policy(request, organization_id, revision):
    user = current_session_user(request)
    if not user.is_superuser:
        raise Http404
    organization = get_object_or_404(
        Organization.objects.select_for_update(no_key=True), pk=organization_id
    )
    require_recent_platform_factor(request)
    if revision != organization.report_revision:
        raise PermissionDenied
    return organization


@sensitive_variables()
def _save_report_policy(request, organization_id, data):
    # Consume the step independently, then recheck the session, role and settings
    # after any concurrent change. A rejected write cannot restore the code.
    with transaction.atomic():
        _locked_report_policy(request, organization_id, data["revision"])
    generation = verify_factor(request.user, data["code"], recovery=False)
    if generation is None or str(generation) != request.session[VERIFIED]["generation"]:
        return False
    with transaction.atomic():
        organization = _locked_report_policy(request, organization_id, data["revision"])
        previous = (organization.report_mode, organization.report_minutes)
        if previous == (data["mode"], data["minutes"]):
            return True
        organization.report_mode = data["mode"]
        organization.report_minutes = data["minutes"]
        organization.report_revision += 1
        organization.save(update_fields=["report_mode", "report_minutes", "report_revision"])
        ReportPolicyEvent.objects.create(
            actor=request.user,
            organization=organization,
            previous_mode=previous[0],
            previous_minutes=previous[1],
            mode=organization.report_mode,
            minutes=organization.report_minutes,
            revision=organization.report_revision,
        )
        ReportProof.objects.filter(organization=organization).delete()
    return True


@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required
def report_policy(request, organization_id):
    require_platform_admin(request)
    organization = get_object_or_404(Organization, pk=organization_id)
    writing = request.method == "POST"
    form = ReportPolicyForm(
        request.POST if writing else None,
        initial={
            "mode": organization.report_mode,
            "minutes": organization.report_minutes,
            "revision": organization.report_revision,
        },
    )
    if writing and form.is_valid():
        if _save_report_policy(request, organization_id, form.cleaned_data):
            return redirect("report-policy", organization_id=organization_id)
        form.add_error(None, _("The code could not be verified."))
    return render(
        request,
        "accounts/report_policy.html",
        {"form": form, "organization": organization},
        status=400 if writing else 200,
    )


class AgentSessionPolicyForm(forms.ModelForm):
    agent_idle_minutes = forms.IntegerField(
        min_value=1,
        max_value=MAX_AGENT_IDLE_MINUTES,
        label=gettext_lazy("Agent inactivity limit (minutes)"),
    )
    agent_absolute_minutes = forms.IntegerField(
        min_value=1,
        max_value=MAX_AGENT_ABSOLUTE_MINUTES,
        label=gettext_lazy("Agent maximum session duration (minutes)"),
    )
    agent_trusted_device_days = forms.IntegerField(
        min_value=0,
        max_value=MAX_TRUSTED_DEVICE_DAYS,
        label=gettext_lazy("Trusted device duration (days)"),
        help_text=gettext_lazy("Use 0 to disable trusted devices."),
    )

    class Meta:
        model = Organization
        fields = ["agent_idle_minutes", "agent_absolute_minutes", "agent_trusted_device_days"]

    def clean(self):
        values = super().clean()
        idle = values.get("agent_idle_minutes")
        absolute = values.get("agent_absolute_minutes")
        if idle is not None and absolute is not None and idle > absolute:
            self.add_error(
                "agent_idle_minutes",
                _("The inactivity limit cannot exceed the maximum session duration."),
            )
        return values


class AppearanceForm(forms.ModelForm):
    class Meta:
        model = Organization
        fields = ["appearance_palette"]
        labels = {"appearance_palette": gettext_lazy("Default color palette")}


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required
@transaction.atomic
def agent_session_policy(request, organization_id):
    writing = request.method == "POST"
    require_platform_admin(request, writing=writing)
    organizations = Organization.objects.all()
    if writing:
        organizations = organizations.select_for_update(no_key=True)
    organization = get_object_or_404(organizations, pk=organization_id)
    if writing:
        require_recent_platform_factor(request)
    form = AgentSessionPolicyForm(request.POST if writing else None, instance=organization)
    if writing and form.is_valid():
        if form.has_changed():
            organization.agent_mfa_revision += 1
            organization.save(update_fields=[*form.Meta.fields, "agent_mfa_revision"])
            AgentSessionPolicyEvent.objects.create(
                organization=organization,
                actor=request.user,
                idle_minutes=organization.agent_idle_minutes,
                absolute_minutes=organization.agent_absolute_minutes,
                trusted_device_days=organization.agent_trusted_device_days,
            )
        return redirect("agent-session-policy", organization_id=organization.pk)
    return render(
        request,
        "accounts/agent_session_policy.html",
        {"form": form, "organization": organization},
        status=400 if writing else 200,
    )


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required
@transaction.atomic
def appearance(request, organization_id):
    writing = request.method == "POST"
    require_platform_admin(request, writing=writing)
    organizations = Organization.objects.all()
    if writing:
        organizations = organizations.select_for_update(no_key=True)
    organization = get_object_or_404(organizations, pk=organization_id)
    if writing:
        require_recent_platform_factor(request)
    form = AppearanceForm(request.POST if writing else None, instance=organization)
    if writing and form.is_valid():
        if form.has_changed():
            organization.save(update_fields=["appearance_palette"])
        return redirect("organization-appearance", organization_id=organization.pk)
    return render(
        request,
        "accounts/organization_appearance.html",
        {"form": form, "organization": organization},
        status=400 if writing else 200,
    )
