# apps/writing/services.py
from django.db import transaction
from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from .models import Seed, WritingPiece, WorkingDocument
from .utils import first_line_as_title, plaintext_to_tiptap_json
from utils.shared.contenttypes import resolve_content_type
from utils.writing.writing_utils import generate_excerpt, generate_excerpt_from_prosemirror


class PromotionError(Exception):
    pass


class WorkingCopyConflict(Exception):
    pass


def get_editing_document(piece, user, *, create=False, lock=False):
    """Use one author-owned draft for group pieces; preserve personal and Dispatch drafts."""
    copies = WorkingDocument.objects.filter(piece=piece)
    if lock:
        copies = copies.select_for_update()

    own_copy = copies.filter(user=user).first()
    author_copy = copies.filter(user=piece.author).first()
    collaborative = copies.filter(dispatch_content__isnull=False).exists()
    if piece.sponsor_content_type and piece.sponsor_content_type.model == "group" and not collaborative:
        if author_copy:
            newer_alternative = copies.exclude(pk=author_copy.pk).filter(
                last_saved_at__gt=author_copy.last_saved_at
            ).order_by("-last_saved_at").first()
            if newer_alternative and newer_alternative.body_json != author_copy.body_json:
                raise WorkingCopyConflict("A newer, separate working copy exists. Review it before editing this group draft.")
            return author_copy
        if copies.exclude(user=piece.author).exists():
            raise WorkingCopyConflict("A separate working copy exists. Review it before creating the shared group draft.")
        owner = piece.author
    else:
        if own_copy or (user.pk != piece.author_id and author_copy):
            return own_copy or author_copy
        owner = user

    if not create:
        return None
    return WorkingDocument.objects.create(
        piece=piece,
        user=owner,
        title=piece.title or "",
        excerpt=piece.excerpt or "",
        body_json=piece.body_json or {},
        bootstrapped_at=timezone.now(),
    )


@transaction.atomic
def promote_seed_to_working_copy(*, seed: Seed, requested_by, extra_meta: dict | None = None):
    """
    Idempotently create a WorkingCopy from a Seed.
    """
    if seed.author_id != requested_by.id and not getattr(requested_by, "is_staff", False):
        raise PromotionError("Not allowed to promote this seed.")
    if seed.promoted_to_id:
        return seed.promoted_to

    # Lazy import to avoid circular refs
    from .models import WorkingDocument

    title = first_line_as_title(seed.body_text) or "Untitled"
    body_json = plaintext_to_tiptap_json(seed.body_text)
    excerpt = generate_excerpt(seed.body_text or "", max_length=280)

    piece = WritingPiece(
        author=seed.author,
        title=title,
        excerpt=excerpt,
        body_json=body_json,
        writing_kind="post",
        status="draft",
    )
    sponsor_ct_raw = (extra_meta or {}).get("sponsor_content_type")
    sponsor_object_id = (extra_meta or {}).get("sponsor_object_id")
    if sponsor_ct_raw and sponsor_object_id:
        piece.sponsor_content_type = resolve_content_type(sponsor_ct_raw)
        piece.sponsor_object_id = sponsor_object_id
    else:
        # Temporary rule: promoted personal drafts sponsor to the user until
        # group storyline sponsorship is defined.
        piece.set_sponsor(seed.author)
    if seed.author_id:
        piece.set_submitted_by(seed.author)
    piece.save()

    wc = WorkingDocument.objects.create(
        piece=piece,
        user=requested_by,
        title=title,
        excerpt=excerpt,
        body_json=body_json,
    )
    seed.promoted_to = wc
    seed.save(update_fields=["promoted_to", "updated_at"])
    return wc


# ============================================================================
# Leaf Services — Storyline content
# ============================================================================

@transaction.atomic
def promote_seed_to_leaf(*, seed: Seed, author):
    """
    Promote a Seed into a Leaf on the author's Storyline.
    Called from the Draftroom as a curation step.

    - Creates Leaf with origin_seed reference
    - Sets published_at to now
    - Does NOT delete the Seed (user chooses)
    """
    from commons.models import Leaf

    if seed.author_id != author.id:
        raise PromotionError("Not allowed to promote this seed.")

    body_json = plaintext_to_tiptap_json(seed.body_text) if seed.body_text else {}
    kind = "voice" if seed.kind == "voice" else "text"

    leaf = Leaf.objects.create(
        author=author,
        body_text=seed.body_text,
        body_json=body_json,
        kind=kind,
        origin_seed=seed,
        audio_file=seed.audio_file if kind == "voice" else None,
        published_at=timezone.now(),
    )
    return leaf


