"""
Connection and habit lifecycle.

  connect            active; a paused prep habit resumes; archived habits are offered back
  explicit disconnect revoked; the habit is archived at once
  uninstall / no sync for HEARTBEAT_DAYS   disconnected; the habit is paused (no lapses) and the
                     timeline asks: archive, keep paused, or reconnect
  disconnected for ARCHIVE_AFTER_DAYS with no answer   archived
"""
from datetime import timedelta

from django.utils import timezone

from board.models import Habit, HabitKind, HabitStatus, TimelineEvent, TimelineEventType
from prep.models import ConnectionState, PrepConnection, PrepPlan

HEARTBEAT_DAYS = 5
ARCHIVE_AFTER_DAYS = 7
DECISIONS = ['Archive the prep habit', 'Keep it paused for now', "I'll reconnect from the extension"]
COMPLETION_DECISIONS = ['Hallmark the plan', "I'll restructure it in the extension", 'Not now']


def prep_habits(user_id, statuses=None):
    qs = Habit.objects.filter(user_id=user_id, kind=HabitKind.PREP)
    return qs.filter(status__in=statuses) if statuses else qs


def candidate_habits(user_id):
    """Habits the user could hand over to the prep plan: their own live habits and archived prep ones."""
    own = Habit.objects.filter(user_id=user_id, kind=HabitKind.USER, is_private=False, is_system=False,
                               linked_squad_habit__isnull=True,
                               status__in=[HabitStatus.ACTIVE.value, HabitStatus.PAUSED.value])
    archived = prep_habits(user_id, [HabitStatus.ARCHIVED.value])
    out = [{'id': h.id, 'name': h.habit, 'kind': 'own', 'status': h.status} for h in own.order_by('habit')]
    out += [{'id': h.id, 'name': h.habit, 'kind': 'archived_prep', 'status': h.status} for h in archived.order_by('-id')]
    return out


def pause_habits(user_id):
    prep_habits(user_id, [HabitStatus.ACTIVE.value]).update(status=HabitStatus.PAUSED.value)


def archive_habits(user_id, statuses=(HabitStatus.ACTIVE.value, HabitStatus.PAUSED.value)):
    prep_habits(user_id, list(statuses)).update(status=HabitStatus.ARCHIVED.value)


def resume_paused(user_id):
    prep_habits(user_id, [HabitStatus.PAUSED.value]).update(status=HabitStatus.ACTIVE.value)


def other_live_connections(user_id, exclude_id):
    return PrepConnection.objects.filter(user_id=user_id, state=ConnectionState.ACTIVE).exclude(pk=exclude_id).exists()


def mark_disconnected(conn, reason=''):
    if conn.state != ConnectionState.ACTIVE:
        return False
    conn.state = ConnectionState.DISCONNECTED
    conn.disconnected_at = timezone.now()
    conn.save(update_fields=['state', 'disconnected_at'])
    if other_live_connections(conn.user_id, conn.pk):
        return True   # another browser is still connected: nothing to pause
    pause_habits(conn.user_id)
    if prep_habits(conn.user_id, [HabitStatus.PAUSED.value]).exists():
        TimelineEvent.objects.create(
            user_id=conn.user_id, timestamp=timezone.now(), event_type=TimelineEventType.TEXT,
            event=('Software Prep Companion is disconnected' + (f' ({reason})' if reason else '') +
                   '. Your prep habit is paused so nothing counts as missed. Reconnect from the extension, '
                   f'or it is archived in {ARCHIVE_AFTER_DAYS} days.'),
            reference={'model': 'PrepConnection', 'id': conn.pk}, action={'decision': DECISIONS})
    return True


def explicit_disconnect(conn):
    conn.state = ConnectionState.REVOKED
    conn.disconnected_at = timezone.now()
    conn.save(update_fields=['state', 'disconnected_at'])
    if conn.client_id:
        from integrations.models import OAuthToken
        OAuthToken.objects.filter(client_id=conn.client_id, user_id=conn.user_id).update(revoked=True)
    if not other_live_connections(conn.user_id, conn.pk):
        archive_habits(conn.user_id)


def heartbeat_sweep(now=None):
    """Celery: stale connections become disconnected; long-disconnected ones archive the habit."""
    now = now or timezone.now()
    n_disc = n_arch = 0
    for conn in PrepConnection.objects.filter(state=ConnectionState.ACTIVE,
                                              last_sync_at__lt=now - timedelta(days=HEARTBEAT_DAYS)):
        n_disc += mark_disconnected(conn, f'no sync for {HEARTBEAT_DAYS} days')
    for conn in PrepConnection.objects.filter(state=ConnectionState.DISCONNECTED,
                                              disconnected_at__lt=now - timedelta(days=ARCHIVE_AFTER_DAYS)):
        conn.state = ConnectionState.ARCHIVED
        conn.save(update_fields=['state'])
        if not other_live_connections(conn.user_id, conn.pk):
            archive_habits(conn.user_id, [HabitStatus.PAUSED.value])
            n_arch += 1
    return {'disconnected': n_disc, 'archived': n_arch}


def prompt_completion(plan):
    """The extension finished a plan: ask on the timeline too (hallmark or restructure)."""
    if not plan.habit_id:
        return
    exists = TimelineEvent.objects.filter(user_id=plan.user_id, reference__model='PrepPlan',
                                          reference__id=plan.pk, action_response__isnull=True).exists()
    if exists:
        return
    TimelineEvent.objects.create(
        user_id=plan.user_id, timestamp=timezone.now(), event_type=TimelineEventType.TEXT,
        event=f'You finished “{(plan.data or {}).get("name") or "your learning plan"}”. Hallmark it, or restructure '
              'it into the next phase from Software Prep Companion.',
        reference={'model': 'PrepPlan', 'id': plan.pk}, action={'decision': COMPLETION_DECISIONS})


def timeline_decision(user_id, model_name, model_id, action_response):
    """Answers to the timeline prompts above (called from the timeline respond endpoint)."""
    choice = (action_response or {}).get('decision')
    if model_name == 'PrepConnection':
        conn = PrepConnection.objects.filter(pk=model_id, user_id=user_id).first()
        if not conn:
            return {'propagated': False, 'reason': 'connection not found'}
        if choice == DECISIONS[0]:
            conn.state = ConnectionState.ARCHIVED
            conn.save(update_fields=['state'])
            archive_habits(user_id, [HabitStatus.PAUSED.value])
            return {'propagated': True, 'model': 'Habit', 'status': 'archived'}
        if choice == DECISIONS[1]:
            # Keep paused: stop the auto-archive clock by moving it forward
            conn.disconnected_at = timezone.now() + timedelta(days=30)
            conn.save(update_fields=['disconnected_at'])
        return {'propagated': True, 'model': 'PrepConnection', 'decision': choice}
    if model_name == 'PrepPlan':
        plan = PrepPlan.objects.filter(pk=model_id, user_id=user_id).select_related('habit').first()
        if plan and choice == COMPLETION_DECISIONS[0] and plan.habit:
            plan.habit.status = HabitStatus.COMPLETED.value
            plan.habit.save(update_fields=['status'])
            plan.data = {**(plan.data or {}), 'status': 'hallmarked'}
            plan.save(update_fields=['data'])
            return {'propagated': True, 'model': 'Habit', 'status': 'completed'}
        return {'propagated': True, 'model': 'PrepPlan', 'decision': choice}
    return {'propagated': False, 'reason': 'unknown prep prompt'}
