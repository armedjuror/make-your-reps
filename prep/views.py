"""
API for Software Prep Companion (the Chrome extension), mounted at /api/prep/. Authenticated with
MYR's OAuth 2.1 bearer tokens (the extension registers as a public client with PKCE), plus a few
session-authenticated endpoints for MYR's own UI (/board/api/prep/) and the public uninstall page.
"""
import json
from datetime import datetime, time, timedelta
from functools import wraps

from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from board.days import logical_today
from board.models import DayMode, DayPlan, Habit, HabitKind, HabitStatus, RoutineEntry, RoutineType, UserDetail
from integrations.oauth import user_for_bearer
from prep import habit as ph
from prep import lifecycle as lc
from prep.models import (
    BankRelease, ConnectionState, PrepConnection, PrepPlan, PrepProfile, PrepProfileVersion, SyncRecord, SyncSeq,
)

ENTITY_TYPES = {'plan', 'plan_day', 'attempt', 'review', 'custom_item', 'custom_list', 'application',
                'follow_up_rule', 'follow_up', 'item_note', 'quiz_stat'}
MAX_PUSH = 500
PULL_PAGE = 500
MAX_PAYLOAD_BYTES = 64 * 1024
SCHEDULE_KEEP_PAST_DAYS = 120
PROGRESS_BACKFILL_DAYS = 30


def _cors(resp):
    resp['Access-Control-Allow-Origin'] = '*'
    resp['Access-Control-Allow-Headers'] = 'Authorization, Content-Type'
    resp['Access-Control-Allow-Methods'] = 'GET, POST, PUT, DELETE, OPTIONS'
    return resp


def ok(data=None, status=200):
    return _cors(JsonResponse(data if data is not None else {}, status=status, safe=False))


def err(message, status=400, **extra):
    return _cors(JsonResponse({'error': message, **extra}, status=status))


def bearer(view):
    """Bearer-token auth for the extension. Also the heartbeat: any call marks its connection alive."""
    @csrf_exempt
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if request.method == 'OPTIONS':
            return _cors(HttpResponse(status=204))
        user_id, token = user_for_bearer(request)
        if not user_id:
            return err('Authorization required', 401)
        body = {}
        if request.method in ('POST', 'PUT') and request.body:
            try:
                body = json.loads(request.body)
            except ValueError:
                return err('body must be JSON')
            if not isinstance(body, dict):
                return err('body must be a JSON object')
        if token and token.client_id:
            PrepConnection.objects.filter(user_id=user_id, client_id=token.client_id,
                                          state=ConnectionState.ACTIVE).update(last_sync_at=timezone.now())
        return view(request, user_id, token, body, *args, **kwargs)
    return wrapper


def _habit_json(h):
    return {'id': h.id, 'name': h.habit, 'status': h.status} if h else None


# ── Connection ─────────────────────────────────────────────

@bearer
def connect(request, user_id, token, body):
    if request.method != 'POST':
        return err('POST only', 405)
    install_id = str(body.get('install_id') or '')[:64]
    if not install_id:
        return err('install_id is required')
    with transaction.atomic():
        conn = PrepConnection.objects.select_for_update().filter(install_id=install_id).first()
        if conn is None:
            conn = PrepConnection(install_id=install_id)
        conn.user_id = user_id
        conn.client = token.client if token else None
        conn.device_id = str(body.get('device_id') or '')[:64]
        conn.client_version = str(body.get('client_version') or '')[:20]
        conn.state = ConnectionState.ACTIVE
        conn.disconnected_at = None
        conn.last_sync_at = timezone.now()
        conn.save()
    lc.resume_paused(user_id)
    detail = UserDetail.objects.filter(user_id=user_id).first()
    archived = lc.prep_habits(user_id, [HabitStatus.ARCHIVED.value]).order_by('-id')
    from django.contrib.auth.models import User
    return ok({
        'email': User.objects.filter(pk=user_id).values_list('email', flat=True).first() or '',
        'theme': _theme(detail),
        'active_habit': _habit_json(ph.active_habit(user_id)),
        'archived_habits': [{'id': h.id, 'name': h.habit, 'archived_at': None} for h in archived],
        'candidate_habits': lc.candidate_habits(user_id),
    })


@bearer
def disconnect(request, user_id, token, body):
    conns = PrepConnection.objects.filter(user_id=user_id, client_id=token.client_id if token else None)
    for conn in conns:
        lc.explicit_disconnect(conn)
    return ok({'disconnected': conns.count()})


