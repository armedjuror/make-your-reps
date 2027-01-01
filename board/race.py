"""
Race: today against one of your own past days.

The Today page draws reps done through the day as a line, next to the same line
for last week's same weekday, your best recent day, or your squad's usual pace.
A rep is one finished habit, routine block or todo. Each rep is returned as
minutes since midnight of its day, so the chart can place it on the clock; a day
that runs past midnight (``day_start``) goes above 1440.
"""
from collections import Counter
from datetime import datetime, time, timedelta

from django.db.models import Q
from django.utils import timezone

from board.models import BlockLog, BlockStatus, HabitLog, Task
from squads.scoping import visible_items

BEST_WINDOW_DAYS = 90
FALLBACK_DAYS = 14      # no reps on last week's weekday: race the latest day that has some
SQUAD_WINDOW_DAYS = 7


def _bounds(detail, start, end):
    """Aware [from, to) covering the logical days start..end."""
    lo = timezone.make_aware(datetime.combine(start, detail.day_start))
    hi = timezone.make_aware(datetime.combine(end + timedelta(days=1), detail.day_start))
    return lo, hi


def _minute(day, at, detail):
    """Minutes since midnight of ``day``, held inside that logical day (late logs land on its edge)."""
    midnight = timezone.make_aware(datetime.combine(day, time(0)))
    start = detail.day_start.hour * 60 + detail.day_start.minute
    m = int((timezone.localtime(at) - midnight).total_seconds() // 60)
    return max(start, min(start + 24 * 60 - 1, m))


def _logical_date(at, detail):
    local = timezone.localtime(at)
    return local.date() - timedelta(days=1) if local.time() < detail.day_start else local.date()


def _sources(user_id, detail, start, end, private):
    """(habit logs, block logs, todos) finished on the logical days start..end."""
    habits = HabitLog.objects.filter(habit__user_id=user_id, is_done=True, date__range=(start, end)).exclude(
        habit__is_system=True)
    if not private:
        habits = habits.filter(habit__is_private=False)
    blocks = BlockLog.objects.filter(user_id=user_id, status=BlockStatus.DONE, date__range=(start, end))
    lo, hi = _bounds(detail, start, end)
    todos = visible_items(user_id, Task).filter(
        Q(completed_by_id=user_id) | Q(completed_by__isnull=True, user_id=user_id),
        is_done=True, is_deleted=False, updated_at__gte=lo, updated_at__lt=hi)
    return habits, blocks, todos


def day_points(user_id, detail, day, private=False):
    """Sorted minutes of every rep finished on ``day``."""
    habits, blocks, todos = _sources(user_id, detail, day, day, private)
    out = []
    done_habits = set()
    for habit_id, logged, updated in habits.values_list('habit_id', 'logged_at', 'updated_at'):
        done_habits.add(habit_id)
        out.append(_minute(day, logged or updated, detail))
    for habit_id, at in blocks.values_list('entry__habit_id', 'logged_at'):
        if habit_id not in done_habits:     # a block that ticks a habit is one rep, not two
            out.append(_minute(day, at, detail))
    out += [_minute(day, at, detail) for at in todos.values_list('updated_at', flat=True)]
    return sorted(out)


def _best_day(user_id, detail, today, private):
    """The day with the most reps in the last 90, latest one on a tie. None without any."""
    start, end = today - timedelta(days=BEST_WINDOW_DAYS), today - timedelta(days=1)
    habits, blocks, todos = _sources(user_id, detail, start, end, private)
    done = set(habits.values_list('date', 'habit_id'))
    totals = Counter(d for d, _ in done)
    totals.update(d for d, h in blocks.values_list('date', 'entry__habit_id') if (d, h) not in done)
    totals.update(_logical_date(at, detail) for at in todos.values_list('updated_at', flat=True))
    return max(totals, key=lambda d: (totals[d], d)) if totals else None


def _squad(user_id, squad_id, detail, today):
    """
    The squad's usual pace, from the contribution ledger every member already sees: only
    squad items count, on both sides. Needs two or more others, so no one's day is readable.
    """
    from squads.models import Board, BoardType, Contribution, ContributionReason
    from squads.scoping import is_member
    board = Board.objects.filter(pk=squad_id, type=BoardType.SQUAD).first()
    if board is None or not is_member(board, user_id):
        return None
    others = list(board.active_memberships().exclude(user_id=user_id).values_list('user_id', flat=True))
    if len(others) < 2:
        return None
    rows = Contribution.objects.filter(
        board=board, reason__in=[ContributionReason.CHECKIN, ContributionReason.VALUE],
        reversal_of__isnull=True, reversed_by__isnull=True)
    usual = rows.filter(user_id__in=others, day__gte=today - timedelta(days=SQUAD_WINDOW_DAYS), day__lt=today)
    points = sorted(_minute(d, at, detail) for d, at in usual.values_list('day', 'created_at'))
    if not points:
        return None
    mine = sorted(_minute(today, at, detail)
                  for at in rows.filter(user_id=user_id, day=today).values_list('created_at', flat=True))
    return {'name': board.name, 'points': points, 'step': 1 / (len(others) * SQUAD_WINDOW_DAYS), 'mine': mine}


def race(user_id, detail, today, private=False, squad_id=None):
    out = {'date': today.isoformat(), 'points': day_points(user_id, detail, today, private),
           'last': None, 'best': None, 'squad': None}
    for back in [7] + [d for d in range(1, FALLBACK_DAYS + 1) if d != 7]:
        day = today - timedelta(days=back)
        points = day_points(user_id, detail, day, private)
        if points:
            out['last'] = {'date': day.isoformat(), 'points': points}
            break
    best = _best_day(user_id, detail, today, private)
    if best:
        out['best'] = {'date': best.isoformat(), 'points': day_points(user_id, detail, best, private)}
    if squad_id:
        out['squad'] = _squad(user_id, squad_id, detail, today)
    return out
