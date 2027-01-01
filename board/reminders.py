"""
What is on Today's timeline, and what is only a reminder.

The timeline holds routine blocks, habits, todos, calendar events and the items
that ask you about other people. Everything else the app computes for a day
(water, meals, trackers, sleep, the journal, walks, weigh-in) is a reminder: it
is notified, never listed. Quick logging on Today reads ``quick_logs``.
"""
from datetime import datetime, time, timedelta

from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from board import metrics as mx
from board.days import block_event, checkin_event, get_detail, logical_today, needs_checkin, resolve_day
from board.models import DailyData, Metric, TimelineEvent, TimelineEventType, UserDetail
from squads.scoping import visible_items

TIMELINE_TYPES = {TimelineEventType.ROUTINE, TimelineEventType.HABIT,
                  TimelineEventType.TODO, TimelineEventType.MEETING}
PEOPLE_TYPES = {TimelineEventType.ACCOUNTABILITY_HABIT, TimelineEventType.ACCOUNTABILITY_INVITE,
                TimelineEventType.FRIEND_REQUEST}


def on_timeline(e):
    if e['event_type'] in TIMELINE_TYPES or e['event_type'] in PEOPLE_TYPES:
        return True
    if str(e['id']).startswith('reminder-'):          # a locked private habit
        return True
    # A stored item still waiting for a decision (prep connections and plans)
    return bool(e['event_type'] == TimelineEventType.TEXT and str(e['id']).isdigit()
                and e.get('action') and not e.get('action_response'))


def by_time(events):
    return sorted(events, key=lambda e: (parse_datetime(str(e['timestamp'])), str(e['id'])))


def _item(key, ts, kind, text, action=None, done=None, ref=None):
    iso = ts.isoformat()
    return {'id': key, 'timestamp': iso, 'event_type': kind, 'event': text, 'reference': ref,
            'action': action, 'action_response': done, 'created_at': iso, 'updated_at': iso}


def tracker_and_system_items(user_id, d, hidden_metrics=()):
    """Tracker reminders, the journal nudge and bedtime."""
    out = []
    detail = get_detail(user_id)
    mx.ensure_sleep_metric(user_id)
    reminded = list(visible_items(user_id, Metric, squads=False).exclude(id__in=hidden_metrics)
                    .filter(Q(remind_at__isnull=False) | Q(system_key='sleep')))
    entries = {}
    daily = [m.id for m in reminded if mx.is_daily(m)]
    others = [m.id for m in reminded if not mx.is_daily(m)]
    for e in mx.MetricEntry.objects.filter(Q(metric__in=daily, date=d)
                                           | Q(metric__in=others, date__gte=d - timedelta(days=366), date__lte=d)):
        entries.setdefault(e.metric_id, []).append(e)
    for m in reminded:
        at = mx.reminder_time(m, detail)
        if at is None:
            continue
        logged = mx.reminder_due(m, d, entries.get(m.id, []))
        if logged is None:
            continue
        sleep = m.system_key == 'sleep'
        out.append(_item(f'metric-{m.id}-{d}', timezone.make_aware(datetime.combine(d, at)),
                         TimelineEventType.SLEEP_TRACKER if sleep else TimelineEventType.TEXT,
                         'Good morning! How did you sleep last night?' if sleep else f'Log {m.name}',
                         action=None if logged else {'metric': ['log']},
                         done={'metric': 'logged'} if logged else None,
                         ref={'model': 'Metric', 'id': m.id}))

    user_detail = UserDetail.objects.filter(user_id=user_id).first()
    sleep_ts = None
    journal_ts = timezone.make_aware(datetime.combine(d, time(21, 0)))
    if user_detail and user_detail.sleep_time:
        sleep_ts = timezone.make_aware(datetime.combine(d, user_detail.sleep_time))
        journal_ts = sleep_ts - timedelta(minutes=30)
    # The journaling habit's own reminder time wins over the default
    habit = user_detail.journal_habit if user_detail and user_detail.journal_habit_id else None
    if habit and habit.notify_at:
        journal_ts = timezone.make_aware(datetime.combine(d, habit.notify_at))
    day = DailyData.objects.filter(user_id=user_id, date=d).first()
    written = bool(day and mx.personal_journal_text(day.journal))
    out.append(_item(f'journal-reminder-{d}', journal_ts, TimelineEventType.JOURNAL,
                     'Time to reflect! Write a few lines in your journal.',
                     action={'open_journal': [True, False]},
                     done={'open_journal': True} if written else None))
    if sleep_ts:
        out.append(_item(f'sleep-notif-{d}', sleep_ts, TimelineEventType.TEXT,
                         "It's time to sleep. Good night! 🌙"))
    return out


