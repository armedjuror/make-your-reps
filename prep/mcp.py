"""
MCP tools for Software Prep Companion (the prep_* toolset). They read what the extension synced, so
plan data is as fresh as the extension's last sync. Unlike the rest of MYR's MCP tools these can log:
an AI-run system design, coding or resume round is recorded as an attempt with source "ai", and the
extension picks it up on its next sync. The resume profile is the structured data an AI parsed from a
resume the user shared in chat; the file itself is never stored.
"""
import uuid
from collections import defaultdict
from datetime import timedelta

from django.utils import timezone

from board.days import logical_today
from prep import habit as ph
from prep.models import BankRelease, PrepPlan, PrepProfile, SyncRecord
from prep.views import save_profile, upsert_record

TRACKS = ('dsa', 'system_design', 'coding_round')
VERDICTS = {'pass': ('self_done', 4), 'partial': ('self_done', 2), 'fail': ('gave_up', None)}
PROFILE_KEYS = ('targets', 'yoe', 'skills', 'experience', 'projects', 'education', 'summary', 'links')


class PrepToolError(Exception):
    pass


def _records(user_id, entity_type):
    return [r.payload for r in SyncRecord.objects.filter(user_id=user_id, entity_type=entity_type, deleted=False)]


def _catalog(user_id):
    rel = BankRelease.objects.order_by('-imported_at').first()
    items = {it['id']: it for it in (rel.data.get('items', []) if rel else [])}
    for it in _records(user_id, 'custom_item'):
        items[it['id']] = it
    topics = {t['id']: t['name'] for t in (rel.data.get('topics', []) if rel else [])}
    return items, topics


def _item_json(items, iid):
    it = items.get(iid)
    if not it:
        slug = iid.split(':', 1)[-1]
        return {'id': iid, 'title': slug.replace('-', ' ').capitalize()}
    return {'id': iid, 'title': it.get('title'), 'track': it.get('track'), 'difficulty': it.get('difficulty'),
            'url': it.get('url'), 'topics': it.get('topics'), 'summary': it.get('summary', '')}


def _active_plan(user_id):
    plans = [p for p in _records(user_id, 'plan') if p.get('status') == 'active']
    return max(plans, key=lambda p: p.get('updated_at', 0)) if plans else None


def _solved(attempts):
    return [a for a in attempts if a.get('result') in ('accepted', 'self_done')]


def _sync_note(user_id):
    from prep.models import PrepConnection
    last = PrepConnection.objects.filter(user_id=user_id).order_by('-last_sync_at').values_list('last_sync_at', flat=True).first()
    return f'Plan data as of the extension\'s last sync ({last:%Y-%m-%d %H:%M} UTC).' if last else \
        'Software Prep Companion has not synced yet: connect it from the extension.'


# ── Read ───────────────────────────────────────────────────

def get_today_plan(user_id, args):
    plan = _active_plan(user_id)
    if not plan:
        return {'plan': None, 'note': _sync_note(user_id)}
    today = logical_today(user_id)
    d = today.isoformat()
    day = next((x for x in _records(user_id, 'plan_day') if x.get('id') == f"{plan['id']}:{d}"), None)
    items, _ = _catalog(user_id)
    attempts = [a for a in _records(user_id, 'attempt') if a.get('date') == d]
    done = {a['item_id'] for a in _solved(attempts)}
    apps = [a for a in _records(user_id, 'application') if a.get('applied_at') == d and a.get('status') != 'saved']
    slots = [{**_item_json(items, s['item_id']), 'kind': s['kind'], 'module': s['module'],
              'est_minutes': s.get('est_minutes'), 'done': s['item_id'] in done}
             for s in (day or {}).get('slots', []) if s.get('item_id')]
    return {'date': d, 'plan': {'name': plan.get('name'), 'modules': plan.get('modules'), 'pace': plan.get('pace'),
                                'est_end_date': plan.get('est_end_date'), 'floors': plan.get('floors')},
            'day_type': (day or {}).get('day_type', 'rest' if not day else 'normal'),
            'targets': (day or {}).get('targets', {}), 'slots': slots, 'applications_today': len(apps),
            'note': _sync_note(user_id)}


