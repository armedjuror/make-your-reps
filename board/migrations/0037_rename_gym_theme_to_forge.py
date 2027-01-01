from django.db import migrations, models


def to_forge(apps, schema_editor):
    apps.get_model('board', 'UserDetail').objects.filter(default_theme='gym').update(default_theme='forge')


def to_gym(apps, schema_editor):
    apps.get_model('board', 'UserDetail').objects.filter(default_theme='forge').update(default_theme='gym')


class Migration(migrations.Migration):

    dependencies = [('board', '0036_tracker_notes_without_notebooks')]

    operations = [
        migrations.AlterField(
            model_name='userdetail',
            name='default_theme',
            field=models.CharField(choices=[('forge', 'Forge'), ('ink', 'Ink'), ('terminal', 'Terminal'), ('tech', 'Tech'), ('aurora', 'Aurora'), ('coach', 'Coach'), ('garden', 'Garden'), ('orbit', 'Orbit'), ('quest', 'Quest'), ('gym', 'Gym'), ('sensei', 'Sensei'), ('paper', 'Paper'), ('plain', 'Plain'), ('dark', 'Dark'), ('light', 'Light')], default='forge', max_length=16),
        ),
        migrations.RunPython(to_forge, to_gym),
    ]
