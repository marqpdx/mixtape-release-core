# Cohort.sponsor: who sponsored the Cohort when it ran. Added nullable, backfilled from each
# Cohort's Course, then made required. Reverse drops the columns (the Course still has its sponsor).

import django.db.models.deletion
from django.db import migrations, models


def backfill_sponsor(apps, schema_editor):
    Cohort = apps.get_model("earthlab", "Cohort")
    Course = apps.get_model("earthlab", "Course")
    sponsors = {
        c["id"]: (c["sponsor_content_type_id"], c["sponsor_object_id"])
        for c in Course.objects.values("id", "sponsor_content_type_id", "sponsor_object_id")
    }
    for cohort in Cohort.objects.filter(sponsor_object_id__isnull=True):
        ct_id, obj_id = sponsors[cohort.course_id]
        cohort.sponsor_content_type_id = ct_id
        cohort.sponsor_object_id = obj_id
        cohort.save(update_fields=["sponsor_content_type", "sponsor_object_id"])


class Migration(migrations.Migration):

    dependencies = [
        ("contenttypes", "0002_remove_content_type_name"),
        ("earthlab", "0007_module_span_parts"),
    ]

    operations = [
        migrations.AddField(
            model_name="cohort",
            name="sponsor_content_type",
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name="+", to="contenttypes.contenttype"),
        ),
        migrations.AddField(
            model_name="cohort",
            name="sponsor_object_id",
            field=models.UUIDField(null=True),
        ),
        migrations.RunPython(backfill_sponsor, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="cohort",
            name="sponsor_content_type",
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                    related_name="+", to="contenttypes.contenttype"),
        ),
        migrations.AlterField(
            model_name="cohort",
            name="sponsor_object_id",
            field=models.UUIDField(),
        ),
        migrations.AddIndex(
            model_name="cohort",
            index=models.Index(fields=["sponsor_content_type", "sponsor_object_id"],
                               name="earthlab_co_sponsor_idx"),
        ),
    ]
