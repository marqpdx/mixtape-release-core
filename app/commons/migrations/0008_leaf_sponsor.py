from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def backfill_sponsors(apps, schema_editor):
    alias = schema_editor.connection.alias
    app_label, model = settings.AUTH_USER_MODEL.split('.')
    content_type, _ = apps.get_model('contenttypes', 'ContentType').objects.using(alias).get_or_create(
        app_label=app_label, model=model.lower(),
    )
    apps.get_model('commons', 'Leaf').objects.using(alias).update(
        sponsor_content_type_id=content_type.pk, sponsor_object_id=models.F('author_id'),
    )


class Migration(migrations.Migration):
    dependencies = [
        ('commons', '0007_commonsitem_place'),
        ('contenttypes', '0002_remove_content_type_name'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.AddField('leaf', 'sponsor_content_type', models.ForeignKey(
            to='contenttypes.contenttype', on_delete=django.db.models.deletion.PROTECT, related_name='+', null=True,
        )),
        migrations.AddField('leaf', 'sponsor_object_id', models.UUIDField(null=True)),
        migrations.RunPython(backfill_sponsors, migrations.RunPython.noop),
        migrations.AlterField('leaf', 'sponsor_content_type', models.ForeignKey(
            to='contenttypes.contenttype', on_delete=django.db.models.deletion.PROTECT, related_name='+',
        )),
        migrations.AlterField('leaf', 'sponsor_object_id', models.UUIDField()),
    ]
