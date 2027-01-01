"""
Metrics (any number, with fields), their day values, the habit link, and the
journals that hang off them.
"""
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

from board.days import get_detail, logical_today
from board.models import (
    DailyData, DayMode, DayPlan, Habit, HabitLog, HabitStatus, Journal, JournalEntry,
    Metric, MetricEntry, MetricKind, MetricPeriod,
)
from squads.scoping import visible_items

SLEEP_METRIC_NAME = 'Sleep'
FIELD_TYPES = {'choice', 'scale', 'text'}
TEXT_MAX = 280


# ── Dates and targets ──────────────────────────────────────

def logical_date_of(user_id, moment):
    """The logical day a moment belongs to (before day_start counts as yesterday)."""
    detail = get_detail(user_id)
    local = timezone.localtime(moment)
    return local.date() - timedelta(days=1) if local.time() < detail.day_start else local.date()


def effective_target(metric, user_id, target_date):
    """target_light applies on Light and Disrupted days when set."""
    if metric.target_light is not None and is_daily(metric):
        plan = DayPlan.objects.filter(user_id=user_id, date=target_date).first()
        if plan and plan.mode in (DayMode.LIGHT, DayMode.DISRUPTED):
            return metric.target_light
    return metric.target


def day_value(metric, target_date):
    qs = MetricEntry.objects.filter(metric=metric, date=target_date)
    if metric.kind == MetricKind.COUNTER:
        return Decimal(qs.count())
    if metric.kind == MetricKind.SINGLE:
        e = qs.order_by('-at').first()
        return e.value if e else Decimal(0)
    return qs.aggregate(t=Sum('value'))['t'] or Decimal(0)


def value_of(metric, entries):
    """``day_value`` from a day's entries already in memory (no query)."""
    if metric.kind == MetricKind.COUNTER:
        return Decimal(len(entries))
    if metric.kind == MetricKind.SINGLE:
        return max(entries, key=lambda e: (e.at, e.id)).value if entries else Decimal(0)
    return sum((e.value for e in entries), Decimal(0))


def light_dates(user_id, start, end):
    """Dates in [start, end] whose plan is Light or Disrupted (where ``target_light`` applies)."""
    return set(DayPlan.objects.filter(user_id=user_id, date__gte=start, date__lte=end,
                                      mode__in=(DayMode.LIGHT, DayMode.DISRUPTED))
               .values_list('date', flat=True))


def target_on(metric, is_light):
    """``effective_target`` when the day's mode is already known."""
    if metric.target_light is not None and is_light and is_daily(metric):
        return metric.target_light
    return metric.target


def breached(metric, user_id, target_date):
    """An 'at most' metric over its target for the day."""
    if metric.direction != 'at_most' or not is_daily(metric):
        return False
    target = effective_target(metric, user_id, target_date)
    return target is not None and day_value(metric, target_date) > target


# ── Periods ────────────────────────────────────────────────

def is_daily(metric):
    return metric.period == MetricPeriod.DAILY


def period_bounds(metric, day):
    """First and last date of the period ``day`` falls in. Weeks start on Monday."""
    p = metric.period
    if p == MetricPeriod.EVER:
        return date.min, date.max
    if p in (MetricPeriod.WEEKLY, MetricPeriod.BIWEEKLY):
        start = day - timedelta(days=day.weekday())
        if p == MetricPeriod.WEEKLY:
            return start, start + timedelta(days=6)
        # Fortnights are counted from the week the tracker was made
        made = timezone.localtime(metric.created_at).date()
        anchor = made - timedelta(days=made.weekday())
        start -= timedelta(days=(start - anchor).days % 14)
        return start, start + timedelta(days=13)
    if p in (MetricPeriod.MONTHLY, MetricPeriod.QUARTERLY, MetricPeriod.YEARLY):
        months = {MetricPeriod.MONTHLY: 1, MetricPeriod.QUARTERLY: 3, MetricPeriod.YEARLY: 12}[p]
        first = day.month - (day.month - 1) % months
        after = first + months
        start = date(day.year, first, 1)
        next_start = date(day.year + (after > 12), (after - 1) % 12 + 1, 1)
        return start, next_start - timedelta(days=1)
    return day, day


