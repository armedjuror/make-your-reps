from calendar import monthrange
from datetime import date, datetime

from django.utils import timezone
from rest_framework import serializers

from board.models import (
    Habit, Task, TaskGroup, UserDetail, DailyData, HabitLog,
    RoutineEntry, ReadingListItem, TimelineEvent, SearchEngine,
    AccountabilityPartner, Friend, FriendRequest,
    Achievement, UserAchievement,
)
from squads.scoping import visible_items


def get_habit_log(habit, target_month, target_year):
    days_in_month = monthrange(target_year, target_month)[1]
    logs = {
        x.date.strftime('%Y-%m-%d'): {'is_done': x.is_done, "date": x.date.strftime('%d')}
        for x in
        HabitLog.objects.filter(
            habit=habit,
            date__year=target_year,
            date__month=target_month,
        ).order_by('date')
    }

    for i in range(1, days_in_month + 1):
        d = date(target_year, target_month, i)
        if str(d) not in logs:
            logs[d.strftime('%Y-%m-%d')] = {'is_done': False, "date": d.strftime('%d')}

    return dict(sorted(logs.items()))


class UserDetailSerializer(serializers.ModelSerializer):
    has_private_pin = serializers.SerializerMethodField()

    class Meta:
        model = UserDetail
        # The PIN hash never leaves the server. The freeze bank is earned, not set by the client.
        # The streak bookkeeping is the server's own; the client never reads or sets it
        exclude = ('created_at', 'updated_at', 'private_pin_hash', 'streak_seen_through', 'streak_up_seen', 'freeze_level',
                   'pin_reset_hash', 'pin_reset_expires', 'pin_reset_tries')
        read_only_fields = ['freezes']

    def get_has_private_pin(self, obj):
        return bool(obj.private_pin_hash)

    def validate_weekend_days(self, value):
        if any(not isinstance(d, int) or d < 0 or d > 6 for d in value) or len(set(value)) != len(value):
            raise serializers.ValidationError('weekend_days must be unique weekdays 0 (Mon) to 6 (Sun)')
        return sorted(value)

    def validate_travel_ramp_days(self, value):
        if value > 7:
            raise serializers.ValidationError('travel_ramp_days must be 7 or less')
        return value

    def validate_private_unlock_minutes(self, value):
        if not 1 <= value <= 120:
            raise serializers.ValidationError('private_unlock_minutes must be 1 to 120')
        return value


class TaskGroupSerializer(serializers.ModelSerializer):
    task_count = serializers.SerializerMethodField()
    pending_count = serializers.SerializerMethodField()

    class Meta:
        model = TaskGroup
        exclude = ('user',)
        read_only_fields = ['created_at', 'updated_at']

    # The list view annotates both counts; single objects fall back to a query
    def get_task_count(self, obj):
        if hasattr(obj, 'n_tasks'):
            return obj.n_tasks
        return obj.tasks.filter(is_deleted=False).count()

    def get_pending_count(self, obj):
        if hasattr(obj, 'n_pending'):
            return obj.n_pending
        return obj.tasks.filter(is_deleted=False, is_done=False).count()


class TaskSerializer(serializers.ModelSerializer):
    group_name = serializers.CharField(source='group.name', read_only=True, default=None)
    squad = serializers.SerializerMethodField()

    class Meta:
        model = Task
        exclude = ('user', 'is_deleted', 'updated_at')
        # Squad fields are set through the squads API only
        read_only_fields = ('board', 'completion_mode', 'assignee', 'completed_by')

    def get_squad(self, obj):
        from squads.items import squad_tag
        return squad_tag(obj.board) if obj.board_id else None

    @staticmethod
    def fast_list(tasks):
        """
        Same output as ``TaskSerializer(tasks, many=True).data`` for the list view, built
        directly: DRF's per-field machinery costs ~0.1 ms a row, which adds up on a long
        todo history.
        """
        from squads.items import squad_tag
        dt = serializers.DateTimeField().to_representation
        tags = {}
        out = []
        for t in tasks:
            if t.board_id not in tags:
                tags[t.board_id] = squad_tag(t.board) if t.board_id else None
            out.append({
                'id': t.id,
                'group_name': t.group.name if t.group_id else None,
                'squad': tags[t.board_id],
                'task_name': t.task_name,
                'deadline': dt(t.deadline) if t.deadline else None,
                'is_done': t.is_done,
                'completion_mode': t.completion_mode,
                'created_at': dt(t.created_at) if t.created_at else None,
                'board': t.board_id,
                'group': t.group_id,
                'assignee': t.assignee_id,
                'completed_by': t.completed_by_id,
            })
        return out