def uninstalled(request):
    """Opened by Chrome after the extension is removed (chrome.runtime.setUninstallURL)."""
    iid = request.GET.get('iid', '')[:64]
    conn = PrepConnection.objects.filter(install_id=iid).first() if iid else None
    if conn:
        lc.mark_disconnected(conn, 'extension removed')
    return render(request, 'prep/uninstalled.html', {'known': bool(conn)})


def _theme(detail):
    theme = getattr(detail, 'default_theme', None) or 'ink'
    return {'dark': 'ink', 'light': 'aurora', 'paper': 'aurora', 'plain': 'aurora', 'sensei': 'garden',
            'gym': 'ink'}.get(theme, theme)   # the Prep apps have no gym theme


@bearer
def state(request, user_id, token, body):
    today = logical_today(user_id)
    try:
        start = datetime.strptime(request.GET.get('from', ''), '%Y-%m-%d').date()
    except ValueError:
        start = today - timedelta(days=7)
    start = max(start, today - timedelta(days=60))
    day_types = {p.date.isoformat(): p.mode for p in DayPlan.objects.filter(
        user_id=user_id, date__gte=start, date__lte=today + timedelta(days=60))}
    active = ph.active_habit(user_id)
    prompts = []
    if not active and lc.prep_habits(user_id, [HabitStatus.ARCHIVED.value]).exists():
        prompts.append({'type': 'archived_on_reconnect'})
    latest = BankRelease.objects.order_by('-imported_at').values_list('version', flat=True).first()
    detail = UserDetail.objects.filter(user_id=user_id).first()
    from prep.interview import connected_ai
    return ok({'theme': _theme(detail), 'habit': {'id': active.id, 'status': active.status} if active else None,
               'prompts': prompts, 'day_types': day_types, 'bank_version': latest, 'ai_client': connected_ai(user_id)})


# ── Record sync ────────────────────────────────────────────

def upsert_record(user_id, entity_type, record_id, payload, updated_at, deleted=False, source='extension'):
    """Last write wins on the client's updated_at. Returns the record if it was written."""
    rec = SyncRecord.objects.filter(user_id=user_id, entity_type=entity_type, record_id=record_id).first()
    if rec and rec.updated_at >= updated_at:
        return None
    seq = SyncSeq.objects.create().id
    if rec is None:
        rec = SyncRecord(user_id=user_id, entity_type=entity_type, record_id=record_id)
    rec.payload, rec.updated_at, rec.deleted, rec.server_seq, rec.source = payload, updated_at, deleted, seq, source
    rec.save()
    return rec


@bearer
def sync_push(request, user_id, token, body):
    if request.method != 'POST':
        return err('POST only', 405)
    records = body.get('records')
    if not isinstance(records, list) or len(records) > MAX_PUSH:
        return err(f'records must be a list of at most {MAX_PUSH}')
    accepted = rejected = 0
    with transaction.atomic():
        for r in records:
            if not isinstance(r, dict) or r.get('entity_type') not in ENTITY_TYPES:
                rejected += 1
                continue
            rid = str(r.get('record_id') or '')[:80]
            payload = r.get('payload') if isinstance(r.get('payload'), dict) else {}
            try:
                updated_at = int(r.get('updated_at'))
            except (TypeError, ValueError):
                rejected += 1
                continue
            if not rid or len(json.dumps(payload)) > MAX_PAYLOAD_BYTES:
                rejected += 1
                continue
            accepted += bool(upsert_record(user_id, r['entity_type'], rid, payload, updated_at, bool(r.get('deleted'))))
    return ok({'accepted': accepted, 'rejected': rejected})


@bearer
def sync_pull(request, user_id, token, body):
    try:
        since = int(request.GET.get('since', '0'))
    except ValueError:
        return err('since must be a number')
    rows = list(SyncRecord.objects.filter(user_id=user_id, server_seq__gt=since).order_by('server_seq')[:PULL_PAGE + 1])
    more = len(rows) > PULL_PAGE
    rows = rows[:PULL_PAGE]
    return ok({
        'records': [{'entity_type': r.entity_type, 'record_id': r.record_id, 'payload': r.payload,
                     'updated_at': r.updated_at, 'deleted': r.deleted, 'server_seq': r.server_seq} for r in rows],
        'next': rows[-1].server_seq if rows else since, 'more': more,
    })


# ── Habit, schedule, progress ──────────────────────────────

def _time(s):
    try:
        h, m = (int(x) for x in str(s)[:5].split(':'))
        return time(h, m)
    except (TypeError, ValueError):
        return None