def _words(e):
    """(notification title, body, what tapping it opens) for a reminder."""
    sid, fit = str(e['id']), e.get('fit') or {}
    kind = fit.get('kind')
    if kind == 'water':
        return 'Drink some water', fit.get('progress') or '', 'water'
    if kind == 'meal':
        return e['event'].split(' · ')[0], fit.get('progress') or e['event'], 'meal'
    if kind == 'workout':
        return 'Workout time', e['event'], 'workout'
    if kind:
        return 'Fitness', e['event'], 'fitness'
    if e['event_type'] == TimelineEventType.SLEEP_TRACKER:
        return 'Sleep', e['event'], 'sleep'
    if sid.startswith('metric-'):
        return 'Tracker reminder', e['event'], 'trackers'
    if e['event_type'] == TimelineEventType.JOURNAL:
        return 'Journal time', e['event'], 'journal'
    if sid.startswith('day-checkin-'):
        return 'What kind of day is it?', e['event'], ''
    return 'Reminder', e['event'], ''


def reminders_for(user_id, d, hidden_habits=(), hidden_metrics=()):
    """The day's reminders, each with the words a notification shows."""
    from fitness.timeline import fitness_events, merge_meals_into_routine
    out = tracker_and_system_items(user_id, d, hidden_metrics)
    detail = get_detail(user_id)
    resolved = resolve_day(user_id, d, detail=detail)
    # A meal or workout that a routine block carries is announced by the block
    blocks = [block_event(b, d) for b in resolved['blocks'] if not b['orphan']]
    merged = merge_meals_into_routine(blocks + fitness_events(user_id, d, hidden_habits, hidden_metrics))
    out += [e for e in merged if e['event_type'] == 'fitness']
    if d == logical_today(user_id, detail=detail) and needs_checkin(resolved['plan']):
        out.append(checkin_event(resolved, d))
    start = timezone.make_aware(datetime.combine(d, time.min))
    for ev in TimelineEvent.objects.filter(user_id=user_id, event_type=TimelineEventType.TEXT, action__isnull=True,
                                           timestamp__gte=start, timestamp__lt=start + timedelta(days=1)):
        out.append(_item(ev.id, ev.timestamp, TimelineEventType.TEXT, ev.event))
    for e in out:
        e['title'], e['body'], e['open'] = _words(e)
        e['notify'] = True
    return by_time(out)


def quick_logs(user_id, d, fitness, hidden_metrics=()):
    """What Today's quick buttons can log, with the day's totals."""
    from fitness.models import FitnessProfile
    metrics = list(visible_items(user_id, Metric, squads=False).exclude(id__in=hidden_metrics))

    def find(key, name=None):
        return next((m for m in metrics if m.fitness_key == key), None) \
            or next((m for m in metrics if name and m.name.strip().lower() == name), None)

    def row(m, target=None):
        if not m:
            return None
        if target is None:
            target = mx.effective_target(m, user_id, d)
        return {'id': m.id, 'unit': m.unit, 'kind': m.kind, 'value': float(mx.day_value(m, d)),
                'target': float(target) if target is not None else None}

    profile = FitnessProfile.objects.filter(user_id=user_id).first()
    targets = (profile.targets_on(d) if profile else {}) or {}
    protein, kcal = find('protein', 'protein'), find('kcal')
    if kcal and not (profile and profile.tracks_calories_on(d)) \
            and not mx.MetricEntry.objects.filter(metric=kcal, date=d).exists():
        kcal = None
    sleep = next((m for m in metrics if m.system_key == 'sleep'), None)
    workout = next((e for e in fitness if (e.get('fit') or {}).get('kind') == 'workout'
                    and not e['action_response']), None)
    return {
        'water': row(find('water', 'water')),
        'protein': row(protein, targets.get('protein_g') or None),
        'kcal': row(kcal, targets.get('kcal') or None),
        'sleep': {'id': sleep.id, 'logged': mx.day_value(sleep, d) > 0} if sleep else None,
        # Only when no routine block carries the workout
        'workout': {'date': d.isoformat(), 'status': workout['fit'].get('status')} if workout else None,
    }
