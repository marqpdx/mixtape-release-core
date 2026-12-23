# commons/models.py

import uuid

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models, transaction

from fundamentals.bases import BaseModel
from fundamentals.mixins import RichBodyMixin
from fundamentals.models import BaseContent


User = get_user_model()


class CommonsItem(BaseContent):
    """
    An entry in the Crossroads Commons atlas: a group or organization at
    one or more Places (ADR-0058 D4 "thing"). Kept as this model rather
    than renamed or dropped (Shuttle OQ1, Commons CM-0b, both resolved
    2026-10-19 — Resolution Log 9b). Its five-state curation lifecycle is
    dropped (D5): it exists once captured, no approval gate.

    Inherits from BaseContent:
      id (UUID), title, summary, slug, body, submitted_by, author,
      sponsor GFK, tags/categories via GenericRelation, published_at,
      created_at, updated_at, deleted_at.
    """

    class ItemType(models.TextChoices):
        PERSON = "person", "Person"
        ORGANIZATION = "organization", "Organization"
        GROUP = "group", "Group"
        PROJECT = "project", "Project"
        PLACE = "place", "Place"
        EVENT = "event", "Event"

    # Type
    item_type = models.CharField(
        max_length=20,
        choices=ItemType.choices,
        blank=True,
        default="",
    )

    # Human recommendation
    recommended_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="commons_recommendations",
    )
    why_recommended = models.TextField(blank=True, default="")

    # External links
    website = models.URLField(max_length=500, blank=True, default="")
    contact_email = models.EmailField(blank=True, default="")
    contact_links = models.JSONField(default=list, blank=True)
    instagram = models.URLField(max_length=500, blank=True, default="")
    youtube = models.URLField(max_length=500, blank=True, default="")
    rss = models.URLField(max_length=500, blank=True, default="")

    # Geographic
    location_name = models.CharField(max_length=255, blank=True, default="")
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    # The thing's geographic anchor (CTO, 2026-10-23, ADR-0058 2026-10-23
    # Headnote): a direct FK to tapestry.Place, set by shuttle.confirm_weave
    # from the Place its packet locale resolved to. location_name keeps the
    # locale as said (e.g. "Portland, OR") even when it later diverges from
    # the resolved Place's own name.
    place = models.ForeignKey(
        "tapestry.Place",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="things",
    )

    # Extraction
    source_url = models.URLField(
        max_length=500,
        blank=True,
        default="",
        help_text="Original submitted URL",
    )
    extracted_data = models.JSONField(
        default=dict,
        blank=True,
        help_text="Raw extraction output from Inkwell",
    )
    additional_data = models.JSONField(
        default=dict,
        blank=True,
        help_text="Flexible metadata (hours, pricing, etc.)",
    )

    # Founder (text for now, Filament relationship later)
    founder = models.CharField(max_length=255, blank=True, default="")

    class Meta(BaseContent.Meta):
        constraints = BaseContent.Meta.constraints + [models.UniqueConstraint(
            fields=['sponsor_content_type', 'sponsor_object_id', 'place'],
            condition=models.Q(deleted_at__isnull=True), name='commons_live_sponsor_place_unique',
        )]
        indexes = BaseContent.Meta.indexes + [
            models.Index(fields=["item_type"]),
        ]

    def __str__(self):
        return self.title or f"CommonsItem {self.pk}"

    def save(self, *args, **kwargs):
        if self.place_id and self.deleted_at is None:
            from tapestry.models import Place
            from .services import validate_shop_place
            with transaction.atomic():
                Place.objects.select_for_update().get(pk=self.place_id)
                validate_shop_place(self)
                return super().save(*args, **kwargs)
        return super().save(*args, **kwargs)


# ============================================================================
# Leaf — Commons content unit (ADR-0049; moved from app/writing/, D19)
# ============================================================================