@bearer
def habit(request, user_id, token, body):
    """Create or update the prep habit for a plan. Only one prep habit is active at a time."""
    if request.method != 'PUT':
        return err('PUT only', 405)
    p = body.get('plan') or {}
    plan_id = str(p.get('id') or '')[:64]
    if not plan_id:
        return err('plan.id is required')
    days = sorted({int(d) for d in (p.get('study_days') or []) if str(d).isdigit() and 0 <= int(d) <= 6})
    fields = {
        'habit': (str(p.get('name') or 'Interview prep'))[:255],
        'identity': (str(p.get('identity') or 'someone who prepares for interviews every day'))[:255],
        'detail': str(p.get('why') or ''),
        'frequency': days,
        'notify_at': _time(p.get('reminder_time')),
    }
    with transaction.atomic():
        plan, _ = PrepPlan.objects.select_for_update().get_or_create(user_id=user_id, plan_id=plan_id)
        target = plan.habit if plan.habit and plan.habit.status != HabitStatus.DELETED.value else None
        reuse = body.get('reuse_habit_id')
        if target and target.status in (HabitStatus.COMPLETED.value,):
            target = None   # a hallmarked habit stays closed; a new phase gets a new habit
        if target is None and reuse:
            # Adopt one of the user's own habits (it becomes the prep habit) or reopen an archived prep one
            target = Habit.objects.filter(user_id=user_id, pk=reuse, kind__in=[HabitKind.USER, HabitKind.PREP],
                                          is_private=False, is_system=False, linked_squad_habit__isnull=True) \
                .exclude(status=HabitStatus.DELETED.value).first()
            if not target:
                return err('habit to reuse not found', 404)
        if target is None:
            target = ph.active_habit(user_id) or lc.prep_habits(user_id, [HabitStatus.PAUSED.value]).first()
        if target is None and not body.get('create_new'):
            candidates = lc.candidate_habits(user_id)
            if candidates:
                # Never create or change a habit behind the user's back: they pick one or ask for a new one
                return err('habit_choice_required', 409, candidate_habits=candidates)
        if target is None:
            target = Habit(user_id=user_id, kind=HabitKind.PREP, on_light='required', on_disrupted='excused')
        for k, v in fields.items():
            setattr(target, k, v)
        target.kind = HabitKind.PREP
        if p.get('status') in ('archived',):
            target.status = HabitStatus.ARCHIVED.value
        elif p.get('status') == 'hallmarked':
            target.status = HabitStatus.COMPLETED.value
        else:
            target.status = HabitStatus.ACTIVE.value
        target.save()
        # Any other prep habit stops: one active at a time
        lc.prep_habits(user_id, [HabitStatus.ACTIVE.value, HabitStatus.PAUSED.value]).exclude(pk=target.pk) \
            .update(status=HabitStatus.ARCHIVED.value)
        plan.habit = target
        plan.data = {k: p.get(k) for k in ('name', 'modules', 'floors', 'study_days', 'status', 'start_date',
                                            'est_end_date', 'reminder_time')}
        plan.save()
    for module in ph.MODULES:
        ph.prep_metric(user_id, module)
    if p.get('status') == 'completed':
        lc.prompt_completion(plan)
    ph.refresh_day(target, logical_today(user_id))
    return ok({'habit_id': target.id, 'status': target.status})


@bearer
def schedule(request, user_id, token, body):
    if request.method != 'PUT':
        return err('PUT only', 405)
    plan = PrepPlan.objects.filter(user_id=user_id, plan_id=str(body.get('plan_id') or '')).first()
    if not plan:
        return err('unknown plan: push the habit first', 404)
    start = ph.to_date(body.get('from')) or logical_today(user_id)
    keep_from = (logical_today(user_id) - timedelta(days=SCHEDULE_KEEP_PAST_DAYS)).isoformat()
    sched = {d: v for d, v in (plan.schedule or {}).items() if keep_from <= d < start.isoformat()}
    for day in body.get('days') or []:
        d = ph.to_date(day.get('date'))
        if not d or d < start:
            continue
        targets = {k: int(v) for k, v in (day.get('targets') or {}).items()
                   if k in ph.MODULES and str(v).lstrip('-').isdigit() and int(v) > 0}
        sched[d.isoformat()] = {'day_type': day.get('day_type') if day.get('day_type') in ('normal', 'light', 'disrupted') else 'normal',
                                'targets': targets}
    plan.schedule = sched
    plan.save(update_fields=['schedule', 'updated_at'])
    if plan.habit:
        ph.refresh_day(plan.habit, logical_today(user_id))
    return ok({'days': len(sched)})


