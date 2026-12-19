from django.db import migrations


def seed_capabilities(apps, schema_editor):
    catalog = apps.get_model('groups', 'GroupDecorator').objects.using(schema_editor.connection.alias)
    offer, _ = catalog.get_or_create(code='can__Offer', defaults={
        'category': 'capability', 'label': 'Offer things',
        'description': 'May offer things, free or paid.',
    })
    business, _ = catalog.get_or_create(code='isA__Business', defaults={
        'category': 'identity', 'label': 'Business',
        'description': 'A business identity, independent of a public location.',
    })
    catalog.get_or_create(code='has__Location', defaults={
        'category': 'capability', 'label': 'Public location',
        'description': 'Has a public shop Place whose address and hours may be shown.',
    })
    business.implies.add(offer)


def unseed_capabilities(apps, schema_editor):
    catalog = apps.get_model('groups', 'GroupDecorator').objects.using(schema_editor.connection.alias)
    catalog.filter(code__in=['can__Offer', 'isA__Business', 'has__Location']).delete()


class Migration(migrations.Migration):
    dependencies = [('groups', '0037_alter_group_in_crossroads_directory')]
    operations = [migrations.RunPython(seed_capabilities, unseed_capabilities)]
