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
# D2 (staging, 2026-12-10): the agent may now change the Dialogue's copy, never trial/ itself. The copy is the
# interview's truth, so the per-turn sync keeps a base snapshot (the hash of each trial/ file the copy was made
# from, held in the interview Relationship's metadata, where the agent cannot reach it) and never overwrites or
# deletes what the agent has changed, added or removed: that is "staged". Writing to trial/ is D3, once, at the end.
# puddlejump zz/build-plan-course-interview-in-mixtape-2026-12-09.md; Spike A and B.

import difflib
import grp
import hashlib
import logging
import os
import re
from pathlib import Path

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from relations.models import Relationship
from relations.service import RelationshipService

logger = logging.getLogger(__name__)

INTERVIEW_TYPE = "course_interview"

# The one folder the interview reads, relative to PUDDLEJUMP_PATH, and the record that holds its rules.
SOURCE_DIR = Path("courses/mindful-brilliance/the-craft-of-knowledge-course-one-foundations/trial")
RECORD_FILE = Path("zz/spike-course-interview-pattern-2026-12-09.md")


def source_dir() -> Path:
    """The folder the interview reads, relative to PUDDLEJUMP_PATH: SOURCE_DIR unless settings.COURSE_INTERVIEW_SOURCE_DIR
    names another (for trying the interview on a different set of files). Relative only, and never up a level.
    A change reaches an interview already open only after a reset: its copy and base snapshot were made from the old one."""
    named = (getattr(settings, "COURSE_INTERVIEW_SOURCE_DIR", "") or "").strip()
    if not named:
        return SOURCE_DIR
    path = Path(named)
    if path.is_absolute() or ".." in path.parts:
        raise InterviewError("COURSE_INTERVIEW_SOURCE_DIR must be a folder inside Puddlejump, with no '..'.")
    return path

_BASE_CONTEXT = """You are helping the author finish a course that is written as lean Markdown: one Course file, \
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
Modules, or the title of a module or lesson exactly as it appears in its file. Include it on every reply. When your \
question is about one module or lesson, name it by its own title, not Modules, so the page marks that one.
  - [settled: Course summary: the wording now agreed] records one thing the author has just settled (accepted a \
draft, or answered the question), as the piece's name, a colon, and the agreed wording on one line. The page keeps a \
"Settled so far" list from these. Add one only when something was settled in the author's last message; leave it out \
otherwise. Settle one thing per line and name it by its own title (a module's or a lesson's title, or Course summary), \
so settling several modules gives a line for each, never one line for all of them. If a later answer changes what was \
settled, send the same name again with the new wording.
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

"""

_READ_ONLY_NOTE = """In this version you can only read: you cannot change any file. When you say what you would change, say it is a \
proposal; the author will see it as one."""

# With staging on (D2) this replaces the read-only note. The copy is the agent's to change; the author's own folder
# is not touched until they review everything at the end and apply it.
_STAGING_NOTE = """You can now change files, but only in your own copy, ./trial. The author's real folder is not touched: \
at the end they review every change and apply the ones they keep.
- Change a file only after the author has accepted your draft for it (they said yes, accepted it, or gave wording to \
use), and make exactly the change they accepted, nothing else.
- Do not create or delete a file unless the author asked you to. Touch nothing outside ./trial. Leave record.md alone.
- After you change a file, say in one line which file and what changed, then take the next single step. Settle it \
as before with a [settled: …] line.
- When you read ./trial again, it includes your earlier accepted changes."""

# The read-only text, as it has been since D1; staging off (the default) keeps it exactly.
INTERVIEW_CONTEXT = _BASE_CONTEXT + _READ_ONLY_NOTE


def staging_enabled() -> bool:
    """D2: may the interview agent change its own copy? Off unless settings.COURSE_INTERVIEW_STAGING."""
    return bool(getattr(settings, "COURSE_INTERVIEW_STAGING", False))


def interview_context() -> str:
    """The agent's standing instruction: read-only (as in D1), or with staging on, able to change its copy."""
    return _BASE_CONTEXT + (_STAGING_NOTE if staging_enabled() else _READ_ONLY_NOTE)


