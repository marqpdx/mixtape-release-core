"""
Add the course_interview RelationshipType (Course interview in Mixtape, build plan unit D1, 2026-12-09).

course_interview: a Course (source) has one interview Dialogue, an atrium.Dialogue (target). Directed,
no lifecycle. One active interview per Course is enforced by earthlab.interview_service, not here.
The Packet's pattern (0011): data only, no schema change, reversible. puddlejump
zz/build-plan-course-interview-in-mixtape-2026-12-09.md; settled attach fork: ac72492b.
"""
from django.db import migrations

NEW_TYPES = [
    {
        "slug": "course_interview",
        "label": "Has interview",
        "inverse_label": "Is the interview of",
        "domain": "structural",
        "is_directed": True,
        "allows_position": False,
        "allows_weight": False,
        "uses_lifecycle": False,
        "valid_source_types": ["earthlab.Course"],
        "valid_target_types": ["atrium.Dialogue"],
    },
]


def add_type(apps, schema_editor):
    RelationshipType = apps.get_model("relations", "RelationshipType")
    for entry in NEW_TYPES:
        RelationshipType.objects.get_or_create(
            slug=entry["slug"],
            defaults={k: v for k, v in entry.items() if k != "slug"},
        )


def remove_type(apps, schema_editor):
    RelationshipType = apps.get_model("relations", "RelationshipType")
    RelationshipType.objects.filter(slug__in=[e["slug"] for e in NEW_TYPES]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("relations", "0011_add_course_packet_relation_type"),
    ]

    operations = [
        migrations.RunPython(add_type, remove_type),
    ]