class Leaf(RichBodyMixin, BaseModel):
    """
    First-class Commons content unit (formerly the Storyline content unit,
    ADR-0049, commons-adr.md D1/D2). Storyline now names the feed of a member's
    or Group's LeafPlacements, a Named Lens; a Storyboard may draw a Leaf from
    it by reference (puddlejump reference/glossary/hand-touch/storyboard.md).
    Sits between Seed (private capture) and WritingPiece (structured publication).

    Two kinds (one model):
    - Native Leaf: original content written for Commons
    - Reference Leaf: curated card pointing to other content via GFK
      (source_content_type / source_object_id set)
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="leaves"
    )
    sponsor_content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT, related_name='+')
    sponsor_object_id = models.UUIDField()
    sponsor = GenericForeignKey('sponsor_content_type', 'sponsor_object_id')

    # Content (body_json + body_text from RichBodyMixin)
    body_json = models.JSONField(
        default=dict,
        help_text="ProseMirror content for rich text + images",
    )
    caption = models.TextField(
        blank=True, default="",
        help_text="Author's original commentary (especially for reference Leafs)",
    )

    LEAF_KIND_CHOICES = [
        ("text", "Text"),
        ("image", "Image"),
        ("link", "Link"),
        ("voice", "Voice"),
    ]
    kind = models.CharField(max_length=16, choices=LEAF_KIND_CHOICES, default="text")

    # Provenance
    origin_seed = models.ForeignKey(
        "writing.Seed", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="promoted_leaves",
    )
    promoted_to = models.OneToOneField(
        "writing.WorkingDocument", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="leaf_origin",
    )

    # Media
    audio_file = models.ForeignKey(
        "files.StoredFile", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="voice_leaves",
    )
    image_file = models.ForeignKey(
        "files.StoredFile", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="image_leaves",
    )
    link_url = models.URLField(null=True, blank=True)
    link_preview = models.JSONField(
        default=dict, blank=True,
        help_text="Cached link preview metadata (title, image, description)",
    )

    # Reference Leaf — GFK to source content (WritingPiece, Course, etc.)
    source_content_type = models.ForeignKey(
        ContentType, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    source_object_id = models.UUIDField(null=True, blank=True)
    source = GenericForeignKey("source_content_type", "source_object_id")

    # Visibility & publishing
    VISIBILITY_CHOICES = [
        ("public", "Public"),
        ("followers", "Followers"),
        ("private", "Private"),
    ]
    visibility = models.CharField(
        max_length=16, choices=VISIBILITY_CHOICES, default="public",
    )
    published_at = models.DateTimeField(null=True, blank=True)

    # Commons (ADR-0049) — Place anchor. Required for Commons-shared Leaves
    # (library_only=False), optional for library-only Leaves; enforced at
    # the service layer when state transitions to closed (OQ-5).
    place = models.ForeignKey(
        "tapestry.Place",
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="leaves",
    )

    # When the session occurred — distinct from created_at (note may be written later)
    occurred_at = models.DateTimeField(null=True, blank=True)

    # Open / Closed lifecycle (ADR-0049 D5)
    STATE_OPEN = "open"
    STATE_CLOSED = "closed"
    STATE_CHOICES = [
        (STATE_OPEN, "Open"),
        (STATE_CLOSED, "Closed"),
    ]
    state = models.CharField(max_length=10, choices=STATE_CHOICES, default=STATE_OPEN)

    # Whether the Closed Leaf is shared to Commons or kept in personal library
    library_only = models.BooleanField(default=False)

    # Feeling state — future-facing, undecided; field reserved but not exposed in Phase 1 (D14)
    feeling_state = models.CharField(max_length=30, blank=True, default="")

    # Intent — future-facing; field reserved but not exposed in Phase 1 (D15)
    intent_primary = models.CharField(max_length=30, blank=True, default="")
    intent_secondary = models.CharField(max_length=30, blank=True, default="")

    class Meta(BaseModel.Meta):
        ordering = ["-published_at", "-created_at"]
        indexes = [
            models.Index(fields=["author", "-published_at"]),
            models.Index(fields=["author", "kind"]),
        ]

    @property
    def is_reference(self):
        return self.source_content_type_id is not None

    def save(self, *args, **kwargs):
        # Existing member-only callers keep their previous ownership semantics.
        if self._state.adding and not self.sponsor_content_type_id and not self.sponsor_object_id:
            self.sponsor = self.author
        return super().save(*args, **kwargs)

    @property
    def is_published(self):
        return self.published_at is not None

    def __str__(self):
        ref = " (ref)" if self.is_reference else ""
        return f"Leaf<{self.kind}{ref}> by {self.author_id}"


class LeafEntry(BaseModel):
    """
    Ordered content entries within a Leaf (ADR-0049 D6). The `shared` flag
    governs trim-for-sharing: False entries stay in the author's library
    (D7) and are excluded from the Commons-facing view of the Leaf.

    Uses `files.StoredFile` for media, matching Leaf's own convention —
    the ADR's draft spec named `stash.StashFile`, but no `stash` app exists
    in this codebase; `files.StoredFile` is the live equivalent.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    leaf = models.ForeignKey(
        Leaf,
        on_delete=models.CASCADE,
        related_name="entries",
    )

    KIND_TEXT = "text"
    KIND_IMAGE = "image"
    KIND_VOICE = "voice"
    KIND_CHOICES = [
        (KIND_TEXT, "Text"),
        (KIND_IMAGE, "Image"),
        (KIND_VOICE, "Voice"),
    ]
    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    position = models.PositiveIntegerField()

    # Content by kind
    body_text = models.TextField(blank=True, default="")
    body_json = models.JSONField(null=True, blank=True)  # ProseMirror rich text
    image_file = models.ForeignKey(
        "files.StoredFile", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="leaf_entry_images",
    )
    thumbnail_file = models.ForeignKey(
        "files.StoredFile", null=True, blank=True,
        on_delete=models.SET_NULL, related_name='leaf_entry_thumbnails',
    )
    audio_file = models.ForeignKey(
        "files.StoredFile", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="leaf_entry_audio",
    )

    # Trim-for-sharing: False = library only, excluded from Commons view
    shared = models.BooleanField(default=True)

    # Music link (ADR-0058 D4, SH-4): Spotify first, generic provider field
    # so a later provider doesn't need a schema change.
    MUSIC_PROVIDER_SPOTIFY = "spotify"
    MUSIC_PROVIDER_CHOICES = [
        (MUSIC_PROVIDER_SPOTIFY, "Spotify"),
    ]
    music_link = models.URLField(blank=True, default="")
    music_provider = models.CharField(
        max_length=20, choices=MUSIC_PROVIDER_CHOICES, blank=True, default=""
    )
    music_embed_metadata = models.JSONField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        ordering = ["position"]

    def __str__(self):
        return f"LeafEntry<{self.kind}> #{self.position} on {self.leaf_id}"


