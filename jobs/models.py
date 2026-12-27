from django.db import models


class JobVacancy(models.Model):
    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        CLOSED = "CLOSED", "Closed"
        CANCELLED = "CANCELLED", "Cancelled"

    class WagePeriod(models.TextChoices):
        DAY = "DAY", "Per day"
        MONTH = "MONTH", "Per month"

    requirement = models.ForeignKey(
        "projects.ProjectRequirement", on_delete=models.PROTECT, related_name="vacancies"
    )
    # Set when the vacancy is created and never changed: it says who owns it.
    contractor_application = models.ForeignKey(
        "projects.ContractorApplication", on_delete=models.PROTECT, related_name="vacancies"
    )
    title = models.CharField("job title", max_length=150)
    description = models.TextField("job description")
    openings = models.PositiveIntegerField()
    wage_amount = models.DecimalField("wage (₹)", max_digits=10, decimal_places=2)
    wage_period = models.CharField(max_length=5, choices=WagePeriod.choices)
    hours_per_day = models.PositiveSmallIntegerField()
    conditions = models.TextField("working conditions")
    accommodation = models.BooleanField("accommodation provided", default=False)
    food = models.BooleanField("food provided", default=False)
    start_date = models.DateField()
    end_date = models.DateField()
    apply_by = models.DateField("last date to apply")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(openings__gt=0), name="vacancy_has_openings"
            ),
            models.CheckConstraint(
                condition=models.Q(wage_amount__gt=0), name="vacancy_wage_positive"
            ),
            models.CheckConstraint(
                condition=models.Q(end_date__gte=models.F("start_date")),
                name="vacancy_ends_after_start",
            ),
        ]

    def __str__(self):
        return self.title


class JobApplication(models.Model):
    class Status(models.TextChoices):
        SUBMITTED = "SUBMITTED", "Submitted"
        SHORTLISTED = "SHORTLISTED", "Shortlisted"
        OFFERED = "OFFERED", "Offered"
        ACCEPTED = "ACCEPTED", "Accepted"
        DECLINED = "DECLINED", "Declined"
        REJECTED = "REJECTED", "Rejected"
        WITHDRAWN = "WITHDRAWN", "Withdrawn"
        EXPIRED = "EXPIRED", "Expired"
        CANCELLED = "CANCELLED", "Cancelled"

    vacancy = models.ForeignKey(JobVacancy, on_delete=models.PROTECT, related_name="applications")
    migrant = models.ForeignKey(
        "accounts.MigrantProfile", on_delete=models.PROTECT, related_name="job_applications"
    )
    note = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.SUBMITTED)
    offered_at = models.DateTimeField(null=True, blank=True)
    offer_expires_at = models.DateTimeField(null=True, blank=True)
    responded_at = models.DateTimeField(null=True, blank=True)
    decision_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["vacancy", "migrant"], name="one_application_per_vacancy"
            )
        ]


class WorkerSelection(models.Model):
    """An engagement. Created only when the worker accepts an offer."""

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        COMPLETED = "COMPLETED", "Completed"
        TERMINATED = "TERMINATED", "Terminated"

    job_application = models.OneToOneField(
        JobApplication, on_delete=models.PROTECT, related_name="selection"
    )
    accepted_at = models.DateTimeField()
    # Copied from the vacancy so that later edits do not rewrite history.
    start_date = models.DateField()
    end_date = models.DateField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    ended_on = models.DateField(null=True, blank=True)
    end_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-start_date", "-pk"]