def carries(metric):
    """A non-daily 'one value' tracker is a balance: it stands until you change it."""
    return metric.kind == MetricKind.SINGLE and not is_daily(metric)


def _latest(entries):
    return max(entries, key=lambda e: (e.date, e.at, e.id))


def period_value(metric, entries, day):
    """The figure for the period holding ``day``, from the tracker's entries."""
    start, end = period_bounds(metric, day)
    if carries(metric):
        seen = [e for e in entries if e.date <= end]
        return _latest(seen).value if seen else Decimal(0)
    return value_of(metric, [e for e in entries if start <= e.date <= end])


def progress_of(metric, entries, day):
    """
    What a non-daily card needs besides the current figure. ``start_value`` is a
    balance's first reading; ``previous`` is what to compare with: the last
    period, or for an 'ever' balance the reading before the latest.
    """
    start, end = period_bounds(metric, day)
    current = [e for e in entries if start <= e.date <= end]
    seen = sorted((e for e in entries if e.date <= end), key=lambda e: (e.date, e.at, e.id))
    first = previous = None
    if carries(metric) and seen:
        first = seen[0].value
    if metric.period == MetricPeriod.EVER:
        if carries(metric) and len(seen) > 1:
            previous = seen[-2].value
    else:
        before = [e for e in entries if e.date < start]
        if before:
            last_start, last_end = period_bounds(metric, start - timedelta(days=1))
            previous = (_latest(before).value if carries(metric)
                        else value_of(metric, [e for e in before if last_start <= e.date <= last_end]))
    return {'has_value': bool(seen if carries(metric) else current), 'entries_in_period': len(current),
            'start_value': _f(first), 'previous': _f(previous)}


# ── Field validation ───────────────────────────────────────

def clean_fields(fields):
    """Validate a metric's field definitions; returns a cleaned list or raises ValueError."""
    if not isinstance(fields, list):
        raise ValueError('fields must be a list')
    out, seen = [], set()
    for f in fields:
        key = str(f.get('key', '')).strip()
        ftype = f.get('type')
        if not key or key in seen or ftype not in FIELD_TYPES:
            raise ValueError(f'invalid field: {f}')
        seen.add(key)
        item = {'key': key, 'label': str(f.get('label', key))[:40], 'type': ftype}
        if ftype == 'choice':
            item['options'] = [str(o)[:40] for o in (f.get('options') or [])][:30]
            item['allow_other'] = bool(f.get('allow_other', True))
        if ftype == 'scale':
            item['max'] = max(2, min(int(f.get('max', 10)), 10))
        out.append(item)
    return out


def clean_data(metric, data):
    """Keep only defined keys and check each against its type."""
    data = data or {}
    out = {}
    for f in metric.fields or []:
        if f['key'] not in data or data[f['key']] in (None, ''):
            continue
        v = data[f['key']]
        if f['type'] == 'scale':
            v = int(v)
            if not 1 <= v <= f.get('max', 10):
                raise ValueError(f"{f['key']} must be 1-{f.get('max', 10)}")
        else:
            v = str(v).strip()[:TEXT_MAX]
            if f['type'] == 'choice' and not f.get('allow_other', True) and v not in f.get('options', []):
                raise ValueError(f"{f['key']} must be one of the options")
        out[f['key']] = v
    return out


def chips(metric, limit_days=90, entries=None):
    """Choice options per field, most used first, then the rest in defined order.

    ``entries``: the window's entry ``data`` dicts when the caller already has them.
    """
    out = {}
    if not any(f.get('type') == 'choice' for f in metric.fields or []):
        return out
    if entries is None:
        since = timezone.localdate() - timedelta(days=limit_days)
        entries = list(MetricEntry.objects.filter(metric=metric, date__gte=since).values_list('data', flat=True))
    for f in metric.fields or []:
        if f['type'] != 'choice':
            continue
        used = Counter(d.get(f['key']) for d in entries if d.get(f['key']))
        opts = list(f.get('options', []))
        for v in used:
            if v not in opts:
                opts.append(v)
        out[f['key']] = sorted(opts, key=lambda o: (-used.get(o, 0), opts.index(o)))
    return out


# ── Logging ────────────────────────────────────────────────

