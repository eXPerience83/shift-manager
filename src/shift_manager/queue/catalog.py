"""Manage organization catalogs with platform-only access."""

from django import forms
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from shift_manager.accounts.models import Organization
from shift_manager.accounts.platform import require_platform_admin, require_recent_platform_factor
from shift_manager.queue.models import Carrier, ServiceCategory, validate_carrier_snapshot


class CategoryForm(forms.ModelForm):
    class Meta:
        model = ServiceCategory
        fields = ["name", "active"]


class CarrierForm(forms.ModelForm):
    class Meta:
        model = Carrier
        fields = ["name", "active"]

    def clean_name(self):
        name = self.cleaned_data["name"]
        validate_carrier_snapshot(f"name:{name}")
        return name


def _catalog_organization(request, organization_id, editing):
    require_platform_admin(request, writing=editing)
    organizations = Organization.objects.all()
    if editing:
        organizations = organizations.select_for_update(no_key=True)
    organization = get_object_or_404(organizations, pk=organization_id)
    if editing:
        require_recent_platform_factor(request)
    return organization


@never_cache
@require_safe
@login_required
def catalog_index(request):
    require_platform_admin(request)
    return redirect("platform-organizations")


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required
@transaction.atomic
def catalog(request, organization_id, category_id=None):
    editing = request.method == "POST"
    organization = _catalog_organization(request, organization_id, editing)
    categories = ServiceCategory.objects.filter(organization=organization)
    category = (
        get_object_or_404(categories, pk=category_id)
        if category_id is not None
        else ServiceCategory(organization=organization)
    )
    was_active = category.pk is not None and category.active
    form = CategoryForm(request.POST if editing else None, instance=category)
    if editing and form.is_valid():
        if categories.filter(name=form.cleaned_data["name"]).exclude(pk=category_id).exists():
            form.add_error("name", _("This organization already has a category with this name."))
        elif (
            was_active
            and not form.cleaned_data["active"]
            and organization.location_set.exists()
            and not categories.filter(active=True).exclude(pk=category_id).exists()
        ):
            form.add_error("active", _("An organization with stores needs an active category."))
        else:
            form.save()
            return redirect("organization-catalog", organization_id=organization_id)
    return render(
        request,
        "queue/catalog.html",
        {
            "organization": organization,
            "category_id": category_id,
            "categories": categories.order_by("name") if category_id is None else (),
            "form": form,
            "language_return_url": (
                reverse("edit-category", args=[organization_id, category_id])
                if category_id is not None
                else reverse("organization-catalog", args=[organization_id])
            ),
        },
        status=400 if editing else 200,
    )


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required
@transaction.atomic
def carrier_catalog(request, organization_id, carrier_id=None):
    editing = request.method == "POST"
    organization = _catalog_organization(request, organization_id, editing)
    carriers = Carrier.objects.filter(organization=organization)
    carrier = (
        get_object_or_404(carriers, pk=carrier_id)
        if carrier_id is not None
        else Carrier(organization=organization)
    )
    form = CarrierForm(request.POST if editing else None, instance=carrier)
    if editing and form.is_valid():
        if carriers.filter(name=form.cleaned_data["name"]).exclude(pk=carrier_id).exists():
            form.add_error("name", _("This organization already has a carrier with this name."))
        else:
            form.save()
            return redirect("organization-carriers", organization_id=organization_id)
    return render(
        request,
        "queue/carriers.html",
        {
            "organization": organization,
            "carrier_id": carrier_id,
            "carriers": carriers.order_by("name") if carrier_id is None else (),
            "form": form,
            "language_return_url": (
                reverse("edit-carrier", args=[organization_id, carrier_id])
                if carrier_id is not None
                else reverse("organization-carriers", args=[organization_id])
            ),
        },
        status=400 if editing else 200,
    )