@transaction.atomic
def quick_post_leaf(*, author, body_text="", body_json=None, kind="text",
                    audio_file=None, image_file=None, link_url=None,
                    publish=True, sponsor=None):
    """
    Create a Leaf directly from the Composer.
    Creates a Seed for provenance, then creates a Leaf.
    If publish=False, the Leaf is saved as a draft (published_at=None).
    """
    from commons.models import Leaf

    from commons.access import can_act_for_sponsor
    sponsor = sponsor if sponsor is not None else author
    if not can_act_for_sponsor(author, sponsor):
        raise PromotionError("Not allowed to create a Leaf for this sponsor.")

    # Create a Seed for provenance
    seed = Seed.objects.create(
        author=author,
        body_text=body_text,
        kind="voice" if kind == "voice" else "text",
        audio_file=audio_file,
    )

    if body_json is None:
        body_json = plaintext_to_tiptap_json(body_text) if body_text else {}

    leaf = Leaf.objects.create(
        author=author,
        body_text=body_text,
        sponsor=sponsor,
        body_json=body_json,
        kind=kind,
        origin_seed=seed,
        audio_file=audio_file,
        image_file=image_file,
        link_url=link_url,
        published_at=timezone.now() if publish else None,
    )
    return leaf


@transaction.atomic
def create_reference_leaf(*, author, source_object, caption="", image_file=None, sponsor=None):
    """
    Create a reference Leaf — a curated card pointing to other content.
    The author writes original commentary (not copied from source).
    """
    from commons.models import Leaf

    from commons.access import can_act_for_sponsor
    sponsor = sponsor if sponsor is not None else author
    if not can_act_for_sponsor(author, sponsor):
        raise PromotionError("Not allowed to create a Leaf for this sponsor.")
    ct = ContentType.objects.get_for_model(source_object)

    leaf = Leaf.objects.create(
        author=author,
        caption=caption,
        sponsor=sponsor,
        kind="text",
        source_content_type=ct,
        source_object_id=source_object.pk,
        image_file=image_file,
        published_at=timezone.now(),
    )
    return leaf


@transaction.atomic
def promote_leaf_to_working_copy(*, leaf, author, extra_meta: dict | None = None):
    """
    Promote a Leaf to a WritingPiece draft (WorkingDocument).
    Follows the same pattern as promote_seed_to_working_copy.
    """
    from commons.models import Leaf
    from .models import WorkingDocument

    from commons.access import can_act_for_leaf
    if not can_act_for_leaf(author, leaf):
        raise PromotionError("Not allowed to promote this leaf.")
    if leaf.promoted_to_id:
        return leaf.promoted_to

    title = first_line_as_title(leaf.body_text) or "Untitled"
    body_json = leaf.body_json if leaf.body_json else plaintext_to_tiptap_json(leaf.body_text)
    if leaf.caption:
        # Caption is plain author commentary, not structured ProseMirror content.
        excerpt = generate_excerpt(leaf.caption, max_length=280)
    else:
        # Leaf bodies are real ProseMirror content (rich text + images per the
        # model docstring) — skip headings/images to find the first real
        # paragraph, same approach as markdown import's resolve_excerpt().
        excerpt = generate_excerpt_from_prosemirror(body_json, max_length=280)
        if not excerpt:
            excerpt = generate_excerpt(leaf.body_text or "", max_length=280)

    piece = WritingPiece(
        author=author,
        title=title,
        excerpt=excerpt,
        body_json=body_json,
        writing_kind="post",
        status="draft",
    )
    sponsor_ct_raw = (extra_meta or {}).get("sponsor_content_type")
    sponsor_object_id = (extra_meta or {}).get("sponsor_object_id")
    if sponsor_ct_raw and sponsor_object_id:
        piece.sponsor_content_type = resolve_content_type(sponsor_ct_raw)
        piece.sponsor_object_id = sponsor_object_id
    else:
        # Temporary rule: promoted personal drafts sponsor to the user until
        # group storyline sponsorship is defined.
        piece.set_sponsor(author)
    piece.set_submitted_by(author)
    piece.save()

    wc = WorkingDocument.objects.create(
        piece=piece,
        user=author,
        title=title,
        excerpt=excerpt,
        body_json=body_json,
    )
    leaf.promoted_to = wc
    leaf.save(update_fields=["promoted_to", "updated_at"])
    return wc


class DispatchError(Exception):
    pass


@transaction.atomic
def create_dispatch(*, seed, destination_type, verb="copy", destination_id=None, dispatched_at=None):
    """
    Record one SeedDispatch (Mobile UX ADR, Shuttle ADR-0058 spike findings:
    "build create_dispatch before inventing another hand-off"). This only
    logs that a Seed was routed somewhere, for the Placement screen's
    history ("Sent to @alex - 3 days ago") -- it does not itself move or
    copy content. The caller performs the actual hand-off first (e.g.
    commons.leaf_services for a Commons dispatch) and calls this to record it.
    """
    from .models import SeedDispatch

    if destination_type not in dict(SeedDispatch.DESTINATION_CHOICES):
        raise DispatchError(f"Unknown destination_type: {destination_type!r}")
    if destination_type != "commons" and destination_id is None:
        raise DispatchError(f"destination_id is required for destination_type={destination_type!r}")

    return SeedDispatch.objects.create(
        seed=seed,
        destination_type=destination_type,
        destination_id=destination_id,
        verb=verb,
        dispatched_at=dispatched_at or timezone.now(),
    )