class DailyDataSerializer(serializers.ModelSerializer):
    class Meta:
        model = DailyData
        fields = '__all__'


class HabitLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = HabitLog
        fields = '__all__'


class HabitSerializer(serializers.ModelSerializer):
    stats = serializers.SerializerMethodField()
    remark = serializers.SerializerMethodField()
    on_light = serializers.ChoiceField(choices=['required', 'excused'], required=False)
    on_disrupted = serializers.ChoiceField(choices=['required', 'excused'], required=False)
    complete_when = serializers.ChoiceField(choices=['all', 'any'], required=False)
    step_count = serializers.SerializerMethodField()

    class Meta:
        model = Habit
        fields = ['id', 'habit', 'detail', 'identity', 'frequency',
                  'notify_at', 'status', 'created_at', 'stats', 'remark',
                  'on_light', 'on_disrupted', 'metric', 'current_stage', 'complete_when',
                  'is_private', 'private_reminder', 'step_count', 'squad', 'routine_links', 'kind']
        read_only_fields = ['created_at', 'user', 'kind']

    squad = serializers.SerializerMethodField()
    routine_links = serializers.SerializerMethodField()

    def get_routine_links(self, obj):
        """The routine block per routine type whose Done also logs this habit."""
        out = {'workday': None, 'holiday': None}
        for b in obj.routine_blocks.all():
            out[b.routine_type] = {'id': b.id, 'title': b.title, 'time': b.time.strftime('%H:%M')}
        return out

    def get_squad(self, obj):
        # A personal habit linked to a squad habit shows that squad's tag
        from squads.items import squad_tag_for_habit
        return squad_tag_for_habit(obj)

    def get_step_count(self, obj):
        # Uses the prefetch cache when the view provided one.
        return len(obj.steps.all())

    def _get_recent_logs(self, obj):
        """Get logs dict for the last 60 days, using prefetched data when available."""
        if hasattr(obj, 'recent_logs_prefetched'):
            return {
                x.date.strftime('%Y-%m-%d'): {'is_done': x.is_done, 'date': x.date}
                for x in obj.recent_logs_prefetched
            }
        now = timezone.localdate()
        start_date = now - timezone.timedelta(days=60)
        return {
            x.date.strftime('%Y-%m-%d'): {'is_done': x.is_done, 'date': x.date}
            for x in HabitLog.objects.filter(
                habit=obj, date__gte=start_date, date__lte=now
            ).order_by('date')
        }

    def _get_stats(self, obj):
        """Compute stats once and cache on the object to avoid double work."""
        if hasattr(obj, '_cached_stats'):
            return obj._cached_stats

        # Total reps: use annotation from view queryset if available, else query
        if hasattr(obj, 'total_reps_count'):
            total_reps = obj.total_reps_count
        else:
            total_reps = HabitLog.objects.filter(habit=obj, is_done=True).count()

        now = timezone.localdate()
        recent_logs = self._get_recent_logs(obj)

        # Month grid: the asked-for month (context 'month' = (year, month)) or this one
        year, month = self.context.get('month') or (now.year, now.month)
        if hasattr(obj, 'month_logs_prefetched'):
            logs = self._build_month_logs(obj.month_logs_prefetched, month, year)
        elif hasattr(obj, 'recent_logs_prefetched') and (year, month) == (now.year, now.month):
            logs = self._build_month_logs(obj.recent_logs_prefetched, month, year)
        else:
            logs = get_habit_log(obj, month, year)

        obj._cached_stats = {
            'streak': obj.current_streak,
            'max_streak': obj.max_streak,
            'total_reps': total_reps,
            'logs': logs,
            'recent_logs': recent_logs,
        }
        return obj._cached_stats

    def _build_month_logs(self, prefetched_logs, target_month, target_year):
        """Build the full-month log dict from already-prefetched logs."""
        days_in_month = monthrange(target_year, target_month)[1]
        logs = {}
        for x in prefetched_logs:
            if x.date.year == target_year and x.date.month == target_month:
                logs[x.date.strftime('%Y-%m-%d')] = {'is_done': x.is_done, 'date': x.date.strftime('%d')}
        for i in range(1, days_in_month + 1):
            d = date(target_year, target_month, i)
            key = d.strftime('%Y-%m-%d')
            if key not in logs:
                logs[key] = {'is_done': False, 'date': d.strftime('%d')}
        return dict(sorted(logs.items()))

    def get_stats(self, obj):
        return self._get_stats(obj)

    def get_remark(self, obj):
        """
        Generate motivational coaching messages based on habit performance
        """
        stats = self._get_stats(obj)
        total_reps = stats['total_reps']
        streak = stats['streak']
        recent_logs = stats.get('recent_logs', {})

        now = timezone.localdate()
        created_date = obj.created_at.date()
        days_since_creation = (now - created_date).days

        # Get recent activity pattern
        last_done_date = self._get_last_done_date(recent_logs)
        missed_days = self._get_consecutive_missed_days(recent_logs)

        # Priority-based messaging system
        message = self._get_priority_message(
            total_reps=total_reps,
            streak=streak,
            max_streak=stats['max_streak'],
            days_since_creation=days_since_creation,
            missed_days=missed_days,
            last_done_date=last_done_date,
            now=now
        )

        return message

    def _get_last_done_date(self, logs):
        """Find the most recent date when habit was completed"""
        for date_str, log in sorted(logs.items(), reverse=True):
            if log.get('is_done', False):
                return datetime.strptime(date_str, "%Y-%m-%d").date()
        return None

    def _get_consecutive_missed_days(self, logs):
        """Count consecutive days missed from today backwards"""
        today = timezone.localdate()
        missed_count = 0

        # Sort logs by date in reverse order (most recent first)
        sorted_logs = sorted(logs.items(), key=lambda x: x[0], reverse=True)

        for date_str, log in sorted_logs:
            log_date = datetime.strptime(date_str, "%Y-%m-%d").date()
            if log_date > today:
                continue
            if not log.get('is_done', False):
                missed_count += 1
            else:
                break

        return missed_count

    def _get_priority_message(self, total_reps, streak, max_streak, days_since_creation,
                              missed_days, last_done_date, now):
        """
        Generate messages based on priority hierarchy.
        Priority: Streak consistency > Recovery from breaks > Milestone celebrations
        """

        # 1. First-time user with no reps
        if total_reps == 0:
            if days_since_creation == 0:
                return "🌟 Welcome to your journey! Take the first step today - every expert was once a beginner."
            elif days_since_creation <= 3:
                return "💪 Let's start small! Just one rep today can build momentum for tomorrow."
            elif days_since_creation <= 7:
                return "🎯 It's been a few days - let's make today count! Small actions lead to big changes."
            else:
                return "🔧 It seems like this habit might be too challenging right now. Consider adjusting it to something smaller and more manageable."

        # 2. Active streak - celebrate and maintain
        if streak > 0:
            if streak >= 30:
                return f"🔥 {streak}-day streak! You're unstoppable! This is who you are now - keep being amazing!"
            elif streak >= 21:
                return f"💎 {streak}-day streak! You're in the habit formation zone. You're becoming the person you want to be!"
            elif streak >= 14:
                return f"⭐ {streak}-day streak! Two weeks of consistency - you're building something real here!"
            elif streak >= 7:
                return f"🚀 {streak}-day streak! One full week! You're proving consistency is your superpower!"
            elif streak >= 3:
                return f"💪 {streak}-day streak! Keep it going - you're building momentum!"
            else:
                return f"✨ {streak}-day streak! Every day counts. Let's keep this going!"

        # 3. Streak broken - use max_streak and missed_days to recover
        if streak == 0 and max_streak > 0:
            if missed_days == 1:
                if max_streak >= 14:
                    return f"⚡ You built a {max_streak}-day streak before! One missed day doesn't erase that. Bounce back today!"
                elif max_streak >= 7:
                    return f"🔄 You had a {max_streak}-day streak! Don't let one day become two. Get back on track now!"
                else:
                    return f"🎯 You missed yesterday, but you've done this {max_streak} days before. Start a new streak today!"

            elif missed_days == 2:
                if max_streak >= 14:
                    return f"🚨 Don't let 2 days become a week! You built a {max_streak}-day streak - you can do it again. Start NOW!"
                else:
                    return "⚠️ Two days missed - this is the critical moment! Don't let it become three. One rep today resets everything!"

            elif missed_days >= 3:
                if max_streak >= 21:
                    return f"💪 You once had a {max_streak}-day streak - that person is still you! Begin again today, one rep at a time."
                elif max_streak >= 7:
                    return f"🌱 Remember your {max_streak}-day streak? You've proven you can do this. Fresh start today!"
                else:
                    return f"🔄 You've completed this habit {total_reps} times before. Today is day one of your comeback story!"

        # 4. No streak and no max_streak - use reps to motivate
        if streak == 0 and max_streak == 0:
            if missed_days >= 2:
                return "🔄 Don't let two days become a habit! Today is a fresh start - one rep is all it takes to begin your streak!"
            elif missed_days == 1:
                return "🎯 You missed yesterday, but today is a new opportunity. Start your streak today!"
            else:
                # First attempt after creation
                return "🌟 Let's build your first streak! One day at a time, one rep at a time."

        # 5. Total reps milestones (secondary - when not covered by streak logic)
        if total_reps >= 100:
            if streak == 0:
                return f"🎉 You've done this {total_reps} times! That's proof you can build consistency. Start a fresh streak today!"
            else:
                return f"🏆 {total_reps} total reps AND a {streak}-day streak! You're crushing it! Consider hallmarking this habit!"

        elif total_reps >= 50:
            if streak == 0:
                return f"🌟 {total_reps} reps completed! You know how to do this. Time to build a streak that matches your effort!"
            else:
                return f"💫 {total_reps} reps with a {streak}-day streak! Consider hallmarking and starting a new challenge!"


