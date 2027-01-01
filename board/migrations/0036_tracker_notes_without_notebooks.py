"""
Trackers no longer get a notebook by themselves. Notebooks that only ever held
tracker notes move into the daily journal and go; ones you wrote in stay.
"""
from django.db import migrations


def fold_auto_books(apps, schema_editor):
    Journal = apps.get_model('board', 'Journal')
    for book in Journal.objects.filter(is_default=False, metric__isnull=False).select_related('metric'):
        if book.entries.filter(metric_entry__isnull=True).exists():
            continue
        daily = Journal.objects.filter(user_id=book.user_id, is_default=True).first()
        if not daily:
            continue
        # Privacy follows the tracker from now on; keep notes hidden if the book alone was private
        if book.is_private and not book.metric.is_private:
            continue
        book.entries.update(journal=daily)
        book.delete()


class Migration(migrations.Migration):
    dependencies = [('board', '0035_gym_theme')]
    operations = [migrations.RunPython(fold_auto_books, migrations.RunPython.noop)]
