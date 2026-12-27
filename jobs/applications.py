"""Job applications, offers and engagements.

Locks are always taken in the order Project, JobVacancy, MigrantProfile,
so that two people acting at once cannot over-fill a vacancy.
"""

from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.models import MigrantProfile, User
from accounts.services import get_profile, missing_for_job_application
from projects.models import Project

from .models import JobApplication, JobVacancy, WorkerSelection
from .notices import tell_contractor, tell_migrant
from .seats import held_seats

AppStatus = JobApplication.Status
OFFER_DAYS = 3


class ApplicationError(Exception):
    pass


def expire_offers():
    """There is no background timer: old offers are expired when data is used."""
    JobApplication.objects.filter(
        status=AppStatus.OFFERED, offer_expires_at__lte=timezone.now()
    ).update(status=AppStatus.EXPIRED, updated_at=timezone.now())


def _lock_vacancy(vacancy_id):
    project_id = (
        JobVacancy.objects.filter(pk=vacancy_id)
        .values_list("requirement__project_id", flat=True).first()
    )
    if project_id is None:
        raise ApplicationError("Vacancy not found.")
    project = Project.objects.select_for_update().get(pk=project_id)
    vacancy = JobVacancy.objects.select_for_update().get(pk=vacancy_id)
    return project, vacancy


def _parties_active(project, vacancy):
    return project.owner.user.is_active and vacancy.contractor_application.contractor.user.is_active


def apply_block_reason(user, vacancy):
    """Why this worker cannot apply, or an empty string."""
    project = vacancy.requirement.project
    if user.role != User.Role.MIGRANT or not user.is_active:
        return "Your account cannot apply."
    if user.verification_status != User.VerificationStatus.VERIFIED:
        return "You must be verified before applying."
    missing = missing_for_job_application(get_profile(user))
    if missing:
        return "First add to your profile: " + ", ".join(missing) + "."
    if (
        vacancy.status != JobVacancy.Status.OPEN
        or project.status != Project.Status.AWARDED
        or not _parties_active(project, vacancy)
    ):
        return "This job is not open."
    if vacancy.apply_by < timezone.localdate():
        return "The last date to apply has passed."
    if held_seats(vacancy) >= vacancy.openings:
        return "All openings are filled or offered."
    return ""


@transaction.atomic
def apply_for_job(*, user, vacancy_id, note=""):
    _, vacancy = _lock_vacancy(vacancy_id)
    profile = get_profile(user)
    if vacancy.applications.filter(migrant=profile).exists():
        raise ApplicationError("You have already applied for this job.")
    reason = apply_block_reason(user, vacancy)
    if reason:
        raise ApplicationError(reason)
    try:
        with transaction.atomic():
            application = JobApplication.objects.create(
                vacancy=vacancy, migrant=profile, note=note
            )
    except IntegrityError:
        raise ApplicationError("You have already applied for this job.")
    tell_contractor(application, "NEW_JOB_APPLICATION",
                    f"New application for '{vacancy.title}'")
    return application


def _mine(user, application_id):
    """The worker's own application, with project and vacancy locked."""
    found = JobApplication.objects.filter(pk=application_id, migrant__user=user)
    vacancy_id = found.values_list("vacancy_id", flat=True).first()
    if vacancy_id is None:
        raise ApplicationError("Application not found.")
    project, vacancy = _lock_vacancy(vacancy_id)
    return project, vacancy, found.get()


@transaction.atomic
def withdraw(*, user, application_id):
    _, vacancy, application = _mine(user, application_id)
    if application.status not in (AppStatus.SUBMITTED, AppStatus.SHORTLISTED):
        raise ApplicationError("This application can no longer be withdrawn.")
    application.status = AppStatus.WITHDRAWN
    application.save()
    tell_contractor(application, "WITHDRAWN", f"An application for '{vacancy.title}' was withdrawn")


def accept_offer(*, user, application_id):
    expire_offers()  # outside the transaction, so it is kept even if we refuse
    with transaction.atomic():
        project, vacancy, application = _mine(user, application_id)
        profile = MigrantProfile.objects.select_for_update().get(user=user)
        if application.status != AppStatus.OFFERED:
            raise ApplicationError("This offer is not open any more.")
        if not user.is_active or user.verification_status != User.VerificationStatus.VERIFIED:
            raise ApplicationError("You must be verified to accept an offer.")
        # SRS open point Q-01: refuse while the contractor or owner is not active.
        if not _parties_active(project, vacancy):
            raise ApplicationError("This offer cannot be accepted at the moment.")
        overlap = WorkerSelection.objects.filter(
            job_application__migrant=profile,
            status=WorkerSelection.Status.ACTIVE,
            start_date__lte=vacancy.end_date,
            end_date__gte=vacancy.start_date,
        ).exists()
        if overlap:
            raise ApplicationError("You already have work on some of these dates.")

        now = timezone.now()
        application.status, application.responded_at = AppStatus.ACCEPTED, now
        application.save()
        selection = WorkerSelection.objects.create(
            job_application=application,
            accepted_at=now,
            start_date=vacancy.start_date,
            end_date=vacancy.end_date,
        )
        tell_contractor(application, "OFFER_ACCEPTED", f"An offer for '{vacancy.title}' was accepted")
        return selection


