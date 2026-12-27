"""Account deletion (SRS section 13.3). All steps happen together or not at all."""

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from accounts.models import (
    ContractorProfile,
    MigrantProfile,
    OwnerProfile,
    User,
)
from feedback.models import Complaint, Rating
from jobs.applications import expire_offers
from jobs.models import JobApplication, WorkerSelection
from notifications.services import notify
from projects.models import ContractorApplication, Project
from verification.services import delete_file

from .services import AdminActionError, record_activity

REMOVED = "[removed]"


def request_deletion(user):
    """Can be asked at any time. The administrator processes it later."""
    if user.role == User.Role.ADMIN:
        raise AdminActionError("Administrator accounts cannot be deleted here.")
    if user.deletion_requested_at:
        return
    user.deletion_requested_at = timezone.now()
    user.save(update_fields=["deletion_requested_at"])
    for admin in User.objects.filter(role=User.Role.ADMIN, account_status="ACTIVE"):
        notify(admin, "DELETION_REQUEST", "An account deletion was requested",
               link=reverse("dashboard:deletions"))


def blockers(user):
    """Why the request cannot be processed yet."""
    reasons = []
    if WorkerSelection.objects.filter(
        job_application__migrant__user=user, status=WorkerSelection.Status.ACTIVE
    ).exists():
        reasons.append("The worker still has active work.")
    if Project.objects.filter(owner__user=user, status=Project.Status.AWARDED).exists():
        reasons.append("The owner has an awarded project that is not completed or cancelled.")
    if Project.objects.filter(
        awarded_application__contractor__user=user, status=Project.Status.AWARDED
    ).exists():
        reasons.append("The contractor still holds an awarded project.")
    return reasons


@transaction.atomic
def process_deletion(*, admin, user_id, ip=None):
    if admin.role != User.Role.ADMIN:
        raise AdminActionError("Only an administrator can do this.")
    expire_offers()
    user = User.objects.select_for_update().get(pk=user_id)
    if user.role == User.Role.ADMIN or not user.deletion_requested_at:
        raise AdminActionError("There is no deletion request for this account.")
    if user.account_status == User.AccountStatus.DEACTIVATED and not user.has_usable_password():
        raise AdminActionError("This request has already been processed.")

    # Lock the projects involved before changing anything on them.
    list(Project.objects.select_for_update().filter(owner__user=user).order_by("pk"))
    reasons = blockers(user)
    if reasons:
        raise AdminActionError(" ".join(reasons))
    now = timezone.now()

    # 1 and 2: the worker's undecided applications and open offers.
    mine = JobApplication.objects.filter(migrant__user=user)
    mine.filter(status__in=["SUBMITTED", "SHORTLISTED"]).update(
        status="WITHDRAWN", updated_at=now)
    mine.filter(status="OFFERED").update(status="DECLINED", responded_at=now, updated_at=now)
    # 3: the contractor's project applications.
    ContractorApplication.objects.filter(contractor__user=user, status="SUBMITTED").update(
        status="WITHDRAWN", decided_at=now, updated_at=now)
    # 4: the owner's unfinished projects.
    for project in Project.objects.filter(owner__user=user, status__in=["DRAFT", "OPEN"]):
        waiting = project.applications.filter(status="SUBMITTED")
        for application in waiting.select_related("contractor__user"):
            notify(application.contractor.user, "PROJECT_CANCELLED",
                   f"The project '{project.name}' was cancelled")
        waiting.update(status="REJECTED", decided_at=now, updated_at=now)
        project.status = Project.Status.CANCELLED
        project.cancel_reason = "The account was deleted"
        project.save()

    # 5: documents, experience, skills and preferred districts.
    for document in user.documents.all():
        delete_file(document)
    user.documents.all().delete()
    for profile in MigrantProfile.objects.filter(user=user):
        profile.experiences.all().delete()
        profile.skills.all().delete()
        profile.preferred_districts.all().delete()

    # 7: profile details.
    MigrantProfile.objects.filter(user=user).update(
        date_of_birth=None, gender="", home_state=None, current_district=None, address="",
        emergency_name="", emergency_mobile="", qualifications="", languages="")
    ContractorProfile.objects.filter(user=user).update(
        business_name="", licence_no="", years_experience=None, district=None, address="",
        description="")
    OwnerProfile.objects.filter(user=user).update(organisation="", district=None, address="")

    # 8: free text written by this person. Other people's text stays.
    mine.update(note="")
    ContractorApplication.objects.filter(contractor__user=user).update(
        proposal=REMOVED, experience_note="")
    Complaint.objects.filter(complainant=user).update(description=REMOVED)
    Rating.objects.filter(rater=user).update(comment="")

    # 6 and 9: replace identity and deactivate.
    user.full_name = f"Deleted user {user.pk}"
    user.mobile = f"X{user.pk:09d}"
    user.email = None
    user.account_status = User.AccountStatus.DEACTIVATED
    user.must_change_password = False
    user.failed_logins = 0
    user.locked_until = None
    user.set_unusable_password()
    user.save()
    record_activity(admin, "PROCESS_DELETION", user, ip=ip)
