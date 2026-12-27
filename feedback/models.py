from django.conf import settings
from django.db import models

USER = settings.AUTH_USER_MODEL


class Rating(models.Model):
    rater = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="ratings_given")
    ratee = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="ratings_received")
    worker_selection = models.ForeignKey(
        "jobs.WorkerSelection", on_delete=models.PROTECT, null=True, blank=True,
        related_name="ratings")
    contractor_application = models.ForeignKey(
        "projects.ContractorApplication", on_delete=models.PROTECT, null=True, blank=True,
        related_name="ratings")
    score = models.PositiveSmallIntegerField()
    comment = models.CharField(max_length=500, blank=True)
    is_hidden = models.BooleanField(default=False)
    hidden_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(score__gte=1, score__lte=5), name="rating_1_to_5"),
            models.CheckConstraint(
                condition=models.Q(
                    worker_selection__isnull=False, contractor_application__isnull=True)
                | models.Q(
                    worker_selection__isnull=True, contractor_application__isnull=False),
                name="rating_has_one_context"),
            models.UniqueConstraint(
                fields=["rater", "worker_selection"], name="one_rating_per_work"),
            models.UniqueConstraint(
                fields=["rater", "contractor_application"], name="one_rating_per_contract"),
        ]


class Complaint(models.Model):
    class Category(models.TextChoices):
        WAGES = "WAGES", "Wages"
        CONDITIONS = "CONDITIONS", "Working conditions"
        CONDUCT = "CONDUCT", "Conduct"
        SAFETY = "SAFETY", "Safety"
        OTHER = "OTHER", "Other"

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        UNDER_REVIEW = "UNDER_REVIEW", "Under review"
        RESOLVED = "RESOLVED", "Resolved"
        DISMISSED = "DISMISSED", "Dismissed"

    complainant = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="complaints_made")
    against = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="complaints_against")
    job_application = models.ForeignKey(
        "jobs.JobApplication", on_delete=models.PROTECT, null=True, blank=True,
        related_name="complaints")
    contractor_application = models.ForeignKey(
        "projects.ContractorApplication", on_delete=models.PROTECT, null=True, blank=True,
        related_name="complaints")
    category = models.CharField(max_length=12, choices=Category.choices)
    description = models.TextField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.OPEN)
    resolution_note = models.TextField(blank=True)
    handled_by = models.ForeignKey(
        USER, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    closed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(
                    job_application__isnull=False, contractor_application__isnull=True)
                | models.Q(
                    job_application__isnull=True, contractor_application__isnull=False),
                name="complaint_has_one_context"),
        ]
