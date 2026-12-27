import shutil
import tempfile
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.tests import PASSWORD, make_user
from dashboard.deletion import process_deletion, request_deletion
from dashboard.services import AdminActionError
from jobs import applications as flow
from jobs.models import WorkerSelection
from jobs.test_applications import Builder
from projects import services as projects
from verification.services import upload_document

from . import services
from .models import Complaint, Rating

TEXT = "Wages were not paid for the last two weeks."


class Base(Builder, TestCase):
    def setUp(self):
        self.build()
        self.admin = make_user("9000000005", "ADMIN")

    def refused(self, text, action, **kwargs):
        with self.assertRaisesMessage(services.FeedbackError, text):
            action(**kwargs)

    def engaged(self, number=1):
        user = self.worker(number)
        application = self.accepted(user)
        return user, application, WorkerSelection.objects.get(job_application=application)

    def complain(self, user, kind, pk):
        return services.file_complaint(
            user=user, kind=kind, pk=pk, category="WAGES", description=TEXT)


class RatingTests(Base):
    def test_tc21_no_rating_before_completion(self):
        user, _, work = self.engaged()
        self.refused("completed", services.rate, user=user, kind="work", pk=work.pk, score=4)

    def test_both_sides_rate_once(self):
        user, _, work = self.engaged()
        flow.complete_engagement(user=self.contractor, selection_id=work.pk)
        services.rate(user=user, kind="work", pk=work.pk, score=4)
        services.rate(user=self.contractor, kind="work", pk=work.pk, score=5)
        self.refused("already", services.rate, user=user, kind="work", pk=work.pk, score=1)
        self.assertEqual(Rating.objects.count(), 2)

    def test_owner_and_worker_ratings_are_separate(self):
        user, _, work = self.engaged()
        contract = self.project.applications.get()
        self.refused("completed", services.rate,
                     user=self.owner, kind="contract", pk=contract.pk, score=2)
        projects.complete_project(user=self.owner, project_id=self.project.pk)
        services.rate(user=self.owner, kind="contract", pk=contract.pk, score=2)
        services.rate(user=user, kind="work", pk=work.pk, score=4)
        self.assertEqual(services.rating_summary(self.contractor, "OWNER"), (2.0, 1))
        self.assertEqual(services.rating_summary(self.contractor, "MIGRANT"), (4.0, 1))

    def test_admin_hides_comment_but_score_stays(self):
        user, _, work = self.engaged()
        flow.complete_engagement(user=self.contractor, selection_id=work.pk)
        rating = services.rate(
            user=user, kind="work", pk=work.pk, score=1, comment="Rude words")
        services.hide_rating(admin=self.admin, rating_id=rating.pk, reason="Abusive")
        self.client.force_login(self.contractor)
        self.assertNotContains(self.client.get(reverse("feedback:mine")), "Rude words")
        self.assertEqual(services.rating_summary(self.contractor, "MIGRANT"), (1.0, 1))


class ComplaintTests(Base):
    def test_tc22_complaint_after_an_offer(self):
        user = self.worker()
        application = self.offered(user)
        complaint = self.complain(user, "job", application.pk)
        self.assertEqual(complaint.status, "OPEN")
        self.assertEqual(complaint.against, self.contractor)
        self.assertTrue(self.admin.notifications.filter(type="COMPLAINT").exists())

    def test_no_complaint_without_an_offer_or_between_owner_and_worker(self):
        user = self.worker()
        application = self.apply(user)
        self.refused("cannot", services.file_complaint, user=user, kind="job",
                     pk=application.pk, category="WAGES", description=TEXT)
        contract = self.project.applications.get()
        self.refused("cannot", services.file_complaint, user=user, kind="contract",
                     pk=contract.pk, category="WAGES", description=TEXT)

    def test_accused_does_not_see_the_text(self):
        user, application, _ = self.engaged()
        self.complain(user, "job", application.pk)
        self.client.force_login(self.contractor)
        response = self.client.get(reverse("feedback:mine"))
        self.assertContains(response, "Wages")
        self.assertNotContains(response, TEXT)

    def test_admin_status_changes(self):
        contract = self.project.applications.get()
        complaint = self.complain(self.owner, "contract", contract.pk)
        services.update_complaint(
            admin=self.admin, complaint_id=complaint.pk, status="UNDER_REVIEW")
        self.refused("reason", services.update_complaint,
                     admin=self.admin, complaint_id=complaint.pk, status="DISMISSED")
        services.update_complaint(
            admin=self.admin, complaint_id=complaint.pk, status="RESOLVED", note="Settled")
        self.refused("not allowed", services.update_complaint,
                     admin=self.admin, complaint_id=complaint.pk, status="UNDER_REVIEW")

    def test_pages(self):
        user, application, work = self.engaged()
        flow.complete_engagement(user=self.contractor, selection_id=work.pk)
        self.client.force_login(user)
        for url in (reverse("feedback:mine"),
                    reverse("feedback:rate", args=["work", work.pk]),
                    reverse("feedback:complain", args=["job", application.pk]),
                    reverse("accounts:delete")):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.client.post(reverse("feedback:rate", args=["work", work.pk]), {"score": "5"})
        complaint = self.complain(user, "job", application.pk)
        self.client.force_login(self.worker(2))
        self.assertEqual(
            self.client.get(reverse("feedback:rate", args=["work", work.pk])).status_code, 404)
        self.client.force_login(self.admin)
        for url in (reverse("feedback:manage_complaints"),
                    reverse("feedback:manage_complaint", args=[complaint.pk]),
                    reverse("feedback:manage_ratings"),
                    reverse("dashboard:deletions"), reverse("dashboard:admin")):
            self.assertEqual(self.client.get(url).status_code, 200, url)