@bearer
def progress(request, user_id, token, body):
    if request.method != 'PUT':
        return err('PUT only', 405)
    plan = PrepPlan.objects.filter(user_id=user_id, plan_id=str(body.get('plan_id') or '')).select_related('habit').first()
    habit_obj = plan.habit if plan else ph.active_habit(user_id)
    today = logical_today(user_id)
    n = 0
    for day in body.get('days') or []:
        d = ph.to_date(day.get('date'))
        if not d or d > today or d < today - timedelta(days=PROGRESS_BACKFILL_DAYS):
            continue
        totals = {k: v for k, v in (day.get('totals') or {}).items() if k in ph.MODULES}
        ph.set_day_totals(user_id, d, totals, habit=habit_obj if habit_obj and d >= habit_obj.created_at.date() else None)
        n += 1
    return ok({'days': n})


@bearer
def lifecycle(request, user_id, token, body):
    if request.method != 'POST':
        return err('POST only', 405)
    action = body.get('action')
    plan = PrepPlan.objects.filter(user_id=user_id, plan_id=str(body.get('plan_id') or '')).select_related('habit').first()
    h = plan.habit if plan else None
    if action == 'reactivate':
        h = lc.prep_habits(user_id).filter(pk=body.get('habit_id')).first() or h
        if not h:
            return err('habit not found', 404)
        lc.prep_habits(user_id, [HabitStatus.ACTIVE.value]).exclude(pk=h.pk).update(status=HabitStatus.ARCHIVED.value)
        h.status = HabitStatus.ACTIVE.value
    elif action == 'hallmark' and h:
        h.status = HabitStatus.COMPLETED.value
    elif action == 'archive' and h:
        h.status = HabitStatus.ARCHIVED.value
    elif action == 'restructure':
        return ok({'status': h.status if h else None})   # the next plan's habit PUT carries the habit on
    elif action not in ('hallmark', 'archive', 'reactivate', 'restructure'):
        return err('action must be hallmark, restructure, archive or reactivate')
    if h:
        h.save(update_fields=['status'])
    if plan:
        plan.data = {**(plan.data or {}), 'status': {'hallmark': 'hallmarked', 'archive': 'archived'}.get(action, (plan.data or {}).get('status'))}
        plan.save(update_fields=['data'])
    return ok({'status': h.status if h else None})


@bearer
def routine(request, user_id, token, body):
    h = ph.active_habit(user_id)
    if request.method == 'GET':
        entries = RoutineEntry.objects.filter(user_id=user_id).order_by('routine_type', 'time')
        return ok({'entries': [{'id': e.id, 'title': e.title, 'time': e.time.strftime('%H:%M'),
                                'routine_type': e.routine_type, 'linked': bool(h and e.habit_id == h.id)} for e in entries],
                    'has_habit': bool(h)})
    if request.method != 'PUT':
        return err('GET or PUT', 405)
    if not h:
        return err('no active prep habit yet', 409)
    if body.get('mode') == 'assign':
        return _assign_routine(user_id, h, body)
    if body.get('mode') == 'link':
        e = RoutineEntry.objects.filter(user_id=user_id, pk=body.get('entry_id')).first()
        if not e:
            return err('routine block not found', 404)
        e.habit = h
        e.save(update_fields=['habit', 'updated_at'])
        return ok({'linked': [e.id]})
    if body.get('mode') == 'create':
        t = _time(body.get('time'))
        if not t:
            return err('time must be HH:MM')
        dur = max(15, min(720, int(body.get('duration_min') or 120)))
        types = [x for x in (body.get('routine_types') or ['workday']) if x in RoutineType.values] or ['workday']
        made = []
        for rt in types:
            e, _ = RoutineEntry.objects.update_or_create(
                user_id=user_id, routine_type=rt, time=t, title='Interview prep',
                defaults={'duration_min': dur, 'habit': h})
            made.append(e.id)
        return ok({'created': made})
    return err('mode must be link or create')


def _assign_routine(user_id, habit, body):
    """One routine block per day type: ``workday`` (weekdays) and ``holiday`` (weekends). Each is
    {entry_id} to use an existing block, {create: {time, duration_min}} for a new one, or null to unlink.
    A type that is left out stays as it is."""
    done = {}
    for rtype in (RoutineType.WORKDAY.value, RoutineType.HOLIDAY.value):
        if rtype not in body:
            continue
        spec = body.get(rtype)
        entry = None
        if spec:
            if spec.get('entry_id') is not None:
                entry = RoutineEntry.objects.filter(pk=spec['entry_id'], user_id=user_id, routine_type=rtype).first()
                if not entry:
                    return err('routine block not found', 404)
            elif spec.get('create'):
                t = _time(spec['create'].get('time'))
                if not t:
                    return err('time must be HH:MM')
                dur = max(15, min(720, int(spec['create'].get('duration_min') or 120)))
                entry, _ = RoutineEntry.objects.update_or_create(
                    user_id=user_id, routine_type=rtype, time=t, title='Interview prep',
                    defaults={'duration_min': dur})
            else:
                return err('give entry_id or create')
        stale = RoutineEntry.objects.filter(habit=habit, routine_type=rtype)
        if entry:
            stale = stale.exclude(pk=entry.pk)
        stale.update(habit=None)
        if entry:
            entry.habit = habit
            entry.save(update_fields=['habit', 'updated_at'])
        done[rtype] = entry.id if entry else None
    return ok({'assigned': done})


