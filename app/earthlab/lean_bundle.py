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
from pathlib import Path, PurePosixPath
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
    # Module and lesson files the course does not place: (kind, title, file). Not imported; shown so a
    # person sees what is lying in the folder (the interview's outline).
    unplaced: list[tuple[str, str, str]] = field(default_factory=list)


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


@dataclass
class _Entry:
    """One line of a Modules or Lessons list: what the author wrote to point at a file."""
    ticked: str | None   # the backticked text, when the line has one (`id` or `file.md`)
    text: str            # the whole item text, as written


def _entries(text: str) -> tuple[list[_Entry], list[str]]:
    """([list entries], [lines the reader could not understand]) from a list section.

    A line indented under an item continues it. Any other non-blank line that is not a list item
    (for example `2, Title`, which has a comma where the list wants a full stop) is returned so the
    caller can say it was not read; it is never dropped silently."""
    entries: list[_Entry] = []
    unreadable: list[str] = []
    for line in text.split("\n"):
        if not line.strip():
            continue
        m = _REF.match(line)
        if m:
            entries.append(_Entry(m.group(1).strip(), _ITEM.match(line).group(1).strip()))
            continue
        item = _ITEM.match(line)
        if item:
            entries.append(_Entry(None, item.group(1).strip()))
            continue
        if line[0] in " \t" and entries:
            continue
        unreadable.append(line.strip())
    return entries, unreadable


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[`*]", "", text)).strip().casefold().rstrip(".:")


_SPLIT = re.compile(r"\s+[—–-]\s+|:\s+")


def _resolve(entry: _Entry, group: dict[str, _Piece]) -> tuple[_Piece | None, str, list[_Piece]]:
    """(the piece a list entry points at, how it was found, the candidates when ambiguous).

    The author may point by id, by file name or by the file's H1, whichever they wrote; tried in
    that order, and the first way that finds exactly one file wins. More than one is ambiguous
    (nothing is guessed). When the author backticked something, only that is tried (a wrong
    `id` is not rescued by the title beside it); otherwise the whole item and the pieces of it
    around a dash or colon, so "Dirt — how it lies" and "Dirt: how it lies" both work."""
    tokens: list[str] = []
    for t in [entry.ticked] if entry.ticked else [entry.text, *_SPLIT.split(entry.text)]:
        t = t.strip().strip("`").strip()
        if t and t not in tokens:
            tokens.append(t)
    pieces = list(group.values())

    def by_id(t: str, p: _Piece) -> bool:
        return p.ref == t.lower()

    def by_file(t: str, p: _Piece) -> bool:
        base = Path(p.file).name.lower()
        stem = Path(p.file).stem.lower()
        return t.lower() in (base, stem, stem.removeprefix(f"{p.kind}-"))

    def by_h1(t: str, p: _Piece) -> bool:
        return bool(p.title) and _norm(t) == _norm(p.title)

    for how, test in (("id", by_id), ("file name", by_file), ("heading", by_h1)):
        hits: list[_Piece] = []
        for t in tokens:
            for p in pieces:
                if test(t, p) and p not in hits:
                    hits.append(p)
        if len(hits) == 1:
            return hits[0], how, []
        if len(hits) > 1:
            return None, how, hits
    return None, "", []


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

# Front matter keys that belong to Puddlejump's own bookkeeping (or are read elsewhere); they are
# never reported. Any other key the reader has no field for is reported as kept, not applied.
_SILENT_KEYS = frozenset({
    "id", "title", "kind", "description", "status", "class", "library", "created", "last_updated",
    "last_updated_note", "related_to", "derived_from", "depends_on", "governed_by", "supersedes",
    "superseded_by", "promoted_from", "uuid", "version", "work_state", "stakes_tier",
    "shape", "sponsor", "steward",
})


def _deprecated(name: str) -> bool:
    """A leading `_` on the file, or on a folder above it, marks it deprecated (CTO, 2026-12-09)."""
    return any(part.startswith("_") for part in PurePosixPath(name.replace("\\", "/")).parts)


def _link(entries: list[_Entry], group: dict[str, _Piece], where: str, kind: str,
          findings: list[tuple[str, str, str]]) -> tuple[list[tuple[str, _Piece | None]], list[str]]:
    """([(label, the piece or None)], [items named but not pointing at any file]).

    A backticked entry that finds no file is returned with None (the caller makes it red); an
    entry with no backticks that finds none is a piece named but not yet drafted. A link made by
    file name or heading is reported, so the author sees how it was matched."""
    linked: list[tuple[str, _Piece | None]] = []
    undrafted: list[str] = []
    for e in entries:
        piece, how, hits = _resolve(e, group)
        if hits:
            names = ", ".join(h.file for h in hits)
            findings.append((YELLOW, where, f"'{e.text}' could match more than one {kind} file by {how} ({names}); not imported"))
            continue
        if piece is not None:
            if how != "id" or not e.ticked:
                findings.append((GREEN, where, f"'{e.text}' linked to {piece.file} by {how}"))
            linked.append((piece.ref, piece))
        elif e.ticked:
            linked.append((e.ticked, None))
        else:
            undrafted.append(e.text)
            findings.append((YELLOW, where, f"{kind} '{e.text}' is named but has no id or file yet; not imported"))
    return linked, undrafted



def parse_bundle(files: dict[str, str], *, course_keys: set[str] | frozenset[str] = frozenset(),
                 module_keys: set[str] | frozenset[str] = frozenset()) -> Bundle:
    """Read {filename: text} into a Course > Modules > Lessons tree, with findings.

    course_keys / module_keys name the front matter keys to carry through (the Shape's fields);
    every other key (Puddlejump's class, library, derived_from, ...) is ignored without comment."""
    findings: list[tuple[str, str, str]] = []
    kept: dict[str, str] = {}
    for n, t in sorted(files.items()):
        if _deprecated(n):
            findings.append((GREEN, n, "ignored: a leading `_` on the file or a folder marks it deprecated"))
        else:
            kept[n] = t
    pieces = [_read_piece(n, t, findings) for n, t in sorted(kept.items())]
    for p in pieces:
        allowed = {"course": course_keys, "module": module_keys}.get(p.kind, frozenset()) | _SILENT_KEYS
        for key in p.meta:
            if key not in allowed:
                findings.append((YELLOW, p.file, f"front matter '{key}' is kept in the file but not applied"))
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

    module_entries, unreadable = _entries(cp.sections.get("modules", ""))
    for line in unreadable:
        findings.append((YELLOW, cp.file, f"Modules list: could not read the line '{line}'; not imported"))
    module_refs, undrafted = _link(module_entries, by_kind["module"], cp.file, "module", findings)
    if not module_refs and not undrafted:
        findings.append((YELLOW, cp.file, "no Modules list; the course would have no modules"))

    modules: list[ModuleDraft] = []
    seen_modules: set[str] = set()
    placed_lessons: dict[str, str] = {}
    for position, (mref, mp) in enumerate(module_refs, start=1):
        if mp is None:
            findings.append((RED, cp.file, f"lists module `{mref}` but no module file has that id, file name or heading"))
            continue
        mref = mp.ref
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

        lesson_entries, l_unreadable = _entries(mp.sections.get("lessons", ""))
        for line in l_unreadable:
            findings.append((YELLOW, mp.file, f"Lessons list: could not read the line '{line}'; not imported"))
        lesson_refs, l_undrafted = _link(lesson_entries, by_kind["lesson"], mp.file, "lesson", findings)
        if not lesson_refs and not l_undrafted:
            findings.append((YELLOW, mp.file, "no Lessons list; the module would have no lessons"))
        lessons: list[LessonDraft] = []
        seen_here: set[str] = set()
        for lpos, (lref, lp) in enumerate(lesson_refs, start=1):
            if lp is None:
                findings.append((RED, mp.file, f"lists lesson `{lref}` but no lesson file has that id, file name or heading"))
                continue
            lref = lp.ref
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

    unplaced: list[tuple[str, str, str]] = []
    for kind, group in (("module", by_kind["module"]), ("lesson", by_kind["lesson"])):
        used = seen_modules if kind == "module" else set(placed_lessons)
        for ref, p in group.items():
            if ref not in used:
                findings.append((YELLOW, p.file, f"{kind} `{ref}` is not listed by its parent; not imported"))
                unplaced.append((kind, p.title, p.file))

    course = CourseDraft(cp.title, fields, description, modules, undrafted, cp.file)
    return Bundle(course, findings, unplaced)


def read_bundle_dir(path: str | Path) -> dict[str, str]:
    """{relative path: text} for every .md file in a directory and the directories below it.

    Names are POSIX paths relative to `path`. Dot-folders are skipped; files marked deprecated
    with a leading `_` are returned too, so the reader can say it ignored them."""
    path = Path(path)
    out: dict[str, str] = {}
    for p in sorted(path.rglob("*.md")):
        rel = p.relative_to(path)
        if any(part.startswith(".") for part in rel.parts):
            continue
        out[rel.as_posix()] = p.read_text(encoding="utf-8")
    return out
