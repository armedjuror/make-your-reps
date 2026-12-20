"""
The prep habit: one MYR habit per learning plan chain, with one quantity subtask per module.

Like the fitness Activity habit, nothing is generated ahead of time: ``expand_prep(habit, date)``
reads the schedule the extension pushed (targets per day) and returns the day's subtasks. Each
subtask is linked to a prep tracker (Metric domain='prep') and ticks itself when the day's quantity
reaches the plan's minimum (the floor). Hitting the floor keeps the streak; the full target is shown
alongside. Progress arrives as absolute daily totals from the extension, plus +1s from MCP logs.
"""
from datetime import date as date_cls
from decimal import Decimal

from django.utils import timezone

from board.models import Habit, HabitKind, HabitStatus, Metric, MetricEntry, MetricKind

MODULES = ('dsa', 'revision', 'system_design', 'coding_round', 'jobs')
LABELS = {
    'dsa': ('DSA', 'problem', 'problems'),
    'revision': ('Revision', 'problem', 'problems'),
    'system_design': ('System design', 'topic', 'topics'),
    'coding_round': ('Coding round', 'exercise', 'exercises'),
    'jobs': ('Applications', 'application', 'applications'),
}
PROGRESS_SOURCES = ('prep', 'mcp')


def prep_metric(user_id, module):
    """The hidden tracker for a module (domain 'prep' keeps it off the Trackers page)."""
    m = Metric.objects.filter(user_id=user_id, domain='prep', fitness_key=module).first()
    if m:
        return m
    label, one, many = LABELS[module]
    return Metric.objects.create(user_id=user_id, name=f'Prep · {label}', unit=many, kind=MetricKind.ADDITIVE,
                                 domain='prep', fitness_key=module, is_system=True)


def plan_for(habit):
    from prep.models import PrepPlan
    return PrepPlan.objects.filter(habit=habit).order_by('-updated_at').first()


def expand_prep(habit, target_date):
    from fitness.program import Item
    plan = plan_for(habit)
    if not plan:
        return []
    day = (plan.schedule or {}).get(target_date.isoformat())
    if not day or day.get('day_type') == 'disrupted':
        return []
    targets = {k: int(v) for k, v in (day.get('targets') or {}).items() if k in MODULES and int(v or 0) > 0}
    if not targets:
        return []
    floors = (plan.data or {}).get('floors') or {}
    light = day.get('day_type') == 'light'
    items = []
    required = 0
    for module in MODULES:
        target = targets.get(module)
        if not target:
            continue
        floor = target if light else min(target, int(floors.get(module) or 0))
        label, one, many = LABELS[module]
        noun = one if target == 1 else many
        name = f'{label}: {target} {noun}'
        how = (f'Minimum {floor} keeps your streak. Logged by Software Prep Companion or your AI.'
               if floor else 'Counts toward your score; no minimum today.')
        items.append(Item(key=f'prep:{module}', name=name, target=f'min {floor}' if floor else '',
                          how_to=how, metric_key=f'prep:{module}',
                          rule={'cmp': 'gte', 'value': floor or 1}, optional=not floor,
                          extra={'module': module, 'target': target, 'floor': floor}))
        required += bool(floor)
    if items and not required:
        # A day must ask for something: the first module's minimum becomes 1
        first = items[0]
        first.optional = False
        first.rule = {'cmp': 'gte', 'value': 1}
        first.target = 'min 1'
        first.extra['floor'] = 1
    return items


def refresh_day(habit, target_date):
    from fitness.program import refresh
    if habit.status != HabitStatus.ACTIVE.value:
        return None
    return refresh(habit, target_date)


def set_day_totals(user_id, target_date, totals, habit=None):
    """Replace a day's progress with the extension's absolute totals (they include pulled MCP logs)."""
    at = timezone.make_aware(timezone.datetime.combine(target_date, timezone.datetime.min.time())) \
        + timezone.timedelta(hours=12)
    for module in MODULES:
        if module not in totals:
            continue
        metric = prep_metric(user_id, module)
        MetricEntry.objects.filter(metric=metric, date=target_date, source__in=PROGRESS_SOURCES).delete()
        value = Decimal(str(int(totals.get(module) or 0)))
        if value:
            MetricEntry.objects.create(metric=metric, date=target_date, at=at, value=value, source='prep')
    if habit:
        refresh_day(habit, target_date)


def add_one(user_id, module, target_date, habit=None):
    """An MCP log: +1 now; the extension's next total for the day replaces it."""
    metric = prep_metric(user_id, module)
    MetricEntry.objects.create(metric=metric, date=target_date, at=timezone.now(), value=Decimal(1), source='mcp')
    if habit:
        refresh_day(habit, target_date)


def active_habit(user_id):
    return Habit.objects.filter(user_id=user_id, kind=HabitKind.PREP, status=HabitStatus.ACTIVE.value).first()


def to_date(s):
    try:
        return date_cls.fromisoformat(str(s)[:10])
    except ValueError:
        return None
