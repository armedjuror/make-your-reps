"""
Strava: OAuth tokens, the inbound webhook (activity → MYR log) and the outbound upload
(MYR workout → Strava activity). PRD "Strava integration".

Inbound keeps only sport_type, start_date_local, elapsed_time and id, plus for walks and runs a
step estimate from the distance, added to the Steps tracker. The distance itself, pace, heart rate,
power, calories, GPS and photos are never stored.
"""
import logging
from datetime import datetime, timedelta
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.core import signing
from django.db import transaction
from django.utils import timezone

from board.models import HabitKind, HabitLog, HabitStepLog, LogSource
from integrations.models import StravaActivity, StravaConnection, StravaTypeMap

logger = logging.getLogger(__name__)

AUTH_URL = 'https://www.strava.com/oauth/authorize'
TOKEN_URL = 'https://www.strava.com/oauth/token'
DEAUTH_URL = 'https://www.strava.com/oauth/deauthorize'
API = 'https://www.strava.com/api/v3'
# read_all so activities set to "Only me" still tick habits (private walks and gym sessions are common).
# Only type, start time, duration and id are kept either way.
SCOPES = 'read,activity:read_all,activity:write'
STATE_SALT = 'strava-connect'
REFRESH_MARGIN = timedelta(minutes=5)
MYR_MARK = 'Logged with Make Your Reps'   # last line of every description MYR uploads
TIMEOUT = 10

# The sport types offered in the mapping screen (Strava's names), most common first
SPORT_TYPES = ['Walk', 'Hike', 'Run', 'TrailRun', 'WeightTraining', 'Workout', 'Yoga', 'Ride',
               'VirtualRide', 'Swim', 'HighIntensityIntervalTraining', 'Pilates', 'Elliptical',
               'StairStepper', 'RockClimbing', 'Badminton', 'Tennis', 'Soccer']
# Strava sends distance but rarely steps: walks and runs add an estimate to the Steps tracker
STEPS_PER_KM = {'Walk': 1300, 'Hike': 1300, 'Run': 1050, 'TrailRun': 1050}
# Subtasks of the fitness habits that a Strava activity can tick
SUBTASK_LABELS = {
    'finish': "Finish today's workout",
    'walk': 'Walk (steps subtask)',
}


class StravaError(Exception):
    pass


# ── Config ─────────────────────────────────────────────────

def scope_list(scope):
    return {x.strip() for x in (scope or '').replace(' ', ',').split(',') if x.strip()}


def can_read(scope):
    """Inbound needs activity:read or activity:read_all (the athlete can untick either on Strava's screen)."""
    return bool(scope_list(scope) & {'activity:read', 'activity:read_all'})


def configured():
    return bool(settings.STRAVA_CLIENT_ID and settings.STRAVA_CLIENT_SECRET)


def athlete_cap():
    return int(getattr(settings, 'STRAVA_ATHLETE_CAP', 1) or 1)


def limited_for(user_id):
    """'Strava sync is in limited beta' once the app's athlete cap is reached."""
    if StravaConnection.objects.filter(user_id=user_id).exists():
        return False
    return StravaConnection.objects.count() >= athlete_cap()


# ── OAuth ──────────────────────────────────────────────────

def authorize_url(user_id):
    state = signing.dumps({'u': user_id}, salt=STATE_SALT)
    return AUTH_URL + '?' + urlencode({
        'client_id': settings.STRAVA_CLIENT_ID,
        'redirect_uri': settings.STRAVA_REDIRECT_URI,
        'response_type': 'code',
        'approval_prompt': 'auto',
        'scope': SCOPES,
        'state': state,
    })


def user_from_state(state):
    try:
        return signing.loads(state, salt=STATE_SALT, max_age=3600)['u']
    except (signing.BadSignature, KeyError, TypeError):
        return None


def _post_token(data):
    resp = requests.post(TOKEN_URL, data={'client_id': settings.STRAVA_CLIENT_ID,
                                          'client_secret': settings.STRAVA_CLIENT_SECRET, **data},
                         timeout=TIMEOUT)
    if resp.status_code != 200:
        body = resp.text[:300]
        if resp.status_code == 403 and 'limit' in body.lower():
            raise StravaError('limited')
        raise StravaError(f'token exchange failed ({resp.status_code})')
    return resp.json()


