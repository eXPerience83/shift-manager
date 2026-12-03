"""Manage the shared organization category catalog with platform-only access."""

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from shift_manager.accounts.models import Factor, Organization, User
from shift_manager.accounts.sessions import VERIFIED, session_time
from shift_manager.queue.models import ServiceCategory


class CategoryForm(forms.ModelForm):
    class Meta:
        model = ServiceCategory
        fields = ["name", "active"]


@never_cache
@require_safe
@login_required
def organizations(request):
    if not request.user.is_superuser:
        raise Http404
    return render(
        request,
        "queue/catalogs.html",
        {"organizations": Organization.objects.order_by("name")},
    )


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required
@transaction.atomic
def catalog(request, organization_id, category_id=None):
    if not request.user.is_superuser:
        raise Http404
    editing = request.method == "POST"
    organizations = Organization.objects.all()
    if editing:
        if (
            not User.objects.select_for_update()
            .filter(pk=request.user.pk, is_active=True, is_superuser=True)
            .exists()
        ):
            raise Http404
        organizations = organizations.select_for_update(no_key=True)
    organization = get_object_or_404(organizations, pk=organization_id)
    if editing:
        marker = request.session.get(VERIFIED)
        if (
            not marker
            or not 0 <= session_time() - marker["start"] < 300
            or not Factor.objects.filter(
                user=request.user, generation=marker["generation"]
            ).exists()
        ):
            raise PermissionDenied(_("Sign out and sign back in to manage categories."))
    categories = ServiceCategory.objects.filter(organization=organization)
    category = (
        get_object_or_404(categories, pk=category_id)
        if category_id is not None
        else ServiceCategory(organization=organization)
    )
    form = CategoryForm(request.POST if editing else None, instance=category)
    if editing and form.is_valid():
        if categories.filter(name=form.cleaned_data["name"]).exclude(pk=category_id).exists():
            form.add_error("name", _("This organization already has a category with this name."))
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
