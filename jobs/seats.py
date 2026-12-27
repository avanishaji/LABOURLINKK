"""Seat counting (BR-13, BR-14, BR-45)."""

from django.db.models import Q
from django.utils import timezone

from .models import JobApplication, JobVacancy, WorkerSelection

Status = JobVacancy.Status
TAKEN = (WorkerSelection.Status.ACTIVE, WorkerSelection.Status.COMPLETED)


def open_offer(prefix=""):
    """An offer that has not expired."""
    return Q(**{
        f"{prefix}status": JobApplication.Status.OFFERED,
        f"{prefix}offer_expires_at__gt": timezone.now(),
    })


def held_filter(prefix=""):
    """Applications that hold a seat: open offers, active or completed work."""
    return open_offer(prefix) | Q(**{f"{prefix}selection__status__in": TAKEN})


def held_seats(vacancy):
    return JobApplication.objects.filter(held_filter(), vacancy=vacancy).count()


def completed_seats(vacancy):
    return WorkerSelection.objects.filter(
        job_application__vacancy=vacancy, status=WorkerSelection.Status.COMPLETED
    ).count()


def committed_seats(requirement, excluding=None):
    """Seats of one skill already promised, across every contractor."""
    total = 0
    vacancies = JobVacancy.objects.filter(requirement=requirement)
    if excluding:
        vacancies = vacancies.exclude(pk=excluding)
    for vacancy in vacancies:
        if vacancy.status == Status.OPEN:
            total += vacancy.openings
        elif vacancy.status == Status.CLOSED:
            total += held_seats(vacancy)
        else:
            total += completed_seats(vacancy)
    return total


def workforce_counts(requirement):
    """The owner's view: numbers only, never names."""
    applications = JobApplication.objects.filter(vacancy__requirement=requirement)
    offered = applications.filter(open_offer()).count()
    accepted = applications.filter(selection__status__in=TAKEN).count()
    required = requirement.workers_required
    return {
        "skill": requirement.skill,
        "required": required,
        "offered": offered,
        "accepted": accepted,
        "remaining": max(required - offered - accepted, 0),
    }