def turn_tools(dialogue):
    """The tools an interview turn is given beyond Atrium's read-only set: the editing set, only when staging is
    on and this Dialogue is a Course interview; None for every other turn (Atrium keeps its own default)."""
    if not staging_enabled() or course_for_dialogue(dialogue) is None:
        return None
    from claude import service as claude_service

    return claude_service.STAGING_TOOLS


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
BASE_KEY = "base_snapshot"  # {relative path in trial/: sha256}, as of the last sync (D2)
STAGED_KEY = "staged_changes"  # [{file, status, diff}] the copy against its base, after the latest turn (D2)
TURNS_KEY = "turn_changes"  # [{entry, changes: [{file, status, diff}]}] what each reply changed (D2), newest last
DECISIONS_KEY = "decisions"  # append-only: what the author did and what was settled, per reply (P5)
MAX_DECISIONS = 1000
MAX_TURNS_KEPT = 30
MAX_DIFF_CHARS = 20_000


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
    _update_metadata(rel, {PHASE_KEY: phase})
    return phase


def _update_metadata(rel, changes: dict) -> None:
    """Merge keys into the interview Relationship's metadata under a row lock, so the phase and the base
    snapshot (written by different requests) never overwrite each other."""
    with transaction.atomic():
        locked = Relationship.objects.select_for_update().get(pk=rel.pk)
        locked.metadata = {**(locked.metadata or {}), **changes}
        locked.save(update_fields=["metadata", "updated_at"])


def reset(course, *, discard_staged: bool = False) -> None:
    """Start the Course's interview over: the interview Relationship is soft-deleted (the old Dialogue and its entries
    are kept), so the next open makes a fresh one in Phase 1. Refuses while changes are staged in the copy, because
    that work lives only in the Dialogue's folder and would be orphaned; `discard_staged=True` says it may be."""
    rel = _relationship_for_course(course)
    if rel is None:
        return
    staged = (rel.metadata or {}).get(STAGED_KEY) or []
    if staged and not discard_staged:
        raise InterviewError(
            f"{len(staged)} change(s) are staged in the interview's copy and have not been applied; "
            "resetting would orphan them. Apply or drop them first, or reset with discard_staged=True.")
    rel.deleted_at = timezone.now()
    rel.save(update_fields=["deleted_at", "updated_at"])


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
        session_context=interview_context(),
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

    src_root = _puddlejump_root() / source_dir()
    if not src_root.is_dir():
        raise InterviewError(f"The interview folder is missing: {source_dir()}")
    files = lean_bundle.read_bundle_dir(src_root)
    bundle = lean_bundle.parse_bundle(files)

    def title_of(name: str) -> str:
        _meta, body, _raw = lean_bundle.split_front_matter(files[name])
        heading, _rest = lean_bundle._split_title(body)
        return heading or name

    folder = {"folder": str(source_dir()), "file_count": len(files), "files": sorted(files)}
    set_aside = [{"title": title_of(n), "file": n} for n in sorted(files) if lean_bundle._deprecated(n)]
    unplaced = [{"kind": k, "title": t, "file": f} for k, t, f in bundle.unplaced]
    c = bundle.course
    if c is None:
        return {"course": None, "modules": [], "unplaced": unplaced, "set_aside": set_aside, **folder}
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
        **folder,
    }


def _puddlejump_root() -> Path:
    from ops.services.puddlejump_reader import resolve_puddlejump_path

    state = resolve_puddlejump_path()
    if not state.available:
        raise InterviewError(f"The interview files are not reachable: {state.reason}")
    return state.root


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _file_digest(path: Path):
    """The digest of a regular file (never read through a symlink); None when there is none."""
    if path.is_symlink() or not path.is_file():
        return None
    return _digest(path)


def _inside(root: Path, path: Path) -> bool:
    """True when the folder that holds `path` really lies inside `root` (no symlinked folder leads out)."""
    try:
        path.parent.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