def get_next_item(user_id, args):
    module = args.get('module') or 'system_design'
    if module not in TRACKS:
        raise PrepToolError('module must be dsa, system_design or coding_round')
    plan = _active_plan(user_id)
    if not plan:
        return {'item': None, 'note': _sync_note(user_id)}
    items, _ = _catalog(user_id)
    solved = {a['item_id'] for a in _solved(_records(user_id, 'attempt'))}
    today = logical_today(user_id).isoformat()
    days = sorted((x for x in _records(user_id, 'plan_day') if x.get('plan_id') == plan['id'] and x.get('date', '') >= today),
                  key=lambda x: x['date'])
    for day in days:
        for s in day.get('slots', []):
            if s.get('module') == module and s.get('kind') == 'new' and s.get('item_id') and s['item_id'] not in solved:
                return {'item': _item_json(items, s['item_id']), 'planned_for': day['date']}
    return {'item': None, 'note': f'No unsolved {module} item left in the plan.'}


def get_revision_due(user_id, args):
    module = args.get('module')
    today = logical_today(user_id).isoformat()
    items, _ = _catalog(user_id)
    due = []
    for r in _records(user_id, 'review'):
        if r.get('mastered') or r.get('due_date', '9999') > today:
            continue
        it = _item_json(items, r['item_id'])
        if module and it.get('track') != module:
            continue
        due.append({**it, 'due_date': r['due_date'], 'step': r.get('step'), 'lapses': r.get('lapses', 0)})
    due.sort(key=lambda x: x['due_date'])
    return {'due': due[:50], 'count': len(due)}


def list_weak_topics(user_id, args):
    items, names = _catalog(user_id)
    since = (logical_today(user_id) - timedelta(days=30)).isoformat()
    by = defaultdict(lambda: [0, 0])
    for a in _records(user_id, 'attempt'):
        if a.get('date', '') < since or a.get('result') == 'open':
            continue
        for t in (items.get(a['item_id']) or {}).get('topics', []):
            by[t][0] += 1
            by[t][1] += a.get('result') not in ('accepted', 'self_done') or (a.get('self_rating') or 3) <= 2
    out = [{'topic': names.get(t, t), 'attempts': n, 'struggles': f, 'score': round(f / n, 2)}
           for t, (n, f) in by.items() if n >= 3]
    return {'weak_topics': sorted(out, key=lambda x: -x['score'])[:10]}


def get_weekly_summary(user_id, args):
    today = logical_today(user_id)
    since = (today - timedelta(days=7)).isoformat()
    attempts = [a for a in _records(user_id, 'attempt') if a.get('date', '') >= since]
    solved = _solved(attempts)
    items, _ = _catalog(user_id)
    by_track = defaultdict(int)
    for a in solved:
        by_track['revision' if a.get('kind') == 'revision' else (items.get(a['item_id']) or {}).get('track', 'dsa')] += 1
    apps = [a for a in _records(user_id, 'application') if a.get('applied_at', '') >= since and a.get('status') != 'saved']
    src = defaultdict(int)
    for a in solved:
        src[a.get('source', 'self')] += 1
    return {'from': since, 'to': today.isoformat(), 'solved': dict(by_track), 'attempts': len(attempts),
            'applications': len(apps), 'by_source': dict(src),
            'responses': sum(1 for a in apps if a.get('status') not in ('applied', 'ghosted'))}


# ── Log ────────────────────────────────────────────────────

def _new_attempt(user_id, item_id, sid):
    now_ms = int(timezone.now().timestamp() * 1000)
    reviewed = SyncRecord.objects.filter(user_id=user_id, entity_type='review', record_id=item_id, deleted=False).exists()
    plan = _active_plan(user_id)
    return {'id': sid, 'item_id': item_id, 'plan_id': plan['id'] if plan else None,
            'date': logical_today(user_id).isoformat(), 'started_at': now_ms, 'ended_at': None, 'active_seconds': 0,
            'paused': False, 'result': 'open', 'wrong_submissions': 0, 'self_rating': None, 'hints_used': 0,
            'source': 'ai', 'kind': 'revision' if reviewed else 'new', 'device_id': 'mcp', 'notes': '',
            'updated_at': now_ms}