@transaction.atomic
def connect(user_id, code, granted_scope):
    """Exchange the code, store encrypted tokens and seed the default type mapping."""
    if limited_for(user_id):
        raise StravaError('limited')
    data = _post_token({'code': code, 'grant_type': 'authorization_code'})
    athlete = data.get('athlete') or {}
    athlete_id = athlete.get('id')
    if not athlete_id:
        raise StravaError('no athlete in token response')
    # One Strava account links to one MYR account
    StravaConnection.objects.filter(athlete_id=athlete_id).exclude(user_id=user_id).delete()
    conn = StravaConnection.objects.filter(user_id=user_id).first() or StravaConnection(user_id=user_id)
    conn.athlete_id = athlete_id
    conn.athlete_name = f"{athlete.get('firstname', '')} {athlete.get('lastname', '')}".strip()[:120]
    conn.access_token = data['access_token']
    conn.refresh_token = data['refresh_token']
    conn.expires_at = datetime.fromtimestamp(int(data['expires_at']), tz=timezone.get_current_timezone())
    conn.scopes = granted_scope or ''
    conn.save()
    seed_default_maps(user_id)
    return conn


def access_token(conn):
    """A valid access token, refreshed shortly before expiry."""
    if conn.expires_at - timezone.now() > REFRESH_MARGIN and conn.access_token:
        return conn.access_token
    data = _post_token({'grant_type': 'refresh_token', 'refresh_token': conn.refresh_token})
    conn.access_token = data['access_token']
    conn.refresh_token = data.get('refresh_token') or conn.refresh_token
    conn.expires_at = datetime.fromtimestamp(int(data['expires_at']), tz=timezone.get_current_timezone())
    conn.save(update_fields=['access_token_enc', 'refresh_token_enc', 'expires_at', 'updated_at'])
    return conn.access_token


def disconnect(user_id, revoke=True):
    """Delete tokens and mappings; MYR logs created from Strava stay."""
    conn = StravaConnection.objects.filter(user_id=user_id).first()
    if conn and revoke:
        try:
            requests.post(DEAUTH_URL, data={'access_token': access_token(conn)}, timeout=TIMEOUT)
        except Exception:   # best effort; the athlete can also revoke on strava.com
            logger.warning('Strava deauthorize failed for user %s', user_id, exc_info=True)
    StravaTypeMap.objects.filter(user_id=user_id).delete()
    StravaActivity.objects.filter(user_id=user_id).delete()
    if conn:
        conn.delete()


# ── Type mapping ───────────────────────────────────────────

def _fitness_habit(user_id, kind):
    from board.models import Habit, HabitStatus
    return Habit.objects.filter(user_id=user_id, kind=kind, status=HabitStatus.ACTIVE.value).first()


def seed_default_maps(user_id, fill=False):
    """WeightTraining/Workout → "Finish today's workout"; Walk/Hike → the walk subtask; Run → a Run habit.
    On connect only when there is no mapping yet. ``fill`` (a fitness plan arrived after connecting)
    adds the defaults for sport types that have no mapping, leaving the rest as the user set them."""
    existing = set(StravaTypeMap.objects.filter(user_id=user_id).values_list('sport_type', flat=True))
    if existing and not fill:
        return
    from board.models import Habit, HabitStatus
    activity = _fitness_habit(user_id, HabitKind.ACTIVITY)
    rows = []
    if activity:
        rows += [('WeightTraining', activity, 'finish'), ('Workout', activity, 'finish'),
                 ('Walk', activity, 'walk'), ('Hike', activity, 'walk')]
    run = Habit.objects.filter(user_id=user_id, status=HabitStatus.ACTIVE.value, kind='',
                               habit__iregex=r'\m(run|running|jog|jogging)\M').first()
    if run:
        rows.append(('Run', run, ''))
    for sport, habit, key in rows:
        if sport not in existing:
            StravaTypeMap.objects.create(user_id=user_id, sport_type=sport, habit=habit, subtask_key=key)


def fitness_plan_ready(user_id):
    """The fitness plan was just installed: map walks and workouts to it, and re-run the week."""
    if not StravaConnection.objects.filter(user_id=user_id).exists():
        return
    try:
        seed_default_maps(user_id, fill=True)
        remap_recent(user_id)
    except Exception:           # never let Strava stand in the way of saving a plan
        logger.exception('Strava remap after fitness plan failed for %s', user_id)