def _write_file(src: Path, dst: Path, mode: int = 0o644) -> None:
    """Put src's bytes at dst through a temporary file and a rename, so a symlink at dst is replaced and never
    written through, and a file the agent owns can still be replaced (the rename needs only the folder)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.sync")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, "wb") as handle:
        handle.write(src.read_bytes())
    os.chmod(tmp, mode)
    os.replace(tmp, dst)


def _runtime_gid() -> int:
    from tenant_runtime.pool import pool_group

    name = pool_group()
    try:
        return grp.getgrnam(name).gr_gid
    except KeyError:
        raise InterviewError(f"The runtime group {name!r} does not exist on this machine, so the interview agent cannot change its copy.") from None


def _require_group(path: Path, gid: int) -> None:
    """The folder must belong to the runtime group, or the agent (a member) cannot write in it. The host sets
    this up (the Dialogue root in the group, new folders inheriting it); core tries to chgrp only as a fallback
    and fails loudly if the folder is still not in the group, so a turn never runs half-able to edit."""
    if os.stat(path).st_gid == gid:
        return
    try:
        os.chown(path, -1, gid)
    except OSError:
        pass
    if os.stat(path).st_gid != gid:
        from tenant_runtime.pool import pool_group

        raise InterviewError(
            f"The interview's working folder is not in the group {pool_group()!r}, so the agent cannot change its copy. "
            "The Dialogue root on this machine needs that group (build plan, D2).")


def _open_for_editing(cwd: Path, dst_root: Path) -> None:
    """Make the interview's own folders and copied files group-writable, so the agent (a pool user in the runtime
    group) can edit and add files there. Only what core owns can be changed; a folder the agent made is left."""
    gid = _runtime_gid()
    _require_group(cwd, gid)
    _require_group(dst_root, gid)
    folders = [cwd, dst_root] + sorted(p for p in dst_root.rglob("*") if p.is_dir() and not p.is_symlink())
    for folder in folders:
        for mode in (0o2775, 0o775):  # setgid where the system allows it
            try:
                os.chmod(folder, mode)
                break
            except OSError:
                continue
    for path in dst_root.rglob("*"):
        if path.is_file() and not path.is_symlink():
            try:
                os.chmod(path, 0o664)
            except OSError:
                pass  # the agent's own file


def changes(course) -> dict:
    """What the interview agent has changed in its copy, for the page: staged in all (against the files as the
    copy was made) and per reply. Recorded by after_turn; this only reads. Nothing in trial/ is involved."""
    rel = _relationship_for_course(course)
    meta = (rel.metadata or {}) if rel else {}
    return {
        "staging": staging_enabled(),
        "staged": meta.get(STAGED_KEY, []),
        "turns": meta.get(TURNS_KEY, []),
    }


def _base_dir(cwd: Path) -> Path:
    """Where the base content is kept: beside the Dialogue's folder, not in it (the agent can read it, not change it)."""
    return Path(cwd).parent / f"{Path(cwd).name}.base"


def _mirror_base_copies(cwd: Path, new_base: dict, src_files: dict) -> None:
    """Keep a copy of each file as it was in trial/ when the working copy was made from it, so a diff can be
    shown later. A staged file keeps its old base content; one whose base content is gone (a copy made before
    this existed) simply has no diff to show."""
    base_dir = _base_dir(cwd)
    base_dir.mkdir(parents=True, exist_ok=True)
    for name, want in new_base.items():
        target = base_dir / name
        if _file_digest(target) == want:
            continue
        src = src_files.get(name)
        if src is not None and _digest(src) == want:
            _write_file(src, target)
    for path in sorted(base_dir.rglob("*")):
        if path.is_file() or path.is_symlink():
            if path.relative_to(base_dir).as_posix() not in new_base:
                path.unlink()


def _read_tree(root: Path) -> dict:
    """{relative path: bytes} of the regular files under root (links are never read)."""
    out = {}
    if root.is_dir():
        for path in sorted(root.rglob("*")):
            if path.is_file() and not path.is_symlink():
                out[path.relative_to(root).as_posix()] = path.read_bytes()
    return out