def start_session(user_id, args):
    item_id = str(args.get('item_id') or '')
    if not item_id:
        raise PrepToolError('item_id is required')
    payload = _new_attempt(user_id, item_id, str(uuid.uuid4()))
    upsert_record(user_id, 'attempt', payload['id'], payload, payload['updated_at'], source='mcp')
    return {'session_id': payload['id'], 'started_at': timezone.now().isoformat(), 'kind': payload['kind']}


def log_performance(user_id, args):
    item_id = str(args.get('item_id') or '')
    verdict = args.get('verdict')
    if not item_id or verdict not in VERDICTS:
        raise PrepToolError('item_id and verdict (pass, partial, fail) are required')
    key = str(args.get('session_id') or args.get('idempotency_key') or '')
    if not key:
        raise PrepToolError('session_id (from prep_start_session) or idempotency_key is required')
    existing = SyncRecord.objects.filter(user_id=user_id, entity_type='attempt', record_id=key).first()
    if existing and existing.payload.get('result') != 'open':
        return {'logged': False, 'note': 'already logged', 'attempt_id': key}
    result, default_rating = VERDICTS[verdict]
    try:
        minutes = max(0, min(600, float(args.get('minutes') or 0)))
        rating = int(args['rating']) if args.get('rating') is not None else default_rating
        hints = max(0, int(args.get('hints_used') or 0))
    except (TypeError, ValueError):
        raise PrepToolError('minutes, rating and hints_used must be numbers')
    if rating is not None and not 1 <= rating <= 5:
        raise PrepToolError('rating must be 1-5')
    now_ms = int(timezone.now().timestamp() * 1000)
    today = logical_today(user_id)
    base = existing.payload if existing else _new_attempt(user_id, item_id, key)
    if existing:
        now_ms = max(now_ms, existing.updated_at + 1)   # last write wins: always newer than the open session
    payload = {**base, 'id': key, 'item_id': item_id, 'result': result, 'ended_at': now_ms,
               'active_seconds': int(minutes * 60), 'self_rating': rating, 'hints_used': hints,
               'notes': str(args.get('notes') or '')[:4000], 'source': 'ai', 'updated_at': now_ms}
    upsert_record(user_id, 'attempt', key, payload, now_ms, source='mcp')
    if result == 'self_done':
        items, _ = _catalog(user_id)
        module = 'revision' if payload.get('kind') == 'revision' else (items.get(item_id) or {}).get('track', 'system_design')
        ph.add_one(user_id, module, today, habit=ph.active_habit(user_id))
    return {'logged': True, 'attempt_id': key, 'result': result,
            'note': 'Recorded. It shows in Software Prep Companion after its next sync; revision is scheduled there.'}


def add_custom_item(user_id, args):
    track = args.get('track')
    title = str(args.get('title') or '').strip()
    if track not in TRACKS or not title:
        raise PrepToolError('track (dsa, system_design, coding_round) and title are required')
    diff = args.get('difficulty') if args.get('difficulty') in ('easy', 'medium', 'hard') else 'medium'
    iid = f'custom:{uuid.uuid4()}'
    now_ms = int(timezone.now().timestamp() * 1000)
    payload = {'id': iid, 'type': 'manual', 'track': track, 'title': title[:200], 'url': args.get('url') or None,
               'difficulty': diff, 'topics': [str(t)[:40] for t in (args.get('topics') or [])][:5] or [f'{track}_custom'],
               'lists': [], 'companies': [], 'est_minutes': None, 'created_at': now_ms, 'updated_at': now_ms}
    upsert_record(user_id, 'custom_item', iid, payload, now_ms, source='mcp')
    return {'item_id': iid}


# ── Profile ────────────────────────────────────────────────

def get_profile(user_id, args):
    prof = PrepProfile.objects.filter(user_id=user_id).first()
    if not prof:
        return {'profile': None, 'note': 'No profile yet. Ask the user to share their resume, parse it, and call prep_save_profile.'}
    return {'profile': prof.data, 'version': prof.version, 'updated_at': prof.updated_at.isoformat()}


