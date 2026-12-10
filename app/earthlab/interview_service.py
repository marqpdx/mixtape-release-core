# earthlab/interview_service.py
#
# The Course interview in Mixtape (build plan unit D1): a Course has one interview Dialogue, an
# atrium.Dialogue linked by a relations.Relationship of type "course_interview" (Course = source,
# Dialogue = target), as the Packet is linked (earthlab/packet_service.py). No new model and no new
# column; the turns themselves run on Atrium's existing Dialogue endpoints and runtime worker.
#
# A bound experiment inside Service Trust ST-2 (CTO, 2026-12-09): the agent only reads, here (D1),
# and only a copy: before a turn, prepare_workdir() copies the interview's one hard-wired Puddlejump
# folder (SOURCE_DIR, "trial/") and the interview record into the Dialogue's working folder. It is off
# unless a Course's slug is named in settings.COURSE_INTERVIEW_COURSE_SLUGS. The uplift trigger to make
# the folder a per-Course setting is a second Course interviewed the same way.
# puddlejump zz/build-plan-course-interview-in-mixtape-2026-12-09.md; Spike A and B.

import hashlib
import logging
from pathlib import Path

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.db import transaction

from relations.models import Relationship
from relations.service import RelationshipService

logger = logging.getLogger(__name__)

INTERVIEW_TYPE = "course_interview"

# The one folder the interview reads, relative to PUDDLEJUMP_PATH, and the record that holds its rules.
SOURCE_DIR = Path("courses/mindful-brilliance/the-craft-of-knowledge-course-one-foundations/trial")
RECORD_FILE = Path("zz/spike-course-interview-pattern-2026-12-09.md")

INTERVIEW_CONTEXT = """You are helping the author finish a course that is written as lean Markdown: one Course file, \
Module files and Lesson files. The files are in ./trial (read them there); the rules and method of this interview \
are in ./record.md (sections 2 and 3). Follow them.

Rules in short: the name of each piece is its H1. A file whose name starts with an underscore is deprecated and \
ignored. Ask in plain words, never field names, in small rounds (Course, then Module, then Lesson), each question \
with a proposal the author can accept or change. State the found shape first: what the files appear to say and what \
looks inconsistent. Mark anything you draft with a leading [draft]. Research and document scans are out of scope.

In this version you can only read: you cannot change any file. Say what you would change and why; the author \
will see it as a proposal."""


class InterviewError(Exception):
    """The interview cannot run; the message is safe to show the steward."""


def interview_enabled(course) -> bool:
    slugs = getattr(settings, "COURSE_INTERVIEW_COURSE_SLUGS", None) or ()
    return course.slug in set(slugs)


def _relationship_for_course(course):
    course_ct = ContentType.objects.get_for_model(course.__class__)
    return (
        Relationship.objects
        .filter(
            relationship_type__slug=INTERVIEW_TYPE,
            source_content_type=course_ct, source_object_id=course.pk,
            status=Relationship.STATUS_ACTIVE, deleted_at__isnull=True,
        )
        .order_by("created_at")
        .first()
    )


def get_dialogue(course):
    """The Course's interview Dialogue, or None if it has none yet."""
    from atrium.models import Dialogue

    rel = _relationship_for_course(course)
    if rel is None:
        return None
    return Dialogue.objects.filter(pk=rel.target_object_id, deleted_at__isnull=True).first()


def course_for_dialogue(dialogue):
    """The Course this Dialogue is the interview of, or None for any other Dialogue."""
    from earthlab.models import Course

    dialogue_ct = ContentType.objects.get_for_model(dialogue.__class__)
    rel = (
        Relationship.objects
        .filter(
            relationship_type__slug=INTERVIEW_TYPE,
            target_content_type=dialogue_ct, target_object_id=dialogue.pk,
            status=Relationship.STATUS_ACTIVE, deleted_at__isnull=True,
        )
        .first()
    )
    if rel is None:
        return None
    return Course.objects.filter(pk=rel.source_object_id, deleted_at__isnull=True).first()


@transaction.atomic
def ensure_dialogue(course, user):
    """The Course's interview Dialogue, created on first use. Sponsored by the Course's Group, with no
    Initiative (a Dialogue's Initiative is optional), and owned by the steward who opens it: their own
    runtime answers the turns."""
    from atrium.models import Dialogue
    from profiles.services.profiles import ensure_user_profile

    if not interview_enabled(course):
        raise InterviewError("The interview is not turned on for this course.")
    # Serialize concurrent first opens on the Course row, as the Packet does.
    type(course).objects.select_for_update().get(pk=course.pk)
    existing = get_dialogue(course)
    if existing is not None:
        return existing
    dialogue = Dialogue.objects.create(
        member=ensure_user_profile(user),
        title=f"{course.title} — interview",
        session_context=INTERVIEW_CONTEXT,
        sponsor_content_type=course.sponsor_content_type,
        sponsor_object_id=course.sponsor_object_id,
        initiative=None,
    )
    RelationshipService.create_relationship(
        type_slug=INTERVIEW_TYPE, source=course, target=dialogue, created_by=user,
        visibility=Relationship.VISIBILITY_PRIVATE,
    )
    return dialogue


def _puddlejump_root() -> Path:
    from ops.services.puddlejump_reader import resolve_puddlejump_path

    state = resolve_puddlejump_path()
    if not state.available:
        raise InterviewError(f"The interview files are not reachable: {state.reason}")
    return state.root


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sync_file(src: Path, dst: Path) -> bool:
    """Copy src to dst when the bytes differ. True if it wrote."""
    if dst.is_file() and not dst.is_symlink() and _digest(dst) == _digest(src):
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(src.read_bytes())
    dst.chmod(0o644)
    return True


def prepare_workdir(dialogue, cwd) -> dict:
    """Copy the interview's folder and record into the Dialogue's working folder (`cwd`), once and then
    only what changed, so the agent reads a copy and never the Puddlejump checkout itself. Files the
    author has since removed or moved are removed from the copy. A no-op for any Dialogue that is not a
    Course interview. Raises InterviewError when the folder is not reachable."""
    course = course_for_dialogue(dialogue)
    if course is None:
        return {}
    root = _puddlejump_root()
    src_root = (root / SOURCE_DIR)
    record = root / RECORD_FILE
    if not src_root.is_dir():
        raise InterviewError(f"The interview folder is missing: {SOURCE_DIR}")

    cwd = Path(cwd)
    dst_root = cwd / "trial"
    wanted: dict[Path, Path] = {}
    for p in sorted(src_root.rglob("*.md")):
        if p.is_symlink() or not p.is_file():
            continue
        wanted[dst_root / p.relative_to(src_root)] = p
    if record.is_file() and not record.is_symlink():
        wanted[cwd / "record.md"] = record

    written = sum(_sync_file(src, dst) for dst, src in wanted.items())
    removed = 0
    if dst_root.is_dir():
        for stale in sorted(dst_root.rglob("*")):
            if stale.is_file() and stale not in wanted:
                stale.unlink()
                removed += 1
    logger.info("[course-interview] workdir %s: %d files, %d written, %d removed", cwd, len(wanted), written, removed)
    return {"files": len(wanted), "written": written, "removed": removed}
