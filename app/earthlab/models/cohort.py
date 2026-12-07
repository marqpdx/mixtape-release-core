# earthlab/models/cohort.py

import uuid

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models

from fundamentals.bases import BaseModel
from earthlab.choices import CohortStatus, EnrollmentEligibility, EnrollmentPolicy


class Cohort(BaseModel):
    """
    A specific offering of a Course. Courses can be offered multiple times,
    each Cohort with its own dates, enrollment cap, and status.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    course = models.ForeignKey(
        "earthlab.Course",
        on_delete=models.CASCADE,
        related_name="cohorts",
    )

    # The sponsor (Group or member) the Course had when this Cohort was created. A Course transfer
    # changes the Course's sponsor, not this one: past Cohorts keep saying who sponsored them.
    sponsor_content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT, related_name="+")
    sponsor_object_id = models.UUIDField()
    sponsor = GenericForeignKey("sponsor_content_type", "sponsor_object_id")

    title = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Optional title for this Cohort (e.g. 'Spring 2026 Cohort')",
    )

    status = models.CharField(
        max_length=16,
        choices=CohortStatus.choices,
        default=CohortStatus.UPCOMING,
    )

    enrollment_policy = models.CharField(
        max_length=16,
        choices=EnrollmentPolicy.choices,
        default=EnrollmentPolicy.OPEN,
    )

    enrollment_eligibility = models.CharField(
        max_length=16,
        choices=EnrollmentEligibility.choices,
        null=True,
        blank=True,
        default=None,
        help_text="This Cohort's own eligibility; null inherits the Course. Counts only if the Course allows overrides",
    )

    start_date = models.DateTimeField(null=True, blank=True)
    end_date = models.DateTimeField(null=True, blank=True)

    max_enrollment = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Max enrollments (null = unlimited)",
    )

    class Meta:
        ordering = ["-start_date", "-created_at"]
        indexes = [
            models.Index(fields=["course", "status"]),
            models.Index(fields=["sponsor_content_type", "sponsor_object_id"], name="earthlab_co_sponsor_idx"),
        ]

    def save(self, *args, **kwargs):
        # Record the sponsor once, from the Course, when the Cohort is first saved.
        if not self.sponsor_object_id and self.course_id:
            self.sponsor_content_type_id = self.course.sponsor_content_type_id
            self.sponsor_object_id = self.course.sponsor_object_id
        super().save(*args, **kwargs)

    def effective_eligibility(self) -> str:
        """The Cohort's own value when it has one and the Course allows overrides; otherwise the Course's."""
        if self.enrollment_eligibility and self.course.cohorts_may_override:
            return self.enrollment_eligibility
        return self.course.enrollment_eligibility

    def __str__(self):
        label = self.title or f"Cohort {self.created_at:%Y-%m-%d}"
        return f"{self.course} — {label}"
