# earthlab/provisioning.py
"""
Course provisioning from a markdown scaffold: parse, validate, plan (dry run).

Discovery build (handoff-2026-12-01-blue-course-scaffold-provisioning, Step 1).
This module creates nothing: it reads a scaffold file, resolves the sponsor Group
and steward, validates deterministically, and returns a plan with a
green / yellow / red state. Apply (Step 2) is a separate, confirmed step.

Scaffold format: puddlejump zz/course-scaffold-template.md (field names are proposed).

Sponsor note: the Shape allows a member (User) as sponsor, but this build has no
tooling for it. Only `group:<slug>` resolves; anything else is a red stop.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.utils.text import slugify

import jsonschema

from earthlab.binding import envelope_schema, load_binding, schema, shape
from groups.models import Group

GREEN, YELLOW, RED = "green", "yellow", "red"

# The vocabulary is read from the Contour Shapes and the envelope schema (earthlab/binding.py),
# not written here. What stays in Python is the mechanism (parse, validate, plan) and the
# cohort-level blocks that have no Shape yet: cohort, gathering and delivery wait for the
# education.cohort Shape.
_COURSE = shape("course")
_MODULE = shape("module")
_ENVELOPE = envelope_schema()

ENVELOPE_KEYS = set(_ENVELOPE["properties"])
ENVELOPE_REQ = tuple(_ENVELOPE["required"])          # shape, sponsor, steward, status
ENVELOPE_OPT = ("template",)
RUN_KEYS = ("delivery", "cohort", "gathering")        # cohort-level; no Shape yet
COURSE_FIELDS = set(_COURSE["field_definitions"])
COURSE_REQ = tuple(_COURSE["required_fields"])        # title
COURSE_READY = tuple(_COURSE["ready_fields"])
COURSE_KEYS = COURSE_FIELDS | ENVELOPE_KEYS | set(RUN_KEYS)
MODULE_FIELDS = set(_MODULE["field_definitions"]) - {"title"}   # the title is the heading
MODULE_REQ = tuple(k for k in _MODULE["required_fields"] if k != "title")
MODULE_READY = tuple(_MODULE["ready_fields"])
MODULE_KEYS = MODULE_FIELDS
COHORT_KEYS = {"capacity", "fee", "start"}
GATHERING_KEYS = {"week", "minutes", "mode", "scheduled_at"}
COURSE_SHAPE_NAMES = ("Course", _COURSE["id"])


def _pending(entity: str) -> dict[str, str]:
    """Shape fields with no column yet, with the reason the binding gives."""
    return load_binding()[entity]["pending"]

UNSET = "unset"


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {} or value == UNSET


@dataclass
class Finding:
    level: str  # green | yellow | red (a "green" finding is informational)
    where: str
    message: str
    field: str | None = None  # the Shape field the finding is about, when it is about one


@dataclass
class ModuleSpec:
    kind: str  # "Module" | "Lesson"
    title: str
    position: int
    fields: dict[str, Any]
    extras: dict[str, Any]
    # Set only by a lean bundle (earthlab/lean_bundle.py): the module's id as written in the
    # files, and its lessons (lean_bundle.LessonDraft). The YAML scaffold leaves both empty.
    ref: str | None = None
    lessons: list[Any] = field(default_factory=list)


@dataclass
class Scaffold:
    path: Path
    header: dict[str, Any]
    extras: dict[str, Any]
    description: str
    modules: list[ModuleSpec]
    parse_findings: list[Finding] = field(default_factory=list)


_FENCE = re.compile(r"```yaml\n(.*?)\n```", re.S)
_SECTION = re.compile(r"^## (Module|Lesson): (.+?)\s*$", re.M)
_DESCRIPTION = re.compile(r"^## Description\s*$", re.M)


def _load_yaml(block: str, where: str, findings: list[Finding]) -> dict[str, Any]:
    try:
        data = yaml.safe_load(block)
    except yaml.YAMLError as exc:
        findings.append(Finding(RED, where, f"YAML does not parse: {exc}"))
        return {}
    if not isinstance(data, dict):
        findings.append(Finding(RED, where, "YAML block is not a mapping"))
        return {}
    return data


def parse_scaffold(path: str | Path) -> Scaffold:
    path = Path(path)
    return parse_scaffold_text(path.read_text(encoding="utf-8"), path)


def parse_scaffold_text(text: str, path: str | Path) -> Scaffold:
    """Parse scaffold markdown already in memory. `path` only anchors relative pointers."""
    path = Path(path)
    findings: list[Finding] = []

    first = _FENCE.search(text)
    header = _load_yaml(first.group(1), "course header", findings) if first else {}
    if not first:
        findings.append(Finding(RED, "course header", "no ```yaml header block found"))

    extras = dict(header.get("extras") or {})
    for key in [k for k in header if k not in COURSE_KEYS]:
        extras[key] = header.pop(key)
        findings.append(Finding(YELLOW, "course header", f"unknown key '{key}' kept in extras"))

    description = ""
    dmatch = _DESCRIPTION.search(text)
    if dmatch:
        rest = text[dmatch.end():]
        nxt = _SECTION.search(rest)
        description = (rest[: nxt.start()] if nxt else rest).strip()

    modules: list[ModuleSpec] = []
    matches = list(_SECTION.finditer(text))
    for index, m in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body = text[m.end():end]
        fence = _FENCE.search(body)
        label = f"{m.group(1)}: {m.group(2)}"
        data = _load_yaml(fence.group(1), label, findings) if fence else {}
        if not fence:
            findings.append(Finding(RED, label, "no ```yaml block"))
        mextras: dict[str, Any] = {}
        for key in [k for k in data if k not in MODULE_KEYS]:
            mextras[key] = data.pop(key)
            findings.append(Finding(YELLOW, label, f"unknown key '{key}' kept in extras"))
        modules.append(ModuleSpec(m.group(1), m.group(2), index + 1, data, mextras))

    return Scaffold(path, header, extras, description, modules, findings)


def scaffold_from_bundle(files: dict[str, str], *, sponsor_slug: str, label: str = "bundle") -> Scaffold:
    """A Scaffold from a lean bundle ({filename: text}: one course file, module files, lesson
    files; see earthlab/lean_bundle.py). The envelope the YAML scaffold spells out is supplied
    by where the import happens: the sponsor is the group, the steward is the submitter, the
    status is draft. Everything the files leave out then shows up in build_plan as the same
    yellow findings the YAML scaffold gets, which is the list of questions for the interview."""
    from earthlab import lean_bundle

    bundle = lean_bundle.parse_bundle(
        files,
        course_keys=(COURSE_KEYS - {"shape", "sponsor", "steward", "status", "title", "description"}),
        module_keys=MODULE_FIELDS,
    )
    findings = [Finding(level, where, message) for level, where, message in bundle.findings]
    course = bundle.course
    if course is None:
        return Scaffold(Path(label), {}, {}, "", [], findings)

    header: dict[str, Any] = {
        "shape": "Course", "sponsor": f"group:{sponsor_slug}", "steward": "submitter",
        "status": "draft", "title": course.title, **course.fields,
    }
    modules = [
        ModuleSpec("Module", m.title, m.position, dict(m.fields), {}, ref=m.ref, lessons=list(m.lessons))
        for m in course.modules
    ]
    return Scaffold(Path(label), header, {}, course.description, modules, findings)


def _heading_anchors(doc: Path) -> set[str]:
    """GitHub-style anchors for every heading in a markdown file."""
    anchors = set()
    for line in doc.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^#{1,6}\s+(.*?)\s*$", line)
        if m:
            slug = re.sub(r"[^\w\- ]", "", m.group(1).lower()).replace(" ", "-")
            anchors.add(slug)
    return anchors


def _check_pointer(pointer: str, base: Path) -> Finding | None:
    file_part, _, anchor = str(pointer).partition("#")
    target = (base / file_part).resolve()
    if not target.is_file():
        return Finding(YELLOW, "content pointer", f"{pointer}: file not found next to the scaffold")
    if anchor and anchor not in _heading_anchors(target):
        return Finding(YELLOW, "content pointer", f"{pointer}: no heading with that anchor")
    return None


_SPAN_TEXT = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(hour|day|week|month)s?\s*$", re.I)


def _span(value: Any) -> dict[str, Any] | None:
    """A span as {amount, unit}. The scaffold may write it as text ('1 week'); both mean the same."""
    if isinstance(value, dict):
        return value
    match = _SPAN_TEXT.match(value) if isinstance(value, str) else None
    if not match:
        return None
    amount = float(match.group(1))
    return {"amount": int(amount) if amount.is_integer() else amount, "unit": match.group(2).lower()}


def _record(fields: dict[str, Any], allowed: set[str]) -> dict[str, Any]:
    """The domain fields of a block as the Shape's schema sees them: known keys, empty values left out."""
    record = {k: v for k, v in fields.items() if k in allowed and not _empty(v)}
    if "span" in record:
        record["span"] = _span(record["span"]) or record["span"]
    return record


