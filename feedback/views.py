from django.contrib import messages
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from accounts.models import User
from core.permissions import role_required
from dashboard.services import client_ip

from . import services
from .forms import ComplaintForm, ComplaintUpdateForm, RatingForm
from .models import Complaint, Rating

members = role_required(User.Role.MIGRANT, User.Role.CONTRACTOR, User.Role.OWNER)
admin_only = role_required(User.Role.ADMIN)


@never_cache
@members
def mine(request):
    user = request.user
    rated_work = set(user.ratings_given.values_list("worker_selection_id", flat=True))
    rated_contracts = set(user.ratings_given.values_list("contractor_application_id", flat=True))
    is_owner = user.role == User.Role.OWNER

    rows = []
    for work in services.work_of(user):
        migrant, contractor = services._work_parties(work)
        other = contractor if user.pk == migrant.pk else migrant
        rows.append({
            "title": work.job_application.vacancy.title, "person": other.full_name,
            "rate": ("work", work.pk)
            if work.status == "COMPLETED" and work.pk not in rated_work else None,
            "complain": ("job", work.job_application_id),
        })
    # Offers that did not become work can still be complained about.
    for application in services.offers_of(user).filter(selection__isnull=True):
        migrant, contractor = services._job_parties(application)
        other = contractor if user.pk == migrant.pk else migrant
        rows.append({
            "title": application.vacancy.title, "person": other.full_name,
            "rate": None, "complain": ("job", application.pk),
        })
    for contract in services.contracts_of(user):
        owner, contractor = services._contract_parties(contract)
        ratable = (contract.status == "SELECTED" and contract.project.status == "COMPLETED"
                   and contract.pk not in rated_contracts)
        rows.append({
            "title": contract.project.name,
            "person": (contractor if is_owner else owner).full_name,
            "rate": ("contract", contract.pk) if ratable else None,
            "complain": ("contract", contract.pk),
        })
    return render(request, "feedback/mine.html", {
        "rows": rows,
        "received": user.ratings_received.all(),
        "made": user.complaints_made.select_related("against"),
        "against_me": user.complaints_against.all(),
    })


def _submit(request, kind, pk, form_class, target_function, action, template, success):
    try:
        target = target_function(request.user, kind, pk)
    except services.FeedbackError as error:
        messages.error(request, str(error))
        return redirect("feedback:mine")
    if target is None:
        raise Http404
    form = form_class(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            action(user=request.user, kind=kind, pk=pk, **form.cleaned_data)
        except services.FeedbackError as error:
            form.add_error(None, str(error))
        else:
            messages.success(request, success)
            return redirect("feedback:mine")
    return render(request, template, {"form": form, "person": target[0]})


@never_cache
@members
def rate(request, kind, pk):
    if kind not in ("work", "contract"):
        raise Http404
    return _submit(request, kind, pk, RatingForm, services.rating_target, services.rate,
                   "feedback/rate.html", _("Rating saved."))


@never_cache
@members
def complain(request, kind, pk):
    if kind not in ("job", "contract"):
        raise Http404
    return _submit(request, kind, pk, ComplaintForm, services.complaint_target,
                   services.file_complaint, "feedback/complain.html",
                   _("Complaint sent to the administrator."))


# ------------------------------------------------------------ admin
def _page(request, items):
    return Paginator(items, 20).get_page(request.GET.get("page"))


@never_cache
@admin_only
def manage_complaints(request):
    items = Complaint.objects.select_related("complainant", "against")
    return render(request, "feedback/manage_complaints.html", {"page": _page(request, items)})


@never_cache
@admin_only
def manage_complaint(request, pk):
    complaint = get_object_or_404(
        Complaint.objects.select_related("complainant", "against"), pk=pk)
    form = ComplaintUpdateForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            services.update_complaint(
                admin=request.user, complaint_id=pk, ip=client_ip(request), **form.cleaned_data)
        except services.FeedbackError as error:
            messages.error(request, str(error))
        else:
            messages.success(request, _("Complaint updated."))
        return redirect("feedback:manage_complaint", pk=pk)
    return render(request, "feedback/manage_complaint.html", {
        "complaint": complaint, "form": form,
        "open": complaint.status not in services.CLOSED,
    })


@never_cache
@admin_only
def manage_ratings(request):
    items = Rating.objects.select_related("rater", "ratee")
    return render(request, "feedback/manage_ratings.html", {"page": _page(request, items)})


@require_POST
@admin_only
def hide(request, pk):
    get_object_or_404(Rating, pk=pk)
    try:
        services.hide_rating(admin=request.user, rating_id=pk,
                             reason=request.POST.get("reason", ""), ip=client_ip(request))
    except services.FeedbackError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, _("Comment hidden."))
    return redirect("feedback:manage_ratings")