def target_options(user_id):
    """[{value, label}] for the mapping screen: fitness subtasks first, then the user's own habits."""
    from board.models import Habit, HabitStatus
    out = []
    activity = _fitness_habit(user_id, HabitKind.ACTIVITY)
    if activity:
        for key, label in SUBTASK_LABELS.items():
            out.append({'value': f'step:{activity.id}:{key}', 'label': f'Fitness · {label}'})
    for h in Habit.objects.filter(user_id=user_id, status=HabitStatus.ACTIVE.value, kind='', is_system=False,
                                  linked_squad_habit__isnull=True).order_by('habit'):
        out.append({'value': f'habit:{h.id}', 'label': h.habit})
    return out


def map_value(m):
    return f'step:{m.habit_id}:{m.subtask_key}' if m.subtask_key else f'habit:{m.habit_id}'


def save_maps(user_id, mapping):
    """``mapping`` = {sport_type: 'habit:<id>' | 'step:<habit_id>:<key>' | ''}. Replaces the user's maps."""
    from board.models import Habit
    clean = []
    for sport, value in (mapping or {}).items():
        sport = str(sport)[:40]
        if not value:
            continue
        parts = str(value).split(':')
        try:
            habit_id = int(parts[1])
        except (IndexError, ValueError):
            raise StravaError(f'Bad target for {sport}')
        habit = Habit.objects.filter(id=habit_id, user_id=user_id).first()
        if not habit:
            raise StravaError(f'Unknown habit for {sport}')
        key = ''
        if parts[0] == 'step':
            key = parts[2] if len(parts) > 2 else ''
            if habit.kind != HabitKind.ACTIVITY or key not in SUBTASK_LABELS:
                raise StravaError(f'Bad subtask for {sport}')
        elif parts[0] != 'habit':
            raise StravaError(f'Bad target for {sport}')
        clean.append((sport, habit, key))
    with transaction.atomic():
        StravaTypeMap.objects.filter(user_id=user_id).delete()
        for sport, habit, key in clean:
            StravaTypeMap.objects.create(user_id=user_id, sport_type=sport, habit=habit, subtask_key=key)


# ── API calls ──────────────────────────────────────────────

def _get_activity(conn, activity_id):
    resp = requests.get(f'{API}/activities/{activity_id}',
                        headers={'Authorization': f'Bearer {access_token(conn)}'}, timeout=TIMEOUT)
    if resp.status_code in (401, 403, 404):
        return None
    resp.raise_for_status()
    return resp.json()


def _create_activity(conn, payload):
    resp = requests.post(f'{API}/activities', data=payload,
                         headers={'Authorization': f'Bearer {access_token(conn)}'}, timeout=TIMEOUT)
    if resp.status_code not in (200, 201):
        raise StravaError(f'Strava refused the upload ({resp.status_code})')
    return resp.json()


# ── Inbound ────────────────────────────────────────────────

def _logical_date(user_id, start_local):
    from board.days import get_detail
    detail = get_detail(user_id)
    d = start_local.date()
    return d - timedelta(days=1) if start_local.time() < detail.day_start else d


def _parse_local(value):
    """Strava's start_date_local ('2026-12-04T07:10:00Z' — local wall time with a Z) → naive datetime."""
    if not value:
        return None
    return datetime.fromisoformat(str(value).replace('Z', '')).replace(tzinfo=None)


def handle_event(event):
    """One webhook event (already acknowledged). Called from the Celery task."""
    object_type = event.get('object_type')
    owner_id = event.get('owner_id')
    conn = StravaConnection.objects.filter(athlete_id=owner_id).select_related('user').first()
    if not conn:
        return 'unknown_athlete'
    if object_type == 'athlete':
        if str((event.get('updates') or {}).get('authorized', '')).lower() == 'false':
            disconnect(conn.user_id, revoke=False)
            return 'deauthorized'
        return 'ignored'
    if object_type != 'activity':
        return 'ignored'
    activity_id = int(event.get('object_id'))
    aspect = event.get('aspect_type')
    if aspect == 'delete':
        row = StravaActivity.objects.filter(activity_id=activity_id, user_id=conn.user_id).first()
        if row:
            date = row.date
            undo_ticks(row)
            undo_steps(row)
            row.delete()
            if date:
                reapply_day(conn.user_id, date)
        return 'deleted'
    # create / update
    from fitness.models import WorkoutSession
    if WorkoutSession.objects.filter(strava_activity_id=activity_id).exists() or \
            StravaActivity.objects.filter(activity_id=activity_id, direction=StravaActivity.OUTBOUND).exists():
        return 'own_upload'
    data = _get_activity(conn, activity_id)
    if data is None:
        return 'unavailable'
    return ingest(conn, data)