# ──────────────────────────────────────
# New Serializers
# ──────────────────────────────────────

class RoutineEntrySerializer(serializers.ModelSerializer):
    habit_name = serializers.SerializerMethodField()

    class Meta:
        model = RoutineEntry
        exclude = ('user',)
        read_only_fields = ['created_at', 'updated_at', 'habit']   # linked from the habit's settings

    def get_habit_name(self, obj):
        h = obj.habit
        return h.habit if h and h.status == 'active' else None


class ReadingListItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = ReadingListItem
        exclude = ('user',)
        read_only_fields = ['created_at', 'updated_at']


class TimelineEventSerializer(serializers.ModelSerializer):
    # Task group for todo events, so the timeline can show and filter by it
    group = serializers.SerializerMethodField()
    # Squad (or challenge) tag for squad todos and linked habits / trackers
    squad = serializers.SerializerMethodField()

    class Meta:
        model = TimelineEvent
        exclude = ('user',)
        read_only_fields = ['created_at', 'updated_at']

    @staticmethod
    def preload(events, context, user_id):
        """Fill the group / squad-tag caches for a page of events in a few queries, not one per event."""
        from squads import items as squad_items
        from board.models import Habit, Metric, Task
        refs = {'Task': set(), 'Habit': set(), 'Metric': set()}
        todo_ids = set()
        for ev in events:
            ref = ev.reference or {}
            model, ref_id = ref.get('model'), ref.get('id')
            if model in refs and isinstance(ref_id, int) and not isinstance(ref_id, bool):
                refs[model].add(ref_id)
                if model == 'Task' and ev.event_type == 'todo':
                    todo_ids.add(ref_id)
        groups = context.setdefault('_task_groups', {})
        if todo_ids:
            rows = {r['id']: r for r in visible_items(user_id, Task).filter(pk__in=todo_ids)
                    .values('id', 'group_id', 'group__name')}
            for i in todo_ids:
                r = rows.get(i)
                groups[i] = {'id': r['group_id'], 'name': r['group__name']} if r and r['group_id'] else None
        tags = context.setdefault('_squad_tags', {})
        loaders = {
            'Task': (lambda ids: Task.objects.filter(pk__in=ids).select_related('board'),
                     lambda row: squad_items.squad_tag(row.board)),
            'Habit': (lambda ids: Habit.objects.filter(pk__in=ids).select_related('linked_squad_habit__board'),
                      squad_items.squad_tag_for_habit),
            'Metric': (lambda ids: Metric.objects.filter(pk__in=ids).select_related('linked_squad_tracker__board'),
                       squad_items.squad_tag_for_metric),
        }
        for model, ids in refs.items():
            if not ids:
                continue
            load, tag_of = loaders[model]
            rows = {row.pk: row for row in load(ids)}
            for i in ids:
                tags[(model, i)] = tag_of(rows[i]) if i in rows else None

    def get_group(self, obj):
        ref = obj.reference or {}
        if obj.event_type != 'todo' or ref.get('model') != 'Task' or not ref.get('id'):
            return None
        from board.models import Task
        cache = self.context.setdefault('_task_groups', {})
        if ref['id'] not in cache:
            scope = self.context.get('_task_scope')
            if scope is None or scope[0] != obj.user_id:
                scope = self.context['_task_scope'] = (obj.user_id, visible_items(obj.user_id, Task))
            row = scope[1].filter(pk=ref['id']).values('group_id', 'group__name').first()
            cache[ref['id']] = ({'id': row['group_id'], 'name': row['group__name']}
                                if row and row['group_id'] else None)
        return cache[ref['id']]

    def get_squad(self, obj):
        ref = obj.reference or {}
        model, ref_id = ref.get('model'), ref.get('id')
        if model not in ('Task', 'Habit', 'Metric') or not ref_id:
            return None
        cache = self.context.setdefault('_squad_tags', {})
        key = (model, ref_id)
        if key not in cache:
            from squads import items as squad_items
            from board.models import Habit, Metric, Task
            tag = None
            if model == 'Task':
                row = Task.objects.filter(pk=ref_id).select_related('board').first()
                tag = squad_items.squad_tag(row.board) if row else None
            elif model == 'Habit':
                row = Habit.objects.filter(pk=ref_id).select_related('linked_squad_habit__board').first()
                tag = squad_items.squad_tag_for_habit(row) if row else None
            else:
                row = Metric.objects.filter(pk=ref_id).select_related('linked_squad_tracker__board').first()
                tag = squad_items.squad_tag_for_metric(row) if row else None
            cache[key] = tag
        return cache[key]


