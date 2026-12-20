from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def backfill_targets(apps, schema_editor):
    alias = schema_editor.connection.alias
    app_label, model = settings.AUTH_USER_MODEL.split('.')
    ct, _ = apps.get_model('contenttypes', 'ContentType').objects.using(alias).get_or_create(
        app_label=app_label, model=model.lower(),
    )
    apps.get_model('fundamentals', 'Follow').objects.using(alias).update(
        followed_content_type_id=ct.pk, followed_object_id=models.F('following_id'),
    )


class Migration(migrations.Migration):
    dependencies = [('fundamentals', '0004_alter_milldraftsuggestion_source_system'),
                    ('contenttypes', '0002_remove_content_type_name'),
                    migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.AddField('follow', 'followed_content_type', models.ForeignKey(
            to='contenttypes.contenttype', on_delete=django.db.models.deletion.PROTECT, related_name='+', null=True)),
        migrations.AddField('follow', 'followed_object_id', models.UUIDField(null=True)),
        migrations.AddField('follow', 'daily_cap', models.PositiveSmallIntegerField(null=True, blank=True)),
        migrations.RunPython(backfill_targets, migrations.RunPython.noop),
        migrations.AlterField('follow', 'followed_content_type', models.ForeignKey(
            to='contenttypes.contenttype', on_delete=django.db.models.deletion.PROTECT, related_name='+')),
        migrations.AlterField('follow', 'followed_object_id', models.UUIDField()),
        migrations.AlterField('follow', 'following', models.ForeignKey(
            to=settings.AUTH_USER_MODEL, on_delete=django.db.models.deletion.CASCADE,
            related_name='followers', help_text='The user being followed', null=True, blank=True)),
        migrations.AddConstraint('follow', models.UniqueConstraint(
            fields=['follower', 'followed_content_type', 'followed_object_id'], name='follow_target_unique')),
        migrations.AddConstraint('follow', models.CheckConstraint(
            condition=~models.Q(follower=models.F('following')), name='follow_not_self')),
        migrations.AddConstraint('follow', models.CheckConstraint(
            condition=models.Q(daily_cap__isnull=True) | models.Q(daily_cap__gt=0), name='follow_cap_positive')),
    ]