def ingest(conn, data):
    """Store one Strava activity (from the webhook's fetch or the list) and tick what it maps to."""
    activity_id = int(data['id'])
    if MYR_MARK in (data.get('description') or ''):
        return 'own_upload'
    start = _parse_local(data.get('start_date_local'))
    row = StravaActivity.objects.filter(activity_id=activity_id).first() or \
        StravaActivity(activity_id=activity_id, user_id=conn.user_id)
    old_date = row.date
    if row.pk:
        undo_ticks(row)
        undo_steps(row)
    row.direction = StravaActivity.INBOUND
    row.sport_type = str(data.get('sport_type') or data.get('type') or '')[:40]
    row.start_date_local = timezone.make_aware(start, timezone.get_current_timezone()) if start else None
    row.elapsed_time = int(data.get('elapsed_time') or 0)
    row.date = _logical_date(conn.user_id, start) if start else None
    row.ticks, row.result = [], ''
    per_km = STEPS_PER_KM.get(row.sport_type)
    distance = float(data.get('distance') or 0)
    row.steps = int(round(distance / 1000 * per_km, -1)) if per_km and distance > 0 else None
    row.save()
    apply_steps(row)
    apply_mapping(row)
    if old_date and old_date != row.date:
        reapply_day(conn.user_id, old_date)
    return row.result


def _today_keys(habit, target_date):
    from fitness.program import expand
    return [it.key for it in expand(habit, target_date)]


def apply_mapping(row):
    """Tick what the user mapped this sport type to. Idempotent: only logs it ticks are recorded."""
    if not row.date:
        row.result = 'no_date'
        row.save(update_fields=['result', 'updated_at'])
        return row
    from board.days import logical_today
    m = StravaTypeMap.objects.filter(user_id=row.user_id, sport_type=row.sport_type).select_related('habit').first()
    if not m or m.habit.status != 'active':
        row.result = 'unmapped'
        row.save(update_fields=['result', 'updated_at'])
        return row
    habit, ticks, now = m.habit, [], timezone.now()
    today = logical_today(row.user_id)
    if row.date > today:
        row.result = 'future'
        row.save(update_fields=['result', 'updated_at'])
        return row
    if not m.subtask_key:
        log, _ = HabitLog.objects.get_or_create(habit=habit, date=row.date)
        if not log.is_done:
            log.is_done, log.source, log.logged_at = True, LogSource.STRAVA, now
            log.late = row.date < today
            log.save()
            ticks.append({'type': 'habit', 'id': log.id})
            if row.date == today:
                from board.gamification import award_points, update_daily_streak
                update_daily_streak(row.user_id)
                award_points(row.user_id, 'habit')
    else:
        from fitness.program import refresh
        refresh(habit, row.date, settle=False)
        keys = _today_keys(habit, row.date)
        if m.subtask_key == 'walk':
            wanted = [k for k in keys if k in ('walk', 'walk20')]
        else:   # finish: the whole session was done on Strava
            wanted = [k for k in keys if k == 'finish' or k.startswith('ex:')]
        if not wanted:
            row.result = 'nothing_today'
            row.save(update_fields=['result', 'updated_at'])
            return row
        for step in habit.steps.filter(key__in=wanted):
            log = HabitStepLog.objects.filter(step=step, date=row.date).first() or HabitStepLog(step=step, date=row.date)
            if not log.done:
                log.done, log.source = True, 'strava'
                log.save()
                ticks.append({'type': 'step', 'id': log.id})
        refresh(habit, row.date)
    row.ticks = ticks
    row.result = 'ticked' if ticks else 'already_done'
    row.save(update_fields=['ticks', 'result', 'updated_at'])
    return row


