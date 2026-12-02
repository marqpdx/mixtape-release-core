# earthlab/models/module.py

import uuid

from django.db import models

from fundamentals.bases import BaseModel


class Module(BaseModel):
    """
    EarthLab's owned representation of a learning module.

    Intentionally minimal — foundation for EarthLab's forthcoming refactor (CR-002).
    A Module wraps a Stackroom Library from EarthLab's perspective. The library_id
    is a loose UUID reference; the Library lives in Stackroom and is resolved via
    REST at CP3+.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    course = models.ForeignKey(
        "earthlab.Course",
        on_delete=models.CASCADE,
        related_name="modules",
    )

    title = models.CharField(max_length=255, blank=True, default="")

    order_index = models.PositiveIntegerField(default=0)

    # Loose UUID reference to Stackroom Library — resolved via REST at CP3+.
    library_id = models.UUIDField(
        null=True,
        blank=True,
        help_text="UUID reference to Stackroom Library (loose — resolved via REST at CP3+)",
    )

    # Scaffold metadata (blank-page course surface, Slice 2). All nullable: a
    # module may be only a title until its steward fills the rest in.
    summary = models.TextField(null=True, blank=True)
    audience = models.TextField(null=True, blank=True)
    expectations = models.JSONField(
        null=True, blank=True,
        help_text="List of optimistic expectations ('Likely able to ...'), not rails",
    )
    span = models.CharField(max_length=64, null=True, blank=True, help_text="Calendar span, e.g. '1 week'")
    effort_hours = models.DecimalField(
        max_digits=6, decimal_places=2, null=True, blank=True,
        help_text="Hours of effort across the span",
    )
    content_pointer = models.CharField(max_length=512, null=True, blank=True)

    class Meta:
        ordering = ["course", "order_index"]
        indexes = []

    def __str__(self):
        return self.title or f"Module {str(self.id)[:8]}"
