"""
Celery job health. Task signals in the worker upsert one JobRun row per task name, so the
console can show when each job last succeeded or failed. Beat dispatch times come from
django_celery_beat's PeriodicTask.last_run_at; together they tell "scheduled but failing"
apart from "never dispatched" (beat is down).
"""
import logging
import time
from datetime import timedelta

from django.db.models import F
from django.utils import timezone

log = logging.getLogger(__name__)
_started = {}


def _name(sender, task=None):
    t = task or sender
    return getattr(t, 'name', None) or str(t)


def on_prerun(sender=None, task_id=None, task=None, **kw):
    from console.models import JobRun
    try:
        _started[task_id] = time.monotonic()
        name = _name(sender, task)
        if not JobRun.objects.filter(task=name).update(last_started_at=timezone.now()):
            JobRun.objects.get_or_create(task=name, defaults={'last_started_at': timezone.now()})
    except Exception:
        log.debug('job heartbeat prerun failed', exc_info=True)


def on_success(sender=None, **kw):
    from console.models import JobRun
    try:
        task_id = getattr(getattr(sender, 'request', None), 'id', None)
        began = _started.pop(task_id, None)
        ms = int((time.monotonic() - began) * 1000) if began else None
        JobRun.objects.filter(task=_name(sender)).update(
            last_success_at=timezone.now(), runs=F('runs') + 1, last_runtime_ms=ms)
    except Exception:
        log.debug('job heartbeat success failed', exc_info=True)


def on_failure(sender=None, task_id=None, exception=None, **kw):
    from console.models import JobRun
    try:
        _started.pop(task_id, None)
        name = _name(sender)
        JobRun.objects.get_or_create(task=name)
        JobRun.objects.filter(task=name).update(
            last_failure_at=timezone.now(), runs=F('runs') + 1, failures=F('failures') + 1,
            last_error=f'{type(exception).__name__}: {exception}'[:2000])
    except Exception:
        log.debug('job heartbeat failure failed', exc_info=True)


def connect():
    from celery.signals import task_failure, task_prerun, task_success
    task_prerun.connect(on_prerun, weak=False, dispatch_uid='console-prerun')
    task_success.connect(on_success, weak=False, dispatch_uid='console-success')
    task_failure.connect(on_failure, weak=False, dispatch_uid='console-failure')


SLACK = timedelta(minutes=10)
STATE_ORDER = {'failing': 0, 'overdue': 1, 'never': 2, 'ok': 3, 'on demand': 4, 'disabled': 5}


def job_rows():
    """Beat schedule joined with JobRun, plus tasks that ran without a beat entry (on-demand tasks)."""
    from django_celery_beat.models import PeriodicTask
    from console.models import JobRun
    runs = {r.task: r for r in JobRun.objects.all()}
    rows, seen = [], set()
    now = timezone.now()
    for pt in PeriodicTask.objects.select_related('interval', 'crontab', 'solar', 'clocked').order_by('name'):
        seen.add(pt.task)
        due_at = None
        try:
            if pt.last_run_at:
                due_at = now + pt.schedule.remaining_estimate(pt.last_run_at)
        except Exception:
            pass
        rows.append(_row(pt.task, runs.get(pt.task), now, name=pt.name, scheduled=True, enabled=pt.enabled,
                         schedule=_describe(pt), dispatched_at=pt.last_run_at, due_at=due_at, pt_id=pt.id,
                         one_off=pt.one_off or bool(pt.clocked_id)))
    for name, r in runs.items():
        if name not in seen:
            rows.append(_row(name, r, now))
    rows.sort(key=lambda x: (STATE_ORDER[x['state']], x['name']))
    return rows


def _describe(pt):
    if pt.interval_id:
        return f'every {pt.interval.every} {pt.interval.period}'
    if pt.crontab_id:
        c = pt.crontab
        return f'cron {c.minute} {c.hour} {c.day_of_month} {c.month_of_year} {c.day_of_week}'
    if pt.clocked_id:
        return f'once at {pt.clocked.clocked_time:%Y-%m-%d %H:%M}'
    return 'other'


def _row(task, r, now, name='', scheduled=False, enabled=True, schedule='on demand', dispatched_at=None,
         due_at=None, pt_id=None, one_off=False):
    ok = r.last_success_at if r else None
    bad = r.last_failure_at if r else None
    if bad and (not ok or bad > ok):
        state = 'failing'
    elif not scheduled:
        state = 'on demand'
    elif not enabled:
        state = 'disabled'
    elif due_at and not one_off and now > due_at + SLACK:
        state = 'overdue'        # beat should have dispatched it by now: beat is down or stuck
    elif not ok:
        state = 'never'          # never reported a success: no worker, or it was never dispatched
    else:
        state = 'ok'
    return {
        'task': task, 'name': name or task, 'scheduled': scheduled, 'schedule': schedule, 'enabled': enabled,
        'dispatched_at': dispatched_at, 'due_at': due_at, 'last_success_at': ok, 'last_failure_at': bad,
        'last_error': r.last_error if r else '', 'runs': r.runs if r else 0, 'failures': r.failures if r else 0,
        'runtime_ms': r.last_runtime_ms if r else None, 'state': state, 'pt_id': pt_id,
    }
