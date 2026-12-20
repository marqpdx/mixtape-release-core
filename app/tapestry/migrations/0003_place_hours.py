from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('tapestry', '0002_split_place_location')]
    operations = [migrations.AddField(
        model_name='place', name='hours',
        field=models.TextField(blank=True, default='', help_text="Opening hours in the shop owner's own words."),
    )]
