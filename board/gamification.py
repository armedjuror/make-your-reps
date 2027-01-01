"""
Gamification logic: points, levels, daily streak, achievements.
Call award_points() and update_daily_streak() on key user actions.
"""
from datetime import date, timedelta

from django.utils import timezone
from board.streaks import grant_freeze
from squads.scoping import visible_items

LEVELS = [
    (1, 'Newcomer',         0),
    (2, 'Consistent',       500),
    (3, 'Focused',          1500),
    (4, 'Disciplined',      3500),
    (5, 'Dedicated',        7000),
    (6, 'Unstoppable',      13000),
    (7, 'Elite',            22000),
    (8, 'Legend',           35000),
]

POINTS = {
    'habit':       10,
    'todo':        5,
    'journal':     10,
    'sleep':       5,
    'pomodoro':    15,
    'achievement': 50,
    'reset':       10,
    'xp':          1,    # exact amounts: award_points(user, 'xp', multiplier=n)
}


def get_level_info(total_points):
    """Return (level_num, level_name, current_threshold, next_threshold)."""
    level_num, level_name, threshold = LEVELS[0]
    next_threshold = LEVELS[1][2]
    for i, (num, name, pts) in enumerate(LEVELS):
        if total_points >= pts:
            level_num, level_name, threshold = num, name, pts
            next_threshold = LEVELS[i + 1][2] if i + 1 < len(LEVELS) else pts
    return level_num, level_name, threshold, next_threshold


def _compute_streak_multiplier(streak):
    return 1.2 if streak >= 7 else 1.0


def award_points(user_id, action, multiplier=1.0):
    """
    Award points for an action. Returns dict with points_awarded and new_achievements.
    action: 'habit' | 'todo' | 'journal' | 'sleep' | 'pomodoro' | 'achievement'
    """
    from board.models import UserDetail
    base = POINTS.get(action, 0)
    if base == 0:
        return {'points_awarded': 0, 'new_achievements': []}

    user_detail, _ = UserDetail.objects.get_or_create(user_id=user_id)
    streak_mult = _compute_streak_multiplier(user_detail.current_streak)
    points = round(base * multiplier * streak_mult)

    user_detail.total_points = max(0, user_detail.total_points + points)
    new_level, _, _, _ = get_level_info(user_detail.total_points)
    user_detail.level = new_level
    user_detail.save(update_fields=['total_points', 'level'])
    _reward_level(user_id)

    new_achievements = check_and_award_achievements(user_id)
    return {'points_awarded': points, 'new_achievements': new_achievements}


def deduct_points(user_id, action, multiplier=1.0):
    """
    Deduct points when an action is reversed (e.g. habit unmarked, todo unchecked).
    Returns dict with points_deducted (negative number).
    """
    from board.models import UserDetail
    base = POINTS.get(action, 0)
    if base == 0:
        return {'points_awarded': 0, 'new_achievements': []}

    user_detail, _ = UserDetail.objects.get_or_create(user_id=user_id)
    streak_mult = _compute_streak_multiplier(user_detail.current_streak)
    points = round(base * multiplier * streak_mult)

    user_detail.total_points = max(0, user_detail.total_points - points)
    new_level, _, _, _ = get_level_info(user_detail.total_points)
    user_detail.level = new_level
    user_detail.save(update_fields=['total_points', 'level'])

    return {'points_awarded': -points, 'new_achievements': []}


def update_daily_streak(user_id):
    """
    Mark user as active today and refresh the streak.
    Call on any meaningful action.

    The streak is no longer a counter bumped by actions: it is computed from the
    closed-day summaries (board.streaks), so idle days and freezes are handled
    in one place. This call records activity and refreshes the cached value.
    """
    from board.models import UserDetail
    from board.streaks import refresh_streak
    today = timezone.localdate()
    user_detail, _ = UserDetail.objects.get_or_create(user_id=user_id)
    if user_detail.last_active_date != today:
        user_detail.last_active_date = today
        user_detail.save(update_fields=['last_active_date'])
    refresh_streak(user_id)


