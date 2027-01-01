import logging
import os
import re
from calendar import monthrange
from datetime import date, datetime, time, timedelta

from django.views.decorators.cache import never_cache

from django.contrib.auth.models import User
from django.db.models import Count, F, Prefetch, Q
from django.shortcuts import render, redirect
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from board.models import (
    Task, TaskGroup, DailyData, UserDetail, Habit, HabitStatus, HabitLog,
    RoutineEntry, ReadingListItem, TimelineEvent, TimelineEventType, SearchEngine,
    AccountabilityPartner, AccountabilityPartnerStatus,
    Friend, FriendRequest, FriendRequestStatus,
    Achievement, UserAchievement, Feedback, Metric, HabitStepLog,
)
from board.serializers import (
    TaskSerializer, TaskGroupSerializer, DailyDataSerializer, UserDetailSerializer, HabitSerializer,
    HabitLogSerializer, RoutineEntrySerializer, ReadingListItemSerializer,
    TimelineEventSerializer, SearchEngineSerializer,
    AccountabilityPartnerSerializer, FriendSerializer, FriendRequestSerializer,
    AchievementSerializer,
)
from main.config_manager import get_config
from main.utils import NoDestroyViewSet, AuthenticatedModelViewSet
from board.tasks import generate_timeline_for_new_item
from board.gamification import award_points, deduct_points, update_daily_streak
from board.models import GoogleCalendarToken, LinkedCalendar
from board import privacy
from board.days import (
    block_event, checkin_event, day_payload, get_detail, logical_today, needs_checkin, resolve_day,
)
from board.streaks import StreakContext, refresh_streak
from squads.scoping import visible_items


# ──────────────────────────────────────
# Social feature helpers
# ──────────────────────────────────────

def _accept_friend_request(freq):
    """Create Friend records in both directions, mark request accepted, notify requester."""
    Friend.objects.get_or_create(user=freq.from_user, friend=freq.to_user)
    Friend.objects.get_or_create(user=freq.to_user, friend=freq.from_user)
    freq.status = FriendRequestStatus.ACCEPTED
    freq.save()
    # Clear action buttons on timeline event
    TimelineEvent.objects.filter(
        user=freq.to_user,
        event_type=TimelineEventType.FRIEND_REQUEST,
        reference__model='FriendRequest',
        reference__id=freq.id,
    ).update(action=None)
    # Notify requester
    acceptor_name = freq.to_user.get_full_name() or freq.to_user.username
    TimelineEvent.objects.create(
        user=freq.from_user,
        timestamp=timezone.now(),
        event_type=TimelineEventType.FRIEND_REQUEST,
        event=f"{acceptor_name} accepted your friend request",
        reference={'model': 'FriendRequest', 'id': freq.id, 'type': 'accepted'},
        action=None,
    )


def _move_partner_checks(habit):
    """The habit's reminder moved: move partners' unanswered check cards from today on."""
    ap_ids = list(AccountabilityPartner.objects.filter(habit=habit).values_list('id', flat=True))
    if not ap_ids:
        return
    events = TimelineEvent.objects.filter(
        event_type=TimelineEventType.ACCOUNTABILITY_HABIT, reference__model='AccountabilityPartner',
        reference__id__in=ap_ids, reference__type='monitor', action_response__isnull=True,
        timestamp__date__gte=timezone.localdate(),
    )
    at = partner_check_time(habit)
    for ev in events:
        local = timezone.localtime(ev.timestamp)
        ev.timestamp = timezone.make_aware(datetime.combine(local.date(), at))
        ev.save(update_fields=['timestamp'])


def _clear_partner_habit_events(habit_id):
    """Remove every partner-facing timeline entry tied to this habit (monitor/done/etc)."""
    ap_ids = list(AccountabilityPartner.objects.filter(habit_id=habit_id).values_list('id', flat=True))
    if not ap_ids:
        return
    TimelineEvent.objects.filter(
        event_type=TimelineEventType.ACCOUNTABILITY_HABIT,
        reference__model='AccountabilityPartner',
        reference__id__in=ap_ids,
    ).delete()


def partner_check_time(habit):
    """The partner's check card shows 10 minutes after the habit's own reminder (08:00 if it has none)."""
    if not habit.notify_at:
        return time(8, 0)
    return (datetime.combine(datetime(2000, 1, 1), habit.notify_at) + timedelta(minutes=10)).time()


def _create_partner_habit_entry(ap, target_date):
    """Create the daily monitoring timeline entry for an accountability partner."""
    if not ap.partner or ap.habit.status != HabitStatus.ACTIVE.value:
        return
    owner_name = ap.habit.user.get_full_name() or ap.habit.user.username
    timestamp = timezone.make_aware(datetime.combine(target_date, partner_check_time(ap.habit)))
    exists = TimelineEvent.objects.filter(
        user=ap.partner,
        event_type=TimelineEventType.ACCOUNTABILITY_HABIT,
        reference__model='AccountabilityPartner',
        reference__id=ap.id,
        reference__type='monitor',
        timestamp__date=target_date,
    ).exists()
    if not exists:
        TimelineEvent.objects.create(
            user=ap.partner,
            timestamp=timestamp,
            event_type=TimelineEventType.ACCOUNTABILITY_HABIT,
            event=f"Check on {owner_name}'s habit: {ap.habit.habit}",
            reference={'model': 'AccountabilityPartner', 'id': ap.id, 'type': 'monitor'},
            action={'check': [True, False], 'remind': [True, False]},
        )


def _accept_accountability_invite(ap, user_id):
    """Accept an accountability partner invite: activate, create today's monitoring entry, notify owner."""
    ap.status = AccountabilityPartnerStatus.ACTIVE
    ap.save()
    # Clear action buttons on invite timeline event
    TimelineEvent.objects.filter(
        user_id=user_id,
        event_type=TimelineEventType.ACCOUNTABILITY_INVITE,
        reference__model='AccountabilityPartner',
        reference__id=ap.id,
    ).update(action=None)
    # Create today's monitoring entry
    _create_partner_habit_entry(ap, timezone.localdate())
    # Notify habit owner
    partner_name = ap.partner.get_full_name() or ap.partner.username
    TimelineEvent.objects.create(
        user=ap.habit.user,
        timestamp=timezone.now(),
        event_type=TimelineEventType.ACCOUNTABILITY_INVITE,
        event=f"{partner_name} accepted your accountability partner request for: {ap.habit.habit}",
        reference={'model': 'AccountabilityPartner', 'id': ap.id, 'type': 'accepted'},
        action=None,
    )


def _invite_email_html(title, body_text, accept_url, button_label):
    """Return a minimal HTML email with an accept button."""
    return f"""
<html><body style="font-family:sans-serif;color:#333;max-width:600px;margin:0 auto;padding:24px">
<h2 style="margin-bottom:8px">{title}</h2>
<p style="line-height:1.6">{body_text}</p>
<p style="margin-top:32px">
  <a href="{accept_url}"
     style="background:#98753f;color:#fff;text-decoration:none;padding:12px 24px;border-radius:6px;font-weight:bold;display:inline-block">
    {button_label}
  </a>
</p>
<p style="margin-top:32px;font-size:13px;color:#888">
  If the button doesn't work, copy and paste this link:<br>
  <a href="{accept_url}" style="color:#98753f">{accept_url}</a>
</p>
<p style="margin-top:24px;font-size:13px;color:#888">— The Make Your Reps Team</p>
</body></html>
"""


def _send_accountability_email(to_email, owner_name, habit_name, token, site_url):
    """Send an email invite to a non-registered user."""
    from django.core.mail import EmailMultiAlternatives
    from django.conf import settings

    accept_url = f"{site_url}accept-invite/{token}/"
    subject = f"{owner_name} invited you as an accountability partner on Make Your Reps"
    plain = (
        f"Hi,\n\n"
        f"{owner_name} has invited you to be their accountability partner "
        f"for the habit: \"{habit_name}\"\n\n"
        f"Accept the invite here: {accept_url}\n\n"
        f"— The Make Your Reps Team"
    )
    html = _invite_email_html(
        title=f"{owner_name} invited you as an accountability partner",
        body_text=f"{owner_name} wants you to be their accountability partner for the habit: <strong>{habit_name}</strong>.<br>Sign up (or log in) to accept.",
        accept_url=accept_url,
        button_label="Accept Invite",
    )
    msg = EmailMultiAlternatives(
        subject=subject,
        body=plain,
        from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', 'Make Your Reps <noreply@makeyourreps.com>'),
        to=[to_email],
    )
    msg.attach_alternative(html, "text/html")
    msg.send(fail_silently=True)


def _send_friend_request_email(to_email, from_name, token, site_url):
    """Send a friend-request email to a non-registered user."""
    from django.core.mail import EmailMultiAlternatives
    from django.conf import settings

    accept_url = f"{site_url}accept-invite/{token}/"
    subject = f"{from_name} sent you a friend request on Make Your Reps"
    plain = (
        f"Hi,\n\n"
        f"{from_name} has sent you a friend request on Make Your Reps.\n\n"
        f"Accept the request here: {accept_url}\n\n"
        f"— The Make Your Reps Team"
    )
    html = _invite_email_html(
        title=f"{from_name} sent you a friend request",
        body_text=f"{from_name} wants to connect with you on Make Your Reps.<br>Sign up (or log in) to accept.",
        accept_url=accept_url,
        button_label="Accept Friend Request",
    )
    msg = EmailMultiAlternatives(
        subject=subject,
        body=plain,
        from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', 'Make Your Reps <noreply@makeyourreps.com>'),
        to=[to_email],
    )
    msg.attach_alternative(html, "text/html")
    msg.send(fail_silently=True)


# ──────────────────────────────────────
# Page Views
# ──────────────────────────────────────

@never_cache
def dashboard(request):
    """Single unified dashboard view serving all panes. Never cached, so it always matches the current JS."""
    if request.user.is_authenticated:
        return render(request, 'board/dashboard.html')
    else:
        return redirect('/')


def journals(request):
    """Redirect legacy journals URL to dashboard with journals pane."""
    if request.user.is_authenticated:
        return redirect('/board/#journals')
    else:
        return redirect('/')


# ──────────────────────────────────────
# Existing ViewSets (modified)
# ──────────────────────────────────────

