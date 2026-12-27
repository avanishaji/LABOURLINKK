"""Pages for applications, offers and engagements."""

from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from accounts.models import User
from core.permissions import role_required

from . import applications as flow
from . import services
from .models import JobApplication, WorkerSelection
from .seats import held_seats

migrant_only = role_required(User.Role.MIGRANT)
contractor_only = role_required(User.Role.CONTRACTOR)
AppStatus = JobApplication.Status


def _page(request, items):
    return Paginator(items, 20).get_page(request.GET.get("page"))


def _act(request, action, success, **kwargs):
    try:
        action(user=request.user, **kwargs)
    except flow.ApplicationError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, success)


def age_on(born, today):
    if born is None:
        return None
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


def applicant_view(application):
    """BR-38: only these details are shown before a worker accepts."""
    profile = application.migrant
    return {
        "id": application.pk,
        "status": application.status,
        "status_label": application.get_status_display(),
        "note": application.note,
        "expires": application.offer_expires_at,
        "name": profile.user.full_name,
        "account": profile.user,  # used only to show the rating
        "age": age_on(profile.date_of_birth, timezone.localdate()),
        "home_state": profile.home_state,
        "district": profile.current_district,
        "preferred_districts": [p.district.name for p in profile.preferred_districts.all()],
        "skills": list(profile.skills.all()),
        "experiences": list(profile.experiences.all()),
        "qualifications": profile.qualifications,
        "languages": profile.languages,
    }


# ------------------------------------------------------------ worker
@never_cache
@migrant_only
def my_applications(request):
    flow.expire_offers()
    items = JobApplication.objects.filter(migrant__user=request.user).select_related(
        "vacancy__requirement__project__district")
    return render(request, "jobs/applications.html", {"page": _page(request, items)})


@require_POST
@migrant_only
def respond(request, pk, action):
    get_object_or_404(JobApplication, pk=pk, migrant__user=request.user)
    actions = {
        "withdraw": (flow.withdraw, _("Application withdrawn.")),
        "accept": (flow.accept_offer, _("You accepted the job.")),
        "decline": (flow.decline_offer, _("You declined the offer.")),
    }
    service, success = actions[action]
    _act(request, service, success, application_id=pk)
    return redirect("jobs:applications")


@never_cache
@migrant_only
def my_work(request):
    items = WorkerSelection.objects.filter(
        job_application__migrant__user=request.user
    ).select_related(
        "job_application__vacancy__contractor_application__contractor__user",
        "job_application__vacancy__requirement__project__district",
    )
    return render(request, "jobs/work.html", {"page": _page(request, items)})


# ------------------------------------------------------------ contractor
@never_cache
@contractor_only
def applicants(request, pk):
    flow.expire_offers()
    vacancy = get_object_or_404(services.own_vacancies(request.user), pk=pk)
    project = vacancy.requirement.project
    status = request.GET.get("status", "")
    items = vacancy.applications.select_related(
        "migrant__user", "migrant__home_state", "migrant__current_district"
    ).prefetch_related(
        "migrant__skills__skill", "migrant__experiences", "migrant__preferred_districts__district"
    )
    if status in AppStatus.values:
        items = items.filter(status=status)
    return render(request, "jobs/applicants.html", {
        "vacancy": vacancy,
        "people": [applicant_view(a) for a in items],
        "statuses": AppStatus.choices,
        "status": status,
        "held": held_seats(vacancy),
        "can_manage": project.status == "AWARDED"
        and project.awarded_application_id == vacancy.contractor_application_id,
    })


@require_POST
@contractor_only
def decide(request, pk, action):
    application = get_object_or_404(
        JobApplication, pk=pk, vacancy__contractor_application__contractor__user=request.user)
    actions = {
        "shortlist": (flow.shortlist, _("Shortlisted.")),
        "reject": (flow.reject, _("Rejected.")),
        "offer": (flow.offer, _("Offer sent.")),
        "revoke": (flow.revoke, _("Offer taken back.")),
    }
    service, success = actions[action]
    _act(request, service, success, application_id=pk)
    return redirect("jobs:applicants", pk=application.vacancy_id)


@never_cache
@contractor_only
def workers(request):
    items = WorkerSelection.objects.filter(
        job_application__vacancy__contractor_application__contractor__user=request.user
    ).select_related("job_application__migrant__user", "job_application__vacancy")
    return render(request, "jobs/workers.html", {"page": _page(request, items)})


@require_POST
@contractor_only
def end_engagement(request, pk, action):
    get_object_or_404(
        WorkerSelection, pk=pk,
        job_application__vacancy__contractor_application__contractor__user=request.user)
    if action == "complete":
        _act(request, flow.complete_engagement, _("Marked completed."), selection_id=pk)
    else:
        _act(request, flow.terminate_engagement, _("Work terminated."), selection_id=pk,
             reason=request.POST.get("reason", ""))
    return redirect("jobs:workers")


# ------------------------------------------------------------ admin
@never_cache
@role_required(User.Role.ADMIN)
def manage_applications(request):
    flow.expire_offers()
    items = JobApplication.objects.select_related("migrant__user", "vacancy")
    return render(request, "jobs/manage_applications.html", {"page": _page(request, items)})