def apply_steps(row):
    """Add the walk's step estimate to the day's Steps tracker (a single value per day: the estimate
    goes on top of what is there). Typing the day's steps from your phone later replaces it."""
    if not row.steps or not row.date:
        return
    from board import metrics as mx
    from board.models import MetricEntry
    from fitness.program import fitness_metric
    m = fitness_metric(row.user_id, 'steps')
    if not m:
        return
    entry = MetricEntry.objects.filter(metric=m, date=row.date).order_by('-at').first()
    counted = dict((entry.data or {}).get('strava') or {}) if entry else {}
    if str(row.activity_id) in counted:
        return
    at = row.start_date_local or timezone.now()
    if mx.logical_date_of(row.user_id, at) != row.date:
        at = timezone.now()
    entry = mx.log_entry(m, value=(float(entry.value) if entry else 0) + row.steps, at=at, source='strava')
    entry.data = {**(entry.data or {}), 'strava': {**counted, str(row.activity_id): row.steps}}
    entry.save(update_fields=['data'])


def undo_steps(row):
    """Take this activity's estimate back off, unless the day's steps were typed in since."""
    if not row.steps or not row.date:
        return
    from board import metrics as mx
    from board.models import MetricEntry
    from fitness.program import fitness_metric
    m = fitness_metric(row.user_id, 'steps')
    entry = m and MetricEntry.objects.filter(metric=m, date=row.date).order_by('-at').first()
    counted = dict((entry.data or {}).get('strava') or {}) if entry else {}
    est = counted.pop(str(row.activity_id), None)
    if est is None:
        return
    left = float(entry.value) - est
    if left <= 0 and not counted:
        mx.delete_entry(entry)
        return
    entry.value = max(0, left)
    entry.data = {**(entry.data or {}), 'strava': counted}
    entry.save(update_fields=['value', 'data'])
    mx.sync_metric_habits(m, row.date)
    mx.sync_linked_steps(m, row.date)


def undo_ticks(row):
    """Untick the logs this activity created (only if they still carry the Strava source)."""
    from board.days import logical_today
    habits = set()
    for t in row.ticks or []:
        if t.get('type') == 'habit':
            log = HabitLog.objects.filter(id=t.get('id'), source=LogSource.STRAVA, is_done=True).select_related('habit').first()
            if log:
                log.is_done = False
                log.save(update_fields=['is_done', 'updated_at'])
                if log.date == logical_today(row.user_id):
                    from board.gamification import deduct_points
                    deduct_points(row.user_id, 'habit')
        elif t.get('type') == 'step':
            log = HabitStepLog.objects.filter(id=t.get('id'), source='strava', done=True).select_related('step__habit').first()
            if log:
                log.done = False
                log.save(update_fields=['done'])
                habits.add(log.step.habit)
    for habit in habits:
        from fitness.program import refresh
        refresh(habit, row.date)
    row.ticks = []


def reapply_day(user_id, target_date):
    """After a delete or a move, other activities that day may now be the ones that tick."""
    for other in StravaActivity.objects.filter(user_id=user_id, date=target_date, direction=StravaActivity.INBOUND):
        if not other.ticks:
            apply_mapping(other)


def remap_recent(user_id, days=7):
    """After the mapping changes, re-run the last week's activities."""
    from board.days import logical_today
    since = logical_today(user_id) - timedelta(days=days)
    rows = list(StravaActivity.objects.filter(user_id=user_id, direction=StravaActivity.INBOUND, date__gte=since))
    for row in rows:
        undo_ticks(row)
        row.save(update_fields=['ticks'])
    for row in rows:
        apply_mapping(row)


# ── Outbound ───────────────────────────────────────────────

def describe(session):
    """'Band squat: 3 × 12, 12, 10 · red band' per exercise, in the order performed."""
    lines, order, by_ex = [], [], {}
    for s in session.sets.select_related('exercise').filter(skipped=False).order_by('id'):
        if s.exercise_id not in by_ex:
            order.append(s.exercise_id)
            by_ex[s.exercise_id] = {'name': s.exercise.name, 'values': [], 'loads': []}
        e = by_ex[s.exercise_id]
        e['values'].append(f'{s.seconds_done} s' if s.seconds_done and not s.reps_done else str(s.reps_done or 0))
        if s.load and s.load not in e['loads']:
            e['loads'].append(s.load)
    for ex_id in order:
        e = by_ex[ex_id]
        line = f"{e['name']}: {len(e['values'])} × {', '.join(e['values'])}"
        if e['loads']:
            line += ' · ' + ' / '.join(e['loads'])
        lines.append(line)
    lines.append(MYR_MARK + ' · makeyourreps.com')
    return '\n'.join(lines)