def save_profile_tool(user_id, args):
    data = args.get('profile')
    if not isinstance(data, dict) or not data:
        raise PrepToolError('profile must be an object')
    clean = {k: data[k] for k in PROFILE_KEYS if k in data}
    if not clean:
        raise PrepToolError(f'profile needs at least one of: {", ".join(PROFILE_KEYS)}')
    prof = save_profile(user_id, clean, source='mcp')
    return {'saved': True, 'version': prof.version}


def delete_profile(user_id, args):
    n, _ = PrepProfile.objects.filter(user_id=user_id).delete()
    return {'deleted': bool(n)}


ITEM = {'type': 'string', 'description': 'item id from the plan, e.g. sd:url-shortener, cr:lru-cache, lc:two-sum'}
MODULE = {'type': 'string', 'enum': list(TRACKS)}
TOOLS = [
    ('prep_get_today_plan', get_today_plan, True,
     "Software Prep Companion: today's interview-prep plan (targets per module, scheduled items and whether each is "
     'done, day type, applications today). Reflects the extension\'s last sync.', {'type': 'object', 'properties': {}}),
    ('prep_get_next_item', get_next_item, True,
     'The next unsolved item of a module in the prep plan (use it to pick the system design or coding round to run).',
     {'type': 'object', 'properties': {'module': MODULE}}),
    ('prep_get_revision_due', get_revision_due, True, 'Prep items due for spaced revision today.',
     {'type': 'object', 'properties': {'module': MODULE}}),
    ('prep_list_weak_topics', list_weak_topics, True, 'Topics the user struggled with in the last 30 days.',
     {'type': 'object', 'properties': {}}),
    ('prep_get_weekly_summary', get_weekly_summary, True, 'Last 7 days of prep: solved by module, applications, sources.',
     {'type': 'object', 'properties': {}}),
    ('prep_start_session', start_session, False,
     'Start a timed practice session (system design, coding round or problem) before you run it with the user. '
     'Returns a session_id for prep_log_performance.',
     {'type': 'object', 'properties': {'item_id': ITEM}, 'required': ['item_id']}),
    ('prep_log_performance', log_performance, False,
     'Log how a session went once it is over: verdict pass / partial / fail, minutes, hints used, 1-5 rating '
     '(1 = struggled, 5 = easy) and short notes on gaps. Counts toward the prep habit; idempotent per session.',
     {'type': 'object', 'properties': {
         'item_id': ITEM, 'session_id': {'type': 'string'}, 'idempotency_key': {'type': 'string'},
         'verdict': {'type': 'string', 'enum': list(VERDICTS)}, 'minutes': {'type': 'number'},
         'hints_used': {'type': 'integer'}, 'rating': {'type': 'integer', 'minimum': 1, 'maximum': 5},
         'notes': {'type': 'string'}}, 'required': ['item_id', 'verdict']}),
    ('prep_add_custom_item', add_custom_item, False,
     'Add a practice item (a system design or coding-round question that is not in the bank) to the user\'s prep items.',
     {'type': 'object', 'properties': {'track': MODULE, 'title': {'type': 'string'}, 'url': {'type': 'string'},
                                       'difficulty': {'type': 'string', 'enum': ['easy', 'medium', 'hard']},
                                       'topics': {'type': 'array', 'items': {'type': 'string'}}},
      'required': ['track', 'title']}),
    ('prep_get_profile', get_profile, True,
     "The user's structured resume profile (for resume-round interviews). Parsed earlier by an AI; no file is stored.",
     {'type': 'object', 'properties': {}}),
    ('prep_save_profile', save_profile_tool, False,
     'Save the structured profile you parsed from a resume the user shared (replaces the current one; versions kept). '
     'Fields: targets, yoe, skills, experience [{company, role, from, to, highlights}], projects [{name, stack, highlights}], '
     'education, summary, links. Ask the user before saving.',
     {'type': 'object', 'properties': {'profile': {'type': 'object'}}, 'required': ['profile']}),
    ('prep_delete_profile', delete_profile, False, "Delete the user's stored resume profile.",
     {'type': 'object', 'properties': {}}),
]