def log_entry(metric, *, value=None, data=None, note='', at=None, source='manual'):
    """
    Log against a metric. counter: +1 entry. additive: adds ``value`` as a new
    entry. single: one row per day, logging again overwrites it and keeps the
    old value in ``data.previous``. A note or answers to the
    tracker's questions become a JournalEntry.
    """
    user_id = metric.user_id
    at = at or timezone.now()
    day = logical_date_of(user_id, at)
    data = clean_data(metric, data)

    if metric.kind == MetricKind.COUNTER:
        value = Decimal(1)
    else:
        if value is None:
            raise ValueError('value is required')
        value = Decimal(str(value))
        if value < 0:
            raise ValueError('value must not be negative')

    if metric.kind == MetricKind.SINGLE:
        entry = MetricEntry.objects.filter(metric=metric, date=day).order_by('-at').first()
        if entry:
            data['previous'] = float(entry.value)
            entry.value, entry.data, entry.at, entry.source = value, data, at, source
            entry.save()
        else:
            entry = MetricEntry.objects.create(metric=metric, date=day, at=at, value=value, data=data,
                                               source=source)
    else:
        entry = MetricEntry.objects.create(metric=metric, date=day, at=at, value=value, data=data,
                                           source=source)

    if metric.system_key == 'sleep':
        # The Sleep tracker keeps the day's sleep_hours in step, like the old sleep card did
        DailyData.objects.update_or_create(user_id=user_id, date=day, defaults={'sleep_hours': entry.value})

    note = (note or '').strip()
    answers = {k: v for k, v in (entry.data or {}).items() if k != 'previous'}
    # A note or an answer to one of the tracker's questions goes in its journal
    if note or answers:
        journal = journal_for_metric(metric)
        # A single-kind note replaces the day's note rather than stacking.
        JournalEntry.objects.filter(metric_entry=entry).delete()
        JournalEntry.objects.create(journal=journal, date=day, at=at, text=note, metric_entry=entry)
    sync_metric_habits(metric, day)
    sync_linked_steps(metric, day)
    return entry


def undo_last(metric, target_date):
    """Undo removes the last entry (counter, additive) or clears the value (single)."""
    start, end = period_bounds(metric, target_date)
    entry = MetricEntry.objects.filter(metric=metric, date__range=(start, end)).order_by('-date', '-at', '-id').first()
    if not entry:
        return False
    delete_entry(entry)
    return True


def delete_entry(entry):
    """Remove one entry and re-evaluate what depended on that day's total."""
    metric, target_date = entry.metric, entry.date
    JournalEntry.objects.filter(metric_entry=entry).delete()
    entry.delete()
    if metric.system_key == 'sleep' and not MetricEntry.objects.filter(metric=metric, date=target_date).exists():
        DailyData.objects.filter(user_id=metric.user_id, date=target_date).update(sleep_hours=None)
    sync_metric_habits(metric, target_date)
    sync_linked_steps(metric, target_date)


def sync_linked_steps(metric, target_date):
    """Fitness subtasks linked to this metric re-evaluate on every write, whatever its source."""
    from fitness.links import on_metric_change
    on_metric_change(metric, target_date)


def sync_metric_habits(metric, target_date):
    """
    'At least' habits are marked done automatically when the day's total meets
    the target (and unmarked if an undo drops it below). 'At most' habits are
    settled at day close.
    """
    # A habit is a daily thing, so only a daily target can tick it off
    if metric.direction != 'at_least' or not is_daily(metric):
        return
    target = effective_target(metric, metric.user_id, target_date)
    if target is None:
        return
    met = day_value(metric, target_date) >= target
    today = logical_today(metric.user_id)
    for habit in visible_items(metric.user_id, Habit, squads=False).filter(metric=metric,
                                      status=HabitStatus.ACTIVE.value):
        log, _ = HabitLog.objects.get_or_create(habit=habit, date=target_date)
        if log.is_done == met:
            continue
        log.is_done = met
        log.save()
        if target_date == today:
            from board.gamification import award_points, deduct_points, update_daily_streak
            if met:
                update_daily_streak(metric.user_id)
                award_points(metric.user_id, 'habit')
            else:
                deduct_points(metric.user_id, 'habit')


# ── Insights ───────────────────────────────────────────────

