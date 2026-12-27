"""Placeholder dashboards. Each later phase adds real content."""

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache

from accounts.models import User
from accounts.services import get_profile, missing_for_job_application
from core.permissions import role_required
from feedback.models import Complaint
from jobs.models import JobApplication, JobVacancy, WorkerSelection
from jobs.seats import open_offer
from projects.models import Project
from verification.models import IdentificationDocument

DASHBOARDS = {
    User.Role.MIGRANT: "dashboard:migrant",
    User.Role.CONTRACTOR: "dashboard:contractor",
    User.Role.OWNER: "dashboard:owner",
    User.Role.ADMIN: "dashboard:admin",
}


@login_required
def home(request):
    """Send each person to the dashboard for their role."""
    target = DASHBOARDS.get(request.user.role)
    if target is None:
        raise PermissionDenied
    return redirect(target)


@never_cache
@role_required(User.Role.MIGRANT)
def migrant(request):
    missing = missing_for_job_application(get_profile(request.user))
    offers = JobApplication.objects.filter(open_offer(), migrant__user=request.user).count()
    return render(request, "dashboard/migrant.html", {"missing": missing, "offers": offers})


@never_cache
@role_required(User.Role.CONTRACTOR)
def contractor(request):
    return render(request, "dashboard/contractor.html")


@never_cache
@role_required(User.Role.OWNER)
def owner(request):
    return render(request, "dashboard/owner.html")


@never_cache
@role_required(User.Role.ADMIN)
def admin_home(request):
    people = User.objects.exclude(role=User.Role.ADMIN)
    counts = [(label, people.filter(role=value).count()) for value, label in User.Role.choices[:3]]
    pending = IdentificationDocument.objects.filter(status="PENDING", is_current=True).count()
    counts += [
        ("Pending documents", pending),
        ("Projects", Project.objects.count()),
        ("Vacancies", JobVacancy.objects.count()),
        ("Active engagements", WorkerSelection.objects.filter(status="ACTIVE").count()),
        ("Open complaints", Complaint.objects.filter(status__in=["OPEN", "UNDER_REVIEW"]).count()),
        ("Deletion requests", people.filter(deletion_requested_at__isnull=False)
         .exclude(full_name__startswith="Deleted user ").count()),
    ]
    return render(request, "dashboard/admin.html", {"counts": counts})
