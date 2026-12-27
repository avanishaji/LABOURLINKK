"""What happens to applications and workers when a vacancy or project ends."""

from django.utils import timezone

from .models import JobApplication, WorkerSelection
from .notices import tell_migrant

AppStatus = JobApplication.Status
PENDING = (AppStatus.SUBMITTED, AppStatus.SHORTLISTED, AppStatus.OFFERED)


def end_work(vacancies, *, engagement_status, reason):
    """Cancel undecided applications and finish active engagements.

    Accepted applications stay accepted: they are part of the history.
    """
    related = ("migrant__user", "vacancy")
    pending = JobApplication.objects.filter(vacancy__in=vacancies, status__in=PENDING)
    for application in pending.select_related(*related):
        application.status = AppStatus.CANCELLED
        application.decision_reason = reason
        application.save()
        tell_migrant(application, "CANCELLED",
                     f"Your application for '{application.vacancy.title}' was cancelled: {reason}")

    active = WorkerSelection.objects.filter(
        job_application__vacancy__in=vacancies, status=WorkerSelection.Status.ACTIVE
    ).select_related("job_application__migrant__user", "job_application__vacancy")
    for selection in active:
        selection.status = engagement_status
        selection.ended_on = timezone.localdate()
        selection.end_reason = reason
        selection.save()
        tell_migrant(selection.job_application, "WORK_ENDED",
                     f"Your work '{selection.job_application.vacancy.title}' ended: {reason}")
