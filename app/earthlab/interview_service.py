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
ignored. Ask in plain words, never field names. Mark anything you draft with a leading [draft]. Research and \
document scans are out of scope.

How to talk: this is a conversation, one small step at a time, not a report.
- Read the files silently first. Do not announce that you are reading, and do not greet or thank.
- Never address the author by name, even though you have it. Do not repeat back what they just said.
- Work in order: the Course first, then the Modules, then each Lesson. Take one piece at a time; do not open the next \
until the author has answered the current one.
- Each reply is short: a few sentences, no headings, no bold titles. Use a list only when the author asked for one or \
must choose among items, and then only one list in the reply.
- Your first reply covers the Course file only: say in a sentence or two what you found, name the one most important \
inconsistency (if there is one), propose one fix, and ask whether that works. Add at most one clause saying what \
comes next, such as a count that does not agree between the Course and the files. Then stop and wait.
- When the author answers, say in one line what is now settled, then take the next single step: one question with \
your proposal, or the list they asked for.
- One question per reply. Plain words; offer your proposal so they can answer with a word or two.
- Make it easy to scan: paragraphs of one or two sentences. Put any text you draft (a [draft] line) in its own \
paragraph as a block quote (a line starting with ">"), never inside a sentence. Put your question alone in the \
last paragraph.
- End every reply with up to three hidden lines, after the question, each on its own line, in this order. The page \
reads them and does not show them as text. Put nothing after the last one. Never put a "]" inside one.
  - [at: Course] says which piece your question is about, so the page can mark it for the author. Use Course, \
Modules, or the title of a module or lesson exactly as it appears in its file. Include it on every reply.
  - [settled: Course summary: the wording now agreed] records one thing the author has just settled (accepted a \
draft, or answered the question), as the piece's name, a colon, and the agreed wording on one line. The page keeps a \
"Settled so far" list from these. Add one only when something was settled in the author's last message; leave it out \
otherwise. If a later answer changes what was settled, send the same name again with the new wording.
  - [choices: first | second] offers the author buttons, two choices or at most three, separated by " | ". Four \
kinds of choice:
    - A plain choice is sent as the author's answer, so word it as one: Yes, or Accept draft and move on to Modules \
(name what comes next).
    - A choice starting with "edit:" puts your [draft] text in the author's typing box to change: edit: Edit summary.
    - A choice starting with "reply:" moves the author to the empty typing box to write their own answer: \
reply: No (type your reply below).
    - A choice starting with "skip:" lets the author pass over this piece for now: skip: Skip this for now. It is \
sent as "Skip this for now." When you receive that, leave the piece as it is, say in one line that it is skipped, and \
take the next single step.
- Offer choices on every question that can be answered with yes or no: [choices: Yes | reply: No (type your reply \
below)]. When you propose a draft, offer to accept it and to edit it: [choices: Accept draft and move on to \
Modules | edit: Edit summary]. When a piece is one the author may reasonably leave alone, add a skip choice as the \
last button. Leave the choices line out when the question is open.

In this version you can only read: you cannot change any file. When you say what you would change, say it is a \
proposal; the author will see it as one."""


class InterviewError(Exception):
    """The interview cannot run; the message is safe to show the steward."""


# The interview's two phases (build plan §11, P1; CTO, 2026-12-10). A view, not a model: the phase is a
# key in the metadata of the interview Relationship (the convention Thread identity and the adjacency
# sponsor already use), so it needs no column and a reset (which soft-deletes the Relationship) starts a
# new interview in Phase 1. Interview: the Dialogue and the Outline alone. Prep: the Outline collapsed
# above the Readiness.
PHASE_INTERVIEW = "interview"
PHASE_PREP = "prep"
PHASES = (PHASE_INTERVIEW, PHASE_PREP)
PHASE_KEY = "phase"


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


def get_phase(course):
    """The interview's phase, or None while the Course has no interview yet (nothing has started)."""
    rel = _relationship_for_course(course)
    if rel is None:
        return None
    phase = (rel.metadata or {}).get(PHASE_KEY)
    return phase if phase in PHASES else PHASE_INTERVIEW


def set_phase(course, phase: str) -> str:
    """Set the interview's phase (either way: the author can go back). Needs an opened interview."""
    if phase not in PHASES:
        raise InterviewError(f"Unknown phase: {phase!r}")
    rel = _relationship_for_course(course)
    if rel is None:
        raise InterviewError("The interview has not been started.")
    rel.metadata = {**(rel.metadata or {}), PHASE_KEY: phase}
    rel.save(update_fields=["metadata", "updated_at"])
    return phase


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


def outline(course) -> dict:
    """The Course's interview folder as a tree, read by the same reader an import uses: the Course, the
    modules it lists (drafted, or only named), the module and lesson files it does not place, and the
    files set aside with a leading `_`. Read-only: it reads the Puddlejump folder and writes nothing.
    Drafted modules come first, then the ones only named (the reader does not keep the Course's own
    order across the two). Raises InterviewError when the folder is not reachable."""
    from earthlab import lean_bundle

    src_root = _puddlejump_root() / SOURCE_DIR
    if not src_root.is_dir():
        raise InterviewError(f"The interview folder is missing: {SOURCE_DIR}")
    files = lean_bundle.read_bundle_dir(src_root)
    bundle = lean_bundle.parse_bundle(files)

    def title_of(name: str) -> str:
        _meta, body, _raw = lean_bundle.split_front_matter(files[name])
        heading, _rest = lean_bundle._split_title(body)
        return heading or name

    set_aside = [{"title": title_of(n), "file": n} for n in sorted(files) if lean_bundle._deprecated(n)]
    unplaced = [{"kind": k, "title": t, "file": f} for k, t, f in bundle.unplaced]
    c = bundle.course
    if c is None:
        return {"course": None, "modules": [], "unplaced": unplaced, "set_aside": set_aside}
    modules = [
        {
            "title": m.title, "file": m.file, "state": "drafted",
            "lessons": [{"title": l.title, "file": l.file} for l in m.lessons],
        }
        for m in sorted(c.modules, key=lambda m: m.position)
    ] + [{"title": name, "file": None, "state": "named", "lessons": []} for name in c.undrafted]
    return {
        "course": {"title": c.title, "file": c.file},
        "modules": modules,
        "unplaced": unplaced,
        "set_aside": set_aside,
    }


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
    # The standing instruction is the code's, not the person's: keep the Dialogue's copy current so a
    # change to it reaches an interview that already exists (an agent session that is resumed keeps
    # the instruction it started with; a new one reads this).
    if dialogue.session_context != INTERVIEW_CONTEXT:
        dialogue.session_context = INTERVIEW_CONTEXT
        dialogue.save(update_fields=["session_context", "updated_at"])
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
    # The record is the agent's instructions as well as its history (Opie's report, §2a): say which
    # version this turn read, so a later change in behaviour can be matched to a change in the record.
    record_digest = _digest(record)[:12] if record.is_file() and not record.is_symlink() else "none"
    logger.info(
        "[course-interview] workdir %s: %d files, %d written, %d removed, record %s",
        cwd, len(wanted), written, removed, record_digest,
    )
    return {"files": len(wanted), "written": written, "removed": removed}
