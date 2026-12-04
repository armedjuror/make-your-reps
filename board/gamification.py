"""
Gamification logic: points, levels, daily streak, achievements.
Call award_points() and update_daily_streak() on key user actions.
"""
from datetime import date, timedelta

from django.utils import timezone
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
        return {'key': key, 'name': achievement.name, 'icon': achievement.icon, 'points': bonus}
    return None


def check_and_award_achievements(user_id):
    """Check all achievement conditions and unlock any newly earned ones. Returns list of new achievements."""
    from django.contrib.auth.models import User
    from board.models import (
        Habit, HabitStatus, HabitLog, Task, DailyData,
        Friend, AccountabilityPartner, AccountabilityPartnerStatus,
        UserDetail, UserAchievement, Achievement,
    )

    new = []
    today = timezone.localdate()

    try:
        user = User.objects.get(pk=user_id)
    except User.DoesNotExist:
        return new

    ud, _ = UserDetail.objects.get_or_create(user_id=user_id)

    def unlock(key):
        result = _unlock(user_id, key)
        if result:
            new.append(result)

    # ── Habits ──
    done_habits = HabitLog.objects.filter(habit__user_id=user_id, habit__is_system=False, is_done=True)
    if done_habits.exists():
        unlock('first_habit_done')

    # Private and system habits never feed achievements: an unlock toast would hint at them.
    active_habits = list(
        visible_items(user_id, Habit, squads=False).filter(status=HabitStatus.ACTIVE.value,
                             is_private=False, is_system=False).prefetch_related('habitlog_set')
    )
    if len(active_habits) >= 5:
        unlock('five_habits')

    # Per-habit streaks (one shared context, logs prefetched)
    from board.streaks import StreakContext
    streak_ctx = StreakContext(user_id)
    for habit in active_habits:
        habit._streak_ctx = streak_ctx
        streak = habit.current_streak
        if streak >= 7:
            unlock('streak_7')
        if streak >= 30:
            unlock('streak_30')
        if streak >= 100:
            unlock('streak_100')

    # Clean sweep: all habits done for each of last 7 days
    if active_habits:
        all_sweep = True
        for i in range(7):
            check_date = today - timedelta(days=i)
            weekday = check_date.weekday()
            due = [h for h in active_habits if not h.frequency or weekday in h.frequency]
            if not due:
                continue
            done_ids = set(HabitLog.objects.filter(
                habit__in=due, date=check_date, is_done=True
            ).values_list('habit_id', flat=True))
            if set(h.id for h in due) != done_ids:
                all_sweep = False
                break
        if all_sweep:
            unlock('clean_sweep_7')

    # ── Todos ──
    total_done = visible_items(user_id, Task, squads=False).filter(is_deleted=False, is_done=True).count()
    if total_done >= 1:
        unlock('first_todo_done')
    if total_done >= 100:
        unlock('todos_100')

    # Inbox zero: no pending tasks today
    pending = visible_items(user_id, Task, squads=False).filter(is_deleted=False, is_done=False).count()
    if total_done > 0 and pending == 0:
        unlock('inbox_zero')

    # Overachiever: 10 todos done today
    done_today = visible_items(user_id, Task, squads=False).filter(is_deleted=False, is_done=True, updated_at__date=today
    ).count()
    if done_today >= 10:
        unlock('overachiever')

    # ── Journal ──
    journal_days = DailyData.objects.filter(
        user_id=user_id
    ).exclude(journal='').exclude(journal__isnull=True).count()
    if journal_days >= 1:
        unlock('first_journal')
    if journal_days >= 10:
        unlock('journal_10')
    if journal_days >= 30:
        unlock('journal_30')

    # ── Sleep ──
    sleep_days = DailyData.objects.filter(
        user_id=user_id, sleep_hours__isnull=False
    ).count()
    if sleep_days >= 30:
        unlock('sleep_30_days')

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
    if sleep_streak >= 7:
        unlock('sleep_7_streak')

    # ── Focus ──
    total_focus = DailyData.objects.filter(
        user_id=user_id
    ).values_list('focus_minutes', flat=True)
    total_focus_mins = sum(total_focus)
    if total_focus_mins >= 1000:
        unlock('grind_1000_minutes')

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

    if cycles_today >= 1:
        unlock('first_pomodoro')
    if cycles_today >= 8:
        unlock('deep_work')

    # Night Owl: 4 cycles between 12am–6am — tracked via focus_minutes logged during those hours
    # We approximate: if focus logged today and current hour is in 0-5
    hour_now = timezone.now().hour
    if 0 <= hour_now < 6 and cycles_today >= 4:
        unlock('night_owl')

    # Early Bird: 4 cycles before 9am
    if hour_now < 9 and cycles_today >= 4:
        unlock('early_bird')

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
    if focus_streak_days >= 7:
        unlock('focus_streak_7')

    # ── Fitness: personal records from the workout player become achievements ──
    from fitness.models import WorkoutSession
    pr_count = sum(len((summary or {}).get('prs') or []) for summary in
                   WorkoutSession.objects.filter(user_id=user_id).exclude(summary={}).values_list('summary', flat=True))
    if pr_count >= 1:
        unlock('first_pr')
    if pr_count >= 10:
        unlock('prs_10')

    # ── Social ──
    if Friend.objects.filter(user_id=user_id).exists():
        unlock('first_friend')

    active_partnerships = AccountabilityPartner.objects.filter(
        partner_id=user_id, status=AccountabilityPartnerStatus.ACTIVE
    ).count()
    if active_partnerships >= 3:
        unlock('three_partners')

    if AccountabilityPartner.objects.filter(
        partner_id=user_id, status=AccountabilityPartnerStatus.ACTIVE
    ).exists():
        unlock('accountability_accepted')

    # ── Daily Streak ──
    if ud.current_streak >= 7:
        unlock('daily_streak_7')
    if ud.current_streak >= 30:
        unlock('daily_streak_30')
    if ud.current_streak >= 100:
        unlock('daily_streak_100')

    # ── Meta ──
    unlocked_count = UserAchievement.objects.filter(user_id=user_id).count()
    if unlocked_count >= 10:
        unlock('ten_achievements')

    account_age = (today - user.date_joined.date()).days
    if account_age >= 365:
        unlock('veteran')

    return new
