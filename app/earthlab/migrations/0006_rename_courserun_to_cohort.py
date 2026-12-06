# Rename earthlab.CourseRun to Cohort (decisions/earthlab-adr/earthlab-cohort-rename-adr.md).
# A rename, not a create-and-delete: no row is rewritten, only table, column,
# index and constraint names. Reversible by migrating back to 0005.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("earthlab", "0005_lesson_module_link"),
    ]

    operations = [
        migrations.RenameModel(old_name="CourseRun", new_name="Cohort"),
        # The index and constraint on the renamed field are dropped first and
        # re-added under their new names (RenameField does not carry them over).
        migrations.RemoveIndex(model_name="enrollment", name="earthlab_en_course__90c9dc_idx"),
        migrations.RemoveConstraint(model_name="enrollment", name="unique_enrollment_per_run"),
        migrations.RenameField(model_name="enrollment", old_name="course_run", new_name="cohort"),
        migrations.AlterField(
            model_name="cohort",
            name="course",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="cohorts",
                to="earthlab.course",
            ),
        ),
        migrations.AlterField(
            model_name="cohort",
            name="title",
            field=models.CharField(
                blank=True, default="", max_length=255,
                help_text="Optional title for this Cohort (e.g. 'Spring 2026 Cohort')",
            ),
        ),
        migrations.RenameIndex(
            model_name="cohort",
            new_name="earthlab_co_course__6107ef_idx",
            old_name="earthlab_co_course__bde346_idx",
        ),
        migrations.AddIndex(
            model_name="enrollment",
            index=models.Index(fields=["cohort", "status"], name="earthlab_en_cohort__a0e12f_idx"),
        ),
        migrations.AddConstraint(
            model_name="enrollment",
            constraint=models.UniqueConstraint(
                fields=("cohort", "user"), name="unique_enrollment_per_cohort"),
        ),
    ]
