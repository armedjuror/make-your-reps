from django.db import migrations, models


def swap(apps, schema_editor):
    """Quest's pixel font was hard to read; move the people it was applied to onto the new one."""
    apps.get_model('board', 'UserDetail').objects.filter(default_theme='quest', font_family='DotGothic16').update(font_family='Fredoka')


class Migration(migrations.Migration):
    dependencies = [('board', '0038_streak_seen')]
    operations = [
        migrations.RunPython(swap, migrations.RunPython.noop),
        migrations.AddField(
            model_name="userdetail",
            name="pin_reset_expires",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="userdetail",
            name="pin_reset_hash",
            field=models.CharField(blank=True, default="", max_length=128),
        ),
        migrations.AddField(
            model_name="userdetail",
            name="pin_reset_tries",
            field=models.IntegerField(default=0),
        ),
    ]