@bearer
def bank(request, user_id, token, body):
    have = request.GET.get('have', '')
    latest = BankRelease.objects.order_by('-imported_at').first()
    if not latest or latest.version == have:
        return ok({'bank': None})
    return ok({'bank': latest.data})


# ── Session endpoints for MYR's own UI (/board/api/prep/) ──

def session_user(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        user_id = request.session.get('user_id') if request.user.is_authenticated else None
        if not user_id:
            return JsonResponse({'status': 'failed', 'error': 'Login required'}, status=401)
        return view(request, user_id, *args, **kwargs)
    return wrapper


@session_user
def ui_status(request, user_id):
    conns = PrepConnection.objects.filter(user_id=user_id).order_by('-connected_at')
    prof = PrepProfile.objects.filter(user_id=user_id).first()
    h = ph.active_habit(user_id)
    return JsonResponse({'status': 'success', 'data': {
        'connections': [{'id': c.id, 'state': c.state, 'connected_at': c.connected_at, 'last_sync_at': c.last_sync_at,
                         'version': c.client_version} for c in conns],
        'habit': _habit_json(h),
        'profile': {'data': prof.data, 'version': prof.version, 'updated_at': prof.updated_at} if prof else None,
    }})


@csrf_exempt
@session_user
def ui_profile(request, user_id):
    prof = PrepProfile.objects.filter(user_id=user_id).first()
    if request.method == 'GET':
        if request.GET.get('download') and prof:
            resp = HttpResponse(json.dumps({'version': prof.version, 'updated_at': prof.updated_at.isoformat(),
                                            'profile': prof.data}, indent=2), content_type='application/json')
            resp['Content-Disposition'] = 'attachment; filename="prep-profile.json"'
            return resp
        return JsonResponse({'status': 'success', 'data': {'data': prof.data, 'version': prof.version} if prof else None})
    if request.method == 'PUT':
        try:
            data = json.loads(request.body or b'{}').get('data')
        except ValueError:
            data = None
        if not isinstance(data, dict):
            return JsonResponse({'status': 'failed', 'error': 'data must be an object'}, status=400)
        save_profile(user_id, data, source='manual')
        return JsonResponse({'status': 'success'})
    if request.method == 'DELETE':
        PrepProfile.objects.filter(user_id=user_id).delete()
        return JsonResponse({'status': 'success'})
    return JsonResponse({'status': 'failed', 'error': 'method not allowed'}, status=405)


@session_user
def ui_heatmap(request, user_id):
    """Per-day prep quantities (all modules) for the habit card's heatmap, last ~6 months."""
    from django.db.models import Sum
    from board.models import MetricEntry
    today = logical_today(user_id)
    start = today - timedelta(days=182)
    rows = MetricEntry.objects.filter(metric__user_id=user_id, metric__domain='prep', date__gte=start) \
        .values('date', 'metric__fitness_key').annotate(v=Sum('value'))
    days = {}
    for r in rows:
        d = days.setdefault(r['date'].isoformat(), {})
        d[r['metric__fitness_key']] = float(r['v'])
    return JsonResponse({'status': 'success', 'data': {'from': start.isoformat(), 'to': today.isoformat(), 'days': days}})


@session_user
def ui_today(request, user_id):
    """Prep page: today's plan and the topics that went worst lately."""
    from prep.mcp import get_today_plan, list_weak_topics
    return JsonResponse({'status': 'success', 'data': {
        **get_today_plan(user_id, {}), 'weak_topics': list_weak_topics(user_id, {})['weak_topics']}})


def save_profile(user_id, data, source='mcp'):
    prof, created = PrepProfile.objects.get_or_create(user_id=user_id, defaults={'data': data, 'source': source})
    if not created:
        prof.version += 1
        prof.data = data
        prof.source = source
        prof.save()
    PrepProfileVersion.objects.create(profile=prof, version=prof.version, data=data, source=source)
    keep = list(prof.versions.values_list('id', flat=True)[:20])
    prof.versions.exclude(id__in=keep).delete()
    return prof
