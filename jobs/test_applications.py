import threading
from datetime import date, timedelta

from django.db import connection
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from accounts.services import get_profile
from accounts.tests import make_user
from core.models import District, Skill, State
from projects import services as projects

from . import applications as flow
from . import services
from .models import JobApplication, WorkerSelection
from .seats import workforce_counts


class Builder:
    """Creates a verified owner, contractor, awarded project and workers."""

    def build(self, openings=2):
        self.today = timezone.localdate()
        self.skill, _ = Skill.objects.get_or_create(name="Masonry")
        self.state, _ = State.objects.get_or_create(name="Kerala")
        self.district, _ = District.objects.get_or_create(name="Thrissur", state=self.state)
        self.owner = make_user("9000000004", "OWNER", verification_status="VERIFIED")
        self.contractor = make_user("9000000010", "CONTRACTOR", verification_status="VERIFIED")
        self.project = projects.create_project(
            user=self.owner,
            data={"name": "School building", "description": "x", "district": self.district,
                  "address": "Lane 7", "start_date": self.today + timedelta(days=10),
                  "end_date": self.today + timedelta(days=90)},
            requirements=[{"skill": self.skill, "workers_required": 5, "notes": ""}])
        projects.publish_project(user=self.owner, project_id=self.project.pk)
        bid = projects.apply_to_project(
            user=self.contractor, project_id=self.project.pk,
            proposal="We have a trained team ready for this work.", workforce_capacity=5)
        projects.select_contractor(
            user=self.owner, project_id=self.project.pk, application_id=bid.pk)
        self.vacancy = self.make_vacancy(openings=openings)

    def make_vacancy(self, openings=2, first=12, last=40):
        day = lambda n: self.today + timedelta(days=n)
        return services.create_vacancy(
            user=self.contractor, requirement_id=self.project.requirements.get().pk,
            data={"title": "Mason wanted", "description": "Brick work", "openings": openings,
                  "wage_amount": 900, "wage_period": "DAY", "hours_per_day": 8,
                  "conditions": "Six days", "accommodation": False, "food": False,
                  "start_date": day(first), "end_date": day(last), "apply_by": day(11)})

    def worker(self, number=2, **extra):
        extra.setdefault("verification_status", "VERIFIED")
        user = make_user(f"900000002{number}", **extra)
        profile = get_profile(user)
        profile.date_of_birth = date(1998, 3, 9)
        profile.home_state = self.state
        profile.current_district = self.district
        profile.address = "Hidden House"
        profile.emergency_mobile = "9111111111"
        profile.save()
        profile.skills.get_or_create(skill=self.skill)
        return user

    def apply(self, user, vacancy=None):
        return flow.apply_for_job(user=user, vacancy_id=(vacancy or self.vacancy).pk)

    def offered(self, user, vacancy=None):
        application = self.apply(user, vacancy)
        flow.offer(user=self.contractor, application_id=application.pk)
        return application

    def accepted(self, user, vacancy=None):
        application = self.offered(user, vacancy)
        flow.accept_offer(user=user, application_id=application.pk)
        return application

    def status(self, application):
        application.refresh_from_db()
        return application.status


