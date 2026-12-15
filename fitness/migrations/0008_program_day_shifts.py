from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("fitness", "0007_fitness_levels"),
    ]

    operations = [
        migrations.AddField(
            model_name="program",
            name="day_shifts",
            field=models.JSONField(blank=True, default=list),
        ),
    ]
