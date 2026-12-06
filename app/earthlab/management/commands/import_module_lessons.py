"""
Import lessons into one module of a course from a markdown file.

    manage.py import_module_lessons <group> <course> --module "Recognize" lessons.md [--draft] [--user NAME]

The file is a series of sections:

    ## Lesson: The vision
    minutes: 15
    summary: One line shown in the week card.

    Body in markdown (use ### for headings inside a lesson). Lists, bold,
    italics, blockquotes and links are supported (writing.importers.markdown_to_tiptap).

Lessons are matched by title within the module, so running it again updates
rather than duplicates. They are created published unless --draft is given
(learners only see published lessons). Lesson order follows the file.
"""

import re
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from earthlab.choices import LessonStatus
from earthlab.models import Course, Lesson, Module
from groups.models import Group
from writing.importers.markdown_to_tiptap import markdown_to_tiptap

_SECTION = re.compile(r"^## Lesson: (.+?)\s*$", re.M)
_META = re.compile(r"^(minutes|summary):\s*(.*)$")


def parse_lessons(text):
    """[{title, minutes, summary, markdown}] from a lessons file."""
    matches = list(_SECTION.finditer(text))
    lessons = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        lines = text[m.end():end].strip("\n").split("\n")
        meta = {}
        while lines and (lines[0].strip() == "" or _META.match(lines[0])):
            mm = _META.match(lines[0])
            if mm:
                meta[mm.group(1)] = mm.group(2).strip()
            lines.pop(0)
        lessons.append({
            "title": m.group(1).strip(),
            "minutes": int(meta["minutes"]) if meta.get("minutes", "").isdigit() else None,
            "summary": meta.get("summary", ""),
            "markdown": "\n".join(lines).strip(),
        })
    return lessons


class Command(BaseCommand):
    help = "Import lessons into a course module from a markdown file."

    def add_arguments(self, parser):
        parser.add_argument("group_slug")
        parser.add_argument("course_slug")
        parser.add_argument("file")
        parser.add_argument("--module", required=True, help="Module title (case-insensitive; a prefix is enough)")
        parser.add_argument("--draft", action="store_true", help="Create as draft instead of published")
        parser.add_argument("--user", help="Author username (default: the group's owner, else a superuser)")

    def handle(self, *args, **opts):
        group = Group.objects.filter(slug=opts["group_slug"]).first()
        if not group:
            raise CommandError(f"No group {opts['group_slug']!r}")
        ct = ContentType.objects.get_for_model(Group)
        course = Course.objects.filter(
            slug=opts["course_slug"], sponsor_content_type=ct, sponsor_object_id=group.id,
            deleted_at__isnull=True,
        ).first()
        if not course:
            slugs = list(Course.objects.filter(
                sponsor_content_type=ct, sponsor_object_id=group.id, deleted_at__isnull=True,
            ).values_list("slug", flat=True))
            raise CommandError(f"No course {opts['course_slug']!r} in {group.slug}. Courses there: {slugs or 'none'}")

        want = opts["module"].strip().lower()
        candidates = [m for m in Module.objects.filter(course=course, deleted_at__isnull=True)
                      if m.title.lower().startswith(want)]
        if len(candidates) != 1:
            raise CommandError(
                f"--module {opts['module']!r} matched {len(candidates)} modules: "
                f"{[m.title for m in candidates] or 'none'}")
        module = candidates[0]

        path = Path(opts["file"])
        if not path.is_file():
            raise CommandError(f"No file {path}")
        lessons = parse_lessons(path.read_text(encoding="utf-8"))
        if not lessons:
            raise CommandError("No '## Lesson: <title>' sections found")

        User = get_user_model()
        author = None
        if opts.get("user"):
            author = User.objects.filter(username=opts["user"]).first()
            if not author:
                raise CommandError(f"No user {opts['user']!r}")
        else:
            from groups.models import GroupMembership
            uct = ContentType.objects.get_for_model(User)
            for ms in GroupMembership.objects.filter(group=group, member_content_type=uct):
                if "owner" in ms.roles:
                    author = User.objects.filter(pk=ms.member_object_id).first()
                    break
            author = author or User.objects.filter(is_superuser=True).first()
        if not author:
            raise CommandError("No author found; pass --user")

        status = LessonStatus.DRAFT if opts["draft"] else LessonStatus.PUBLISHED
        made = updated = 0
        with transaction.atomic():
            for order, spec in enumerate(lessons, start=1):
                doc, warnings = markdown_to_tiptap(spec["markdown"])
                for w in warnings:
                    self.stderr.write(f"  [{spec['title']}] {w}")
                lesson = Lesson.objects.filter(
                    module=module, title=spec["title"], deleted_at__isnull=True).first()
                if lesson is None:
                    lesson = Lesson(title=spec["title"], author=author, submitted_by=author)
                    lesson.set_sponsor(group)
                    made += 1
                else:
                    updated += 1
                lesson.module = module
                lesson.module_order = order
                lesson.summary = spec["summary"]
                lesson.body = spec["markdown"]
                lesson.tiptap_json = doc
                lesson.estimated_duration = spec["minutes"]
                lesson.status = status
                lesson.save()
        self.stdout.write(self.style.SUCCESS(
            f"{module.title}: {made} created, {updated} updated ({status})."))