def insights(metric, days=30):
    user_id = metric.user_id
    today = logical_today(user_id)
    since = today - timedelta(days=days - 1)
    series = None
    if not is_daily(metric):
        every = list(MetricEntry.objects.filter(metric=metric))
        series = period_series(metric, every, today, days)
        since = date.fromisoformat(series[0]['date']) if series else today
    entries = list(MetricEntry.objects.filter(metric=metric, date__gte=since))
    by_day = {}
    for e in entries:
        by_day.setdefault(e.date, []).append(e)
    light = light_dates(user_id, since, today) if metric.target_light is not None else set()
    daily = []
    for i in range(days if series is None else 0):
        d = since + timedelta(days=i)
        daily.append({'date': d.isoformat(), 'value': float(value_of(metric, by_day.get(d, []))),
                      'target': _f(target_on(metric, d in light))})
    triggers = {}
    for f in metric.fields or []:
        if f['type'] == 'choice':
            triggers[f['key']] = dict(Counter(e.data.get(f['key']) for e in entries if e.data.get(f['key'])))
    hours = [0] * 24
    weekdays = [0] * 7
    for e in entries:
        local = timezone.localtime(e.at)
        hours[local.hour] += 1
        weekdays[e.date.weekday()] += 1
    # For other periods 'daily' holds one point per period (per month for 'ever')
    return {'daily': daily if series is None else series,
            **({} if series is None else {'period': metric.period}), 'triggers': triggers, 'time_of_day': hours, 'weekday': weekdays}


def period_series(metric, entries, today, limit):
    """
    The last ``limit`` periods, oldest first, from the one with the first entry.
    'Ever' has one period, so it shows the running figure at each month's end.
    """
    if not entries:
        return []
    ever = metric.period == MetricPeriod.EVER
    step = Metric(period=MetricPeriod.MONTHLY) if ever else metric
    first = min(e.date for e in entries)
    out, day = [], today
    while len(out) < limit:
        start, end = period_bounds(step, day)
        if end < first:
            break
        if ever:
            upto = [e for e in entries if e.date <= end]
            value = _latest(upto).value if carries(metric) else value_of(metric, upto)
        else:
            value = period_value(metric, entries, day)
        out.append({'date': start.isoformat(), 'value': float(value), 'target': _f(metric.target)})
        day = start - timedelta(days=1)
    return out[::-1]


def reminder_due(metric, day, entries):
    """
    Daily trackers remind every day. The others remind only on the last day of
    their period ('ever': on Sundays), and not if something was logged in it.
    Returns None when there is no reminder that day, else whether it's logged.
    """
    if is_daily(metric):
        return value_of(metric, [e for e in entries if e.date == day]) > 0
    span = Metric(period=MetricPeriod.WEEKLY) if metric.period == MetricPeriod.EVER else metric
    start, end = period_bounds(span, day)
    if day != end:
        return None
    return any(start <= e.date <= end for e in entries)


def _f(v):
    return float(v) if v is not None else None


# ── Sleep metric and journals ──────────────────────────────

def reminder_time(metric, detail=None):
    """When the tracker's reminder shows. Sleep defaults to 30 minutes after the day starts."""
    if metric.remind_at:
        return metric.remind_at
    if metric.system_key == 'sleep':
        from board.days import get_detail
        start = (detail or get_detail(metric.user_id)).day_start
        return (datetime.combine(date.today(), start) + timedelta(minutes=30)).time()
    return None


def ensure_sleep_metric(user_id):
    metric = visible_items(user_id, Metric, squads=False).filter(system_key='sleep').first()
    if not metric:
        metric = Metric.objects.create(
            user_id=user_id, name=SLEEP_METRIC_NAME, unit='h', kind=MetricKind.SINGLE,
            direction='at_least', quick_steps=[], fields=[], is_system=True, system_key='sleep',
        )
    return metric


def ensure_slip_metric(user_id):
    """Built-in private tracker: every "I slipped" adds one, so its chart shows how often."""
    metric = visible_items(user_id, Metric, squads=False).filter(system_key='slip').first()
    if not metric:
        metric = Metric.objects.create(
            user_id=user_id, name='Slips', unit='', kind=MetricKind.COUNTER, direction='at_most',
            quick_steps=[1], fields=[], is_private=True, is_system=True, system_key='slip',
        )
    return metric


