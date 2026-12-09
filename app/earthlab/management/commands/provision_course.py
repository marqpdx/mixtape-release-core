"""
Preview a course provisioned from a markdown scaffold, or from a lean bundle. Creates nothing.

Usage:
    python manage.py provision_course path/to/course.md --as USERNAME
    python manage.py provision_course path/to/bundle-dir/ --group GROUP_SLUG --as USERNAME

The first form reads a YAML scaffold (Step 1 of handoff-2026-12-01-blue-course-scaffold-provisioning:
dry run only; there is deliberately no apply flag). The second reads a directory of lean files
(course-*.md, module-*.md, lesson-*.md; see earthlab/lean_bundle.py): the sponsor is --group, the
steward is --as. Applying either is the import endpoint's job, after you have read the plan.
"""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from earthlab.lean_bundle import read_bundle_dir
from earthlab.provisioning import RED, build_plan, parse_scaffold, render_plan, scaffold_from_bundle


class Command(BaseCommand):
    help = "Dry-run: preview the course a markdown scaffold or lean bundle would provision. Creates nothing."

    def add_arguments(self, parser):
        parser.add_argument("scaffold", help="Path to a course scaffold .md file, or a directory of lean files.")
        parser.add_argument("--as", dest="submitter", default="",
                            help="Username of the submitter (becomes the steward).")
        parser.add_argument("--group", default="",
                            help="Sponsor group slug (required for a directory of lean files).")

    def handle(self, *args, **options):
        path = Path(options["scaffold"])
        try:
            if path.is_dir():
                if not options["group"]:
                    raise CommandError("A directory of lean files needs --group <slug> (the sponsor).")
                files = read_bundle_dir(path)
                if not files:
                    raise CommandError(f"No .md files in {path}")
                scaffold = scaffold_from_bundle(files, sponsor_slug=options["group"], label=path.name)
            else:
                scaffold = parse_scaffold(path)
        except OSError as exc:
            raise CommandError(str(exc))
        plan = build_plan(scaffold, submitter_username=options["submitter"] or None,
                          check_pointers=not path.is_dir())   # a bundle has no content: pointers
        self.stdout.write(render_plan(plan))
        if plan.state == RED:
            raise CommandError("Preview is RED: creation would be refused.")
