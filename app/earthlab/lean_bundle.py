# earthlab/lean_bundle.py
"""
Read a lean course bundle: one Course file, Module files and Lesson files, as plain markdown.

Pure Python (no Django): it turns {filename: text} into a tree of drafts plus findings, and
earthlab.provisioning.scaffold_from_bundle hands that tree to the same plan/apply machinery the
YAML scaffold uses. Puddlejump's trial files (courses/.../trial/) are the first examples.

The shape, kept deliberately lean so a person can write it by hand:

  course-<id>.md   # Title, then sections named Description, Audience, Learning Objectives,
                   # and Modules (a list: "1. `module-id` - Title"). A "Course Overview"
                   # heading above them is a container and is ignored.
  module-<id>.md   # # Title, then Description, Audience, Learning Objectives (or Outcome), and
                   # Lessons (a list: "1. `lesson-id` - Title").
  lesson-<id>.md   # # Title, then the learner-facing body in markdown.

Rules of the reader:
  * A file's kind comes from its name prefix (course-, module-, lesson-); failing that, from its
    front matter `kind:`; failing that, from its sections (Modules -> course, Lessons -> module).
  * A file's id is its front matter `id:`; failing that, its name without prefix and extension.
    Parents reference children by id, in backticks. A list item with no backticked id is a piece
    that is named but not yet drafted: reported, not imported.
  * Sections are found by name at any heading depth, case-insensitively. Prose wins over front
    matter when both give the same field and differ (reported). Front matter carries what the
    interview fills in (summary, span, effort_hours, ...), so only keys the caller names are read.
  * Puddlejump Headnotes (`> **Headnote ...`) are never content.
  * A section the reader does not know is reported, never silently dropped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

GREEN, YELLOW, RED = "green", "yellow", "red"

_FRONT = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.S)
_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_HEADNOTE = re.compile(r"(?m)^> \*\*Headnote.*(?:\n>.*)*\n?")
_REF = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+`([^`]+)`\s*(?:[—–:-]+\s*(.*\S))?\s*$")
_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*\S)\s*$")
_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_KINDS = ("course", "module", "lesson")

_DESCRIPTION = ("description",)
_AUDIENCE = ("audience",)
_OBJECTIVES = ("learning objectives", "learning objective", "objectives", "outcome", "outcomes")


@dataclass
class LessonDraft:
    ref: str
    title: str
    markdown: str
    position: int
    file: str


@dataclass
class ModuleDraft:
    ref: str
    title: str
    fields: dict[str, Any]
    lessons: list[LessonDraft]
    position: int
    file: str


@dataclass
class CourseDraft:
    title: str
    fields: dict[str, Any]
    description: str
    modules: list[ModuleDraft]
    undrafted: list[str]
    file: str


@dataclass
class Bundle:
    course: CourseDraft | None
    findings: list[tuple[str, str, str]] = field(default_factory=list)


@dataclass
class _Piece:
    kind: str
    file: str
    ref: str
    title: str
    meta: dict[str, Any]
    intro: str
    sections: dict[str, str]
    body: str            # everything after the title heading, Headnotes removed


# ---- text helpers ------------------------------------------------------------------------

def split_front_matter(text: str) -> tuple[dict[str, Any], str, str | None]:
    """(meta, body, error). A front matter block that does not parse is an error, not a crash."""
    m = _FRONT.match(text)
    if not m:
        return {}, text, None
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError as exc:
        return {}, text[m.end():], f"front matter does not parse: {exc}"
    if not isinstance(meta, dict):
        return {}, text[m.end():], "front matter is not a mapping"
    return meta, text[m.end():], None


def _split_title(body: str) -> tuple[str, list[str]]:
    """The first `# ` heading and the lines after it. No heading: ('', all lines)."""
    lines = body.split("\n")
    for i, line in enumerate(lines):
        m = _HEADING.match(line)
        if m and len(m.group(1)) == 1:
            return m.group(2).strip(), lines[i + 1:]
        if line.strip():
            break
    return "", lines


def _sections(lines: list[str]) -> tuple[str, dict[str, str], list[str]]:
    """(intro, {name: text}, order). A section runs to the next heading of any depth."""
    intro: list[str] = []
    out: dict[str, list[str]] = {}
    order: list[str] = []
    current: list[str] | None = None
    for line in lines:
        m = _HEADING.match(line)
        if m and len(m.group(1)) >= 2:
            name = re.sub(r"\s+", " ", m.group(2).strip().lower().rstrip(":"))
            current = out.setdefault(name, [])
            if name not in order:
                order.append(name)
            continue
        (current if current is not None else intro).append(line)
    return ("\n".join(intro).strip(), {k: "\n".join(v).strip() for k, v in out.items()}, order)


def _items(text: str) -> list[str]:
    return [m.group(1) for m in (_ITEM.match(line) for line in text.split("\n")) if m]


def _paragraphs(text: str) -> list[str]:
    return [re.sub(r"\s*\n\s*", " ", p.strip()) for p in re.split(r"\n\s*\n", text) if p.strip()]


def _list_or_paragraphs(text: str) -> list[str]:
    return _items(text) or _paragraphs(text)


def _first(sections: dict[str, str], names: tuple[str, ...]) -> tuple[str | None, str | None]:
    for n in names:
        if n in sections:
            return n, sections[n]
    return None, None


def _refs(text: str) -> tuple[list[tuple[str, str]], list[str]]:
    """([(id, title hint)], [titles with no id]) from a list section."""
    refs, undrafted = [], []
    for line in text.split("\n"):
        m = _REF.match(line)
        if m:
            refs.append((m.group(1).strip(), (m.group(2) or "").strip()))
            continue
        item = _ITEM.match(line)
        if item:
            undrafted.append(item.group(1).strip())
    return refs, undrafted


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, list) or isinstance(b, list):
        return [str(x).strip() for x in (a or [])] == [str(x).strip() for x in (b or [])]
    return str(a).strip() == str(b).strip()


# ---- one file -----------------------------------------------------------------------------

def _kind_of(name: str, meta: dict[str, Any], sections: dict[str, str]) -> str:
    base = Path(name).name.lower()
    for k in _KINDS:
        if base.startswith(k + "-"):
            return k
    if str(meta.get("kind", "")).lower() in _KINDS:
        return str(meta["kind"]).lower()
    if "modules" in sections:
        return "course"
    if "lessons" in sections:
        return "module"
    return "lesson"


def _read_piece(name: str, text: str, findings: list[tuple[str, str, str]]) -> _Piece:
    meta, body, error = split_front_matter(text)
    if error:
        findings.append((RED, name, error))
    body = _HEADNOTE.sub("", body)
    heading, rest = _split_title(body)
    intro, sections, _ = _sections(rest)
    kind = _kind_of(name, meta, sections)

    base = Path(name).stem
    ref = str(meta.get("id") or "").strip()
    if not ref:
        ref = re.sub(rf"^{kind}-", "", base.lower())
        findings.append((YELLOW, name, f"no `id:` in the front matter; using '{ref}' from the file name"))
    if not _ID.match(ref):
        findings.append((RED, name, f"id '{ref}' must be lowercase letters, digits and hyphens"))

    fm_title = str(meta.get("title") or "").strip()
    title = heading or fm_title
    if heading and fm_title and heading != fm_title:
        findings.append((YELLOW, name, f"front matter title differs from the heading; using the heading, '{heading}'"))
    if not title:
        title = ref
        findings.append((YELLOW, name, "no title (heading or front matter); using the id"))
    return _Piece(kind, name, ref, title, meta, intro, sections, "\n".join(rest).strip())


# ---- the bundle ---------------------------------------------------------------------------

def parse_bundle(files: dict[str, str], *, course_keys: set[str] | frozenset[str] = frozenset(),
                 module_keys: set[str] | frozenset[str] = frozenset()) -> Bundle:
    """Read {filename: text} into a Course > Modules > Lessons tree, with findings.

    course_keys / module_keys name the front matter keys to carry through (the Shape's fields);
    every other key (Puddlejump's class, library, derived_from, ...) is ignored without comment."""
    findings: list[tuple[str, str, str]] = []
    pieces = [_read_piece(n, t, findings) for n, t in sorted(files.items())]
    by_kind: dict[str, dict[str, _Piece]] = {k: {} for k in _KINDS}
    for p in pieces:
        if p.ref in by_kind[p.kind]:
            findings.append((RED, p.file, f"two {p.kind} files have id '{p.ref}' ({by_kind[p.kind][p.ref].file})"))
            continue
        by_kind[p.kind][p.ref] = p

    courses = list(by_kind["course"].values())
    if not courses:
        findings.append((RED, "bundle", "no course file (name it course-<id>.md)"))
        return Bundle(None, findings)
    if len(courses) > 1:
        findings.append((RED, "bundle", f"{len(courses)} course files; one bundle is one course: " + ", ".join(c.file for c in courses)))
    cp = courses[0]

    # Course fields: front matter first, prose over it.
    fields: dict[str, Any] = {k: v for k, v in cp.meta.items()
                              if k in course_keys and k not in ("title", "description", "status")}
    for k in ("shape", "sponsor", "steward"):
        if k in cp.meta:
            findings.append((YELLOW, cp.file, f"front matter '{k}' ignored: the {k} is set by where you import"))
            fields.pop(k, None)
    description = _first(cp.sections, _DESCRIPTION)[1] or cp.intro
    _, audience = _first(cp.sections, _AUDIENCE)
    objectives_text = _first(cp.sections, _OBJECTIVES)[1]
    for key, value in (("audience", audience or None),
                       ("learning_objectives", _list_or_paragraphs(objectives_text) if objectives_text else None)):
        if value:
            if key in fields and not _same(fields[key], value):
                findings.append((YELLOW, cp.file, f"'{key}' is in the text and in the front matter and they differ; using the text"))
            fields[key] = value
    known = set(_DESCRIPTION + _AUDIENCE + _OBJECTIVES) | {"course overview", "modules"}
    for name in cp.sections:
        if name not in known:
            findings.append((YELLOW, cp.file, f"section '{name}' is not one the reader knows; its text is not imported"))

    module_refs, undrafted = _refs(cp.sections.get("modules", ""))
    if not module_refs and not undrafted:
        findings.append((YELLOW, cp.file, "no Modules list; the course would have no modules"))
    for t in undrafted:
        findings.append((YELLOW, cp.file, f"module '{t}' is named but has no id or file yet; not imported"))

    modules: list[ModuleDraft] = []
    seen_modules: set[str] = set()
    placed_lessons: dict[str, str] = {}
    for position, (mref, _hint) in enumerate(module_refs, start=1):
        mp = by_kind["module"].get(mref)
        if mp is None:
            findings.append((RED, cp.file, f"lists module `{mref}` but no module file has that id"))
            continue
        if mref in seen_modules:
            findings.append((RED, cp.file, f"module `{mref}` is listed twice"))
            continue
        seen_modules.add(mref)

        mfields: dict[str, Any] = {k: v for k, v in mp.meta.items()
                                   if k in module_keys and k not in ("id", "title")}
        summary = _first(mp.sections, _DESCRIPTION)[1] or mp.intro
        _, m_aud = _first(mp.sections, _AUDIENCE)
        m_obj_text = _first(mp.sections, _OBJECTIVES)[1]
        for key, value in (("summary", summary or None), ("audience", m_aud or None),
                           ("learning_objectives", _list_or_paragraphs(m_obj_text) if m_obj_text else None)):
            if value:
                if key in mfields and not _same(mfields[key], value):
                    findings.append((YELLOW, mp.file, f"'{key}' is in the text and in the front matter and they differ; using the text"))
                mfields[key] = value
        mknown = set(_DESCRIPTION + _AUDIENCE + _OBJECTIVES) | {"lessons"}
        for name in mp.sections:
            if name not in mknown:
                findings.append((YELLOW, mp.file, f"section '{name}' is not one the reader knows; its text is not imported"))

        lesson_refs, l_undrafted = _refs(mp.sections.get("lessons", ""))
        if not lesson_refs and not l_undrafted:
            findings.append((YELLOW, mp.file, "no Lessons list; the module would have no lessons"))
        for t in l_undrafted:
            findings.append((YELLOW, mp.file, f"lesson '{t}' is named but has no id or file yet; not imported"))
        lessons: list[LessonDraft] = []
        seen_here: set[str] = set()
        for lpos, (lref, _lh) in enumerate(lesson_refs, start=1):
            lp = by_kind["lesson"].get(lref)
            if lp is None:
                findings.append((RED, mp.file, f"lists lesson `{lref}` but no lesson file has that id"))
                continue
            if lref in seen_here:
                findings.append((RED, mp.file, f"lesson `{lref}` is listed twice"))
                continue
            if lref in placed_lessons:
                findings.append((RED, mp.file,
                                 f"lesson `{lref}` is already in module `{placed_lessons[lref]}`; a lesson belongs to one module for now"))
                continue
            seen_here.add(lref)
            placed_lessons[lref] = mref
            if not lp.body:
                findings.append((YELLOW, lp.file, "the lesson has no body text"))
            lessons.append(LessonDraft(lref, lp.title, lp.body, lpos, lp.file))
        modules.append(ModuleDraft(mref, mp.title, mfields, lessons, position, mp.file))

    for kind, group in (("module", by_kind["module"]), ("lesson", by_kind["lesson"])):
        used = seen_modules if kind == "module" else set(placed_lessons)
        for ref, p in group.items():
            if ref not in used:
                findings.append((YELLOW, p.file, f"{kind} `{ref}` is not listed by its parent; not imported"))

    course = CourseDraft(cp.title, fields, description, modules, undrafted, cp.file)
    return Bundle(course, findings)


def read_bundle_dir(path: str | Path) -> dict[str, str]:
    """{filename: text} for the .md files directly inside a directory."""
    path = Path(path)
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(path.glob("*.md"))}