def _changes(old: dict, new: dict) -> list:
    """What differs between two {name: bytes} trees: [{file, status: changed|added|removed, diff}]."""
    out = []
    for name in sorted(set(old) | set(new)):
        a, b = old.get(name), new.get(name)
        if a == b:
            continue
        status = "added" if a is None else "removed" if b is None else "changed"
        diff = "".join(difflib.unified_diff(
            (a or b"").decode("utf-8", "replace").splitlines(keepends=True),
            (b or b"").decode("utf-8", "replace").splitlines(keepends=True),
            fromfile=f"a/{name}", tofile=f"b/{name}", n=2,
        ))
        truncated = len(diff) > MAX_DIFF_CHARS
        out.append({"file": name, "status": status, "diff": diff[:MAX_DIFF_CHARS], "truncated": truncated})
    return out


def copy_before_turn(dialogue, cwd):
    """A reading of the working copy before an interview turn, for after_turn to compare with; None unless
    staging is on and this is a Course interview."""
    if not staging_enabled() or course_for_dialogue(dialogue) is None:
        return None
    return _read_tree(Path(cwd) / "trial")


_CHOICES_LINE = re.compile(r"\[choices:([^\]]*)\]\s*$", re.I)
_SETTLED_LINE = re.compile(r"^\s*\[settled:([^\]]*)\]\s*$", re.I | re.M)
SKIP_MESSAGE = "Skip this for now."  # what the page's skip button sends; the instruction names it


def _settled_lines(text: str) -> list:
    out = []
    for raw in _SETTLED_LINE.findall(text or ""):
        value = raw.strip()
        if not value:
            continue
        cut = value.find(": ")
        out.append({"label": value[:cut].strip(), "text": value[cut + 2:].strip()} if cut > 0 else {"label": "", "text": value})
    return out


def _how_the_author_answered(dialogue, reply_id) -> tuple:
    """(how, said) for the message this reply answers: "skip" when it is the skip answer, "button" when it equals a
    plain choice the previous reply offered (the page sends a button's label as it stands), otherwise "typed".
    Read from the Dialogue's own entries, so it needs nothing from the page."""
    from atrium.models import DialogueEntry, DialogueRole

    try:
        reply = DialogueEntry.objects.filter(pk=reply_id).first()
    except (ValueError, ValidationError):  # not an entry id: nothing to read the author's answer from
        return "", ""
    if reply is None:
        return "", ""
    person = (DialogueEntry.objects
              .filter(dialogue=dialogue, role=DialogueRole.USER, created_at__lt=reply.created_at)
              .order_by("-created_at").first())
    if person is None:
        return "", ""
    said = (person.content or "").strip()
    if said == SKIP_MESSAGE:
        return "skip", said
    earlier = (DialogueEntry.objects
               .filter(dialogue=dialogue, created_at__lt=person.created_at).exclude(role=DialogueRole.USER)
               .order_by("-created_at").first())
    offered = _CHOICES_LINE.search(earlier.content or "") if earlier else None
    labels = [p.strip() for p in offered.group(1).split("|")] if offered else []
    plain = [p for p in labels if p and not re.match(r"^(edit|reply|skip):", p, re.I)]
    return ("button" if said in plain else "typed"), said