def decline_offer(*, user, application_id):
    expire_offers()
    with transaction.atomic():
        _, vacancy, application = _mine(user, application_id)
        if application.status != AppStatus.OFFERED:
            raise ApplicationError("This offer is not open any more.")
        application.status, application.responded_at = AppStatus.DECLINED, timezone.now()
        application.save()
        tell_contractor(application, "OFFER_DECLINED", f"An offer for '{vacancy.title}' was declined")


# ---------------------------------------------------------------- contractor
def _for_contractor(user, application_id):
    """An application to the contractor's own vacancy, on a project they still hold."""
    if user.role != User.Role.CONTRACTOR or not user.is_active:
        raise ApplicationError("Your account cannot do this.")
    found = JobApplication.objects.filter(
        pk=application_id, vacancy__contractor_application__contractor__user=user
    )
    vacancy_id = found.values_list("vacancy_id", flat=True).first()
    if vacancy_id is None:
        raise ApplicationError("Application not found.")
    project, vacancy = _lock_vacancy(vacancy_id)
    if (
        project.status != Project.Status.AWARDED
        or project.awarded_application_id != vacancy.contractor_application_id
    ):
        raise ApplicationError("This project is no longer yours to manage.")
    return project, vacancy, found.select_related("migrant__user").get()


@transaction.atomic
def shortlist(*, user, application_id):
    _, vacancy, application = _for_contractor(user, application_id)
    if application.status != AppStatus.SUBMITTED:
        raise ApplicationError("Only a new application can be shortlisted.")
    application.status = AppStatus.SHORTLISTED
    application.save()
    tell_migrant(application, "SHORTLISTED", f"You were shortlisted for '{vacancy.title}'")


@transaction.atomic
def reject(*, user, application_id):
    _, vacancy, application = _for_contractor(user, application_id)
    if application.status not in (AppStatus.SUBMITTED, AppStatus.SHORTLISTED):
        raise ApplicationError("This application can no longer be rejected.")
    application.status = AppStatus.REJECTED
    application.save()
    tell_migrant(application, "REJECTED", f"Your application for '{vacancy.title}' was not successful")


def offer(*, user, application_id):
    expire_offers()
    with transaction.atomic():
        project, vacancy, application = _for_contractor(user, application_id)
        if user.verification_status != User.VerificationStatus.VERIFIED:
            raise ApplicationError("Your account must be verified first.")
        if vacancy.status != JobVacancy.Status.OPEN:
            raise ApplicationError("Offers can be sent only for an open vacancy.")
        if application.status not in (AppStatus.SUBMITTED, AppStatus.SHORTLISTED):
            raise ApplicationError("An offer cannot be sent for this application.")
        if not project.owner.user.is_active or not application.migrant.user.is_active:
            raise ApplicationError("An account involved is not active.")
        held = held_seats(vacancy)
        if held >= vacancy.openings:
            raise ApplicationError(f"No free opening: {held} of {vacancy.openings} are taken.")
        now = timezone.now()
        application.status = AppStatus.OFFERED
        application.offered_at = now
        application.offer_expires_at = now + timedelta(days=OFFER_DAYS)
        application.save()
        tell_migrant(application, "OFFER",
                     f"You have a job offer for '{vacancy.title}'. Reply within {OFFER_DAYS} days")


def revoke(*, user, application_id):
    expire_offers()
    with transaction.atomic():
        _, vacancy, application = _for_contractor(user, application_id)
        if application.status != AppStatus.OFFERED:
            raise ApplicationError("There is no unanswered offer to take back.")
        application.status = AppStatus.SHORTLISTED
        application.offer_expires_at = None  # offered_at is kept: an offer was made
        application.save()
        tell_migrant(application, "OFFER_REVOKED", f"The offer for '{vacancy.title}' was taken back")


def _end_engagement(user, selection_id, status, reason):
    if user.role != User.Role.CONTRACTOR or not user.is_active:
        raise ApplicationError("Your account cannot do this.")
    found = WorkerSelection.objects.filter(
        pk=selection_id,
        job_application__vacancy__contractor_application__contractor__user=user,
    )
    vacancy_id = found.values_list("job_application__vacancy_id", flat=True).first()
    if vacancy_id is None:
        raise ApplicationError("Engagement not found.")
    _lock_vacancy(vacancy_id)
    selection = found.select_related("job_application__migrant__user",
                                     "job_application__vacancy").get()
    if selection.status != WorkerSelection.Status.ACTIVE:
        raise ApplicationError("This engagement has already ended.")
    selection.status = status
    selection.ended_on = timezone.localdate()
    selection.end_reason = reason
    selection.save()
    title = selection.job_application.vacancy.title
    tell_migrant(selection.job_application, "WORK_ENDED",
                 f"Your work '{title}' is marked {status.label.lower()}")


@transaction.atomic
def complete_engagement(*, user, selection_id):
    _end_engagement(user, selection_id, WorkerSelection.Status.COMPLETED, "")


@transaction.atomic
def terminate_engagement(*, user, selection_id, reason):
    reason = reason.strip()
    if not reason:
        raise ApplicationError("Enter a reason.")
    _end_engagement(user, selection_id, WorkerSelection.Status.TERMINATED, reason)