def _reward_level(user_id):
    """One streak freeze for each level reached for the first time."""
    from board.models import UserDetail
    ud = UserDetail.objects.get(user_id=user_id)
    gained = ud.level - ud.freeze_level
    # The conditional update makes sure two requests can't both pay for the same level
    if gained > 0 and UserDetail.objects.filter(user_id=user_id, freeze_level=ud.freeze_level) \
            .update(freeze_level=ud.level):
        grant_freeze(user_id, gained)


def _unlock(user_id, key):
    """Unlock achievement by key. Returns achievement dict if newly unlocked, else None."""
    from board.models import Achievement, UserAchievement
    try:
        achievement = Achievement.objects.get(key=key)
    except Achievement.DoesNotExist:
        return None
    _, created = UserAchievement.objects.get_or_create(
        user_id=user_id, achievement=achievement
    )
    if created:
        # Award bonus points (no recursion — pass multiplier=1 directly)
        from board.models import UserDetail
        bonus = POINTS['achievement']
        ud, _ = UserDetail.objects.get_or_create(user_id=user_id)
        ud.total_points += bonus
        new_level, _, _, _ = get_level_info(ud.total_points)
        ud.level = new_level
        ud.save(update_fields=['total_points', 'level'])
        _reward_level(user_id)
        freeze = bool(grant_freeze(user_id))
        return {'key': key, 'name': achievement.name, 'icon': achievement.icon, 'points': bonus, 'freeze': freeze}
    return None


# Each trophy and its levels, in order: (achievement key, what is measured, target).
TROPHIES = [
    ('Daily streak', [('daily_streak_7', 'day_streak', 7), ('daily_streak_30', 'day_streak', 30), ('daily_streak_100', 'day_streak', 100)]),
    ('Habit streak', [('streak_7', 'habit_streak', 7), ('streak_30', 'habit_streak', 30), ('streak_100', 'habit_streak', 100)]),
    ('First rep', [('first_habit_done', 'habit_reps', 1)]),
    ('Habit builder', [('five_habits', 'habits', 5)]),
    ('Clean sweep', [('clean_sweep_7', 'sweep', 7)]),
    ('Tasks', [('first_todo_done', 'todos', 1), ('todos_100', 'todos', 100)]),
    ('Inbox zero', [('inbox_zero', 'inbox_zero', 1)]),
    ('Overachiever', [('overachiever', 'done_today', 10)]),
    ('Journal', [('first_journal', 'journal_days', 1), ('journal_10', 'journal_days', 10), ('journal_30', 'journal_days', 30)]),
    ('Sleep log', [('sleep_30_days', 'sleep_days', 30)]),
    ('Well rested', [('sleep_7_streak', 'sleep_streak', 7)]),
    ('Focus session', [('first_pomodoro', 'cycles_today', 1), ('deep_work', 'cycles_today', 8)]),
    ('Focus streak', [('focus_streak_7', 'focus_days', 7)]),
    ('Focus time', [('grind_1000_minutes', 'focus_minutes', 1000)]),
    ('Night owl', [('night_owl', 'night_cycles', 4)]),
    ('Early bird', [('early_bird', 'early_cycles', 4)]),
    ('Records', [('first_pr', 'prs', 1), ('prs_10', 'prs', 10)]),
    ('Friends', [('first_friend', 'friends', 1)]),
    ('Partner', [('accountability_accepted', 'partnerships', 1), ('three_partners', 'partnerships', 3)]),
    ('Collector', [('ten_achievements', 'badges', 10)]),
    ('Veteran', [('veteran', 'account_days', 365)]),
]