def after_turn(dialogue, cwd, before, reply_id, reply_text: str = "") -> dict:
    """Record what the agent changed in this turn and what is staged in all: against the copy as it was before
    the turn, and against the base. Stored in the interview Relationship's metadata (the diff is computed here,
    where the folder is; the page only reads it). Only files under trial/ count: anything else the agent left in
    the folder is logged and ignored, and a deletion is logged (expected zero) and shown for the author to judge.
    Never raises: a turn is not failed because its change record could not be kept."""
    if before is None:
        return {}
    try:
        cwd = Path(cwd)
        now = _read_tree(cwd / "trial")
        turn = _changes(before, now)
        staged = _changes(_read_tree(_base_dir(cwd)), now)
        removed = [c["file"] for c in turn if c["status"] == "removed"]
        if removed:
            logger.warning("[course-interview] %s: the agent removed %s", cwd, ", ".join(removed))
        strays = sorted(p.name for p in cwd.iterdir() if p.name not in ("trial", "record.md"))
        if strays:
            logger.warning("[course-interview] %s: left outside trial/, ignored: %s", cwd, ", ".join(strays[:10]))
        course = course_for_dialogue(dialogue)
        rel = _relationship_for_course(course) if course else None
        if rel is not None:
            with transaction.atomic():
                locked = Relationship.objects.select_for_update().get(pk=rel.pk)
                meta = dict(locked.metadata or {})
                turns = [t for t in meta.get(TURNS_KEY, []) if t.get("entry") != str(reply_id)]
                if turn:
                    turns.append({"entry": str(reply_id), "changes": turn})
                meta[TURNS_KEY] = turns[-MAX_TURNS_KEPT:]
                meta[STAGED_KEY] = staged[:200]
                # P5: what the author did and what was settled, kept as data (append-only, not capped by the turn list).
                how, said = _how_the_author_answered(dialogue, reply_id)
                settled = _settled_lines(reply_text)
                if settled or turn or how == "skip":
                    decisions = [d for d in meta.get(DECISIONS_KEY, []) if d.get("entry") != str(reply_id)]
                    decisions.append({
                        "entry": str(reply_id), "at": timezone.now().isoformat(),
                        "by": str(getattr(dialogue.member, "user_id", "") or ""),
                        "how": how, "said": said[:300], "settled": settled, "files": [c["file"] for c in turn],
                    })
                    meta[DECISIONS_KEY] = decisions[-MAX_DECISIONS:]
                locked.metadata = meta
                locked.save(update_fields=["metadata", "updated_at"])
        logger.info("[course-interview] %s: turn changed %d file(s); %d staged in all", cwd, len(turn), len(staged))
        return {"turn": len(turn), "staged": len(staged)}
    except Exception:  # noqa: BLE001 - recording must never fail the turn
        logger.exception("[course-interview] could not record the changes of %s", cwd)
        return {}