class SearchEngineSerializer(serializers.ModelSerializer):
    class Meta:
        model = SearchEngine
        fields = '__all__'


class AccountabilityPartnerSerializer(serializers.ModelSerializer):
    partner_name = serializers.SerializerMethodField()
    habit_name = serializers.CharField(source='habit.habit', read_only=True)
    owner_name = serializers.SerializerMethodField()

    class Meta:
        model = AccountabilityPartner
        fields = ['id', 'habit', 'habit_name', 'partner', 'partner_name', 'owner_name',
                  'invited_email', 'status', 'created_at']
        read_only_fields = ['created_at', 'status']

    def get_partner_name(self, obj):
        if obj.partner:
            return obj.partner.get_full_name() or obj.partner.username
        return obj.invited_email

    def get_owner_name(self, obj):
        owner = obj.habit.user
        return owner.get_full_name() or owner.username


class FriendSerializer(serializers.ModelSerializer):
    friend_name = serializers.SerializerMethodField()
    friend_username = serializers.CharField(source='friend.username', read_only=True)
    friend_email = serializers.EmailField(source='friend.email', read_only=True)

    class Meta:
        model = Friend
        fields = ['id', 'friend', 'friend_name', 'friend_username', 'friend_email', 'created_at']
        read_only_fields = ['created_at']

    def get_friend_name(self, obj):
        return obj.friend.get_full_name() or obj.friend.username


