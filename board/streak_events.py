"""
What the streak did that the user hasn't been shown yet: it went up, a freeze
covered a missed day, or it broke. The client plays each once and acknowledges it,
so it plays once across the web app and the extension.
"""
from datetime import timedelta

from board.days import logical_today
from board.models import DaySummary
from board.streaks import COUNTS, _consecutive_counted, refresh_streak, today_is_met

LOOK_BACK_DAYS = 7      # how far back a first-time visit looks for a miss


def _week(user_id, today, met_today):
    rows = dict(DaySummary.objects.filter(user_id=user_id, date__gt=today - timedelta(days=7),
                                          date__lt=today).values_list('date', 'outcome'))
    out = []
    for i in range(6, -1, -1):
        d = today - timedelta(days=i)
        if d == today:
            state = 'met' if met_today else 'open'
        else:
            o = rows.get(d)
            state = 'met' if o in COUNTS else o or 'none'
        out.append({'date': d.isoformat(), 'state': state})
    return out


def pending_events(user_id):
    detail = refresh_streak(user_id)
    today = logical_today(user_id, detail=detail)
    seen = detail.streak_seen_through or today - timedelta(days=LOOK_BACK_DAYS + 1)
    met = today_is_met(user_id, today, detail)
    streak = detail.current_streak

    broke, frozen = None, []
    for d, outcome in DaySummary.objects.filter(user_id=user_id, date__gt=seen, date__lt=today) \
            .order_by('date').values_list('date', 'outcome'):
        if outcome == 'frozen':
            frozen.append(d)
        elif outcome == 'missed':
            lost = _consecutive_counted(user_id, d - timedelta(days=1))
            if lost:
                broke = {'type': 'broken', 'lost': lost, 'missed_on': d.isoformat(),
                         'saved': [x.isoformat() for x in frozen]}
                frozen = []

    events = []
    if broke:
        events.append(broke)
    before_today = streak - 1 if met and streak else streak
    if frozen and before_today:
        events.append({'type': 'freeze', 'dates': [x.isoformat() for x in frozen],
                       'streak': before_today, 'freezes_left': detail.freezes})
    if met and streak and detail.streak_up_seen != today:
        events.append({'type': 'up', 'from': streak - 1, 'to': streak})
    return {'events': events, 'today': today.isoformat(), 'streak': streak,
            'week': _week(user_id, today, met)}