def ensure_default_journal(user_id):
    journal = Journal.objects.filter(user_id=user_id, is_default=True).first()
    if not journal:
        journal = Journal.objects.create(
            user_id=user_id, name='Journal', is_default=True, metric=ensure_sleep_metric(user_id),
        )
    return journal


def journal_for_metric(metric):
    """
    Where a tracker's notes are written: the notebook you made for it, or else
    your daily journal. A tracker never gets a notebook by itself.
    """
    return Journal.objects.filter(metric=metric).first() or ensure_default_journal(metric.user_id)


def tracker_notes(journal_ids_qs, hidden_metrics=()):
    """Entries the viewer may read: a private tracker's notes stay hidden even in the daily journal."""
    return (JournalEntry.objects.filter(journal__in=journal_ids_qs)
            .exclude(metric_entry__metric_id__in=hidden_metrics))


def sync_sleep(user_id, target_date, hours):
    """The sleep card writes DailyData.sleep_hours; mirror it into the Sleep metric."""
    metric = ensure_sleep_metric(user_id)
    existing = MetricEntry.objects.filter(metric=metric, date=target_date).order_by('-at').first()
    if hours is None:
        if existing:
            existing.delete()
            sync_linked_steps(metric, target_date)
        return
    if existing and existing.value == Decimal(str(hours)):
        return
    at = timezone.make_aware(datetime.combine(target_date, datetime.min.time())) + timedelta(hours=12)
    if existing:
        existing.data = {**existing.data, 'previous': float(existing.value)}
        existing.value, existing.at = Decimal(str(hours)), at
        existing.save()
    else:
        MetricEntry.objects.create(metric=metric, date=target_date, at=at, value=Decimal(str(hours)))
    sync_linked_steps(metric, target_date)


def personal_journal_text(text):
    """The journal minus the lines the app adds itself (off days), i.e. what you wrote."""
    return '\n'.join(l for l in (text or '').splitlines() if not l.startswith('Off day:')).strip()


def sync_journal_habit(user_id, target_date, text):
    """
    The habit chosen in Settings follows your own journal for the day: done once
    you've written something, undone if you clear it again.
    """
    from board.days import get_detail
    habit_id = get_detail(user_id).journal_habit_id
    if not habit_id:
        return None
    wrote = bool(personal_journal_text(text))
    log = HabitLog.objects.filter(habit_id=habit_id, date=target_date).first()
    if wrote and not (log and log.is_done):
        log = log or HabitLog(habit_id=habit_id, date=target_date)
        log.is_done = True
        log.save()
    elif not wrote and log and log.is_done:
        log.is_done = False
        log.save(update_fields=['is_done'])
    return wrote


OFF_REASONS = {
    'travel': 'Travelling', 'night_shift': 'Night shift', 'sick': 'Unwell',
    'family': 'Family', 'event': 'An event', 'other': 'Off day',
}


def note_off_day(user_id, target_date, reason, note=''):
    """Add 'Off day: Night shift. <note>' to that day's journal, once."""
    line = f"Off day: {OFF_REASONS.get(reason, 'Off day')}" + (f'. {note}' if note else '')
    dd, _ = DailyData.objects.get_or_create(user_id=user_id, date=target_date)
    text = (dd.journal or '').strip()
    if line in text:
        return
    dd.journal = f'{line}\n\n{text}' if text else line
    dd.save(update_fields=['journal'])
    sync_default_journal(user_id, target_date, dd.journal)


def sync_default_journal(user_id, target_date, text):
    """The journal pane writes DailyData.journal; keep the default journal's entry for the date."""
    journal = ensure_default_journal(user_id)
    entry = JournalEntry.objects.filter(journal=journal, date=target_date, metric_entry__isnull=True).first()
    text = (text or '').strip()
    if not text:
        if entry:
            entry.delete()
        return
    if entry:
        if entry.text != text:
            entry.text = text
            entry.save(update_fields=['text'])
    else:
        at = timezone.make_aware(datetime.combine(target_date, datetime.min.time())) + timedelta(hours=21)
        JournalEntry.objects.create(journal=journal, date=target_date, at=at, text=text)