class FriendRequestSerializer(serializers.ModelSerializer):
    from_user_name = serializers.SerializerMethodField()
    to_user_name = serializers.SerializerMethodField()

    class Meta:
        model = FriendRequest
        fields = ['id', 'from_user', 'from_user_name', 'to_user', 'to_user_name', 'status', 'created_at']
        read_only_fields = ['created_at', 'status', 'from_user', 'to_user']

    def get_from_user_name(self, obj):
        return obj.from_user.get_full_name() or obj.from_user.username

    def get_to_user_name(self, obj):
        if obj.to_user is None:
            return obj.invited_email or 'Invited user'
        return obj.to_user.get_full_name() or obj.to_user.username


class AchievementSerializer(serializers.ModelSerializer):
    unlocked = serializers.SerializerMethodField()
    unlocked_at = serializers.SerializerMethodField()

    class Meta:
        model = Achievement
        fields = ['id', 'key', 'name', 'description', 'icon', 'category', 'unlocked', 'unlocked_at']

    def get_unlocked(self, obj):
        request_user_id = self.context.get('user_id')
        if not request_user_id:
            return False
        return UserAchievement.objects.filter(user_id=request_user_id, achievement=obj).exists()

    def get_unlocked_at(self, obj):
        request_user_id = self.context.get('user_id')
        if not request_user_id:
            return None
        ua = UserAchievement.objects.filter(user_id=request_user_id, achievement=obj).first()
        return ua.unlocked_at.isoformat() if ua else None