def prepare_workdir(dialogue, cwd) -> dict:
    """Bring the Dialogue's working folder (`cwd`) up to date with the interview's folder and record, without
    undoing what the agent has staged. A no-op for any Dialogue that is not a Course interview. Raises
    InterviewError when the folder is not reachable.

    Each trial/ file's hash is kept as a base snapshot in the interview Relationship's metadata. A file in the
    copy that differs from its base (changed), a base file missing from the copy (removed) and a file with no
    base that is not in trial/ (added) are the agent's staged work: left alone. Everything else follows trial/:
    copied when trial/ changed, dropped when trial/ lost it, and the base follows. The first sync of an
    interview (no snapshot yet: a new one, or one made while the agent could only read) takes the copy as
    untouched and brings it fully in line. If the copy has vanished (a cleared temporary folder), it is rebuilt
    from trial/ and the staged work in it is lost; that is logged as a warning."""
    course = course_for_dialogue(dialogue)
    if course is None:
        return {}
    # The standing instruction is the code's, not the person's: keep the Dialogue's copy current so a
    # change to it reaches an interview that already exists (an agent session that is resumed keeps
    # the instruction it started with; a new one reads this).
    context = interview_context()
    if dialogue.session_context != context:
        dialogue.session_context = context
        dialogue.save(update_fields=["session_context", "updated_at"])
    root = _puddlejump_root()
    src_root = root / source_dir()
    record = root / RECORD_FILE
    if not src_root.is_dir():
        raise InterviewError(f"The interview folder is missing: {source_dir()}")

    cwd = Path(cwd)
    dst_root = cwd / "trial"
    rel = _relationship_for_course(course)
    snapshot = ((rel.metadata or {}).get(BASE_KEY)) if rel else None
    fresh = snapshot is None or not dst_root.is_dir()
    if snapshot and not dst_root.is_dir():
        logger.warning("[course-interview] workdir %s is gone: rebuilt from trial/, staged work in it is lost", cwd)
    base = {} if fresh else dict(snapshot)

    src_files = {}
    for p in sorted(src_root.rglob("*.md")):
        if p.is_symlink() or not p.is_file():
            continue
        src_files[p.relative_to(src_root).as_posix()] = p

    dst_root.mkdir(parents=True, exist_ok=True)
    staging = staging_enabled()
    if staging:
        _open_for_editing(cwd, dst_root)  # before anything is written: a folder not in the group stops the turn
    file_mode = 0o664 if staging else 0o644
    new_base: dict[str, str] = {}
    written = removed = staged = refused = 0

    for name, src in src_files.items():
        dst = dst_root / name
        if not _inside(dst_root, dst):
            refused += 1
            logger.warning("[course-interview] %s: a folder in the copy leads outside it; %s not synced", cwd, name)
            continue
        linked = dst.is_symlink()
        if linked:
            # A link is not work: take it away and put the file back from trial/.
            dst.unlink()
            logger.warning("[course-interview] %s: a link at %s was removed", cwd, name)
        src_hash = _digest(src)
        have = _file_digest(dst)
        was = base.get(name)
        if linked:
            is_staged = False
        elif was is None:
            # Not in the last snapshot: a new trial/ file. A different file already there is the agent's.
            is_staged = not fresh and have is not None and have != src_hash
        else:
            is_staged = have is None or have != was
        if is_staged:
            staged += 1
            new_base[name] = was if was is not None else src_hash
            continue
        if have != src_hash:
            try:
                _write_file(src, dst, file_mode)
            except PermissionError:
                # A folder the agent made, which core cannot write in: leave the file as the agent has it.
                staged += 1
                new_base[name] = was if was is not None else src_hash
                logger.warning("[course-interview] %s: could not write %s (a folder the agent made)", cwd, name)
                continue
            written += 1
        new_base[name] = src_hash

    # What lies in the copy but no longer in trial/.
    for path in sorted(dst_root.rglob("*")):
        if path.is_dir() and not path.is_symlink():
            continue
        name = path.relative_to(dst_root).as_posix()
        if name in src_files:
            continue
        if path.is_symlink():
            path.unlink()
            removed += 1
            logger.warning("[course-interview] %s: a link at %s was removed", cwd, name)
            continue
        was = base.get(name)
        if fresh or (was is not None and _file_digest(path) == was):
            try:
                path.unlink()  # trial/ dropped it and the agent had not touched it
                removed += 1
            except PermissionError:
                staged += 1  # in a folder the agent made, which core cannot write in
                logger.warning("[course-interview] %s: could not remove %s (a folder the agent made)", cwd, name)
                if was is not None:
                    new_base[name] = was
        else:
            staged += 1  # the agent's own file, or trial/ dropped one the agent had changed
            if was is not None:
                new_base[name] = was

    if staging:
        _open_for_editing(cwd, dst_root)  # new folders and files made by the sync above
    record_written = 0
    if record.is_file() and not record.is_symlink():
        target = cwd / "record.md"
        if _file_digest(target) != _digest(record):
            _write_file(record, target)
            record_written = 1

    if rel is not None and (rel.metadata or {}).get(BASE_KEY) != new_base:
        _update_metadata(rel, {BASE_KEY: new_base})
    if staging:
        _mirror_base_copies(cwd, new_base, src_files)

    files = len(src_files) + (1 if record.is_file() and not record.is_symlink() else 0)
    written += record_written
    # The record is the agent's instructions as well as its history (Opie's report, §2a): say which
    # version this turn read, so a later change in behaviour can be matched to a change in the record.
    record_digest = _digest(record)[:12] if record.is_file() and not record.is_symlink() else "none"
    logger.info(
        "[course-interview] workdir %s: %d files, %d written, %d removed, %d staged, record %s",
        cwd, files, written, removed, staged, record_digest,
    )
    return {"files": files, "written": written, "removed": removed, "staged": staged}
