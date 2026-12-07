import datetime
from django.db import migrations

VERSION = '2.0.0'


def seed(apps, schema_editor):
    ReleaseLog = apps.get_model('main', 'ReleaseLog')
    ReleaseLog.objects.get_or_create(
        version=VERSION,
        defaults=dict(
            title='Squads, Fitness, Focus mode and AI apps',
            description=(
                '- Squads: shared boards for friends, family or study groups, with their own habits, todos and trackers, a squad streak, points, goals and a weekly recap\n'
                '- Invite links, and email sign-in with a one-time code so friends without Google can join\n'
                '- Challenges: streak, daily target, ladder and squad-vs-squad, shared by link or listed publicly on Discover\n'
                '- Scheduled squad focus sessions with email RSVP and calendar invites\n'
                '- Fitness tab: a short questionnaire builds a plan around your goal, equipment and injuries, with daily targets for calories, protein, water, steps and sleep\n'
                '- Exercise library with 3D animated demos, rotating workout programs and a workout player that counts sets, reps and rest\n'
                '- Meals and walks on the timeline; meals tick once you log protein around them\n'
                '- Focus mode is now the one focus timer: full screen, minimisable to the footer, and synced across your devices\n'
                '- Strava: link a habit to a sport and it ticks itself when the activity syncs (private activities included); save workouts back to Strava\n'
                '- Share posters with stickers for finished workouts, focus sessions and challenges\n'
                '- Connect Claude or any MCP app: it can read your board and propose changes, which you can undo from Settings for 7 days\n'
                '- Resilient days: switch a day to Normal, Light or Disrupted, mark off days, and keep your streak through travel and bad days\n'
                '- Trackers for anything: counters, running totals or one value a day, with charts, reminders, notes and a journal per tracker\n'
                '- Private mode: lock habits, trackers and journals behind a PIN\n'
                '- Conversational add and edit forms across the app, plus first-run setup and a guided tour\n'
                '- Link habits to routine blocks; a fairer productivity score that counts routine blocks, trackers and todos\n'
                '- Pause habits, and browse habits and journals by month\n'
                '- Web push reminders\n'
                '- Public pages (privacy policy, release log, AI app docs) follow your saved theme\n'
                '- Many mobile layout fixes: swipe between squads and bookmarks, tighter timeline, day chips in one row'
            ),
            release_type='major',
            released_at=datetime.date(2026, 12, 8),
            is_public=True,
        ),
    )


def unseed(apps, schema_editor):
    apps.get_model('main', 'ReleaseLog').objects.filter(version=VERSION).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('main', '0011_alter_extensionuninstallfeedback_id'),
    ]

    operations = [
        migrations.RunPython(seed, reverse_code=unseed),
    ]