def _course_record(scaffold: "Scaffold") -> dict[str, Any]:
    record = _record(scaffold.header, COURSE_FIELDS)
    if scaffold.description:
        record["description"] = scaffold.description
    return record


def _module_record(spec: "ModuleSpec") -> dict[str, Any]:
    record = _record(spec.fields, MODULE_FIELDS)
    record["title"] = spec.title
    return record


def _shape_findings(entity: str, where: str, record: dict[str, Any], allowed: set[str]) -> list[Finding]:
    """Red findings for values the Shape's schema rejects (a wrong enum, a bad span, a wrong type).
    Missing required fields are reported by the caller, so 'required' errors are skipped here."""
    out = []
    for err in jsonschema.Draft7Validator(schema(entity)).iter_errors(record):
        if err.validator == "required":
            continue
        field_name = ".".join(str(p) for p in err.path) or "(record)"
        out.append(Finding(RED, where, f"'{field_name}' does not match the {entity} Shape: {err.message}"))
    return out


@dataclass
class Plan:
    state: str
    scaffold: Scaffold
    findings: list[Finding]
    creates: list[str]
    exists: list[str]
    unset: list[str]
    not_happening: list[str]
    group: Group | None = None
    steward: Any = None


def build_plan(scaffold: Scaffold, *, submitter_username: str | None = None,
               record_exists_ok: bool = False, check_pointers: bool = True) -> Plan:
    h = scaffold.header
    findings = list(scaffold.parse_findings)
    ignored = set(h.get("ignored") or [])
    creates: list[str] = []
    exists: list[str] = []
    unset: list[str] = []

    for key in ENVELOPE_REQ + COURSE_REQ:
        if _empty(h.get(key)):
            findings.append(Finding(RED, "course", f"required field '{key}' is empty"))
    if h.get("shape") not in (None, *COURSE_SHAPE_NAMES):
        findings.append(Finding(RED, "course", f"shape '{h.get('shape')}' is not '{COURSE_SHAPE_NAMES[0]}'"))
    if h.get("status") not in (None, "draft"):
        findings.append(Finding(RED, "course", "status must be 'draft' from this script"))
    findings.extend(_shape_findings("course", "course", _course_record(scaffold), COURSE_FIELDS))

    # Sponsor: Group by slug.
    group = None
    sponsor = str(h.get("sponsor") or "")
    if sponsor.startswith("group:"):
        slug = sponsor.split(":", 1)[1]
        group = Group.objects.filter(slug=slug, deleted_at__isnull=True).first() if hasattr(
            Group, "deleted_at") else Group.objects.filter(slug=slug).first()
        if not group:
            findings.append(Finding(RED, "sponsor", f"no Group with slug '{slug}'"))
    elif sponsor:
        findings.append(Finding(RED, "sponsor", f"'{sponsor}' unsupported: only group:<slug> has tooling"))

    # Steward: the submitter.
    steward = None
    if h.get("steward") == "submitter":
        if not submitter_username:
            findings.append(Finding(RED, "steward", "steward is 'submitter' but no submitter was given (--as)"))
        else:
            steward = get_user_model().objects.filter(username=submitter_username).first()
            if not steward:
                findings.append(Finding(RED, "steward", f"no user '{submitter_username}'"))
    elif h.get("steward"):
        findings.append(Finding(RED, "steward", "only 'submitter' is supported"))

    # Ready fields and cohort-level blocks: yellow unless ticked ignored. A ready field the record
    # has no column for yet cannot be filled, so it is reported once as information, not as work.
    pending = _pending("course")
    for key in ENVELOPE_OPT + RUN_KEYS + COURSE_READY:
        value = scaffold.description if key == "description" else h.get(key)
        if key in pending:
            if _empty(value):
                findings.append(Finding(GREEN, "course", f"'{key}' has no place in the record yet ({pending[key]}); not checked"))
            continue
        if _empty(value) and key not in ignored:
            findings.append(Finding(YELLOW, "course", f"optional '{key}' is empty and not in ignored", key))
    for key in pending:
        if key in COURSE_FIELDS and not _empty(h.get(key)):
            findings.append(Finding(YELLOW, "course", f"'{key}' has no column yet; kept in the scaffold, not applied"))
    if h.get("delivery"):
        findings.append(Finding(YELLOW, "delivery",
                                f"'{h.get('delivery')}' is how a cohort goes; the cohort has no Shape yet, so it is kept, not applied"))

    # Existing course?
    title = h.get("title") or ""
    slug = slugify(title)
    course_exists = False
    if group and title:
        from earthlab.models import Course
        gct = ContentType.objects.get_for_model(Group)
        found = Course.objects.filter(sponsor_content_type=gct, sponsor_object_id=group.id, slug=slug,
                                     deleted_at__isnull=True).first()
        course_exists = found is not None
        if found and record_exists_ok:
            exists.append(f"Course '{title}' (slug {slug}, id {found.id}): this is the record being previewed")
        elif found:
            exists.append(f"Course '{title}' (slug {slug}, id {found.id}) already exists: apply would stop")
            findings.append(Finding(YELLOW, "course", "a course with this slug already exists for the sponsor"))
        else:
            creates.append(f"Course '{title}' (slug {slug}), draft, sponsor group:{group.slug}")

    # Scaffold cohort: block -> earthlab.Cohort.
    cohort = h.get("cohort") or {}
    for key in [k for k in cohort if k not in COHORT_KEYS]:
        scaffold.extras.setdefault("cohort", {})[key] = cohort[key]
        findings.append(Finding(YELLOW, "cohort", f"unknown key '{key}' kept in extras"))
    if cohort:
        creates.append(f"Cohort: max_enrollment={cohort.get('capacity')}, upcoming, dates unset (not applied yet: the cohort has no Shape yet)")
        if cohort.get("fee"):
            findings.append(Finding(RED, "cohort", "fee > 0: no payment tooling; refuse"))
        else:
            findings.append(Finding(GREEN, "cohort", "fee 0: Cohort has no fee field; recorded only as free"))
        if _empty(cohort.get("start")):
            unset.append("Cohort.start_date")

    # Gathering: no EarthLab event model.
    gathering = h.get("gathering") or {}
    for key in [k for k in gathering if k not in GATHERING_KEYS]:
        scaffold.extras.setdefault("gathering", {})[key] = gathering[key]
        findings.append(Finding(YELLOW, "gathering", f"unknown key '{key}' kept in extras"))
    if gathering:
        findings.append(Finding(YELLOW, "gathering", "EarthLab has no event/gathering model: nothing to create; kept in extras"))
        if _empty(gathering.get("scheduled_at")):
            unset.append("gathering.scheduled_at")

    # Modules and lessons.
    base = scaffold.path.parent
    if not scaffold.modules:
        findings.append(Finding(YELLOW, "modules", "no ## Module / ## Lesson sections"))
    seen_titles: set[str] = set()
    for spec in scaffold.modules:
        where = f"{spec.kind}: {spec.title}"
        if spec.title in seen_titles:
            findings.append(Finding(RED, where, "duplicate title in this scaffold"))
        seen_titles.add(spec.title)
        if spec.kind == "Module":
            for key in MODULE_REQ:
                if _empty(spec.fields.get(key)):
                    findings.append(Finding(RED, where, f"required field '{key}' is empty"))
            mpending = _pending("module")
            for key in MODULE_READY:
                if key in mpending:
                    continue
                if _empty(spec.fields.get(key)) and key not in ignored:
                    findings.append(Finding(YELLOW, where, f"optional '{key}' is empty and not in ignored", key))
            for key in mpending:
                if key in MODULE_FIELDS and not _empty(spec.fields.get(key)):
                    findings.append(Finding(YELLOW, where, f"'{key}' has no column yet; kept in the scaffold, not applied"))
            findings.extend(_shape_findings("module", where, _module_record(spec), MODULE_FIELDS | {"title"}))
            pointer = spec.fields.get("content")
            if pointer and check_pointers:
                bad = _check_pointer(pointer, base)
                if bad:
                    findings.append(Finding(bad.level, where, bad.message))
        creates.append(f"{spec.kind} #{spec.position}: {spec.title}")
        for lesson in spec.lessons:
            creates.append(f"  Lesson {spec.position}.{lesson.position}: {lesson.title} (slug {lesson.ref}), body -> Lesson.body and TipTap")
            if group and not course_exists:
                from earthlab.models import Lesson
                # A lesson left behind by a deleted course does not count: apply sets it aside.
                taken = Lesson.objects.filter(
                    sponsor_content_type=ContentType.objects.get_for_model(Group),
                    sponsor_object_id=group.id, slug=lesson.ref, deleted_at__isnull=True,
                    module__course__deleted_at__isnull=True).first()
                if taken:
                    findings.append(Finding(RED, f"Lesson: {lesson.title}",
                                            f"a lesson with slug '{lesson.ref}' already exists for this sponsor (in another course)"))
    if scaffold.description:
        creates.append("Course description (prose) -> Course.body")

    for key, value in scaffold.extras.items():
        findings.append(Finding(YELLOW, "extras", f"'{key}' present ({value!r}); kept, not applied"))

    levels = {f.level for f in findings}
    state = RED if RED in levels else YELLOW if YELLOW in levels else GREEN
    not_happening = [
        "publish anything (status stays draft)",
        "enroll or invite anyone",
        "create an external meeting (Zoom) or schedule the gathering",
        "payment or fee handling",
        "any write (this is a dry run)",
    ]
    return Plan(state, scaffold, findings, creates, exists, unset, not_happening, group, steward)


