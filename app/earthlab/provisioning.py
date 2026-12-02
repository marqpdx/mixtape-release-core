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

from groups.models import Group

GREEN, YELLOW, RED = "green", "yellow", "red"

COURSE_KEYS = {
    "shape", "template", "title", "sponsor", "steward", "delivery", "span_weeks",
    "status", "ignored", "cohort", "gathering", "extras",
}
COURSE_REQ = ("shape", "title", "sponsor", "steward", "status")
COURSE_OPT = ("template", "delivery", "span_weeks", "cohort", "gathering")
COHORT_KEYS = {"capacity", "fee", "start"}
GATHERING_KEYS = {"week", "minutes", "mode", "scheduled_at"}
MODULE_KEYS = {"summary", "audience", "expectations", "span", "effort_hours", "content"}
MODULE_REQ = ("summary", "expectations", "span", "effort_hours")
MODULE_OPT = ("audience", "content")

# scaffold delivery word -> earthlab.choices.DeliveryType value.
# Only the unambiguous mapping is made; others are reported, never guessed.
DELIVERY_MAP = {"self-guided": "self_paced"}

UNSET = "unset"


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {} or value == UNSET


@dataclass
class Finding:
    level: str  # green | yellow | red (a "green" finding is informational)
    where: str
    message: str


@dataclass
class ModuleSpec:
    kind: str  # "Module" | "Lesson"
    title: str
    position: int
    fields: dict[str, Any]
    extras: dict[str, Any]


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
               record_exists_ok: bool = False) -> Plan:
    h = scaffold.header
    findings = list(scaffold.parse_findings)
    ignored = set(h.get("ignored") or [])
    creates: list[str] = []
    exists: list[str] = []
    unset: list[str] = []

    for key in COURSE_REQ:
        if _empty(h.get(key)):
            findings.append(Finding(RED, "course", f"required field '{key}' is empty"))
    if h.get("shape") not in (None, "Course"):
        findings.append(Finding(RED, "course", f"shape '{h.get('shape')}' is not 'Course'"))
    if h.get("status") not in (None, "draft"):
        findings.append(Finding(RED, "course", "status must be 'draft' from this script"))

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

    # Optional fields: yellow unless ticked ignored.
    for key in COURSE_OPT:
        if _empty(h.get(key)) and key not in ignored:
            findings.append(Finding(YELLOW, "course", f"optional '{key}' is empty and not in ignored"))
    if not scaffold.description and "description" not in ignored:
        findings.append(Finding(YELLOW, "course", "optional 'description' is empty and not in ignored"))
    delivery = h.get("delivery")
    if delivery and delivery not in DELIVERY_MAP:
        findings.append(Finding(YELLOW, "delivery", f"'{delivery}' has no unambiguous DeliveryType; left to default"))

    # Existing course?
    title = h.get("title") or ""
    slug = slugify(title)
    if group and title:
        from earthlab.models import Course
        gct = ContentType.objects.get_for_model(Group)
        found = Course.objects.filter(sponsor_content_type=gct, sponsor_object_id=group.id, slug=slug).first()
        if found and record_exists_ok:
            exists.append(f"Course '{title}' (slug {slug}, id {found.id}): this is the record being previewed")
        elif found:
            exists.append(f"Course '{title}' (slug {slug}, id {found.id}) already exists: apply would stop")
            findings.append(Finding(YELLOW, "course", "a course with this slug already exists for the sponsor"))
        else:
            creates.append(f"Course '{title}' (slug {slug}), draft, sponsor group:{group.slug}")

    # Cohort -> CourseRun.
    cohort = h.get("cohort") or {}
    for key in [k for k in cohort if k not in COHORT_KEYS]:
        scaffold.extras.setdefault("cohort", {})[key] = cohort[key]
        findings.append(Finding(YELLOW, "cohort", f"unknown key '{key}' kept in extras"))
    if cohort:
        creates.append(f"CourseRun: max_enrollment={cohort.get('capacity')}, upcoming, dates unset")
        if cohort.get("fee"):
            findings.append(Finding(RED, "cohort", "fee > 0: no payment tooling; refuse"))
        else:
            findings.append(Finding(GREEN, "cohort", "fee 0: CourseRun has no fee field; recorded only as free"))
        if _empty(cohort.get("start")):
            unset.append("CourseRun.start_date")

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
            for key in MODULE_OPT:
                if _empty(spec.fields.get(key)) and key not in ignored:
                    findings.append(Finding(YELLOW, where, f"optional '{key}' is empty and not in ignored"))
            pointer = spec.fields.get("content")
            if pointer:
                bad = _check_pointer(pointer, base)
                if bad:
                    findings.append(Finding(bad.level, where, bad.message))
        creates.append(f"{spec.kind} #{spec.position}: {spec.title}")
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

_DELIVERY_WORD = {v: k for k, v in DELIVERY_MAP.items()}


def course_to_scaffold_text(course, group: Group, ignored: list[str] | None = None) -> str:
    """Render a Course record as scaffold markdown (course level only; modules arrive in Slice 2)."""
    header = {
        "shape": "Course",
        "template": None,
        "title": course.title,
        "sponsor": f"group:{group.slug}",
        "steward": "submitter",
        "delivery": _DELIVERY_WORD.get(course.delivery_type, course.delivery_type) or None,
        "status": course.status,
        "ignored": [k for k in (ignored or []) if k in COURSE_OPT or k == "description"],
        "extras": {},
    }
    block = yaml.safe_dump(header, sort_keys=False, allow_unicode=True).rstrip()
    text = f"```yaml\n{block}\n```\n"
    description = (course.body or course.summary or "").strip()
    if description:
        text += f"\n## Description\n\n{description}\n"
    for module in course.modules.filter(deleted_at__isnull=True).order_by("order_index", "created_at"):
        text += module_to_scaffold_text(module)
    return text


def module_to_scaffold_text(module) -> str:
    """Render one earthlab.Module as a `## Module:` block. Empty fields are omitted, so readiness sees them as missing."""
    data: dict[str, Any] = {}
    for key in ("summary", "audience", "expectations", "span"):
        value = getattr(module, key)
        if not _empty(value):
            data[key] = value
    if module.effort_hours is not None:
        hours = float(module.effort_hours)
        data["effort_hours"] = int(hours) if hours.is_integer() else hours
    if module.content_pointer:
        data["content"] = module.content_pointer
    block = yaml.safe_dump(data, sort_keys=False, allow_unicode=True).rstrip() if data else "{}"
    return f"\n## Module: {module.title}\n\n```yaml\n{block}\n```\n"


def plan_to_dict(plan: Plan) -> dict[str, Any]:
    order = [RED, YELLOW, GREEN]
    return {
        "state": plan.state,
        "creates": plan.creates,
        "exists": plan.exists,
        "unset": plan.unset,
        "not_happening": plan.not_happening,
        "findings": [
            {"level": f.level, "where": f.where, "message": f.message}
            for f in sorted(plan.findings, key=lambda f: order.index(f.level))
        ],
    }