class HiringTests(Builder, TestCase):
    def setUp(self):
        self.build()

    def refused(self, text, action, **kwargs):
        with self.assertRaisesMessage(flow.ApplicationError, text):
            action(**kwargs)

    def test_tc15_unverified_worker_cannot_apply(self):
        user = self.worker(verification_status="PENDING")
        self.refused("verified", flow.apply_for_job, user=user, vacancy_id=self.vacancy.pk)

    def test_incomplete_profile_cannot_apply(self):
        user = make_user("9000000029", verification_status="VERIFIED")
        self.refused("First add", flow.apply_for_job, user=user, vacancy_id=self.vacancy.pk)

    def test_apply_once_and_no_reapply_after_withdrawal(self):
        user = self.worker()
        application = self.apply(user)
        flow.withdraw(user=user, application_id=application.pk)
        self.refused("already applied", flow.apply_for_job, user=user, vacancy_id=self.vacancy.pk)

    def test_tc16_expired_vacancy_is_refused(self):
        self.vacancy.apply_by = self.today - timedelta(days=1)
        self.vacancy.save()
        self.refused("passed", flow.apply_for_job, user=self.worker(), vacancy_id=self.vacancy.pk)

    def test_tc18_accept_creates_engagement_and_shows_contacts(self):
        user = self.worker()
        application = self.accepted(user)
        self.assertEqual(self.status(application), "ACCEPTED")
        selection = WorkerSelection.objects.get()
        self.assertEqual(selection.start_date, self.vacancy.start_date)
        self.client.force_login(user)
        self.assertContains(self.client.get(reverse("jobs:work")), self.contractor.mobile)
        self.client.force_login(self.contractor)
        self.assertContains(self.client.get(reverse("jobs:workers")), user.mobile)

    def test_contractor_sees_limited_profile_before_acceptance(self):
        user = self.worker()
        self.apply(user)
        self.client.force_login(self.contractor)
        response = self.client.get(reverse("jobs:applicants", args=[self.vacancy.pk]))
        self.assertContains(response, "Test Person")
        for hidden in (user.mobile, "Hidden House", "9111111111", "1998"):
            self.assertNotContains(response, hidden)

    def test_offers_hold_seats(self):
        first, second, third = self.worker(1), self.worker(2), self.worker(3)
        applications = [self.apply(user) for user in (first, second, third)]
        flow.offer(user=self.contractor, application_id=applications[0].pk)
        flow.offer(user=self.contractor, application_id=applications[1].pk)
        self.refused("No free opening", flow.offer,
                     user=self.contractor, application_id=applications[2].pk)
        flow.revoke(user=self.contractor, application_id=applications[0].pk)
        flow.offer(user=self.contractor, application_id=applications[2].pk)
        self.assertEqual(self.status(applications[0]), "SHORTLISTED")

    def test_tc19_overlapping_dates_are_refused(self):
        user = self.worker()
        self.accepted(user)
        other = self.make_vacancy(openings=1, first=40, last=60)  # shares day 40
        application = self.offered(user, other)
        self.refused("already have work", flow.accept_offer,
                     user=user, application_id=application.pk)
        self.assertEqual(self.status(application), "OFFERED")

    def test_tc20_expired_offer_is_refused(self):
        user = self.worker()
        application = self.offered(user)
        JobApplication.objects.update(offer_expires_at=timezone.now() - timedelta(minutes=1))
        self.refused("not open", flow.accept_offer, user=user, application_id=application.pk)
        self.assertEqual(self.status(application), "EXPIRED")

    def test_cannot_accept_while_contractor_is_suspended(self):
        user = self.worker()
        application = self.offered(user)
        self.contractor.account_status = "SUSPENDED"
        self.contractor.save()
        self.refused("cannot be accepted", flow.accept_offer,
                     user=user, application_id=application.pk)

    def test_wage_and_dates_lock_after_first_application(self):
        self.apply(self.worker())
        data = {name: getattr(self.vacancy, name) for name in services.FIELDS}
        with self.assertRaisesMessage(services.JobError, "cannot change"):
            services.update_vacancy(user=self.contractor, vacancy_id=self.vacancy.pk,
                                    data={**data, "wage_amount": 800})
        services.update_vacancy(user=self.contractor, vacancy_id=self.vacancy.pk,
                                data={**data, "description": "Stone work"})

    def test_closed_vacancy_keeps_offers_but_sends_no_new_ones(self):
        first, second = self.worker(1), self.worker(2)
        sent, waiting = self.offered(first), self.apply(second)
        services.close_vacancy(user=self.contractor, vacancy_id=self.vacancy.pk)
        self.refused("open vacancy", flow.offer, user=self.contractor, application_id=waiting.pk)
        flow.shortlist(user=self.contractor, application_id=waiting.pk)
        flow.accept_offer(user=first, application_id=sent.pk)

    def test_terminate_frees_seat_and_complete_keeps_it(self):
        first, second = self.worker(1), self.worker(2)
        self.accepted(first)
        self.accepted(second)
        one, two = WorkerSelection.objects.order_by("pk")
        flow.complete_engagement(user=self.contractor, selection_id=one.pk)
        self.refused("reason", flow.terminate_engagement,
                     user=self.contractor, selection_id=two.pk, reason=" ")
        flow.terminate_engagement(user=self.contractor, selection_id=two.pk, reason="Left")
        counts = workforce_counts(self.project.requirements.get())
        self.assertEqual((counts["accepted"], counts["remaining"]), (1, 4))

    def test_tc23_cancelling_the_project_ends_everything_together(self):
        working, waiting = self.worker(1), self.worker(2)
        done, pending = self.accepted(working), self.offered(waiting)
        projects.cancel_project(user=self.owner, project_id=self.project.pk, reason="Stop")
        self.assertEqual(self.status(done), "ACCEPTED")
        self.assertEqual(self.status(pending), "CANCELLED")
        self.assertEqual(WorkerSelection.objects.get().status, "TERMINATED")
        self.assertTrue(working.notifications.filter(type="WORK_ENDED").exists())

    def test_completing_the_project_completes_work(self):
        self.accepted(self.worker(1))
        pending = self.apply(self.worker(2))
        projects.complete_project(user=self.owner, project_id=self.project.pk)
        self.assertEqual(WorkerSelection.objects.get().status, "COMPLETED")
        self.assertEqual(self.status(pending), "CANCELLED")

    def test_tc24_owner_sees_counts_but_no_workers(self):
        user = self.worker()
        user.full_name = "Secret Worker"
        user.save()
        self.accepted(user)
        self.client.force_login(self.owner)
        response = self.client.get(reverse("projects:detail", args=[self.project.pk]))
        self.assertContains(response, "Workforce")
        self.assertNotContains(response, "Secret Worker")
        self.assertNotContains(response, user.mobile)

    def test_another_contractor_and_worker_get_not_found(self):
        user = self.worker(1)
        application = self.offered(user)
        self.client.force_login(self.worker(2))
        self.assertEqual(
            self.client.post(reverse("jobs:accept", args=[application.pk])).status_code, 404)
        self.client.force_login(
            make_user("9000000011", "CONTRACTOR", verification_status="VERIFIED"))
        self.assertEqual(
            self.client.get(reverse("jobs:applicants", args=[self.vacancy.pk])).status_code, 404)

    def test_apply_and_accept_through_the_pages(self):
        user = self.worker()
        self.client.force_login(user)
        detail = reverse("jobs:detail", args=[self.vacancy.pk])
        self.assertContains(self.client.get(detail), "Apply for this job")
        self.client.post(detail, {"note": "I can start early"})
        application = JobApplication.objects.get()
        self.client.force_login(self.contractor)
        self.client.post(reverse("jobs:offer", args=[application.pk]))
        self.client.force_login(user)
        self.assertContains(self.client.get(reverse("dashboard:migrant")), "Reply now")
        self.client.post(reverse("jobs:accept", args=[application.pk]))
        self.assertEqual(self.status(application), "ACCEPTED")
        for name in ("jobs:applications", "jobs:work"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200)
        self.client.force_login(make_user("9000000005", "ADMIN"))
        self.assertContains(self.client.get(reverse("jobs:manage_applications")), "Mason wanted")


class SimultaneousOfferTests(Builder, TransactionTestCase):
    def test_tc17_two_offers_at_once_for_one_opening(self):
        self.build(openings=1)
        ids = [self.apply(self.worker(n)).pk for n in (1, 2)]
        results = []
        gate = threading.Barrier(2)

        def send(application_id):
            gate.wait()
            try:
                flow.offer(user=self.contractor, application_id=application_id)
                results.append("sent")
            except flow.ApplicationError:
                results.append("refused")
            finally:
                connection.close()

        threads = [threading.Thread(target=send, args=[pk]) for pk in ids]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(results), ["refused", "sent"])
