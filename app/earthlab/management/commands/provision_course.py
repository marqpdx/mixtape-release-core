"""
Preview a course provisioned from a markdown scaffold. Creates nothing.

Usage:
    python manage.py provision_course path/to/course.md --as USERNAME

Step 1 of handoff-2026-12-01-blue-course-scaffold-provisioning: dry run only.
There is deliberately no apply flag yet (Step 2, dev only, after the CTO decides
where module metadata lives).
"""

from django.core.management.base import BaseCommand, CommandError

from earthlab.provisioning import RED, build_plan, parse_scaffold, render_plan


class Command(BaseCommand):
    help = "Dry-run: preview the course a markdown scaffold would provision. Creates nothing."

    def add_arguments(self, parser):
        parser.add_argument("scaffold", help="Path to the course scaffold .md file.")
        parser.add_argument("--as", dest="submitter", default="",
                            help="Username of the submitter (becomes the steward).")

    def handle(self, *args, **options):
        try:
            scaffold = parse_scaffold(options["scaffold"])
        except OSError as exc:
            raise CommandError(str(exc))
        plan = build_plan(scaffold, submitter_username=options["submitter"] or None)
        self.stdout.write(render_plan(plan))
        if plan.state == RED:
            raise CommandError("Preview is RED: creation would be refused.")