def upload_workout(session):
    """Create a WeightTraining activity for a finished workout. Returns the Strava activity id."""
    from fitness.models import SessionStatus
    if session.strava_activity_id:
        return session.strava_activity_id
    if session.status not in (SessionStatus.COMPLETED, SessionStatus.PARTIAL):
        raise StravaError('Only a finished workout can be saved to Strava')
    conn = StravaConnection.objects.filter(user_id=session.user_id).first()
    if not conn:
        raise StravaError('Connect Strava first')
    if not conn.has_scope('activity:write'):
        raise StravaError('Reconnect Strava and allow uploads')
    started = timezone.localtime(session.started_at)
    elapsed = int((session.summary or {}).get('duration_seconds') or
                  ((session.ended_at - session.started_at).total_seconds() if session.ended_at else 0))
    data = _create_activity(conn, {
        'name': f'MYR · {session.name or "Workout"}'[:200],
        'sport_type': 'WeightTraining',
        'start_date_local': started.replace(tzinfo=None).isoformat(timespec='seconds'),
        'elapsed_time': max(elapsed, 60),
        'description': describe(session),
    })
    activity_id = int(data['id'])
    session.strava_activity_id = activity_id
    session.save(update_fields=['strava_activity_id', 'updated_at'])
    StravaActivity.objects.update_or_create(
        activity_id=activity_id,
        defaults=dict(user_id=session.user_id, direction=StravaActivity.OUTBOUND, sport_type='WeightTraining',
                      start_date_local=session.started_at, elapsed_time=elapsed, date=session.date,
                      result='own_upload'))
    return activity_id


def sync_recent(user_id, days=7):
    """Pull the last ``days`` of activities from Strava: catches anything the webhook missed.
    Activities already applied are left alone; returns how many were new."""
    from fitness.models import WorkoutSession
    conn = StravaConnection.objects.filter(user_id=user_id).first()
    if not conn:
        raise StravaError('Connect Strava first')
    after = int((timezone.now() - timedelta(days=days)).timestamp())
    resp = requests.get(f'{API}/athlete/activities', params={'after': after, 'per_page': 100},
                        headers={'Authorization': f'Bearer {access_token(conn)}'}, timeout=TIMEOUT)
    if resp.status_code in (401, 403):
        raise StravaError('Strava refused the request. Disconnect and connect again.')
    resp.raise_for_status()
    new = 0
    for data in resp.json() or []:
        aid = data.get('id')
        if not aid:
            continue
        if WorkoutSession.objects.filter(strava_activity_id=aid).exists() or \
                StravaActivity.objects.filter(activity_id=aid, direction=StravaActivity.OUTBOUND).exists():
            continue
        row = StravaActivity.objects.filter(activity_id=aid, user_id=user_id).first()
        if row and row.ticks:
            continue                        # already ticked something: nothing to redo
        ingest(conn, data)
        new += 1
    return new


def status(user_id):
    conn = StravaConnection.objects.filter(user_id=user_id).first()
    data = {'configured': configured(), 'connected': bool(conn), 'limited': limited_for(user_id)}
    if conn:
        data.update({
            'athlete': conn.athlete_name or str(conn.athlete_id),
            'always_upload': conn.always_upload,
            'can_upload': conn.has_scope('activity:write'),
            'can_read_private': conn.has_scope('activity:read_all'),
            'sport_types': SPORT_TYPES,
            'maps': {m.sport_type: map_value(m) for m in StravaTypeMap.objects.filter(user_id=user_id)},
            'options': target_options(user_id),
            'recent': [{'sport_type': a.sport_type, 'date': a.date.isoformat() if a.date else None,
                        'result': a.result, 'direction': a.direction}
                       for a in StravaActivity.objects.filter(user_id=user_id).order_by('-updated_at')[:5]],
        })
    return data
