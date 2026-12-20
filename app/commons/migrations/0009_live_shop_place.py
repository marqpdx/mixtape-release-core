from django.db import migrations, models


def check_duplicates(apps, schema_editor):
    duplicates = apps.get_model('commons', 'CommonsItem').objects.using(schema_editor.connection.alias).filter(
        deleted_at__isnull=True, place__isnull=False,
    ).values('sponsor_content_type_id', 'sponsor_object_id', 'place_id').annotate(
        n=models.Count('pk'),
    ).filter(n__gt=1)
    if duplicates.exists():
        raise RuntimeError('Duplicate live CommonsItem sponsor/Place entries exist; review them before migration. No rows were changed.')


class Migration(migrations.Migration):
    dependencies = [('commons', '0008_leaf_sponsor')]
    operations = [
        migrations.RunPython(check_duplicates, migrations.RunPython.noop),
        migrations.AddConstraint('commonsitem', models.UniqueConstraint(
            fields=['sponsor_content_type', 'sponsor_object_id', 'place'],
            condition=models.Q(deleted_at__isnull=True), name='commons_live_sponsor_place_unique')),
    ]
