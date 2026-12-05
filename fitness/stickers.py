"""
Poster stickers: each is unlocked by a rule over the user's own logs (never bought).
Rules are evaluated after a workout or focus session ends and whenever the sticker list is read,
so time-based ones (a phase that has ended, a streak) unlock without a dedicated job.
The SVG artwork lives in share-poster.js; the server only knows keys and rules.
"""
from datetime import time, timedelta

from django.utils import timezone

from fitness.models import SessionStatus, SetLog, StickerUnlock, WorkoutSession

STICKERS = [
    ('first_rep', 'First rep', 'Finish your first workout'),
    ('week_one', 'Week one', 'Keep a 7-day Activity streak'),
    ('band_upgrade', 'Band upgrade', 'Take a "go heavier" suggestion for the first time'),
    ('deep_work', 'Deep work', 'Finish 4 focus cycles in one session'),
    ('early_bird', 'Early bird', 'Finish a workout or focus session before 7 am'),
    ('phase_cleared', 'Phase cleared', 'Complete the first phase of a program'),
]
EARLY = time(7, 0)


def _first_rep(user_id):
    return WorkoutSession.objects.filter(user_id=user_id, status=SessionStatus.COMPLETED).exists()


def _week_one(user_id):
    from fitness.workouts import activity_habit
    habit = activity_habit(user_id)
    return bool(habit and habit.current_streak >= 7)


def _band_upgrade(user_id):
    """A completed session suggested 'go heavier' and a later set used that load (or the progression move)."""
    sessions = WorkoutSession.objects.filter(user_id=user_id, status__in=[SessionStatus.COMPLETED, SessionStatus.PARTIAL])
    for s in sessions.order_by('started_at'):
        for sug in ((s.summary or {}).get('suggestions') or {}).values():
            if sug.get('type') != 'up':
                continue
            later = SetLog.objects.filter(session__user_id=user_id, session__started_at__gt=s.started_at, skipped=False)
            if sug.get('load') and later.filter(exercise_id=sug.get('exercise'), load__iexact=sug['load']).exists():
                return True
            if sug.get('to_exercise') and later.filter(exercise_id=sug['to_exercise']).exists():
                return True
    return False


def _deep_work(user_id):
    from focus.models import FocusSession, FocusStatus
    return FocusSession.objects.filter(user_id=user_id, status=FocusStatus.COMPLETED, completed_cycles__gte=4,
                                       focus_minutes__gt=0).exists()


def _early(dt):
    return dt is not None and timezone.localtime(dt).time() < EARLY


def _early_bird(user_id):
    from focus.models import FocusSession, FocusStatus
    ends = list(WorkoutSession.objects.filter(user_id=user_id, status=SessionStatus.COMPLETED)
                .values_list('ended_at', flat=True))
    ends += list(FocusSession.objects.filter(user_id=user_id, status=FocusStatus.COMPLETED, focus_minutes__gt=0)
                 .values_list('ended_at', flat=True))
    return any(_early(e) for e in ends)


def _phase_cleared(user_id):
    """Phase 1 of any program has ended and at least half its planned workouts were completed."""
    from board.days import logical_today
    from fitness.models import DayKind, Program
    from fitness.program import week_anchor
    today = logical_today(user_id)
    for program in Program.objects.filter(user_id=user_id).prefetch_related('phases__days'):
        phases = list(program.phases.all())
        if not phases:
            continue
        first = phases[0]
        start = week_anchor(program) + timedelta(days=7 * (first.week_from - 1))
        end = week_anchor(program) + timedelta(days=7 * first.week_to - 1)
        if end >= today:
            continue
        start = max(start, program.start_date)
        session_days = {d.weekday for d in first.days.all() if d.kind == DayKind.SESSION}
        planned = sum(1 for i in range((end - start).days + 1) if (start + timedelta(days=i)).weekday() in session_days)
        done = WorkoutSession.objects.filter(user_id=user_id, program=program, status=SessionStatus.COMPLETED,
                                             date__gte=start, date__lte=end).values('date').distinct().count()
        if planned and done * 2 >= planned:
            return True
    return False


RULES = {'first_rep': _first_rep, 'week_one': _week_one, 'band_upgrade': _band_upgrade,
         'deep_work': _deep_work, 'early_bird': _early_bird, 'phase_cleared': _phase_cleared}


def evaluate(user_id):
    """Unlock every sticker whose rule now holds. Returns the keys unlocked by this call."""
    have = set(StickerUnlock.objects.filter(user_id=user_id).values_list('key', flat=True))
    new = []
    for key, _, _ in STICKERS:
        if key in have:
            continue
        try:
            met = RULES[key](user_id)
        except Exception:     # a rule must never break a finish
            met = False
        if met:
            _, created = StickerUnlock.objects.get_or_create(user_id=user_id, key=key)
            if created:
                new.append(key)
    return new


def listing(user_id, evaluate_first=True):
    if evaluate_first:
        evaluate(user_id)
    got = {s.key: s.unlocked_at for s in StickerUnlock.objects.filter(user_id=user_id)}
    return [{'key': k, 'name': n, 'how': how, 'unlocked': k in got,
             'unlocked_at': got[k].isoformat() if k in got else None} for k, n, how in STICKERS]