class UserDetailView(APIView):
    def get(self, request):
        user_id = request.session.get('user_id')
        if not user_id:
            return Response({'status': 'failed', 'error': 'Not authenticated'}, status=401)
        user_detail, _ = UserDetail.objects.get_or_create(user_id=user_id)
        return Response({
            'status': 'success',
            'data': {
                **UserDetailSerializer(user_detail).data,
                'first_name': user_detail.user.first_name,
                'last_name': user_detail.user.last_name,
                'email': user_detail.user.email,
            }
        })

    def put(self, request):
        user_id = request.session.get('user_id')
        if not user_id:
            return Response({'status': 'failed', 'error': 'Not authenticated'}, status=401)
        user_detail, _ = UserDetail.objects.get_or_create(user_id=user_id)

        # Handle User model name fields separately
        name_fields = {}
        if 'first_name' in request.data:
            name_fields['first_name'] = request.data['first_name']
        if 'last_name' in request.data:
            name_fields['last_name'] = request.data['last_name']
        if name_fields:
            User.objects.filter(pk=user_id).update(**name_fields)

        slip_metric = request.data.get('slip_metric')
        if slip_metric and not visible_items(user_id, Metric, squads=False).filter(pk=slip_metric).exists():
            return Response({'status': 'failed', 'error': 'Metric not found'}, status=status.HTTP_404_NOT_FOUND)
        journal_habit = request.data.get('journal_habit')
        if journal_habit and not visible_items(user_id, Habit, squads=False).filter(pk=journal_habit, is_system=False).exists():
            return Response({'status': 'failed', 'error': 'Habit not found'}, status=status.HTTP_404_NOT_FOUND)
        serializer = UserDetailSerializer(user_detail, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return Response({
                'status': 'success',
                'data': serializer.data
            })
        return Response({
            'status': 'failed',
            'error': serializer.errors
        }, status=status.HTTP_400_BAD_REQUEST)


class DashboardConfigView(APIView):
    def get(self, request):
        if not request.session.get('user_id'):
            return Response({'status': 'failed', 'error': 'Not authenticated'}, status=401)
        configs = get_config().get_all()
        return Response({
            'status': 'success',
            'data': {
                'greetings': {
                    'night': configs.get('board_greetings_night', []),
                    'morning': configs.get('board_greetings_morning', []),
                    'afternoon': configs.get('board_greetings_afternoon', []),
                    'evening': configs.get('board_greetings_evening', []),
                },
                'messages': {
                    'night': configs.get('board_messages_night', []),
                    'morning': configs.get('board_messages_morning', []),
                    'afternoon': configs.get('board_messages_afternoon', []),
                    'evening': configs.get('board_messages_evening', []),
                },
                'section_titles': {
                    'tasks': configs.get('board_tasks_title', 'Tasks'),
                    'habits': configs.get('board_habits_title', 'Habits'),
                    'routines': configs.get('board_routines_title', 'Routines'),
                    'sleep_tracker': configs.get('board_sleep_tracker_title', 'Sleep Tracker'),
                },
                'copyright_text': configs.get('copyright_text', ''),
            }
        })


class TaskGroupViewSet(AuthenticatedModelViewSet):
    serializer_class = TaskGroupSerializer

    def get_queryset(self):
        return TaskGroup.objects.filter(is_active=True).order_by('id')

    def list(self, request, **kwargs):
        user_id = request.session.get('user_id')
        queryset = self.get_queryset().filter(user_id=user_id).annotate(
            n_tasks=Count('tasks', filter=Q(tasks__is_deleted=False)),
            n_pending=Count('tasks', filter=Q(tasks__is_deleted=False, tasks__is_done=False)),
        )
        data = self.get_serializer(queryset, many=True).data
        return Response({'status': 'success', 'data': data})

    def create(self, request, **kwargs):
        user_id = request.session.get('user_id')
        name = request.data.get('name', '').strip()
        if not name:
            return Response({'status': 'failed', 'error': 'Group name is required'},
                            status=status.HTTP_400_BAD_REQUEST)
        # Check uniqueness
        if self.get_queryset().filter(user_id=user_id, name__iexact=name).exists():
            return Response({'status': 'failed', 'error': 'A group with this name already exists'},
                            status=status.HTTP_400_BAD_REQUEST)
        serializer = self.get_serializer(data=request.data)
        if serializer.is_valid():
            serializer.save(user_id=user_id)
            return Response({'status': 'success', 'data': serializer.data},
                            status=status.HTTP_201_CREATED)
        return Response({'status': 'failed', 'error': serializer.errors},
                        status=status.HTTP_400_BAD_REQUEST)

    def update(self, request, **kwargs):
        """Rename a group."""
        pk = int(kwargs['pk'])
        user_id = request.session.get('user_id')
        group = self.get_queryset().get(pk=pk, user_id=user_id)
        new_name = request.data.get('name', '').strip()
        if not new_name:
            return Response({'status': 'failed', 'error': 'Group name is required'},
                            status=status.HTTP_400_BAD_REQUEST)
        if self.get_queryset().filter(user_id=user_id, name__iexact=new_name).exclude(pk=pk).exists():
            return Response({'status': 'failed', 'error': 'A group with this name already exists'},
                            status=status.HTTP_400_BAD_REQUEST)
        group.name = new_name
        group.save()
        return Response({'status': 'success', 'data': self.get_serializer(group).data})

    def destroy(self, request, **kwargs):
        """Delete a group — moves its tasks to General (or first active group)."""
        pk = int(kwargs['pk'])
        user_id = request.session.get('user_id')
        group = self.get_queryset().get(pk=pk, user_id=user_id)

        # Find or create a General group to reassign tasks
        fallback, _ = TaskGroup.objects.get_or_create(
            user_id=user_id, name='General',
            defaults={'is_active': True}
        )
        if fallback.pk == pk:
            return Response({'status': 'failed', 'error': 'Cannot delete the General group'},
                            status=status.HTTP_400_BAD_REQUEST)

        # Move tasks to fallback
        Task.objects.filter(group=group, is_deleted=False).update(group=fallback)
        group.is_active = False
        group.save()
        return Response({'status': 'success', 'message': f'Group deleted. Tasks moved to {fallback.name}.'})


class TaskViewSet(AuthenticatedModelViewSet):
    serializer_class = TaskSerializer

    def get_queryset(self):
        # Own todos plus squad todos the caller can see (shared, or assigned to them)
        request = getattr(self, 'request', None)
        user_id = request.session.get('user_id') if request else None
        return visible_items(user_id, Task).filter(is_deleted=False).select_related('group', 'board')

    def list(self, request, **kwargs):
        queryset = self.get_queryset()

        # Filter by group
        group_id = request.GET.get('group')
        if group_id:
            queryset = queryset.filter(group_id=group_id)

        # Filter by status
        done_filter = request.GET.get('done')
        if done_filter == 'true':
            queryset = queryset.filter(is_done=True)
        elif done_filter == 'false':
            queryset = queryset.filter(is_done=False)

        queryset = queryset.order_by(F('deadline').asc(nulls_last=True), 'created_at')
        data = TaskSerializer.fast_list(queryset)
        return Response({
            'status': 'success',
            'data': data
        })

    def create(self, request, **kwargs):
        user_id = request.session.get('user_id')

        # Auto-assign to General if no group specified
        group_id = request.data.get('group')
        if not group_id:
            general, _ = TaskGroup.objects.get_or_create(
                user_id=user_id, name='General',
                defaults={'is_active': True}
            )
            # Inject group into request data
            request.data['group'] = general.pk

        serializer = self.get_serializer(data=request.data)
        if serializer.is_valid():
            task = serializer.save(user_id=user_id)
            generate_timeline_for_new_item.delay('todo', serializer.data['id'])
            try:
                from board.calendar_views import push_task_to_calendar
                from django.contrib.auth.models import User
                push_task_to_calendar(User.objects.get(id=user_id), task)
            except Exception:
                pass
            return Response({
                "status": "success",
                "data": serializer.data
            }, status=status.HTTP_201_CREATED)
        else:
            return Response({
                "status": "failed",
                "error": serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

    def update(self, request, **kwargs):
        task_id = kwargs.get('pk')
        task = self.get_queryset().filter(pk=task_id).first()
        if task is None:
            return Response({'status': 'failed', 'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
        uid = request.session.get('user_id')
        if task.board.type != 'personal':
            from squads import items as squad_items
            denied = squad_items.check_todo_update(task, uid, request.data)
            if denied:
                return Response({'status': 'failed', 'error': denied}, status=status.HTTP_403_FORBIDDEN)
        deadline_changing = 'deadline' in request.data and request.data['deadline'] != (
            task.deadline.isoformat() if task.deadline else None
        )
        was_done = task.is_done
        serializer = self.get_serializer(task, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            gamification_result = {}
            is_done_value = request.data.get('is_done')
            if task.board.type != 'personal' and is_done_value in (True, False) and was_done != is_done_value:
                from squads import items as squad_items
                squad_items.todo_closed(task, uid, is_done_value)
            if is_done_value is True and not was_done:
                update_daily_streak(uid)
                gamification_result = award_points(uid, 'todo')
            elif is_done_value is False and was_done:
                gamification_result = deduct_points(uid, 'todo')
            if deadline_changing:
                TimelineEvent.objects.filter(
                    event_type=TimelineEventType.TODO,
                    reference__model='Task',
                    reference__id=task_id,
                ).delete()
                generate_timeline_for_new_item.delay('todo', task_id)
            return Response({
                'status': 'success',
                'data': serializer.data,
                'message': 'Task updated successfully',
                'gamification': gamification_result,
            })
        else:
            return Response({
                "status": "failed",
                "error": serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

    def destroy(self, request, **kwargs):
        task_id = kwargs.get('pk')
        task = self.get_queryset().filter(pk=task_id).first()
        if task is None:
            return Response({'status': 'failed', 'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
        if task.board.type != 'personal':
            from squads.scoping import can_edit
            if not (can_edit(task.board, request.session.get('user_id'))
                    or task.user_id == request.session.get('user_id')):
                return Response({'status': 'failed', 'error': 'Only squad admins can delete this todo'},
                                status=status.HTTP_403_FORBIDDEN)
        task.is_deleted = True
        task.save()
        TimelineEvent.objects.filter(
            event_type=TimelineEventType.TODO,
            reference__model='Task',
            reference__id=task_id,
        ).delete()
        return Response({
            'status': 'success',
            'message': 'Task deleted successfully',
        })


class DailyDataViewSet(NoDestroyViewSet):
    serializer_class = DailyDataSerializer

    def get_queryset(self):
        return DailyData.objects.all()

    def list(self, request, **kwargs):
        user_id = request.session.get('user_id')
        start_date = request.GET.get('start_date')
        if start_date:
            try:
                start_date = datetime.strptime(start_date, '%Y-%m-%d')
            except ValueError:
                return Response({
                    'status': 'failed',
                    'error': 'Invalid start date',
                }, status=status.HTTP_400_BAD_REQUEST)

        end_date = request.GET.get('end_date')
        if end_date:
            try:
                end_date = datetime.strptime(end_date, '%Y-%m-%d')
            except ValueError:
                return Response({
                    'status': 'failed',
                    'error': 'Invalid end date',
                }, status=status.HTTP_400_BAD_REQUEST)

        if start_date and end_date:
            queryset = self.get_queryset().filter(user_id=user_id, date__gte=start_date, date__lte=end_date)
        elif start_date:
            queryset = self.get_queryset().filter(user_id=user_id, date__gte=start_date)
        else:
            queryset = self.get_queryset().filter(user_id=user_id)

        data = self.get_serializer(queryset, many=True).data
        return Response({
            'status': 'success',
            'data': data
        })

    def retrieve(self, request, **kwargs):
        user_id = request.session.get('user_id')
        date_str = kwargs.get('pk')
        try:
            target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
        except ValueError:
            return Response({'status': 'failed', 'error': 'Invalid date'}, status=400)

        obj, created = DailyData.objects.get_or_create(
            user_id=user_id, date=target_date
        )
        return Response({
            'status': 'success',
            'data': self.get_serializer(obj).data
        })

    def update(self, request, **kwargs):
        user_id = request.session.get('user_id')
        date_str = kwargs.get('pk')
        try:
            target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
        except ValueError:
            return Response({'status': 'failed', 'error': 'Invalid date'}, status=400)

        obj, created = DailyData.objects.get_or_create(
            user_id=user_id, date=target_date
        )
        had_journal = bool(obj.journal and obj.journal.strip())
        had_sleep = obj.sleep_hours is not None
        serializer = self.get_serializer(obj, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            uid = request.session.get('user_id')
            gamification_result = {}
            now_journal = bool(serializer.data.get('journal', ''))
            now_sleep = serializer.data.get('sleep_hours') is not None
            from board import metrics as mx
            if 'sleep_hours' in request.data:
                mx.sync_sleep(uid, target_date, obj.sleep_hours)
            if 'journal' in request.data:
                mx.sync_default_journal(uid, target_date, serializer.data.get('journal'))
                mx.sync_journal_habit(uid, target_date, serializer.data.get('journal'))
            if not had_journal and now_journal:
                update_daily_streak(uid)
                gamification_result = award_points(uid, 'journal')
            elif not had_sleep and now_sleep:
                update_daily_streak(uid)
                gamification_result = award_points(uid, 'sleep')
            return Response({
                'status': 'success',
                'data': serializer.data,
                'gamification': gamification_result,
            })
        else:
            return Response({
                "status": "failed",
                "error": serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['post'], url_path='add_focus')
    def add_focus_minutes(self, request, **kwargs):
        """Atomically add minutes to today's focus_minutes."""
        from django.db.models import F
        user_id = request.session.get('user_id')
        if not user_id:
            return Response({'status': 'failed', 'error': 'Not authenticated'}, status=401)
        minutes = request.data.get('minutes', 0)
        try:
            minutes = int(minutes)
        except (ValueError, TypeError):
            return Response({'status': 'failed', 'error': 'Invalid minutes'}, status=400)

        today = timezone.localdate()
        obj, _ = DailyData.objects.get_or_create(user_id=user_id, date=today)
        DailyData.objects.filter(pk=obj.pk).update(focus_minutes=F('focus_minutes') + minutes)
        obj.refresh_from_db()

        # Award points per completed cycle (25 min = 1 cycle)
        gamification_result = {}
        cycles_added = minutes // 25
        if cycles_added > 0:
            update_daily_streak(user_id)
            gamification_result = award_points(user_id, 'pomodoro', multiplier=float(cycles_added))

        return Response({'status': 'success', 'data': {'focus_minutes': obj.focus_minutes}, 'gamification': gamification_result})


def set_habit_done(habit, day, done, user_id, note=''):
    """Mark a habit done (or not) for a day: the log, points on today, and partner notes.
    Shared by the habit grid and a linked routine block. Returns (log, gamification)."""
    habit_log, _ = HabitLog.objects.get_or_create(habit_id=habit.id, date=day)
    was_done = habit_log.is_done
    habit_log.is_done = done
    if note:
        habit_log.note = note[:500]
    habit_log.save()

    gamification_result = {}
    if day == logical_today(user_id):
        if not was_done and done:
            update_daily_streak(user_id)
            gamification_result = award_points(user_id, 'habit')
        elif was_done and not done:
            gamification_result = deduct_points(user_id, 'habit')
    if was_done == done:
        return habit_log, gamification_result

    # Notify active accountability partners
    active_partners = AccountabilityPartner.objects.filter(
        habit=habit, status=AccountabilityPartnerStatus.ACTIVE,
    ).select_related('partner', 'habit__user')
    owner_name = habit.user.get_full_name() or habit.user.username
    today = timezone.localdate()
    for ap in active_partners:
        if not ap.partner:
            continue
        if habit_log.is_done:
            exists = TimelineEvent.objects.filter(
                user=ap.partner,
                event_type=TimelineEventType.ACCOUNTABILITY_HABIT,
                reference__model='AccountabilityPartner',
                reference__id=ap.id,
                reference__type='done',
                timestamp__date=today,
            ).exists()
            if not exists:
                TimelineEvent.objects.create(
                    user=ap.partner,
                    timestamp=timezone.now(),
                    event_type=TimelineEventType.ACCOUNTABILITY_HABIT,
                    event=f"{owner_name} completed: {habit.habit}",
                    reference={'model': 'AccountabilityPartner', 'id': ap.id, 'type': 'done'},
                    action=None,
                )
        else:
            TimelineEvent.objects.filter(
                user=ap.partner,
                event_type=TimelineEventType.ACCOUNTABILITY_HABIT,
                reference__model='AccountabilityPartner',
                reference__id=ap.id,
                reference__type='done',
                timestamp__date=today,
            ).delete()
    return habit_log, gamification_result


class HabitViewSet(AuthenticatedModelViewSet):
    serializer_class = HabitSerializer

    def get_queryset(self):
        # Always scoped to the caller. Private habits are absent while locked;
        # the hidden system habit (Reset) is never listed or edited here.
        request = getattr(self, 'request', None)
        user_id = request.session.get('user_id') if request else None
        qs = visible_items(user_id, Habit, squads=False).exclude(
            status=HabitStatus.DELETED.value).filter(is_system=False)
        if request is not None and not privacy.include_private(request):
            qs = qs.filter(is_private=False)
        return qs

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx['user_id'] = self.request.session.get('user_id')
        return ctx

    def list(self, request, **kwargs):
        user_id = request.session.get('user_id')
        habit_status = request.GET.get('status', 'active')
        now = timezone.localdate()
        start_date = now - timezone.timedelta(days=60)
        # ?month=YYYY-MM shows that month's grid (defaults to this month)
        month = (now.year, now.month)
        if request.GET.get('month'):
            try:
                y, m = (int(x) for x in request.GET['month'].split('-'))
                date(y, m, 1)
                month = (y, m)
            except (ValueError, TypeError):
                return Response({'status': 'failed', 'error': 'month must be YYYY-MM'},
                                status=status.HTTP_400_BAD_REQUEST)
        month_start = date(*month, 1)
        month_end = date(*month, monthrange(*month)[1])
        streak_ctx = StreakContext(user_id)
        # Health / Activity habits live in the Fitness tab, not on the Habits page
        # Paused habits stay on the Habits page (with a Resume button) so they are never lost
        statuses = [habit_status] + ([HabitStatus.PAUSED.value] if habit_status == HabitStatus.ACTIVE.value else [])
        queryset = self.get_queryset().filter(
            status__in=statuses, kind__in=['', 'prep']
        ).prefetch_related(
            Prefetch(
                'habitlog_set',
                queryset=HabitLog.objects.filter(date__gte=start_date, date__lte=now).order_by('date'),
                to_attr='recent_logs_prefetched',
            ),
            Prefetch(
                'habitlog_set',
                queryset=HabitLog.objects.filter(date__gte=month_start, date__lte=month_end),
                to_attr='month_logs_prefetched',
            ),
            'steps',
            'routine_blocks',
        ).order_by('notify_at', 'created_at', 'id')
        queryset = list(queryset)
        # Full history for the streak walk and total reps: one light query of
        # (habit, date, is_done) tuples instead of a model object per log
        log_maps = {h.id: {} for h in queryset}
        for hid, d, done in HabitLog.objects.filter(habit_id__in=log_maps).values_list('habit_id', 'date', 'is_done'):
            log_maps[hid][d] = done
        for h in queryset:
            h._streak_ctx = streak_ctx
            h._log_map = log_maps[h.id]
            h.total_reps_count = sum(1 for done in h._log_map.values() if done)
        ctx = self.get_serializer_context()
        ctx['month'] = month
        data = self.serializer_class(queryset, many=True, context=ctx).data
        return Response({
            'status': 'success',
            'data': data,
            'month': f'{month[0]}-{month[1]:02d}',
        })

    @action(detail=False, methods=['get'])
    def heatmap(self, request, **kwargs):
        """Done days per habit for a date range (up to ~13 months): the Habits page heatmap."""
        try:
            start = datetime.strptime(request.GET.get('start', ''), '%Y-%m-%d').date()
            end = datetime.strptime(request.GET.get('end', ''), '%Y-%m-%d').date()
        except ValueError:
            return Response({'status': 'failed', 'error': 'start and end (YYYY-MM-DD) are required'},
                            status=status.HTTP_400_BAD_REQUEST)
        if end < start or (end - start).days > 400:
            return Response({'status': 'failed', 'error': 'Range must be 400 days or less'},
                            status=status.HTTP_400_BAD_REQUEST)
        habits = self.get_queryset().filter(kind__in=['', 'prep'])
        out = {}
        for log in HabitLog.objects.filter(habit__in=habits, date__gte=start, date__lte=end, is_done=True) \
                .values('habit_id', 'date', 'late', 'note'):
            h = out.setdefault(log['habit_id'], {'done': [], 'late': [], 'notes': {}})
            d = log['date'].isoformat()
            h['done'].append(d)
            if log['late']:
                h['late'].append(d)
            if log['note']:
                h['notes'][d] = log['note']
        # days with some sub-tasks ticked but the habit not done yet
        for habit_id, day in HabitStepLog.objects.filter(step__habit__in=habits, date__gte=start, date__lte=end, done=True) \
                .values_list('step__habit_id', 'date').distinct():
            h = out.setdefault(habit_id, {'done': [], 'late': [], 'notes': {}})
            if day.isoformat() not in h['done']:
                h.setdefault('partial', []).append(day.isoformat())
        return Response({'status': 'success', 'data': out})

    @action(detail=False, methods=['get'])
    def months(self, request, **kwargs):
        """Reps done per month of a year, for the Habits month picker."""
        try:
            year = int(request.GET.get('year', ''))
        except ValueError:
            return Response({'status': 'failed', 'error': 'year is required'},
                            status=status.HTTP_400_BAD_REQUEST)
        habits = self.get_queryset().filter(kind__in=['', 'prep'])
        rows = HabitLog.objects.filter(habit__in=habits, is_done=True, date__year=year) \
            .values_list('date__month').annotate(n=Count('id'))
        counts = {m: 0 for m in range(1, 13)}
        for m, n in rows:
            counts[m] = n
        return Response({'status': 'success', 'data': {'year': year, 'months': counts}})

    def _check_metric(self, request, user_id):
        """A linked metric must belong to the caller. Returns an error Response or None."""
        mid = request.data.get('metric')
        if mid and not visible_items(user_id, Metric, squads=False).filter(pk=mid).exists():
            return Response({'status': 'failed', 'error': 'Metric not found'}, status=status.HTTP_404_NOT_FOUND)
        return None

    def create(self, request, **kwargs):
        user_id = request.session.get('user_id')
        bad = self._check_metric(request, user_id)
        if bad:
            return bad
        serializer = self.serializer_class(data=request.data)
        if serializer.is_valid():
            habit = serializer.save(user_id=user_id)
            generate_timeline_for_new_item.delay('habit', serializer.data['id'])
            try:
                if not habit.is_private:   # private habits never reach Calendar sync
                    from board.calendar_views import push_habit_to_calendar
                    from django.contrib.auth.models import User
                    push_habit_to_calendar(User.objects.get(id=user_id), habit)
            except Exception:
                pass
            return Response({
                "status": "success",
                "data": serializer.data
            }, status=status.HTTP_201_CREATED)
        return Response({
            "status": "failed",
            "error": serializer.errors
        }, status=status.HTTP_400_BAD_REQUEST)

    def update(self, request, **kwargs):
        try:
            pk = int(kwargs['pk'])
            bad = self._check_metric(request, request.session.get('user_id'))
            if bad:
                return bad
            habit = self.get_queryset().get(pk=pk)
            before = (habit.notify_at, list(habit.frequency or []), habit.status)
            serializer = self.serializer_class(habit, data=request.data, partial=True)
            if serializer.is_valid():
                serializer.save()
                habit.refresh_from_db()
                if before != (habit.notify_at, list(habit.frequency or []), habit.status):
                    self._resync_today_event(habit)
                if before[0] != habit.notify_at:
                    _move_partner_checks(habit)
                if habit.is_private:
                    # Going private ends any sharing: partners never see private habits.
                    AccountabilityPartner.objects.filter(habit=habit).delete()
                    _clear_partner_habit_events(habit.id)
                if habit.status != HabitStatus.ACTIVE.value:
                    _clear_partner_habit_events(habit.id)
                return Response({
                    "status": "success",
                    "data": serializer.data,
                    "message": "Habit updated successfully"
                })
            return Response({
                "status": "failed",
                "error": serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)
        except Habit.DoesNotExist:
            return Response({
                "status": "failed",
                "error": "Habit not found"
            }, status=status.HTTP_404_NOT_FOUND)

    def _resync_today_event(self, habit):
        """
        The reminder time (or schedule) changed: drop today's not-yet-answered
        timeline event for this habit and recreate it at the new time.
        """
        from board.tasks import generate_timeline_for_new_item
        TimelineEvent.objects.filter(
            event_type=TimelineEventType.HABIT,
            reference__model='Habit',
            reference__id=habit.id,
            timestamp__date=timezone.localdate(),
            action_response__isnull=True,
        ).delete()
        if habit.status == HabitStatus.ACTIVE.value:
            try:
                generate_timeline_for_new_item('habit', habit.id)
            except Exception:
                pass

    def destroy(self, request, **kwargs):
        habit_id = int(kwargs['pk'])
        try:
            habit = self.get_queryset().get(pk=habit_id)
        except Habit.DoesNotExist:
            return Response({'status': 'failed', 'error': 'Habit not found'}, status=status.HTTP_404_NOT_FOUND)
        habit.status = HabitStatus.DELETED.value
        habit.save()
        TimelineEvent.objects.filter(
            event_type=TimelineEventType.HABIT,
            reference__model='Habit',
            reference__id=habit_id,
        ).delete()
        _clear_partner_habit_events(habit_id)
        return Response({
            "status": "success",
            "message": "Habit deleted successfully"
        })

    @action(detail=True, methods=['get'])
    def logs(self, request, **kwargs):
        start_date = request.GET.get('start_date')
        end_date = request.GET.get('end_date')
        habit_id = int(kwargs['pk'])
        if not self.get_queryset().filter(pk=habit_id).exists():
            return Response({'status': 'failed', 'error': 'Habit not found'}, status=status.HTTP_404_NOT_FOUND)
        dataset = HabitLog.objects.filter(habit__id=habit_id)
        if start_date:
            dataset = dataset.filter(date__gte=start_date)
        if end_date:
            dataset = dataset.filter(date__lte=end_date)
        return Response({
            "status": "success",
            'data': HabitLogSerializer(dataset, many=True).data
        })

    @action(detail=True, methods=['put'], url_path='routine_links')
    def routine_links(self, request, **kwargs):
        """Link the habit to one routine block per routine type (workday / holiday), or unlink
        with null. Marking that block done then logs the habit."""
        user_id = request.session.get('user_id')
        try:
            habit = self.get_queryset().get(pk=int(kwargs['pk']))
        except Habit.DoesNotExist:
            return Response({'status': 'failed', 'error': 'Habit not found'}, status=status.HTTP_404_NOT_FOUND)
        for rtype in ('workday', 'holiday'):
            if rtype not in request.data:
                continue
            entry_id = request.data.get(rtype)
            entry = None
            if entry_id not in (None, ''):
                entry = RoutineEntry.objects.filter(pk=entry_id, user_id=user_id, routine_type=rtype).first()
                if entry is None:
                    return Response({'status': 'failed', 'error': 'Routine block not found'},
                                    status=status.HTTP_404_NOT_FOUND)
            stale = RoutineEntry.objects.filter(habit=habit, routine_type=rtype)
            if entry:
                stale = stale.exclude(pk=entry.pk)
            stale.update(habit=None)
            if entry:
                entry.habit = habit                 # a block logs one habit: this replaces any other
                entry.save(update_fields=['habit'])
        habit = Habit.objects.get(pk=habit.pk)
        return Response({'status': 'success', 'data': self.get_serializer(habit).data['routine_links']})

    @action(detail=True, methods=['put'])
    def toggle(self, request, **kwargs):
        habit_id = int(kwargs['pk'])
        toggle_date = request.data.get('date')
        try:
            habit = self.get_queryset().get(pk=habit_id)
        except Habit.DoesNotExist:
            return Response({
                "status": "failed",
                "error": "Habit not found"
            }, status=status.HTTP_404_NOT_FOUND)

        if habit.kind == 'prep':
            return Response({'status': 'failed',
                             'error': 'Interview prep is logged by Software Prep Companion or your AI, not ticked here.'},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            parsed_date = datetime.strptime(toggle_date, '%Y-%m-%d').date()
            if parsed_date > logical_today(request.session.get('user_id')):
                return Response({'status': 'failed', 'error': 'This date is in future'},
                                status=status.HTTP_400_BAD_REQUEST)
            if parsed_date < habit.created_at.replace(tzinfo=None).date():
                return Response({
                    "status": "failed",
                    "error": "This date is before the habit creation"
                })
        except ValueError:
            return Response({'status': 'failed', 'error': 'Invalid Date'},
                            status=status.HTTP_400_BAD_REQUEST)

        user_id = request.session.get('user_id')
        was_done = HabitLog.objects.filter(habit_id=habit_id, date=parsed_date, is_done=True).exists()
        want = request.data.get('done')
        done = (not was_done) if want is None else bool(want)
        reason = str(request.data.get('reason') or '').strip()
        if parsed_date != logical_today(user_id) and done != was_done and not reason:
            return Response({'status': 'failed', 'error': 'Say why you are changing a day other than today'},
                            status=status.HTTP_400_BAD_REQUEST)
        habit_log, gamification_result = set_habit_done(habit, parsed_date, done, user_id,
                                                        note=reason if parsed_date != logical_today(user_id) else '')

        return Response({
            'status': 'success',
            'data': HabitLogSerializer(habit_log).data,
            'message': self.get_serializer(habit).data['remark'],
            'gamification': gamification_result,
        })


# ──────────────────────────────────────
# New ViewSets
# ──────────────────────────────────────

class RoutineEntryViewSet(AuthenticatedModelViewSet):
    serializer_class = RoutineEntrySerializer

    def get_queryset(self):
        # Scoped to the caller so update/destroy by pk cannot touch another user's routine.
        request = getattr(self, 'request', None)
        return RoutineEntry.objects.filter(user_id=request.session.get('user_id') if request else None)

    def list(self, request, **kwargs):
        user_id = request.session.get('user_id')
        routine_type = request.GET.get('type')
        queryset = self.get_queryset().filter(user_id=user_id)
        if routine_type:
            queryset = queryset.filter(routine_type=routine_type)
        data = self.get_serializer(queryset, many=True).data
        return Response({'status': 'success', 'data': data})

    def create(self, request, **kwargs):
        user_id = request.session.get('user_id')
        serializer = self.get_serializer(data=request.data)
        if serializer.is_valid():
            serializer.save(user_id=user_id)
            return Response({
                'status': 'success',
                'data': serializer.data
            }, status=status.HTTP_201_CREATED)
        return Response({
            'status': 'failed',
            'error': serializer.errors
        }, status=status.HTTP_400_BAD_REQUEST)

    def update(self, request, **kwargs):
        pk = int(kwargs['pk'])
        try:
            entry = self.get_queryset().get(pk=pk)
        except RoutineEntry.DoesNotExist:
            return Response({'status': 'failed', 'error': 'Routine entry not found'},
                            status=status.HTTP_404_NOT_FOUND)
        serializer = self.get_serializer(entry, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return Response({
                'status': 'success',
                'data': serializer.data
            })
        return Response({
            'status': 'failed',
            'error': serializer.errors
        }, status=status.HTTP_400_BAD_REQUEST)

    def destroy(self, request, **kwargs):
        pk = int(kwargs['pk'])
        deleted, _ = self.get_queryset().filter(pk=pk).delete()
        if not deleted:
            return Response({'status': 'failed', 'error': 'Routine entry not found'},
                            status=status.HTTP_404_NOT_FOUND)
        return Response({'status': 'success', 'message': 'Routine entry deleted'})

    @action(detail=False, methods=['post'])
    def bulk_create(self, request, **kwargs):
        """
        Save the whole routine for one type as an upsert, so entry ids (and the
        logs keyed to them) survive an edit. Rows with an ``id`` are updated,
        rows without one are created, and only rows missing from the payload
        are deleted. An empty list clears the routine.
        """
        user_id = request.session.get('user_id')
        routine_type = request.data.get('routine_type')
        entries = request.data.get('entries')

        if not routine_type or not isinstance(entries, list):
            return Response({
                'status': 'failed',
                'error': 'routine_type and entries are required'
            }, status=status.HTTP_400_BAD_REQUEST)

        existing = {e.id: e for e in RoutineEntry.objects.filter(user_id=user_id, routine_type=routine_type)}
        validated = []
        for entry_data in entries:
            entry_data = dict(entry_data)
            entry_id = entry_data.pop('id', None)
            entry_data['routine_type'] = routine_type
            instance = None
            if entry_id is not None:
                instance = existing.get(int(entry_id))
                if instance is None:
                    return Response({'status': 'failed', 'error': f'Routine entry {entry_id} not found'},
                                    status=status.HTTP_404_NOT_FOUND)
            serializer = self.get_serializer(instance, data=entry_data, partial=instance is not None)
            if not serializer.is_valid():
                return Response({'status': 'failed', 'error': serializer.errors},
                                status=status.HTTP_400_BAD_REQUEST)
            validated.append((instance, serializer))

        from django.db import IntegrityError, transaction
        keep = {inst.id for inst, _ in validated if inst is not None}
        saved = []
        try:
            with transaction.atomic():
                RoutineEntry.objects.filter(user_id=user_id, routine_type=routine_type) \
                    .exclude(id__in=keep).delete()
                for instance, serializer in validated:
                    serializer.save(user_id=user_id) if instance is None else serializer.save()
                    saved.append(serializer.data)
        except IntegrityError:
            return Response({'status': 'failed', 'error': 'Two entries share the same time and title'},
                            status=status.HTTP_400_BAD_REQUEST)

        return Response({
            'status': 'success',
            'data': saved,
            'message': f'{len(saved)} routine entries saved'
        }, status=status.HTTP_201_CREATED)


class ReadingListItemViewSet(AuthenticatedModelViewSet):
    serializer_class = ReadingListItemSerializer
    MAX_FEATURED = 6

    def get_queryset(self):
        return ReadingListItem.objects.filter(is_active=True)

    def list(self, request, **kwargs):
        user_id = request.session.get('user_id')
        featured_only = request.GET.get('featured')
        queryset = self.get_queryset().filter(user_id=user_id)
        if featured_only:
            queryset = queryset.filter(is_featured=True)
        data = list(self.get_serializer(queryset, many=True).data)
        data.extend(self._prep_bookmark(user_id))
        return Response({'status': 'success', 'data': data})

    @staticmethod
    def _prep_bookmark(user_id):
        """Software Prep Companion's web app, shown as a bookmark while it is connected. Not stored, not editable."""
        from django.conf import settings
        from prep.models import ConnectionState, PrepConnection
        connections = list(PrepConnection.objects.filter(user_id=user_id, state=ConnectionState.ACTIVE)
                           .select_related('client').order_by('-last_sync_at'))
        if not connections:
            return []
        # The OAuth redirect (https://<id>.chromiumapp.org/) names the installed extension, so
        # Make Your Reps' own extension can open its dashboard instead of the web app.
        extension_ids = []
        for conn in connections:
            for uri in (conn.client.redirect_uris if conn.client else []):
                found = re.match(r'https://([a-p]{32})\.chromiumapp\.org/', uri)
                if found and found.group(1) not in extension_ids:
                    extension_ids.append(found.group(1))
        site = settings.SITE_URL.rstrip('/')
        return [{'id': 0, 'name': 'Prep', 'url': f'{site}/prep/app/', 'icon': f'{site}{settings.STATIC_URL}prep_app/icons/icon-48.png',
                 'is_featured': True, 'virtual': True, 'extension_ids': extension_ids}]

    def create(self, request, **kwargs):
        user_id = request.session.get('user_id')
        is_featured = request.data.get('is_featured', False)

        if is_featured:
            current_featured = self.get_queryset().filter(
                user_id=user_id, is_featured=True
            ).count()
            if current_featured >= self.MAX_FEATURED:
                return Response({
                    'status': 'failed',
                    'error': f'You can pin up to {self.MAX_FEATURED} links. Unpin one first.'
                }, status=status.HTTP_400_BAD_REQUEST)

        serializer = self.get_serializer(data=request.data)
        if serializer.is_valid():
            serializer.save(user_id=user_id)
            return Response({
                'status': 'success',
                'data': serializer.data
            }, status=status.HTTP_201_CREATED)
        return Response({
            'status': 'failed',
            'error': serializer.errors
        }, status=status.HTTP_400_BAD_REQUEST)

    def update(self, request, **kwargs):
        pk = int(kwargs['pk'])
        user_id = request.session.get('user_id')
        item = self.get_queryset().get(pk=pk)
        is_featured = request.data.get('is_featured')

        if is_featured and not item.is_featured:
            current_featured = self.get_queryset().filter(
                user_id=user_id, is_featured=True
            ).count()
            if current_featured >= self.MAX_FEATURED:
                return Response({
                    'status': 'failed',
                    'error': f'You can pin up to {self.MAX_FEATURED} links. Unpin one first.'
                }, status=status.HTTP_400_BAD_REQUEST)

        serializer = self.get_serializer(item, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return Response({
                'status': 'success',
                'data': serializer.data
            })
        return Response({
            'status': 'failed',
            'error': serializer.errors
        }, status=status.HTTP_400_BAD_REQUEST)

    def destroy(self, request, **kwargs):
        pk = int(kwargs['pk'])
        item = self.get_queryset().get(pk=pk)
        item.is_active = False
        item.save()
        return Response({'status': 'success', 'message': 'Item removed'})


def _day_start(d):
    """Start of a local calendar date as an aware datetime."""
    return timezone.make_aware(datetime.combine(d, time.min))


def _drop_stale_todo_events(events):
    """A todo's "Due today" / "Overdue" item is stored when it's made, so a deadline moved
    anywhere (the todo list, a timeline snooze, an AI change) or a deleted todo could leave it
    behind. Drop the ones that no longer fit their task, and delete those never answered."""
    todo = [e for e in events if e.event_type == TimelineEventType.TODO
            and isinstance(e.reference, dict) and e.reference.get('model') == 'Task']
    if not todo:
        return events
    tasks = {t.id: t for t in Task.objects.filter(pk__in={e.reference.get('id') for e in todo})}
    stale = set()
    for e in todo:
        t = tasks.get(e.reference.get('id'))
        if t is None or t.is_deleted:
            stale.add(e.id)
            continue
        if e.action_response or t.is_done:
            continue                                    # answered or done: it stays as history
        day = timezone.localtime(e.timestamp).date()
        due = timezone.localtime(t.deadline).date() if t.deadline else None
        if due is None or (due > day) or (e.event.startswith('Due today') and due != day):
            stale.add(e.id)
    if stale:
        TimelineEvent.objects.filter(pk__in=stale, action_response__isnull=True).delete()
    return [e for e in events if e.id not in stale]


class TimelineEventViewSet(AuthenticatedModelViewSet):
    serializer_class = TimelineEventSerializer

    def get_queryset(self):
        return TimelineEvent.objects.all()

    def list(self, request, **kwargs):
        """
        Paginated timeline. Supports:
        - ?date=YYYY-MM-DD (filter by date, defaults to today)
        - ?before=ISO_TIMESTAMP (for lazy loading older events)
        - ?limit=N (defaults to 100)

        Routine events are NOT stored in the DB — they are computed here from
        RoutineEntry rows and injected into the response for the requested date.
        Google Calendar events are fetched live on first load and kept fresh via webhooks.
        """
        from django.contrib.auth.models import User
        user_id = request.session.get('user_id')
        target_date = request.GET.get('date')
        before = request.GET.get('before')
        limit = int(request.GET.get('limit', 100))

        # Exclude ROUTINE and system reminders from DB — those are computed below
        queryset = self.get_queryset().filter(user_id=user_id).exclude(
            event_type=TimelineEventType.ROUTINE
        )

        # Private habits: absent while locked (or a bare 'Reminder' when the habit opts in).
        masked_habit_ids = []
        if not privacy.include_private(request):
            hidden = visible_items(user_id, Habit, squads=False).filter(is_private=True)
            masked_habit_ids = list(hidden.filter(private_reminder=True).values_list('id', flat=True))
            hidden_ids = list(hidden.values_list('id', flat=True))
            if hidden_ids:
                queryset = queryset.exclude(
                    event_type=TimelineEventType.HABIT,
                    reference__model='Habit', reference__id__in=hidden_ids,
                )

        # Hide partner-monitoring entries whose habit is no longer active (deleted/archived),
        # including rows created before habits started cleaning these up.
        inactive_ap_ids = list(
            AccountabilityPartner.objects.filter(partner_id=user_id)
            .exclude(habit__status=HabitStatus.ACTIVE.value)
            .values_list('id', flat=True)
        )
        if inactive_ap_ids:
            queryset = queryset.exclude(
                event_type=TimelineEventType.ACCOUNTABILITY_HABIT,
                reference__model='AccountabilityPartner',
                reference__id__in=inactive_ap_ids,
            )

        parsed_date = None
        if before:
            try:
                before_dt = datetime.fromisoformat(before)
                queryset = queryset.filter(timestamp__lt=before_dt)
            except ValueError:
                pass
        elif target_date:
            try:
                parsed_date = datetime.strptime(target_date, '%Y-%m-%d').date()
                # A range, not timestamp__date, so the (user, timestamp) index is used
                queryset = queryset.filter(timestamp__gte=_day_start(parsed_date),
                                           timestamp__lt=_day_start(parsed_date + timedelta(days=1)))
            except ValueError:
                pass

        # Refresh Google Calendar events for the requested date before reading the DB,
        # so newly created/edited/deleted events show up without relying on webhooks.
        if parsed_date:
            try:
                from board.calendar_views import sync_calendar_events_for_user_date
                sync_calendar_events_for_user_date(user_id, parsed_date)
            except Exception:
                logging.getLogger(__name__).exception('Calendar sync failed for user %s', user_id)

        events = _drop_stale_todo_events(list(queryset.order_by('-timestamp')[:limit]))
        ctx = self.get_serializer_context()
        TimelineEventSerializer.preload(events, ctx, user_id)
        data = list(TimelineEventSerializer(events, many=True, context=ctx).data)
        day_info = quick = None

        # Answered habit reminders for a masked private habit show as a bare 'Reminder'
        if masked_habit_ids:
            masked_events = self.get_queryset().filter(
                user_id=user_id, event_type=TimelineEventType.HABIT, action_response__isnull=True,
                reference__model='Habit', reference__id__in=masked_habit_ids,
            )
            if parsed_date:
                masked_events = masked_events.filter(timestamp__gte=_day_start(parsed_date),
                                                     timestamp__lt=_day_start(parsed_date + timedelta(days=1)))
            for ev in masked_events:
                data.append({
                    'id': f'reminder-{ev.id}', 'timestamp': ev.timestamp.isoformat(),
                    'event_type': TimelineEventType.TEXT, 'event': 'Reminder',
                    'reference': None, 'action': None, 'action_response': None,
                    'created_at': ev.timestamp.isoformat(), 'updated_at': ev.timestamp.isoformat(),
                })

        # Inject routine events for the requested date (app-layer computation).
        # The template and mode come from one resolver, never from the weekday here.
        if parsed_date:
            detail = get_detail(user_id)
            resolved = resolve_day(user_id, parsed_date, detail=detail)
            day_info = day_payload(resolved)
            for block in resolved['blocks']:
                if not block['orphan']:
                    data.append(block_event(block, parsed_date))


            # Fitness blocks: a meal or workout block carries its fitness logging
            from board.day_views import hidden_ids as _hidden_ids
            from board import reminders
            from fitness.timeline import fitness_events, merge_meals_into_routine
            hidden_habits, hidden_metrics = _hidden_ids(request, user_id)
            merged = merge_meals_into_routine(data + fitness_events(user_id, parsed_date, hidden_habits, hidden_metrics))
            quick = reminders.quick_logs(user_id, parsed_date,
                                         [e for e in merged if e.get('event_type') == 'fitness'], hidden_metrics)
            data = reminders.by_time(e for e in merged if reminders.on_timeline(e))

        return Response({
            'status': 'success',
            'data': data,
            'day': day_info,
            'quick': quick,
            'has_more': len(data) == limit,
        })

    def create(self, request, **kwargs):
        """Allow manual creation of timeline events (e.g., text notes, meetings)."""
        user_id = request.session.get('user_id')
        serializer = self.get_serializer(data=request.data)
        if serializer.is_valid():
            serializer.save(user_id=user_id)
            return Response({
                'status': 'success',
                'data': serializer.data
            }, status=status.HTTP_201_CREATED)
        return Response({
            'status': 'failed',
            'error': serializer.errors
        }, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['put'])
    def respond(self, request, **kwargs):
        """
        Record the user's action response on a timeline event.
        Propagates to the source model (e.g., toggle HabitLog, mark Task done).
        """
        pk = int(kwargs['pk'])
        user_id = request.session.get('user_id')
        event = self.get_queryset().get(pk=pk, user_id=user_id)
        action_response = request.data.get('action_response')

        if not action_response:
            return Response({
                'status': 'failed',
                'error': 'action_response is required'
            }, status=status.HTTP_400_BAD_REQUEST)

        # A snooze is 'tomorrow' or a date (YYYY-MM-DD) that is today or later
        snooze = action_response.get('snooze') if isinstance(action_response, dict) else None
        if snooze and snooze != 'tomorrow':
            try:
                if datetime.strptime(str(snooze), '%Y-%m-%d').date() < timezone.localdate():
                    raise ValueError('past')
            except ValueError:
                return Response({
                    'status': 'failed',
                    'error': 'snooze must be tomorrow or a date from today onwards (YYYY-MM-DD)'
                }, status=status.HTTP_400_BAD_REQUEST)

        event.action_response = action_response
        event.save()

        # Propagate to source model
        propagation_result = self._propagate_action(event, action_response, user_id)

        return Response({
            'status': 'success',
            'data': self.get_serializer(event).data,
            'propagation': propagation_result
        })

    @respond.mapping.delete
    def unrespond(self, request, **kwargs):
        """Undo a Done or Skip on a habit, todo or meeting: the card is open again and so is its source."""
        user_id = request.session.get('user_id')
        event = self.get_queryset().get(pk=int(kwargs['pk']), user_id=user_id)
        response = event.action_response or {}
        if event.event_type not in (TimelineEventType.HABIT, TimelineEventType.TODO, TimelineEventType.MEETING) or 'mark_done' not in response:
            return Response({'status': 'failed', 'error': 'There is nothing to undo here'},
                            status=status.HTTP_400_BAD_REQUEST)
        result = {'propagated': False}
        if response.get('mark_done') and event.event_type != TimelineEventType.MEETING:   # nothing behind a meeting
            result = self._propagate_action(event, {'mark_done': False}, user_id)
            if not result.get('propagated'):
                return Response({'status': 'failed', 'error': result.get('reason') or 'Could not undo that'},
                                status=status.HTTP_400_BAD_REQUEST)
        event.action_response = None
        event.save(update_fields=['action_response', 'updated_at'])
        return Response({'status': 'success', 'data': self.get_serializer(event).data, 'propagation': result})

    def _propagate_action(self, event, action_response, user_id=None):
        """Propagate timeline action to the actual source model."""
        ref = event.reference
        if not ref:
            return {'propagated': False, 'reason': 'No reference'}

        model_name = ref.get('model')
        model_id = ref.get('id')

        try:
            if model_name in ('PrepConnection', 'PrepPlan'):
                from prep.lifecycle import timeline_decision
                return timeline_decision(user_id, model_name, model_id, action_response)
            if event.event_type == TimelineEventType.HABIT and model_name == 'Habit':
                mark_done = action_response.get('mark_done', False)
                # Log against the event's own date, not today: answering yesterday's card logs yesterday.
                event_day = timezone.localtime(event.timestamp).date()
                habit = visible_items(user_id, Habit, squads=False).get(pk=model_id)
                habit_log, _ = HabitLog.objects.get_or_create(habit=habit, date=event_day)
                habit_log.is_done = mark_done
                habit_log.save()
                return {'propagated': True, 'model': 'HabitLog', 'is_done': mark_done}

            elif event.event_type == TimelineEventType.TODO and model_name == 'Task':
                if action_response.get('snooze'):
                    # Move the deadline to the chosen day (default tomorrow), keeping the time of day
                    task = visible_items(user_id, Task).get(pk=model_id, is_deleted=False)
                    target = action_response['snooze']
                    new_day = (timezone.localdate() + timedelta(days=1) if target == 'tomorrow'
                               else datetime.strptime(str(target), '%Y-%m-%d').date())
                    time_of_day = timezone.localtime(task.deadline).time() if task.deadline else time(9, 0)
                    task.deadline = timezone.make_aware(datetime.combine(new_day, time_of_day))
                    task.save()
                    return {'propagated': True, 'model': 'Task', 'snoozed_to': task.deadline.isoformat()}
                mark_done = action_response.get('mark_done', False)
                task = visible_items(user_id, Task).get(pk=model_id)
                if task.board.type != 'personal':
                    from squads import items as squad_items
                    if squad_items.check_todo_update(task, user_id, {'is_done': mark_done}):
                        return {'propagated': False, 'reason': 'Only the assignee can close this todo'}
                    if task.is_done != mark_done:
                        squad_items.todo_closed(task, user_id, mark_done)
                task.is_done = mark_done
                task.save()
                return {'propagated': True, 'model': 'Task', 'is_done': mark_done}

            elif event.event_type == TimelineEventType.SLEEP_TRACKER:
                return {'propagated': False, 'reason': 'Sleep logged via daily_data API'}

            elif event.event_type == TimelineEventType.JOURNAL:
                return {'propagated': False, 'reason': 'Journal edited via daily_data API'}

            elif event.event_type == TimelineEventType.MEETING:
                return {'propagated': False, 'reason': 'Client-side action'}

            elif event.event_type == TimelineEventType.FRIEND_REQUEST and model_name == 'FriendRequest':
                freq = FriendRequest.objects.get(pk=model_id, to_user_id=user_id)
                if freq.status != FriendRequestStatus.PENDING:
                    return {'propagated': False, 'reason': 'Already responded'}
                if action_response.get('accept'):
                    _accept_friend_request(freq)
                    return {'propagated': True, 'action': 'accepted'}
                else:
                    freq.status = FriendRequestStatus.DECLINED
                    freq.save()
                    TimelineEvent.objects.filter(pk=event.pk).update(action=None)
                    return {'propagated': True, 'action': 'declined'}

            elif event.event_type == TimelineEventType.ACCOUNTABILITY_INVITE and model_name == 'AccountabilityPartner':
                ap = AccountabilityPartner.objects.get(pk=model_id, partner_id=user_id)
                if ap.status != AccountabilityPartnerStatus.REQUEST_SENT:
                    return {'propagated': False, 'reason': 'Already responded'}
                if action_response.get('accept'):
                    _accept_accountability_invite(ap, user_id)
                    return {'propagated': True, 'action': 'accepted'}
                else:
                    ap.status = AccountabilityPartnerStatus.INACTIVE
                    ap.save()
                    TimelineEvent.objects.filter(pk=event.pk).update(action=None)
                    return {'propagated': True, 'action': 'declined'}

        except Exception as e:
            return {'propagated': False, 'reason': str(e)}

        return {'propagated': False, 'reason': 'Unknown event type'}

    @action(detail=False, methods=['post'], url_path='generate')
    def generate(self, request, **kwargs):
        """Generate timeline events for a specific date if not already generated."""
        from django.contrib.auth.models import User
        from board.tasks import _generate_habit_events, _generate_todo_events, _sync_calendar_events

        user_id = request.session.get('user_id')
        date_str = request.data.get('date')
        if not date_str:
            return Response({'status': 'error', 'message': 'date required'}, status=400)

        try:
            target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
        except ValueError:
            return Response({'status': 'error', 'message': 'invalid date'}, status=400)

        today = timezone.localdate()
        if abs((target_date - today).days) > 30:
            return Response({'status': 'error', 'message': 'date out of range'}, status=400)

        try:
            user = User.objects.get(id=user_id)
        except User.DoesNotExist:
            return Response({'status': 'error', 'message': 'user not found'}, status=404)

        weekday = target_date.weekday()
        _generate_habit_events(user, target_date, weekday)
        _generate_todo_events(user, target_date)
        _sync_calendar_events(user, target_date)

        return Response({'status': 'success'})

    def destroy(self, request, **kwargs):
        """Don't actually delete timeline events."""
        return Response({
            'status': 'failed',
            'error': 'Timeline events cannot be deleted'
        }, status=status.HTTP_405_METHOD_NOT_ALLOWED)


class RemindersView(APIView):
    """GET ?date=YYYY-MM-DD: what to notify about on a day. None of it is listed on the timeline."""

    def get(self, request):
        from board import reminders
        from board.day_views import hidden_ids
        user_id = request.session.get('user_id')
        if not user_id:
            return Response({'status': 'failed', 'error': 'Not signed in'}, status=status.HTTP_401_UNAUTHORIZED)
        try:
            day = datetime.strptime(request.GET.get('date', ''), '%Y-%m-%d').date()
        except ValueError:
            return Response({'status': 'failed', 'error': 'date required'}, status=status.HTTP_400_BAD_REQUEST)
        hidden_habits, hidden_metrics = hidden_ids(request, user_id)
        return Response({'status': 'success',
                         'data': reminders.reminders_for(user_id, day, hidden_habits, hidden_metrics)})


class SearchEngineViewSet(NoDestroyViewSet):
    """Read-only master list of search engines."""
    serializer_class = SearchEngineSerializer

    def get_queryset(self):
        return SearchEngine.objects.filter(is_active=True)

    def list(self, request, **kwargs):
        data = self.get_serializer(self.get_queryset(), many=True).data
        return Response({'status': 'success', 'data': data})


class FriendViewSet(AuthenticatedModelViewSet):
    serializer_class = FriendSerializer

    def get_queryset(self):
        return Friend.objects.all()

    def list(self, request, **kwargs):
        user_id = request.session.get('user_id')
        friends = self.get_queryset().filter(user_id=user_id).select_related('friend')
        return Response({'status': 'success', 'data': FriendSerializer(friends, many=True).data})

    def destroy(self, request, **kwargs):
        """Revoke friendship — removes both directions and cleans up the friend request."""
        user_id = request.session.get('user_id')
        pk = int(kwargs['pk'])
        friendship = self.get_queryset().get(pk=pk, user_id=user_id)
        friend_id = friendship.friend_id
        Friend.objects.filter(user_id=user_id, friend_id=friend_id).delete()
        Friend.objects.filter(user_id=friend_id, friend_id=user_id).delete()
        FriendRequest.objects.filter(
            from_user_id__in=[user_id, friend_id],
            to_user_id__in=[user_id, friend_id],
        ).delete()
        return Response({'status': 'success', 'message': 'Friendship removed'})

    @action(detail=False, methods=['post'], url_path='send_request')
    def send_request(self, request, **kwargs):
        user_id = request.session.get('user_id')
        email = request.data.get('email', '').strip()

        if not email:
            return Response({'status': 'failed', 'error': 'Email is required'}, status=400)

        try:
            to_user = User.objects.get(email=email)
        except User.DoesNotExist:
            to_user = None

        from_user = User.objects.get(pk=user_id)
        from_name = from_user.get_full_name() or from_user.username

        if to_user is None:
            # Non-registered user — store by email and send invite
            if FriendRequest.objects.filter(from_user=from_user, invited_email=email).exists():
                return Response({'status': 'failed', 'error': 'Friend request already sent'}, status=400)
            freq = FriendRequest.objects.create(
                from_user=from_user,
                to_user=None,
                invited_email=email,
                status=FriendRequestStatus.PENDING,
            )
            site_url = request.build_absolute_uri('/')
            _send_friend_request_email(email, from_name, freq.token, site_url)
            return Response({'status': 'success', 'message': 'Friend request sent'})

        if to_user.id == user_id:
            return Response({'status': 'failed', 'error': 'Cannot send friend request to yourself'}, status=400)

        if Friend.objects.filter(user_id=user_id, friend=to_user).exists():
            return Response({'status': 'failed', 'error': 'Already friends'}, status=400)

        # Check if they sent us a request already — auto-accept mutual
        existing_reverse = FriendRequest.objects.filter(
            from_user=to_user, to_user_id=user_id, status=FriendRequestStatus.PENDING
        ).first()
        if existing_reverse:
            _accept_friend_request(existing_reverse)
            return Response({'status': 'success', 'message': 'Mutual request found — you are now friends!'})

        freq, created = FriendRequest.objects.get_or_create(
            from_user=from_user,
            to_user=to_user,
            defaults={'status': FriendRequestStatus.PENDING},
        )
        if not created:
            if freq.status == FriendRequestStatus.PENDING:
                return Response({'status': 'failed', 'error': 'Friend request already sent'}, status=400)
            freq.status = FriendRequestStatus.PENDING
            freq.save()

        TimelineEvent.objects.create(
            user=to_user,
            timestamp=timezone.now(),
            event_type=TimelineEventType.FRIEND_REQUEST,
            event=f"{from_name} sent you a friend request",
            reference={'model': 'FriendRequest', 'id': freq.id},
            action={'accept': [True, False]},
        )
        site_url = request.build_absolute_uri('/')
        _send_friend_request_email(to_user.email, from_name, freq.token, site_url)
        return Response({'status': 'success', 'message': 'Friend request sent'})

    @action(detail=False, methods=['get'])
    def requests(self, request, **kwargs):
        user_id = request.session.get('user_id')
        received = FriendRequest.objects.filter(to_user_id=user_id, status=FriendRequestStatus.PENDING)
        sent = FriendRequest.objects.filter(from_user_id=user_id).exclude(status=FriendRequestStatus.DECLINED)
        return Response({
            'status': 'success',
            'data': {
                'received': FriendRequestSerializer(received, many=True).data,
                'sent': FriendRequestSerializer(sent, many=True).data,
            }
        })


class FriendRequestViewSet(AuthenticatedModelViewSet):
    serializer_class = FriendRequestSerializer

    def get_queryset(self):
        return FriendRequest.objects.all()

    def list(self, request, **kwargs):
        user_id = request.session.get('user_id')
        queryset = self.get_queryset().filter(to_user_id=user_id, status=FriendRequestStatus.PENDING)
        return Response({'status': 'success', 'data': FriendRequestSerializer(queryset, many=True).data})

    @action(detail=True, methods=['post'])
    def accept(self, request, **kwargs):
        user_id = request.session.get('user_id')
        freq = self.get_queryset().get(pk=int(kwargs['pk']), to_user_id=user_id)
        if freq.status != FriendRequestStatus.PENDING:
            return Response({'status': 'failed', 'error': 'Already responded'}, status=400)
        _accept_friend_request(freq)
        return Response({'status': 'success', 'message': 'Friend request accepted'})

    @action(detail=True, methods=['post'])
    def decline(self, request, **kwargs):
        user_id = request.session.get('user_id')
        freq = self.get_queryset().get(pk=int(kwargs['pk']), to_user_id=user_id)
        if freq.status != FriendRequestStatus.PENDING:
            return Response({'status': 'failed', 'error': 'Already responded'}, status=400)
        freq.status = FriendRequestStatus.DECLINED
        freq.save()
        TimelineEvent.objects.filter(
            user_id=user_id,
            event_type=TimelineEventType.FRIEND_REQUEST,
            reference__model='FriendRequest',
            reference__id=freq.id,
        ).update(action=None)
        return Response({'status': 'success', 'message': 'Friend request declined'})

    @action(detail=True, methods=['delete'])
    def withdraw(self, request, **kwargs):
        user_id = request.session.get('user_id')
        freq = self.get_queryset().get(pk=int(kwargs['pk']), from_user_id=user_id)
        freq_id = freq.id
        TimelineEvent.objects.filter(
            event_type=TimelineEventType.FRIEND_REQUEST,
            reference__model='FriendRequest',
            reference__id=freq_id,
        ).delete()
        freq.delete()
        return Response({'status': 'success', 'message': 'Friend request withdrawn'})


class AccountabilityPartnerViewSet(AuthenticatedModelViewSet):
    serializer_class = AccountabilityPartnerSerializer

    def get_queryset(self):
        return AccountabilityPartner.objects.select_related('habit__user', 'partner')

    def list(self, request, **kwargs):
        user_id = request.session.get('user_id')
        habit_id = request.GET.get('habit_id')
        if habit_id:
            queryset = self.get_queryset().filter(habit__user_id=user_id, habit_id=habit_id)
        else:
            queryset = self.get_queryset().filter(
                partner_id=user_id, status=AccountabilityPartnerStatus.ACTIVE,
                habit__status=HabitStatus.ACTIVE.value,
            )
        return Response({'status': 'success', 'data': AccountabilityPartnerSerializer(queryset, many=True).data})

    @action(detail=False, methods=['get'], url_path='my_invites')
    def my_invites(self, request, **kwargs):
        user_id = request.session.get('user_id')
        invites = self.get_queryset().filter(partner_id=user_id, status=AccountabilityPartnerStatus.REQUEST_SENT)
        return Response({'status': 'success', 'data': AccountabilityPartnerSerializer(invites, many=True).data})

    def create(self, request, **kwargs):
        user_id = request.session.get('user_id')
        habit_id = request.data.get('habit_id')
        email = request.data.get('email', '').strip()

        if not habit_id or not email:
            return Response({'status': 'failed', 'error': 'habit_id and email are required'}, status=400)

        try:
            habit = visible_items(user_id, Habit, squads=False).get(pk=habit_id, status=HabitStatus.ACTIVE.value)
        except Habit.DoesNotExist:
            return Response({'status': 'failed', 'error': 'Habit not found'}, status=404)

        if habit.is_private:
            return Response({'status': 'failed', 'error': 'Private habits cannot be shared with partners'},
                            status=400)

        try:
            partner_user = User.objects.get(email=email)
        except User.DoesNotExist:
            partner_user = None

        if partner_user and partner_user.id == user_id:
            return Response({'status': 'failed', 'error': 'Cannot add yourself as partner'}, status=400)

        if partner_user and AccountabilityPartner.objects.filter(habit=habit, partner=partner_user).exists():
            return Response({'status': 'failed', 'error': 'Already an accountability partner for this habit'}, status=400)

        is_friend = partner_user and Friend.objects.filter(user_id=user_id, friend=partner_user).exists()
        ap_status = AccountabilityPartnerStatus.ACTIVE if is_friend else AccountabilityPartnerStatus.REQUEST_SENT

        ap = AccountabilityPartner.objects.create(
            habit=habit,
            partner=partner_user,
            invited_email=email,
            status=ap_status,
        )

        owner = User.objects.get(pk=user_id)
        owner_name = owner.get_full_name() or owner.username

        if partner_user:
            if is_friend:
                TimelineEvent.objects.create(
                    user=partner_user,
                    timestamp=timezone.now(),
                    event_type=TimelineEventType.ACCOUNTABILITY_INVITE,
                    event=f"{owner_name} added you as accountability partner for: {habit.habit}",
                    reference={'model': 'AccountabilityPartner', 'id': ap.id, 'type': 'accepted'},
                    action=None,
                )
                _create_partner_habit_entry(ap, timezone.localdate())
            else:
                TimelineEvent.objects.create(
                    user=partner_user,
                    timestamp=timezone.now(),
                    event_type=TimelineEventType.ACCOUNTABILITY_INVITE,
                    event=f"{owner_name} invited you as accountability partner for: {habit.habit}",
                    reference={'model': 'AccountabilityPartner', 'id': ap.id},
                    action={'accept': [True, False]},
                )
                site_url = request.build_absolute_uri('/')
                _send_accountability_email(partner_user.email, owner_name, habit.habit, ap.token, site_url)
        else:
            site_url = request.build_absolute_uri('/')
            _send_accountability_email(email, owner_name, habit.habit, ap.token, site_url)

        return Response({'status': 'success', 'data': AccountabilityPartnerSerializer(ap).data}, status=201)

    def destroy(self, request, **kwargs):
        """Habit owner removes a partner."""
        user_id = request.session.get('user_id')
        pk = int(kwargs['pk'])
        ap = self.get_queryset().get(pk=pk, habit__user_id=user_id)
        if ap.partner:
            TimelineEvent.objects.filter(
                user=ap.partner,
                event_type__in=[TimelineEventType.ACCOUNTABILITY_INVITE, TimelineEventType.ACCOUNTABILITY_HABIT],
                reference__model='AccountabilityPartner',
                reference__id=ap.id,
            ).delete()
        ap.delete()
        return Response({'status': 'success', 'message': 'Accountability partner removed'})

    @action(detail=True, methods=['post'])
    def accept(self, request, **kwargs):
        user_id = request.session.get('user_id')
        ap = self.get_queryset().get(pk=int(kwargs['pk']), partner_id=user_id)
        if ap.status != AccountabilityPartnerStatus.REQUEST_SENT:
            return Response({'status': 'failed', 'error': 'Invite already responded to'}, status=400)
        _accept_accountability_invite(ap, user_id)
        update_daily_streak(user_id)
        award_points(user_id, 'achievement')
        return Response({'status': 'success', 'message': 'Accepted'})

    @action(detail=True, methods=['post'])
    def decline(self, request, **kwargs):
        user_id = request.session.get('user_id')
        ap = self.get_queryset().get(pk=int(kwargs['pk']), partner_id=user_id)
        if ap.status != AccountabilityPartnerStatus.REQUEST_SENT:
            return Response({'status': 'failed', 'error': 'Invite already responded to'}, status=400)
        ap.status = AccountabilityPartnerStatus.INACTIVE
        ap.save()
        TimelineEvent.objects.filter(
            user_id=user_id,
            event_type=TimelineEventType.ACCOUNTABILITY_INVITE,
            reference__model='AccountabilityPartner',
            reference__id=ap.id,
        ).update(action=None)
        return Response({'status': 'success', 'message': 'Declined'})

    @action(detail=True, methods=['post'])
    def check(self, request, **kwargs):
        """Return the habit status for this partnership on the given date (partner-only, no side effects)."""
        user_id = request.session.get('user_id')
        ap = self.get_queryset().get(pk=int(kwargs['pk']), partner_id=user_id, status=AccountabilityPartnerStatus.ACTIVE)
        date_str = request.data.get('date')
        try:
            check_date = datetime.strptime(date_str, '%Y-%m-%d').date() if date_str else timezone.localdate()
        except ValueError:
            check_date = timezone.localdate()
        log = HabitLog.objects.filter(habit=ap.habit, date=check_date).first()
        return Response({
            'status': 'success',
            'data': {
                'habit': ap.habit.habit,
                'date': check_date.isoformat(),
                'is_done': log.is_done if log else False,
            }
        })

    @action(detail=True, methods=['post'])
    def remind(self, request, **kwargs):
        """Partner sends a reminder to the habit owner."""
        user_id = request.session.get('user_id')
        ap = self.get_queryset().get(pk=int(kwargs['pk']), partner_id=user_id, status=AccountabilityPartnerStatus.ACTIVE)
        partner = User.objects.get(pk=user_id)
        partner_name = partner.get_full_name() or partner.username
        TimelineEvent.objects.create(
            user=ap.habit.user,
            # Shows 15 minutes after the partner taps Remind
            timestamp=timezone.now() + timedelta(minutes=15),
            event_type=TimelineEventType.ACCOUNTABILITY_HABIT,
            event=f"{partner_name} reminded you to: {ap.habit.habit}",
            reference={'model': 'AccountabilityPartner', 'id': ap.id, 'type': 'reminder'},
            action=None,
        )
        return Response({'status': 'success', 'message': 'Reminder sent'})


class GamificationView(APIView):
    """Return user gamification stats + all achievements (with unlocked status)."""

    def get(self, request):
        user_id = request.session.get('user_id')
        if not user_id:
            return Response({'status': 'failed', 'error': 'Not authenticated'}, status=401)

        from board.gamification import get_level_info, trophy_board
        from board.streaks import FREEZE_BONUS_EVERY, FREEZE_EVERY, MAX_FREEZES
        # Closes any idle days, so a lapsed streak shows as lapsed instead of its old number.
        ud = refresh_streak(user_id)
        level_num, level_name, threshold, next_threshold = get_level_info(ud.total_points)
        xp_in_level = ud.total_points - threshold
        xp_needed = next_threshold - threshold
        xp_pct = round((xp_in_level / xp_needed) * 100, 1) if xp_needed > 0 else 100.0

        achievements = Achievement.objects.all().order_by('id')
        serializer = AchievementSerializer(achievements, many=True, context={'user_id': user_id})

        return Response({
            'status': 'success',
            'data': {
                'total_points': ud.total_points,
                'level': level_num,
                'level_name': level_name,
                'xp_pct': xp_pct,
                'xp_in_level': xp_in_level,
                'xp_needed': xp_needed,
                'current_streak': ud.current_streak,
                'longest_streak': ud.longest_streak,
                'freezes': ud.freezes,
                'achievements': serializer.data,
                'trophies': trophy_board(user_id),
                'freeze_rules': {'max': MAX_FREEZES, 'have': ud.freezes, 'next_streak_in': FREEZE_EVERY - ud.current_streak % FREEZE_EVERY,
                                 'next_month_in': FREEZE_BONUS_EVERY - ud.current_streak % FREEZE_BONUS_EVERY},
                'unlocked_count': UserAchievement.objects.filter(user_id=user_id).count(),
                'total_count': achievements.count(),
            }
        })


class StreakEventsView(APIView):
    """Streak changes not yet shown to the user (GET), and marking them shown (POST)."""

    def get(self, request):
        user_id = request.session.get('user_id')
        if not user_id:
            return Response({'status': 'failed', 'error': 'Not authenticated'}, status=401)
        from board.streak_events import pending_events
        return Response({'status': 'success', 'data': pending_events(user_id)})

    def post(self, request):
        user_id = request.session.get('user_id')
        if not user_id:
            return Response({'status': 'failed', 'error': 'Not authenticated'}, status=401)
        from board.days import logical_today
        today = logical_today(user_id)
        try:
            day = date.fromisoformat(str(request.data.get('today')))
        except ValueError:
            return Response({'status': 'failed', 'error': 'today (YYYY-MM-DD) is required'},
                            status=status.HTTP_400_BAD_REQUEST)
        day = min(day, today)
        changes = {'streak_seen_through': day - timedelta(days=1)}
        if request.data.get('up'):
            changes['streak_up_seen'] = day
        UserDetail.objects.filter(user_id=user_id).update(**changes)
        return Response({'status': 'success'})


class OnboardingCompleteView(APIView):
    def post(self, request):
        user_id = request.session.get('user_id')
        if not user_id:
            return Response({'status': 'failed', 'error': 'Not authenticated'}, status=401)
        UserDetail.objects.filter(user_id=user_id).update(is_onboarded=True)
        return Response({'status': 'success'})


class FeedbackView(APIView):
    def post(self, request):
        user_id = request.session.get('user_id')
        fb_type = request.data.get('type', 'general')
        subject = request.data.get('subject', '').strip()
        message = request.data.get('message', '').strip()
        if not subject or not message:
            return Response({'status': 'error', 'error': 'Subject and message are required.'})
        user = User.objects.filter(id=user_id).first() if user_id else None
        Feedback.objects.create(user=user, type=fb_type, subject=subject, message=message)
        return Response({'status': 'success'})


# Category weights out of 10. A day's score is what you've done out of what the day asks
# of you, so it starts at 0 and only reaches 10 once everything for the day is done.
# A category with nothing in it that day drops out (its weight is shared by the rest).
SCORE_WEIGHTS = {'habit': 4, 'routine': 3, 'todo': 1, 'tracker': 1, 'journal': 1}


def _compute_productivity_score(user_id, target_date, now=None, include_private=False):
    """Compute productivity score for a given date. Returns a dict."""
    return _productivity_scores(user_id, [target_date], now=now, include_private=include_private)[target_date]


def _productivity_scores(user_id, dates, now=None, include_private=False):
    """
    Productivity scores for many dates of one user, {date: dict}.

    Every category is loaded once for the whole range and split per date in memory,
    so 30 days cost about the same number of queries as one.
    """
    from board.days import resolve_days
    from board.metrics import light_dates, reminder_time, target_on, value_of
    from board.models import HabitKind, Metric, MetricEntry
    from fitness.models import SessionStatus, WorkoutSession
    dates = list(dates)
    lo, hi = min(dates), max(dates)

    # Habits: every habit scheduled for the day. The fitness Health habit is left out (its
    # water / protein / sleep are the trackers below), and so is Activity on a day the
    # workout was skipped (a deliberate choice, like a skipped routine block).
    habits_qs = visible_items(user_id, Habit, squads=False).filter(status=HabitStatus.ACTIVE.value, is_system=False) \
        .exclude(kind=HabitKind.HEALTH)
    if not include_private:
        habits_qs = habits_qs.filter(is_private=False)
    habits = list(habits_qs.only('id', 'habit', 'frequency', 'kind'))
    skipped = set(WorkoutSession.objects.filter(user_id=user_id, date__gte=lo, date__lte=hi,
                                                status=SessionStatus.SKIPPED).values_list('date', flat=True))
    done_by_date = {}
    for hid, d in HabitLog.objects.filter(habit_id__in=[h.id for h in habits], date__gte=lo, date__lte=hi,
                                          is_done=True).values_list('habit_id', 'date'):
        done_by_date.setdefault(d, set()).add(hid)

    # Routine: every block of the day. Skipped and dropped (running late) blocks are a
    # deliberate choice and stay out.
    detail = UserDetail.objects.filter(user_id=user_id).first()
    resolved = resolve_days(user_id, dates, now=now, detail=detail)

    # Todos: due that day (by deadline), or done that day without a deadline
    tasks_qs = visible_items(user_id, Task, squads=False).filter(is_deleted=False)
    day_lo = timezone.make_aware(datetime.combine(lo, time.min))
    day_hi = timezone.make_aware(datetime.combine(hi + timedelta(days=1), time.min))
    due, open_todos_by_date = {}, {}
    for deadline, is_done, name, created in tasks_qs.filter(deadline__gte=day_lo, deadline__lt=day_hi) \
            .values_list('deadline', 'is_done', 'task_name', 'created_at'):
        d = timezone.localtime(deadline).date()
        n = due.setdefault(d, [0, 0])
        n[0] += 1
        n[1] += is_done
        if not is_done:
            open_todos_by_date.setdefault(d, []).append((created, name))
    done_no_deadline = {}
    for (updated_at,) in tasks_qs.filter(deadline__isnull=True, is_done=True,
                                         updated_at__gte=day_lo, updated_at__lt=day_hi).values_list('updated_at'):
        d = timezone.localtime(updated_at).date()
        done_no_deadline[d] = done_no_deadline.get(d, 0) + 1

    daily = {dd.date: dd for dd in DailyData.objects.filter(user_id=user_id, date__gte=lo, date__lte=hi)}

    # Trackers, one share each:
    #   at most + limit:  earned while you stay within the limit
    #   at least + target: earned once the target is reached
    #   no target:        earned by logging; part of the day when it has a reminder (or is logged)
    # Slips never count.
    # Weekly and longer trackers have no daily due, so they stay out of the day's score
    trackers_qs = visible_items(user_id, Metric, squads=False).filter(period='daily').exclude(system_key='slip')
    if not include_private:
        trackers_qs = trackers_qs.filter(is_private=False)
    trackers = [(m, timezone.localtime(m.created_at).date(), reminder_time(m, detail) is not None)
                for m in trackers_qs]
    entries = {}
    for e in MetricEntry.objects.filter(metric_id__in=[m.id for m, _, _ in trackers], date__gte=lo, date__lte=hi):
        entries.setdefault((e.metric_id, e.date), []).append(e)
    light = light_dates(user_id, lo, hi) if any(m.target_light is not None for m, _, _ in trackers) else set()

    out = {}
    for target_date in dates:
        weekday = target_date.weekday()
        done_ids = done_by_date.get(target_date, set())
        habits_due = habits_done = 0
        open_habits = []
        for habit in habits:
            if target_date in skipped and habit.kind == HabitKind.ACTIVITY:
                continue
            scheduled = not habit.frequency or weekday in habit.frequency
            if scheduled or habit.id in done_ids:
                habits_due += 1
                habits_done += habit.id in done_ids
                if habit.id not in done_ids:
                    open_habits.append(habit.habit)

        blocks = resolved[target_date]['blocks']
        routine_done = sum(1 for b in blocks if b['status'] == 'done')
        routine_due = sum(1 for b in blocks if b['status'] in ('done', 'missed', 'pending'))
        open_blocks = [b['title'] for b in blocks if b['status'] in ('missed', 'pending')]

        todos_due, todos_done_deadline = due.get(target_date, (0, 0))
        total_todos_done = todos_done_deadline + done_no_deadline.get(target_date, 0)
        todos_count = max(todos_due, total_todos_done)
        # Newest first, as the Task ordering gave them
        open_todos = [n for _, n in sorted(open_todos_by_date.get(target_date, []),
                                           key=lambda x: x[0], reverse=True)[:10]]

        daily_data = daily.get(target_date)
        journaled = bool(daily_data and daily_data.journal and daily_data.journal.strip())
        sleep_logged = bool(daily_data and daily_data.sleep_hours is not None)

        trackers_due = trackers_done = 0
        open_trackers = []
        for m, created, has_reminder in trackers:
            if created > target_date:
                continue
            day_entries = entries.get((m.id, target_date), [])
            target = target_on(m, target_date in light)
            value = value_of(m, day_entries)
            if target is not None and m.direction == 'at_most':
                is_due, earned = True, value <= target
            elif target is not None:
                is_due, earned = True, value >= target
            else:
                earned = bool(day_entries)
                is_due = earned or has_reminder
            trackers_due += is_due
            trackers_done += earned and is_due
            if is_due and not earned:
                open_trackers.append({'name': m.name, 'unit': m.unit, 'value': float(value or 0),
                                      'target': float(target) if target is not None else None,
                                      'limit': m.direction == 'at_most'})

        parts = {'habit': (habits_done, habits_due), 'routine': (routine_done, routine_due),
                 'todo': (total_todos_done, todos_count), 'tracker': (trackers_done, trackers_due),
                 'journal': (int(journaled), 1)}
        available = sum(SCORE_WEIGHTS[k] for k, (_, n) in parts.items() if n)
        earned = sum(SCORE_WEIGHTS[k] * d / n for k, (d, n) in parts.items() if n)
        total = round(10 * earned / available, 1) if available else 0.0
        # Each category's share of the 10, as it stands
        share = {k: round(10 * SCORE_WEIGHTS[k] * d / n / available, 1) if n else 0.0 for k, (d, n) in parts.items()}
        # What made the score, for the breakdown under the ring: each part's points of its
        # possible points, and what's still open in it
        open_items = {'habit': open_habits, 'routine': open_blocks, 'todo': open_todos,
                      'tracker': open_trackers, 'journal': [] if journaled else ['Write today’s journal']}
        labels = {'habit': 'Habits', 'routine': 'Routine', 'todo': 'Todos', 'tracker': 'Trackers', 'journal': 'Journal'}
        detail_parts = [{'key': k, 'label': labels[k], 'done': d, 'of': n,
                         'points': share[k], 'max': round(10 * SCORE_WEIGHTS[k] / available, 1) if available else 0.0,
                         'open': open_items[k]} for k, (d, n) in parts.items() if n]
        out[target_date] = {
            'total': total,
            **share,
            'parts': detail_parts,
            'breakdown': {
                'habits_done': habits_done,
                'habits_due': habits_due,
                'routine_done': routine_done,
                'routine_due': routine_due,
                'todos_done': total_todos_done,
                'todos_due': todos_due,
                'trackers_done': trackers_done,
                'trackers_due': trackers_due,
                'journaled': journaled,
                'sleep_logged': sleep_logged,
            }
        }
    return out


class ProductivityScoreView(APIView):
    """Compute productivity score for today (or a given date via ?date=YYYY-MM-DD)."""

    def get(self, request):
        user_id = request.session.get('user_id')
        if not user_id:
            return Response({'status': 'failed', 'error': 'Not authenticated'}, status=401)

        now = timezone.now()
        date_param = request.GET.get('date')
        if date_param:
            try:
                target_date = datetime.strptime(date_param, '%Y-%m-%d').date()
            except ValueError:
                return Response({'status': 'failed', 'error': 'Invalid date'}, status=400)
        else:
            target_date = timezone.localdate()

        data = _compute_productivity_score(user_id, target_date, now=now,
                                           include_private=privacy.include_private(request))
        return Response({'status': 'success', 'data': data})


class RaceView(APIView):
    """Reps through the day for ?date= (default today), with the past days to race: see board/race.py."""

    def get(self, request):
        user_id = request.session.get('user_id')
        if not user_id:
            return Response({'status': 'failed', 'error': 'Not authenticated'}, status=401)
        from board.days import get_detail, logical_today
        from board.race import race
        detail = get_detail(user_id)
        try:
            day = (datetime.strptime(request.GET['date'], '%Y-%m-%d').date() if request.GET.get('date')
                   else logical_today(user_id, detail=detail))
            squad_id = int(request.GET['squad']) if request.GET.get('squad') else None
        except ValueError:
            return Response({'status': 'failed', 'error': 'Invalid date or squad'}, status=400)
        return Response({'status': 'success', 'data': race(
            user_id, detail, day, private=privacy.include_private(request), squad_id=squad_id)})


class ProductivityScoreHistoryView(APIView):
    """Return productivity scores for the last N days (default 7)."""

    def get(self, request):
        user_id = request.session.get('user_id')
        if not user_id:
            return Response({'status': 'failed', 'error': 'Not authenticated'}, status=401)

        from datetime import timedelta
        try:
            days = max(1, min(int(request.GET.get('days', 7)), 365))
        except ValueError:
            days = 7
        now = timezone.now()
        today = timezone.localdate()

        # Longer ranges stop where the account began; 30 days and under always show in full
        from django.contrib.auth.models import User
        from board.models import DaySummary
        joined = timezone.localtime(User.objects.get(pk=user_id).date_joined).date()
        first = DaySummary.objects.filter(user_id=user_id).order_by('date').values_list('date', flat=True).first()
        start = max(today - timedelta(days=days - 1), min(joined, first or joined, today - timedelta(days=29)))
        span = [start + timedelta(days=i) for i in range((today - start).days + 1)]
        scores = _productivity_scores(user_id, span, now=now, include_private=privacy.include_private(request))
        history = [{'date': d.isoformat(), 'score': scores[d]['total']} for d in span]

        return Response({'status': 'success', 'data': history})


def process_invite_token(token_str, user):
    """
    Accept a pending invite (FriendRequest or AccountabilityPartner) identified by token_str
    for the given user.
    Returns 'accepted', 'wrong_user', or 'not_found'.
    """
    import uuid as _uuid
    try:
        token_uuid = _uuid.UUID(token_str)
    except (ValueError, AttributeError):
        return 'not_found'

    freq = FriendRequest.objects.filter(token=token_uuid, status=FriendRequestStatus.PENDING).first()
    if freq:
        if freq.to_user_id and freq.to_user_id != user.id:
            return 'wrong_user'
        if freq.to_user_id is None:
            if freq.invited_email and freq.invited_email.lower() != user.email.lower():
                return 'wrong_user'
            freq.to_user = user
            freq.save()
        _accept_friend_request(freq)
        return 'accepted'

    ap = AccountabilityPartner.objects.filter(token=token_uuid, status=AccountabilityPartnerStatus.REQUEST_SENT).first()
    if ap:
        if ap.partner_id and ap.partner_id != user.id:
            return 'wrong_user'
        if ap.partner_id is None:
            if ap.invited_email and ap.invited_email.lower() != user.email.lower():
                return 'wrong_user'
            ap.partner = user
            ap.save()
        _accept_accountability_invite(ap, user.id)
        return 'accepted'

    return 'not_found'


def accept_invite_by_token(request, token):
    """
    Token-based invite acceptance link used in emails.
    - If the user is logged in: accept immediately and redirect to the app.
    - If not: store the token in session and redirect to the main page so the user
      can log in / sign up via the normal UI. The login signal finishes the acceptance.
    """
    from django.shortcuts import redirect as _redirect

    user_id = request.session.get('user_id') or (request.user.id if request.user.is_authenticated else None)
    if not user_id:
        request.session['pending_invite_token'] = str(token)
        return _redirect('/')

    user = User.objects.get(pk=user_id)
    result = process_invite_token(str(token), user)
    if result == 'accepted':
        return _redirect('/board/?invite_accepted=1#friends')
    if result == 'wrong_user':
        return _redirect('/board/?invite_error=wrong_user#friends')
    return _redirect('/board/#friends')