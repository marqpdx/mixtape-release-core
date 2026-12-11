"""
TEMPORARY, for trying the Course interview (build plan §11): start a Course's interview over, or list the
files it reads.

Usage:
    python manage.py reset_course_interview COURSE_SLUG                  # reset (refuses while changes are staged)
    python manage.py reset_course_interview COURSE_SLUG --discard-staged # reset, dropping staged changes
    python manage.py reset_course_interview COURSE_SLUG --files          # list the folder the agent reads; no change

A reset soft-deletes the interview's Relationship, so the next open makes a fresh interview in Phase 1; the old
Dialogue and its entries are kept. Staged changes live only in the old Dialogue's copy and are not applied anywhere.
"""

from django.core.management.base import BaseCommand, CommandError

from earthlab import interview_service
from earthlab.models import Course


class Command(BaseCommand):
    help = "Temporary: reset a Course's interview, or list the files it reads."

    def add_arguments(self, parser):
        parser.add_argument("course_slug")
        parser.add_argument("--discard-staged", action="store_true",
                            help="Reset even when the agent has staged changes (they are dropped).")
        parser.add_argument("--files", action="store_true",
                            help="Only list the folder and files the interview reads; change nothing.")

    def handle(self, *args, course_slug, discard_staged, files, **options):
        matches = list(Course.objects.filter(slug=course_slug)[:2])
        if not matches:
            raise CommandError(f"No Course with slug {course_slug!r}.")
        if len(matches) > 1:
            raise CommandError(f"More than one Course has slug {course_slug!r}; this command will not guess.")
        course = matches[0]
        if not interview_service.interview_enabled(course):
            self.stdout.write(self.style.WARNING(
                "The interview is not switched on for this Course in this process "
                "(COURSE_INTERVIEW_COURSE_SLUGS); continuing anyway."))
        if files:
            try:
                tree = interview_service.outline(course)
            except interview_service.InterviewError as exc:
                raise CommandError(str(exc))
            self.stdout.write(f"Folder: {tree['folder']}  ({tree['file_count']} files)")
            for name in tree["files"]:
                self.stdout.write(f"  {name}")
            return
        try:
            interview_service.reset(course, discard_staged=discard_staged)
        except interview_service.InterviewError as exc:
            raise CommandError(str(exc))
        self.stdout.write(self.style.SUCCESS(
            "Interview reset. The next open starts a new one in Phase 1 (the old Dialogue is kept)."))
