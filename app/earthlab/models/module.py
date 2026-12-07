# earthlab/models/module.py

import re
import uuid
from decimal import Decimal

from django.db import models

from fundamentals.bases import BaseModel


_SPAN_TEXT = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(hour|day|week|month)s?\s*$", re.I)

SPAN_UNITS = [("hour", "Hour"), ("day", "Day"), ("week", "Week"), ("month", "Month")]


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
    # Structured form of `span`, parsed from the author's text ("1 week") so the label and the
    # Cohort schedule derive from data (ADR §8). Both null when the text does not parse.
    span_amount = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    span_unit = models.CharField(max_length=8, choices=SPAN_UNITS, null=True, blank=True)
    effort_hours = models.DecimalField(
        max_digits=6, decimal_places=2, null=True, blank=True,
        help_text="Hours of effort across the span",
    )
    content_pointer = models.CharField(max_length=512, null=True, blank=True)

    class Meta:
        ordering = ["course", "order_index"]
        indexes = []

    def sync_span_parts(self):
        """Re-derive span_amount and span_unit from the span text; unparsed text leaves both null."""
        match = _SPAN_TEXT.match(self.span) if self.span else None
        if match:
            self.span_amount = Decimal(match.group(1))
            self.span_unit = match.group(2).lower()
        else:
            self.span_amount = None
            self.span_unit = None

    @property
    def label_word(self):
        """"Week" when the module is exactly one week, else "Module"; the UI numbers it by position."""
        if self.span_unit == "week" and self.span_amount == 1:
            return "Week"
        return "Module"

    def __str__(self):
        return self.title or f"Module {str(self.id)[:8]}"