def render_plan(plan: Plan) -> str:
    icon = {GREEN: "GREEN", YELLOW: "YELLOW", RED: "RED"}
    out = [f"Scaffold: {plan.scaffold.path.name}", f"State: {icon[plan.state]}", ""]
    for title, items in (
        ("Would create", plan.creates),
        ("Already exists", plan.exists),
        ("Stays unset", plan.unset),
        ("Will not happen", plan.not_happening),
    ):
        out.append(f"{title}:")
        out.extend(f"  - {i}" for i in items) if items else out.append("  (none)")
        out.append("")
    out.append("Findings:")
    for f in sorted(plan.findings, key=lambda f: [RED, YELLOW, GREEN].index(f.level)):
        out.append(f"  [{f.level:6}] {f.where}: {f.message}")
    return "\n".join(out)



# ---- Blank-page surface (Slice 1): the record as scaffold markdown, and the plan as JSON ----

def _export_value(spec: dict[str, Any], obj: Any, entity: str, field_name: str) -> Any:
    """One bound field's value, out of the model and into the Shape's terms (binding transform)."""
    value = getattr(obj, spec["model"])
    value = getattr(value, "value", value)       # a Django choice enum is written as its plain value
    transform = spec.get("transform")
    if value is None:
        return None
    if transform == "hours_to_minutes":          # stored as minutes; the Shape speaks hours
        hours = value / 60
        return int(hours) if float(hours).is_integer() else round(hours, 2)
    if field_name == "id":
        return str(value)
    if field_name == "effort_hours":
        hours = float(value)
        return int(hours) if hours.is_integer() else hours
    return value