class DeletionTests(Base):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.override = override_settings(PRIVATE_DOCUMENT_ROOT=self.folder)
        self.override.enable()
        super().setUp()

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.folder)

    def delete(self, user):
        request_deletion(user)
        with self.captureOnCommitCallbacks(execute=True):
            process_deletion(admin=self.admin, user_id=user.pk)
        user.refresh_from_db()

    def test_active_work_blocks_deletion(self):
        user, _, _ = self.engaged()
        request_deletion(user)
        with self.assertRaisesMessage(AdminActionError, "active work"):
            process_deletion(admin=self.admin, user_id=user.pk)

    def test_worker_is_anonymised_and_history_stays(self):
        user, application, work = self.engaged()
        flow.complete_engagement(user=self.contractor, selection_id=work.pk)
        services.rate(user=user, kind="work", pk=work.pk, score=4, comment="My comment")
        services.rate(
            user=self.contractor, kind="work", pk=work.pk, score=5, comment="Good worker")
        self.complain(user, "job", application.pk)
        other = self.make_vacancy(openings=1, first=50, last=60)
        offered = self.offered(user, other)
        document = upload_document(
            user=user, doc_type="VOTER_ID",
            upload=SimpleUploadedFile("id.pdf", b"%PDF-1.4 test"))
        path = Path(document.file.path)

        self.delete(user)

        self.assertEqual(user.full_name, f"Deleted user {user.pk}")
        self.assertEqual(user.account_status, "DEACTIVATED")
        self.assertIsNone(user.migrant_profile.date_of_birth)
        self.assertEqual(user.migrant_profile.address, "")
        self.assertFalse(path.exists())
        self.assertEqual(user.documents.count(), 0)
        self.assertEqual(user.migrant_profile.skills.count(), 0)
        self.assertEqual(self.status(application), "ACCEPTED")
        self.assertEqual(self.status(offered), "DECLINED")
        self.assertEqual(
            sorted(Rating.objects.values_list("comment", flat=True)), ["", "Good worker"])
        self.assertEqual(Complaint.objects.get().description, "[removed]")
        self.assertFalse(self.client.login(username="9000000021", password=PASSWORD))

    def test_owner_open_project_is_cancelled(self):
        owner = make_user("9000000030", "OWNER", verification_status="VERIFIED")
        project = projects.create_project(
            user=owner,
            data={"name": "Another work", "description": "x", "district": self.district,
                  "address": "x", "start_date": self.project.start_date,
                  "end_date": self.project.end_date},
            requirements=[{"skill": self.skill, "workers_required": 1, "notes": ""}])
        projects.publish_project(user=owner, project_id=project.pk)
        self.delete(owner)
        project.refresh_from_db()
        self.assertEqual(project.status, "CANCELLED")

    def test_request_needs_the_password(self):
        user = self.worker()
        self.client.force_login(user)
        url = reverse("accounts:delete")
        self.client.post(url, {"password": "wrong"})
        user.refresh_from_db()
        self.assertIsNone(user.deletion_requested_at)
        self.client.post(url, {"password": PASSWORD})
        user.refresh_from_db()
        self.assertIsNotNone(user.deletion_requested_at)
