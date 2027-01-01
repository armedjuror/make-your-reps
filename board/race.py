"""
Race: today against one of your own past days.

The Today page draws reps done through the day as a line, next to the same line
for last week's same weekday, your best recent day, or your squad's usual pace.
``score`` is the day's productivity score (out of 10) as it built up, so a day with
little planned and all of it done beats a long list half done. ``points`` lists the
reps (finished habits, routine blocks and todos), which the squad line counts.
Times are minutes since midnight of the day, so the chart can place them on the
clock; a day that runs past midnight (``day_start``) goes above 1440.
"""
from collections import Counter
from datetime import datetime, time, timedelta

from django.db.models import Q
from django.utils import timezone

from board.models import BlockLog, BlockStatus, HabitLog, MetricEntry, Task, UserDetail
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


def _score_steps(user_id, detail, day, result, today, private):
    """[[minute, score so far]] for ``day``, ending on that day's productivity score."""
    habits, blocks, todos = _sources(user_id, detail, day, day, private)
    trackers = {}
    for metric_id, at in MetricEntry.objects.filter(metric__user_id=user_id, date=day, **({} if private else {'metric__is_private': False})).values_list('metric_id', 'at'):
        trackers[metric_id] = max(at, trackers.get(metric_id, at))
    times = {
        'habit': [logged or updated for logged, updated in habits.values_list('logged_at', 'updated_at')],
        'routine': list(blocks.values_list('logged_at', flat=True)),
        'todo': list(todos.values_list('updated_at', flat=True)),
        'tracker': list(trackers.values()),
    }
    steps, untimed = [], []
    for part in result['parts']:
        done, share = int(part['done']), result[part['key']]
        if not done or not share:
            continue
        known = sorted(_minute(day, at, detail) for at in times.get(part['key'], []) if at)[:done]
        steps += [(m, share / done) for m in known]
        untimed += [share / done] * (done - len(known))
    if untimed:
        # No time on record (the journal, a limit you simply stayed under): counted at the
        # latest moment there is, which for today is now
        if day == today:
            last = _minute(day, timezone.now(), detail)
        else:
            last = max((m for m, _ in steps), default=detail.day_start.hour * 60 + 24 * 60 - 1)
        steps += [(last, value) for value in untimed]
    out, total = [], 0
    for minute, value in sorted(steps):
        total += value
        out.append([minute, round(total, 1)])
    if out:
        out[-1][1] = result['total']      # the shares are rounded; end exactly on the score
    return out


def _active_days(user_id, detail, today, private):
    """Past logical days in the window with at least one rep."""
    start, end = today - timedelta(days=BEST_WINDOW_DAYS), today - timedelta(days=1)
    habits, blocks, todos = _sources(user_id, detail, start, end, private)
    days = set(habits.values_list('date', flat=True))
    days.update(blocks.values_list('date', flat=True))
    days.update(_logical_date(at, detail) for at in todos.values_list('updated_at', flat=True))
    return {d for d in days if start <= d <= end}


def _squad(user_id, squad_id, detail, today):
    """
    The other members' usual day. ``score`` is their average productivity score as it
    builds through the day; ``points`` counts squad items from the contribution ledger, for
    clients that don't read scores. Needs two or more others, so no one's day is readable.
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
    score = _squad_score(others, today)
    if not points and not score:
        return None
    mine = sorted(_minute(today, at, detail)
                  for at in rows.filter(user_id=user_id, day=today).values_list('created_at', flat=True))
    return {'name': board.name, 'score': score, 'points': points, 'step': 1 / (len(others) * SQUAD_WINDOW_DAYS), 'mine': mine}


def _squad_score(others, today):
    """
    [[minute, score]]: the productivity score of the other members, averaged over the days
    each was active in the last week. Private items stay out. None unless two of them were.
    """
    from board.views import _productivity_scores
    since = today - timedelta(days=SQUAD_WINDOW_DAYS)
    changes, days, who = Counter(), 0, set()
    for detail in UserDetail.objects.filter(user_id__in=others):
        member = detail.user_id
        active = sorted(d for d in _active_days(member, detail, today, False) if d >= since)
        if not active:
            continue
        scores = _productivity_scores(member, active, now=timezone.now())
        for day in active:
            before = 0
            for minute, value in _score_steps(member, detail, day, scores[day], today, False):
                changes[minute] += value - before
                before = value
        days += len(active)
        who.add(member)
    if len(who) < 2:
        return None
    out, total = [], 0
    for minute in sorted(changes):
        total += changes[minute]
        out.append([minute, round(total / days, 1)])
    return out


def race(user_id, detail, today, private=False, squad_id=None):
    from board.views import _productivity_scores
    active = _active_days(user_id, detail, today, private)
    scores = _productivity_scores(user_id, sorted(active | {today}), now=timezone.now(), include_private=private)

    def one(day):
        return {'date': day.isoformat(), 'points': day_points(user_id, detail, day, private),
                'score': _score_steps(user_id, detail, day, scores[day], today, private)}

    out = {**one(today), 'last': None, 'best': None, 'squad': None}
    # Last week's same weekday, else the latest day with something done
    for back in [7] + [d for d in range(1, FALLBACK_DAYS + 1) if d != 7]:
        day = today - timedelta(days=back)
        if day in active:
            out['last'] = one(day)
            break
    if active:
        out['best'] = one(max(active, key=lambda d: (scores[d]['total'], d)))
    if squad_id:
        out['squad'] = _squad(user_id, squad_id, detail, today)
    return out