def course_to_scaffold_text(course, group: Group, ignored: list[str] | None = None) -> str:
    """Render a Course record as scaffold markdown. Which fields appear, and under which key,
    comes from the binding; empty fields are left out so readiness sees them as missing."""
    ignorable = set(ENVELOPE_OPT) | set(RUN_KEYS) | set(COURSE_READY) | set(MODULE_READY) | {"description"}
    header: dict[str, Any] = {
        "shape": "Course",
        "template": None,
        "title": course.title,
        "sponsor": f"group:{group.slug}",
        "steward": "submitter",
        "status": getattr(course.status, "value", course.status),
        "ignored": [k for k in (ignored or []) if k in ignorable],
    }
    for name, spec in load_binding()["course"]["bound"].items():
        if name in ("title", "description"):
            continue
        value = _export_value(spec, course, "course", name)
        if not _empty(value):
            header[spec["scaffold"]] = value
    header["extras"] = {}
    block = yaml.safe_dump(header, sort_keys=False, allow_unicode=True).rstrip()
    text = f"```yaml\n{block}\n```\n"
    description = (course.body or "").strip()
    if description:
        text += f"\n## Description\n\n{description}\n"
    for module in course.modules.filter(deleted_at__isnull=True).order_by("order_index", "created_at"):
        text += module_to_scaffold_text(module)
    return text