def trophy_board(user_id):
    """
    Trophies as the Progress page shows them: the level reached and how far to the
    next. Progress is the count so far against the next target.
    """
    from board.models import Achievement, UserAchievement
    stats = trophy_stats(user_id)
    info = {a.key: a for a in Achievement.objects.all()}
    won = dict(UserAchievement.objects.filter(user_id=user_id).values_list('achievement__key', 'unlocked_at'))
    out = []
    for name, levels in TROPHIES:
        levels = [lv for lv in levels if lv[0] in info]
        if not levels:
            continue
        top = max((i for i, lv in enumerate(levels) if lv[0] in won), default=-1)   # highest level held
        upcoming = levels[top + 1] if top + 1 < len(levels) else None
        shown = info[levels[max(top, 0)][0]]
        row = {'name': name, 'level': top + 1, 'levels': len(levels), 'key': shown.key, 'icon': shown.icon,
               'title': shown.name, 'unlocked_at': won[shown.key].isoformat() if top >= 0 else None, 'next': None}
        if upcoming:
            key, stat, target = upcoming
            row['next'] = {'title': info[key].name, 'description': info[key].description,
                           'have': min(stats.get(stat, 0), target), 'target': target}
        out.append(row)
    return out


def trophy_stats(user_id):
    """Where the user stands on everything a trophy measures."""
    from django.contrib.auth.models import User
    from board.models import (
        Habit, HabitStatus, HabitLog, Task, DailyData,
        Friend, AccountabilityPartner, AccountabilityPartnerStatus,
        UserDetail, UserAchievement, Achievement,
    )

    today = timezone.localdate()
    try:
        user = User.objects.get(pk=user_id)
    except User.DoesNotExist:
        return {}
    ud, _ = UserDetail.objects.get_or_create(user_id=user_id)
    stats = {}

    # ── Habits ──
    stats['habit_reps'] = HabitLog.objects.filter(habit__user_id=user_id, habit__is_system=False, is_done=True).count()

    # Private and system habits never feed achievements: an unlock toast would hint at them.
    active_habits = list(
        visible_items(user_id, Habit, squads=False).filter(status=HabitStatus.ACTIVE.value,
                             is_private=False, is_system=False).prefetch_related('habitlog_set')
    )
    stats['habits'] = len(active_habits)

    # Per-habit streaks (one shared context, logs prefetched)
    from board.streaks import StreakContext
    streak_ctx = StreakContext(user_id)
    best = 0
    for habit in active_habits:
        habit._streak_ctx = streak_ctx
        best = max(best, habit.current_streak)
    stats['habit_streak'] = best

    # Clean sweep: days in a row (up to 7) with every habit done
    sweep = 0
    if active_habits:
        for i in range(7):
            check_date = today - timedelta(days=i)
            due = [h for h in active_habits if not h.frequency or check_date.weekday() in h.frequency]
            if due:
                done_ids = set(HabitLog.objects.filter(
                    habit__in=due, date=check_date, is_done=True
                ).values_list('habit_id', flat=True))
                if set(h.id for h in due) != done_ids:
                    break
            sweep += 1
    stats['sweep'] = sweep

    # ── Todos ──
    total_done = visible_items(user_id, Task, squads=False).filter(is_deleted=False, is_done=True).count()
    stats['todos'] = total_done

    # Inbox zero: no pending tasks today
    pending = visible_items(user_id, Task, squads=False).filter(is_deleted=False, is_done=False).count()
    # Earned by finishing the list: deleting what was left doesn't count.
    stats['inbox_zero'] = 0
    if pending == 0:
        todos = visible_items(user_id, Task, squads=False)
        finished_today = todos.filter(is_deleted=False, is_done=True, updated_at__date=today).exists()
        dropped_today = todos.filter(is_deleted=True, is_done=False, updated_at__date=today).exists()
        stats['inbox_zero'] = int(finished_today and not dropped_today)

    # Overachiever: 10 todos done today
    done_today = visible_items(user_id, Task, squads=False).filter(is_deleted=False, is_done=True, updated_at__date=today
    ).count()
    stats['done_today'] = done_today

    # ── Journal ──
    journal_days = DailyData.objects.filter(
        user_id=user_id
    ).exclude(journal='').exclude(journal__isnull=True).count()
    stats['journal_days'] = journal_days

    # ── Sleep ──
    sleep_days = DailyData.objects.filter(
        user_id=user_id, sleep_hours__isnull=False
    ).count()
    stats['sleep_days'] = sleep_days

    # Well Rested: 8+ hours sleep for 7 consecutive days
    sleep_streak = 0
    for i in range(7):
        d = DailyData.objects.filter(
            user_id=user_id, date=today - timedelta(days=i), sleep_hours__gte=8
        ).first()
        if d:
            sleep_streak += 1
        else:
            break
    stats['sleep_streak'] = sleep_streak

    # ── Focus ──
    total_focus = DailyData.objects.filter(
        user_id=user_id
    ).values_list('focus_minutes', flat=True)
    total_focus_mins = sum(total_focus)
    stats['focus_minutes'] = total_focus_mins

    # Today's focus cycles: completed focus-mode cycles that earned focus time.
    # Older days (and the browser extension) only have minutes, at 25 min a cycle.
    from django.db.models import Sum
    from focus.models import FocusSession, FocusStatus
    today_data = DailyData.objects.filter(user_id=user_id, date=today).first()
    today_focus = today_data.focus_minutes if today_data else 0
    session_cycles = FocusSession.objects.filter(
        user_id=user_id, date=today, status=FocusStatus.COMPLETED, focus_minutes__gt=0,
    ).aggregate(n=Sum('completed_cycles'))['n'] or 0
    cycles_today = max(session_cycles, today_focus // 25)

    stats['cycles_today'] = cycles_today

    # Night Owl (12am to 6am) and Early Bird (before 9am): 4 cycles, judged by the hour now
    hour_now = timezone.localtime().hour
    stats['night_cycles'] = cycles_today if hour_now < 6 else 0
    stats['early_cycles'] = cycles_today if hour_now < 9 else 0

    # Focus streak: at least one full focus cycle a day for 7 consecutive days
    focus_streak_days = 0
    for i in range(7):
        day = today - timedelta(days=i)
        d = DailyData.objects.filter(user_id=user_id, date=day, focus_minutes__gte=25).first() or \
            FocusSession.objects.filter(user_id=user_id, date=day, status=FocusStatus.COMPLETED,
                                        focus_minutes__gt=0).first()
        if d:
            focus_streak_days += 1
        else:
            break
    stats['focus_days'] = focus_streak_days

    # ── Fitness: personal records from the workout player become achievements ──
    from fitness.models import WorkoutSession
    pr_count = sum(len((summary or {}).get('prs') or []) for summary in
                   WorkoutSession.objects.filter(user_id=user_id).exclude(summary={}).values_list('summary', flat=True))
    stats['prs'] = pr_count

    # ── Social ──
    stats['friends'] = Friend.objects.filter(user_id=user_id).count()
    stats['partnerships'] = AccountabilityPartner.objects.filter(
        partner_id=user_id, status=AccountabilityPartnerStatus.ACTIVE
    ).count()
    stats['day_streak'] = ud.current_streak
    stats['badges'] = UserAchievement.objects.filter(user_id=user_id).count()
    stats['account_days'] = (today - user.date_joined.date()).days
    return stats


def check_and_award_achievements(user_id):
    """Unlock every trophy level newly reached. Returns the list of new ones."""
    stats, new = trophy_stats(user_id), []
    if not stats:
        return new
    # Table order matters: 'badges' counts what was unlocked just before it
    for _, levels in TROPHIES:
        for key, stat, target in levels:
            if stat == 'badges':
                from board.models import UserAchievement
                stats['badges'] = UserAchievement.objects.filter(user_id=user_id).count()
            if stats[stat] >= target:
                result = _unlock(user_id, key)
                if result:
                    new.append(result)
    return new
