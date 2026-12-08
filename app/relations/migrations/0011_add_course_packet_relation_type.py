"""
Add the course_packet RelationshipType (Course Packet design P1 and P4, 2026-12-06).

course_packet: a Course (source) has one Packet, a curation.Collection with scope "course" (target).
Directed, no lifecycle. One active Packet per Course is enforced by earthlab.packet_service, not here.
Data only: no schema change, reversible. puddlejump zz/design-course-packet-2026-12-06.md.
"""
from django.db import migrations

NEW_TYPES = [
    {
        "slug": "course_packet",
        "label": "Has Packet",
        "inverse_label": "Is the Packet of",
        "domain": "structural",
        "is_directed": True,
        "allows_position": False,
        "allows_weight": False,
        "uses_lifecycle": False,
        "valid_source_types": ["earthlab.Course"],
        "valid_target_types": ["curation.Collection"],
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
        ("relations", "0010_correct_commons_leaf_type_labels"),
    ]

    operations = [
        migrations.RunPython(add_type, remove_type),
    ]
