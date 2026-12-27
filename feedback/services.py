"""Rules for ratings (BR-23, 26, 39) and complaints (BR-24, 25)."""

from django.db import IntegrityError, transaction
from django.db.models import Avg, Count
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from dashboard.services import record_activity
from jobs.models import JobApplication, WorkerSelection
from notifications.services import notify
from projects.models import ContractorApplication

from .models import Complaint, Rating

SELECTED_EVER = ("SELECTED", "TERMINATED")
CLOSED = (Complaint.Status.RESOLVED, Complaint.Status.DISMISSED)


class FeedbackError(Exception):
    pass


def _work_parties(selection):
    application = selection.job_application
    return (application.migrant.user, application.vacancy.contractor_application.contractor.user)


def _job_parties(application):
    return (application.migrant.user, application.vacancy.contractor_application.contractor.user)


def _contract_parties(application):
    return (application.project.owner.user, application.contractor.user)


def _other(user, parties):
    first, second = parties
    if user.pk == first.pk:
        return second
    if user.pk == second.pk:
        return first
    return None  # not part of it


# ---------------------------------------------------------------- what can be rated
def work_of(user):
    filters = {
        User.Role.MIGRANT: {"job_application__migrant__user": user},
        User.Role.CONTRACTOR: {
            "job_application__vacancy__contractor_application__contractor__user": user},
    }.get(user.role)
    if not filters:
        return WorkerSelection.objects.none()
    return WorkerSelection.objects.filter(**filters).select_related(
        "job_application__migrant__user",
        "job_application__vacancy__contractor_application__contractor__user")


def offers_of(user):
    """Job applications where an offer was made: a complaint is allowed."""
    filters = {
        User.Role.MIGRANT: {"migrant__user": user},
        User.Role.CONTRACTOR: {"vacancy__contractor_application__contractor__user": user},
    }.get(user.role)
    if not filters:
        return JobApplication.objects.none()
    return JobApplication.objects.filter(offered_at__isnull=False, **filters).select_related(
        "migrant__user", "vacancy__contractor_application__contractor__user")


def contracts_of(user):
    filters = {
        User.Role.OWNER: {"project__owner__user": user},
        User.Role.CONTRACTOR: {"contractor__user": user},
    }.get(user.role)
    if not filters:
        return ContractorApplication.objects.none()
    return ContractorApplication.objects.filter(
        status__in=SELECTED_EVER, **filters
    ).select_related("project__owner__user", "contractor__user")


def rating_target(user, kind, pk):
    """(person to be rated, field name, record) if this user may rate it."""
    if kind == "work":
        record = work_of(user).filter(pk=pk).first()
        if record is None:
            return None
        if record.status != WorkerSelection.Status.COMPLETED:
            raise FeedbackError("You can rate only after the work is completed.")
        return _other(user, _work_parties(record)), "worker_selection", record
    record = contracts_of(user).filter(pk=pk).first()
    if record is None:
        return None
    if record.status != "SELECTED" or record.project.status != "COMPLETED":
        raise FeedbackError("You can rate only after the project is completed.")
    return _other(user, _contract_parties(record)), "contractor_application", record


def complaint_target(user, kind, pk):
    if kind == "job":
        record = offers_of(user).filter(pk=pk).first()
        if record is None:
            return None
        return _other(user, _job_parties(record)), "job_application", record
    record = contracts_of(user).filter(pk=pk).first()
    if record is None:
        return None
    return _other(user, _contract_parties(record)), "contractor_application", record


@transaction.atomic
def rate(*, user, kind, pk, score, comment=""):
    target = rating_target(user, kind, pk)
    if target is None or not user.is_active:
        raise FeedbackError("You cannot rate this.")
    other, field, record = target
    if score not in range(1, 6):
        raise FeedbackError("Choose a score from 1 to 5.")
    if Rating.objects.filter(rater=user, **{field: record}).exists():
        raise FeedbackError("You have already rated this.")
    try:
        with transaction.atomic():
            rating = Rating.objects.create(
                rater=user, ratee=other, score=score, comment=comment.strip(), **{field: record})
    except IntegrityError:
        raise FeedbackError("You have already rated this.")
    notify(other, "RATING", "You received a new rating", link=reverse("feedback:mine"))
    return rating


def rating_summary(person, from_role):
    """Average and count. Hidden comments still count their score."""
    result = Rating.objects.filter(ratee=person, rater__role=from_role).aggregate(
        average=Avg("score"), count=Count("pk"))
    return result["average"], result["count"]


@transaction.atomic
def hide_rating(*, admin, rating_id, reason, ip=None):
    if admin.role != User.Role.ADMIN:
        raise FeedbackError("Only an administrator can do this.")
    reason = reason.strip()
    if not reason:
        raise FeedbackError("Enter a reason.")
    rating = Rating.objects.select_for_update().get(pk=rating_id)
    rating.is_hidden, rating.hidden_reason = True, reason
    rating.save()
    record_activity(admin, "HIDE_RATING_COMMENT", rating, reason=reason, ip=ip)


# ---------------------------------------------------------------- complaints
@transaction.atomic
def file_complaint(*, user, kind, pk, category, description):
    target = complaint_target(user, kind, pk)
    if target is None or not user.is_active:
        raise FeedbackError("You cannot file a complaint about this.")
    other, field, record = target
    description = description.strip()
    if category not in Complaint.Category.values:
        raise FeedbackError("Choose a category.")
    if not 20 <= len(description) <= 2000:
        raise FeedbackError("Describe the problem in 20 to 2000 characters.")
    complaint = Complaint.objects.create(
        complainant=user, against=other, category=category, description=description,
        **{field: record})
    for admin in User.objects.filter(role=User.Role.ADMIN, account_status="ACTIVE"):
        notify(admin, "COMPLAINT", "A new complaint needs attention",
               link=reverse("feedback:manage_complaint", args=[complaint.pk]))
    notify(other, "COMPLAINT",
           f"A complaint was filed about you ({complaint.get_category_display()})",
           link=reverse("feedback:mine"))
    return complaint


@transaction.atomic
def update_complaint(*, admin, complaint_id, status, note="", ip=None):
    if admin.role != User.Role.ADMIN:
        raise FeedbackError("Only an administrator can do this.")
    complaint = Complaint.objects.select_for_update().get(pk=complaint_id)
    Status = Complaint.Status
    allowed = {
        Status.OPEN: (Status.UNDER_REVIEW, Status.RESOLVED, Status.DISMISSED),
        Status.UNDER_REVIEW: (Status.RESOLVED, Status.DISMISSED),
    }.get(complaint.status, ())
    if status not in allowed:
        raise FeedbackError("This change is not allowed.")
    note = note.strip()
    if status == Status.DISMISSED and not note:
        raise FeedbackError("Enter a reason for dismissing.")
    complaint.status = status
    complaint.resolution_note = note
    complaint.handled_by = admin
    complaint.closed_at = timezone.now() if status in CLOSED else None
    complaint.save()
    record_activity(admin, f"COMPLAINT_{status}", complaint, reason=note, ip=ip)
    for person in (complaint.complainant, complaint.against):
        notify(person, "COMPLAINT",
               f"A complaint is now: {complaint.get_status_display()}",
               link=reverse("feedback:mine"))