def module_to_scaffold_text(module) -> str:
    """Render one earthlab.Module as a `## Module:` block, from the binding. Empty fields are omitted."""
    data: dict[str, Any] = {}
    for name, spec in load_binding()["module"]["bound"].items():
        if name == "title":
            continue
        value = _export_value(spec, module, "module", name)
        if not _empty(value):
            data[spec["scaffold"]] = value
    block = yaml.safe_dump(data, sort_keys=False, allow_unicode=True).rstrip() if data else "{}"
    return f"\n## Module: {module.title}\n\n```yaml\n{block}\n```\n"


# ---- Apply: write the records a confirmed plan describes ----

class ApplyRefused(Exception):
    """The plan cannot be applied (red, or the course already exists). Nothing was written."""


def _span_text(value: Any) -> str | None:
    """The module column keeps a span as text ('1 week'); the Shape speaks {amount, unit}."""
    span = _span(value)
    if not span:
        return str(value) if value else None
    amount = span["amount"]
    return f"{amount:g} {span['unit']}{'' if amount == 1 else 's'}"


def apply_plan(plan: Plan, *, user) -> dict[str, Any]:
    """Create the draft Course, its Modules and (from a lean bundle) their Lessons from a confirmed
    plan, in one transaction.

    Refuses a red plan and a course that already exists (delete the old one first to reimport).
    A module's `id`, when it is a free UUID, becomes the module's id, so identity survives a
    delete-and-reimport; a lean bundle's readable module id gives a UUID derived from it. Lessons
    are created published (as import_module_lessons does): the draft Course is what keeps learners
    out, and the steward preview shows published lessons only. Not applied, and reported:
    cohort/gathering/delivery (cohort-level, no Shape yet), fields with no column yet, extras."""
    import uuid
    from decimal import Decimal, InvalidOperation

    from django.db import transaction
    from django.utils import timezone

    from earthlab.choices import LessonStatus
    from earthlab.models import Course, Lesson, Module
    from writing.importers.markdown_to_tiptap import markdown_to_tiptap

    if plan.state == RED:
        raise ApplyRefused("The plan is red; nothing was written.")
    if any("already exists" in e for e in plan.exists):
        raise ApplyRefused("A course with this slug already exists for the sponsor; delete it first to reimport.")
    if plan.group is None or plan.steward is None:
        raise ApplyRefused("The sponsor group or steward did not resolve; nothing was written.")

    binding = load_binding()
    header = plan.scaffold.header
    fields: dict[str, Any] = {"title": header["title"], "body": plan.scaffold.description or ""}
    for name, spec in binding["course"]["bound"].items():
        if name in ("title", "description"):
            continue
        value = header.get(spec["scaffold"])
        if _empty(value):
            continue
        if spec.get("transform") == "hours_to_minutes":
            value = int(round(float(value) * 60))
        fields[spec["model"]] = value
    skipped = [f"{m.kind}: {m.title}" for m in plan.scaffold.modules if m.kind != "Module"]

    with transaction.atomic():
        course = Course(**fields, status="draft", author=plan.steward, submitted_by=plan.steward,
                        ignored=list(header.get("ignored") or []))
        course.set_sponsor(plan.group)
        course.save()
        made = 0
        lessons_made = 0
        for spec in plan.scaffold.modules:
            if spec.kind != "Module":
                continue
            data: dict[str, Any] = {"course": course, "title": spec.title, "order_index": spec.position}
            for name, mspec in binding["module"]["bound"].items():
                if name in ("title", "id"):
                    continue
                value = spec.fields.get(mspec["scaffold"])
                if _empty(value):
                    continue
                if name == "span":
                    value = _span_text(value)
                elif name == "effort_hours":
                    try:
                        value = Decimal(str(value))
                    except InvalidOperation:
                        continue
                data[mspec["model"]] = value
            try:
                wanted = uuid.UUID(str(spec.fields.get("id")))
            except (ValueError, TypeError):
                wanted = None
            if wanted is None and spec.ref:
                # A lean bundle names a module by a readable id; derive a stable UUID from it, so
                # the same files imported again (after a delete) give the module the same id.
                wanted = uuid.uuid5(uuid.NAMESPACE_URL, f"mixtape:{plan.group.slug}/{slugify(header['title'])}/{spec.ref}")
            if wanted and not Module.objects.filter(pk=wanted).exists():
                data["id"] = wanted
            module = Module(**data)
            module.sync_span_parts()
            module.save()
            made += 1
            for lesson_spec in spec.lessons:
                # A deleted course leaves its lessons behind, and a slug is unique per sponsor:
                # set those aside (renamed, soft-deleted) so the same files can be imported again.
                for old in Lesson.objects.filter(sponsor_content_type=course.sponsor_content_type,
                                                 sponsor_object_id=course.sponsor_object_id, slug=lesson_spec.ref):
                    Lesson.objects.filter(pk=old.pk).update(
                        slug=f"{lesson_spec.ref[:40]}-{str(old.pk)[:8]}", slug_is_custom=True,
                        deleted_at=old.deleted_at or timezone.now())
                doc, _warnings = markdown_to_tiptap(lesson_spec.markdown)
                lesson = Lesson(
                    title=lesson_spec.title, slug=lesson_spec.ref, slug_is_custom=True,
                    body=lesson_spec.markdown, tiptap_json=doc, status=LessonStatus.PUBLISHED,
                    module=module, module_order=lesson_spec.position,
                    author=plan.steward, submitted_by=plan.steward)
                lesson.set_sponsor(plan.group)
                lesson.save()
                lessons_made += 1
    return {"course": course, "modules": made, "lessons": lessons_made, "skipped": skipped}


def plan_to_dict(plan: Plan) -> dict[str, Any]:
    order = [RED, YELLOW, GREEN]
    return {
        "state": plan.state,
        "creates": plan.creates,
        "exists": plan.exists,
        "unset": plan.unset,
        "not_happening": plan.not_happening,
        "findings": [
            {"level": f.level, "where": f.where, "message": f.message, "field": f.field}
            for f in sorted(plan.findings, key=lambda f: order.index(f.level))
        ],
    }
