"""
MCP tools: everything is scoped to the authenticated user and reads MYR-native data only.
Private items (PIN mode) and the hidden system habit are never returned. Writes happen only
through propose_changes → apply_proposal (integrations.proposals).
"""
from collections import defaultdict
from datetime import datetime, timedelta

from django.db.models import Q
from django.utils import timezone

from board.models import (
    FITNESS_HABIT_KINDS, MANAGED_HABIT_KINDS, BlockLog, Habit, HabitLog, HabitStatus, HabitStepLog, Metric, MetricEntry,
    RoutineEntry, Task,
)
from integrations import proposals as P

WEEKDAY_NAMES = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
MAX_RANGE_DAYS = 92


class ToolError(Exception):
    pass


def _date(v, default):
    if not v:
        return default
    try:
        return datetime.strptime(str(v)[:10], '%Y-%m-%d').date()
    except ValueError:
        raise ToolError('dates must be YYYY-MM-DD')


def _range(args, user_id, default_days=28):
    from board.days import logical_today
    today = logical_today(user_id)
    end = _date(args.get('to'), today)
    start = _date(args.get('from'), end - timedelta(days=default_days - 1))
    if start > end:
        raise ToolError('from must be on or before to')
    if (end - start).days >= MAX_RANGE_DAYS:
        raise ToolError(f'ranges are limited to {MAX_RANGE_DAYS} days')
    return start, end


def _num(x):
    if x is None:
        return None
    f = float(x)
    return int(f) if f == int(f) else round(f, 2)


def _visible_habits(user_id, statuses=(HabitStatus.ACTIVE.value,)):
    from squads.scoping import visible_items
    return visible_items(user_id, Habit, squads=False).filter(status__in=statuses, is_private=False, is_system=False)


def _visible_metrics(user_id):
    from squads.scoping import visible_items
    return visible_items(user_id, Metric, squads=False).filter(is_private=False)


# ── Fitness ────────────────────────────────────────────────

def get_fitness_profile(user_id, args):
    from fitness.levels import status as levels_status
    from fitness.models import FitnessProfile
    p = FitnessProfile.objects.filter(user_id=user_id).first()
    if not p:
        return {'profile': None, 'note': 'No fitness profile yet: the user fills the questionnaire in the Fitness tab.'}
    return {'answers': p.latest_answers(), 'health_flags': p.health_flags, 'equipment': p.equipment,
            'setting': p.setting, 'weight_kg': p.weight_kg, 'height_cm': p.height_cm, 'age': p.age, 'sex': p.sex,
            'activity_level': p.activity_level, 'goal': p.goal, 'why': p.why, 'targets': p.targets,
            'explanation': p.explanation, 'track_calories': p.track_calories, 'times': p.times,
            'rules_version': p.rules_version, 'level': levels_status(user_id)}


def _day_json(day, lib, overrides):
    out = {'weekday': WEEKDAY_NAMES[day.weekday], 'weekday_index': day.weekday, 'kind': day.kind, 'name': day.name}
    if day.kind == 'session':
        blocks = []
        for b in day.blocks or []:
            items = []
            for it in b.get('items', []):
                ex_id = it.get('exercise')
                if ex_id in overrides:
                    if overrides[ex_id] is None:
                        continue
                    ex_id = overrides[ex_id]
                ex = lib.get(ex_id)
                items.append({'exercise': ex_id, 'name': ex.name if ex else ex_id,
                              'dose': ex.dose_label(b.get('rounds', 1), it.get('reps'), it.get('seconds')) if ex else '',
                              'reps': it.get('reps'), 'seconds': it.get('seconds')})
            blocks.append({'block': b.get('block'), 'rounds': b.get('rounds', 1), 'rest_after': b.get('rest_after'),
                           'items': items})
        out['blocks'] = blocks
    return out


def get_plan(user_id, args):
    from board.days import logical_today
    from fitness.models import Exercise
    from fitness.program import active_program, program_day, program_end, week_of
    from fitness.workouts import activity_habit
    habit = activity_habit(user_id)
    program = active_program(habit) if habit else None
    if not program:
        return {'plan': None, 'note': 'No active fitness plan.'}
    today = logical_today(user_id)
    phase, day = program_day(program, today)
    lib = Exercise.objects.in_bulk()
    overrides = program.overrides or {}
    end = program_end(program)
    return {
        'name': program.name, 'template': program.template.slug if program.template_id else None,
        'start_date': program.start_date.isoformat(), 'end_date': end.isoformat() if end else None,
        'current_week': week_of(program, today), 'current_phase': phase.name if phase else None,
        'today': _day_json(day, lib, overrides) if day else None,
        'swaps': overrides,
        'phases': [{'name': ph.name, 'weeks': [ph.week_from, ph.week_to],
                    'days': [_day_json(d, lib, overrides) for d in ph.days.all()]} for ph in program.phases.all()],
    }


def get_today(user_id, args):
    from board.days import default_template, get_detail, logical_today, plan_for
    from fitness.program import expand, fitness_habits
    d = _date(args.get('date'), logical_today(user_id))
    plan = plan_for(user_id, d)
    day_type = {'template': plan.template, 'mode': plan.mode} if plan else \
        {'template': default_template(get_detail(user_id), d), 'mode': 'normal'}
    habits = []
    for h in _visible_habits(user_id):
        if h.kind in FITNESS_HABIT_KINDS:
            continue
        if h.frequency and d.weekday() not in h.frequency:
            continue
        log = HabitLog.objects.filter(habit=h, date=d).first()
        habits.append({'id': h.id, 'habit': h.habit, 'done': bool(log and log.is_done)})
    fitness = []
    for h in fitness_habits(user_id):
        items = expand(h, d)
        done = set(HabitStepLog.objects.filter(step__habit=h, date=d, done=True).values_list('step__key', flat=True))
        log = HabitLog.objects.filter(habit=h, date=d).first()
        fitness.append({'habit': h.habit, 'kind': h.kind, 'done': bool(log and log.is_done),
                        'subtasks': [{'key': it.key, 'name': it.name, 'target': it.target,
                                      'done': it.key in done or it.auto_done, 'optional': it.optional}
                                     for it in items]})
    from fitness.models import WorkoutSession
    workouts = [{'name': w.name, 'status': w.status, 'source': w.source}
                for w in WorkoutSession.objects.filter(user_id=user_id, date=d)]
    from squads.scoping import visible_items
    open_todos = visible_items(user_id, Task, squads=False).filter(is_deleted=False, is_done=False).count()
    return {'date': d.isoformat(), 'weekday': WEEKDAY_NAMES[d.weekday()],
            'day_type': day_type,
            'habits': habits, 'fitness': fitness, 'workouts': workouts, 'open_todos': open_todos}


def get_exercises(user_id, args):
    from fitness.models import Exercise
    qs = Exercise.objects.filter(retired=False)
    if args.get('pattern'):
        qs = qs.filter(pattern=args['pattern'])
    if args.get('level'):
        qs = qs.filter(level__lte=int(args['level']))
    if args.get('query'):
        q = str(args['query'])
        qs = qs.filter(Q(name__icontains=q) | Q(id__icontains=q.replace(' ', '_')))
    have = args.get('equipment')
    setting = args.get('setting')
    avoid = set(args.get('avoid_contraindications') or [])
    out = []
    for ex in qs.order_by('pattern', 'level', 'name'):
        if have is not None and not set(ex.equipment) <= set(have) | {'none'}:
            continue
        if setting and setting not in ex.settings:
            continue
        if avoid & set(ex.contraindications or []):
            continue
        out.append({'id': ex.id, 'name': ex.name, 'pattern': ex.pattern, 'primary_muscles': ex.primary_muscles,
                    'equipment': ex.equipment, 'settings': ex.settings, 'level': ex.level,
                    'intensity': ex.intensity, 'measure': ex.measure, 'default_reps': ex.default_reps,
                    'default_seconds': ex.default_seconds, 'unilateral': ex.unilateral,
                    'contraindications': ex.contraindications, 'regression': ex.regression_id,
                    'progression': ex.progression_id})
        if len(out) >= int(args.get('limit') or 40):
            break
    return {'count': len(out), 'exercises': out}


# ── Logs and setup ─────────────────────────────────────────

def get_logs(user_id, args):
    from fitness.models import WorkoutSession
    from focus.models import FocusSession
    start, end = _range(args, user_id, default_days=14)
    habit_ids = list(_visible_habits(user_id, (HabitStatus.ACTIVE.value, HabitStatus.PAUSED.value,
                                               HabitStatus.COMPLETED.value)).values_list('id', flat=True))
    habits = [{'habit_id': l.habit_id, 'habit': l.habit.habit, 'date': l.date.isoformat(), 'done': l.is_done,
               'source': l.source}
              for l in HabitLog.objects.filter(habit_id__in=habit_ids, date__gte=start, date__lte=end)
              .select_related('habit').order_by('date')]
    trackers = [{'tracker': e.metric.name, 'unit': e.metric.unit, 'date': e.date.isoformat(), 'value': _num(e.value)}
                for e in MetricEntry.objects.filter(metric__in=_visible_metrics(user_id), date__gte=start, date__lte=end)
                .select_related('metric').order_by('date', 'at')]
    workouts = [{'date': w.date.isoformat(), 'name': w.name, 'status': w.status, 'source': w.source,
                 'sets_done': (w.summary or {}).get('sets_done'), 'sets_planned': (w.summary or {}).get('sets_planned'),
                 'duration_min': round(((w.summary or {}).get('duration_seconds') or 0) / 60),
                 'est_kcal': w.est_kcal, 'prs': (w.summary or {}).get('prs', [])}
                for w in WorkoutSession.objects.filter(user_id=user_id, date__gte=start, date__lte=end).order_by('date')]
    focus = [{'date': f.date.isoformat(), 'title': f.title, 'focus_minutes': f.focus_minutes,
              'cycles': f.completed_cycles, 'interruptions': f.interruptions,
              'started_hour': timezone.localtime(f.started_at).hour}
             for f in FocusSession.objects.filter(user_id=user_id, date__gte=start, date__lte=end).order_by('date')]
    blocks = [{'date': b.date.isoformat(), 'title': b.title, 'scheduled': b.scheduled_time.strftime('%H:%M'),
               'status': b.status}
              for b in BlockLog.objects.filter(user_id=user_id, date__gte=start, date__lte=end).order_by('date')]
    return {'from': start.isoformat(), 'to': end.isoformat(), 'habit_logs': habits, 'tracker_entries': trackers,
            'workouts': workouts, 'focus_sessions': focus, 'routine_blocks': blocks}


def list_habits(user_id, args):
    statuses = [HabitStatus.ACTIVE.value] + ([HabitStatus.PAUSED.value] if args.get('include_paused', True) else [])
    out = []
    for h in _visible_habits(user_id, statuses).prefetch_related('steps').order_by('id'):
        out.append({'id': h.id, 'habit': h.habit, 'detail': h.detail, 'identity': h.identity,
                    'frequency': [WEEKDAY_NAMES[d] for d in (h.frequency or range(7))],
                    'notify_at': h.notify_at.strftime('%H:%M') if h.notify_at else None,
                    'status': h.status, 'kind': h.kind or 'user',
                    'editable': h.kind not in MANAGED_HABIT_KINDS and not h.linked_squad_habit_id,
                    'subtasks': [{'name': s.name, 'target': s.target} for s in h.steps.all()]
                    if h.kind not in MANAGED_HABIT_KINDS else
                    ('follows the prep plan (prep_* tools)' if h.kind == 'prep' else 'follows the fitness plan'),
                    'current_streak': h.current_streak})
    return {'habits': out}


def list_tasks(user_id, args):
    from squads.scoping import visible_items
    qs = visible_items(user_id, Task, squads=False).filter(is_deleted=False).select_related('group')
    if not args.get('include_done'):
        qs = qs.filter(is_done=False)
    return {'todos': [{'id': t.id, 'task_name': t.task_name, 'is_done': t.is_done,
                       'deadline': t.deadline.isoformat() if t.deadline else None,
                       'group': t.group.name if t.group_id else None, 'created_at': t.created_at.date().isoformat()}
                      for t in qs.order_by('-created_at')[:200]]}


def list_routines(user_id, args):
    from board.days import get_detail
    detail = get_detail(user_id)
    rows = defaultdict(list)
    for e in RoutineEntry.objects.filter(user_id=user_id).order_by('time'):
        rows[e.routine_type].append({'id': e.id, 'title': e.title, 'time': e.time.strftime('%H:%M'),
                                     'duration_min': e.duration_min, 'tier': e.tier, 'fixed_time': e.fixed_time})
    return {'weekend_days': [WEEKDAY_NAMES[d] for d in detail.weekend_days or []],
            'day_start': detail.day_start.strftime('%H:%M'), 'workday': rows['workday'], 'holiday': rows['holiday']}


def get_insights(user_id, args):
    from fitness.models import SessionStatus, SetLog, WorkoutSession
    from focus.models import FocusSession, FocusStatus
    start, end = _range(args, user_id, default_days=28)
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    habits = []
    for h in _visible_habits(user_id).filter(created_at__date__lte=end):
        due = [d for d in days if d >= h.created_at.date() and (not h.frequency or d.weekday() in h.frequency)]
        done = set(HabitLog.objects.filter(habit=h, date__gte=start, date__lte=end, is_done=True)
                   .values_list('date', flat=True))
        by_wd = {}
        for wd in range(7):
            dd = [d for d in due if d.weekday() == wd]
            if dd:
                by_wd[WEEKDAY_NAMES[wd]] = round(sum(1 for d in dd if d in done) / len(dd), 2)
        habits.append({'id': h.id, 'habit': h.habit, 'due_days': len(due),
                       'completion_rate': round(sum(1 for d in due if d in done) / len(due), 2) if due else None,
                       'by_weekday': by_wd, 'current_streak': h.current_streak, 'max_streak': h.max_streak})
    body = {}
    for key in ('weight', 'waist'):
        m = _visible_metrics(user_id).filter(domain='fitness', fitness_key=key).first()
        if m:
            body[key] = [{'date': e.date.isoformat(), 'value': _num(e.value)}
                         for e in m.entries.filter(date__gte=start - timedelta(days=60), date__lte=end).order_by('date')]
    prog = defaultdict(list)
    for s in SetLog.objects.filter(session__user_id=user_id, skipped=False, session__date__gte=start,
                                   session__date__lte=end).select_related('session', 'exercise').order_by('session__date'):
        prog[s.exercise.name].append((s.session.date.isoformat(), s.reps_done, s.load))
    progression = {}
    for name, rows in prog.items():
        per_day = {}
        for d, reps, load in rows:
            top = per_day.get(d)
            if not top or (reps or 0) > (top['best_reps'] or 0):
                per_day[d] = {'date': d, 'best_reps': reps, 'load': load}
        progression[name] = list(per_day.values())
    workouts = WorkoutSession.objects.filter(user_id=user_id, date__gte=start, date__lte=end)
    focus = FocusSession.objects.filter(user_id=user_id, date__gte=start, date__lte=end, status=FocusStatus.COMPLETED)
    by_hour = defaultdict(int)
    for f in focus:
        by_hour[timezone.localtime(f.started_at).hour] += f.focus_minutes
    blocks = defaultdict(lambda: {'done': 0, 'skipped': 0, 'dropped': 0})
    for b in BlockLog.objects.filter(user_id=user_id, date__gte=start, date__lte=end):
        blocks[b.title][b.status] = blocks[b.title].get(b.status, 0) + 1
    return {
        'from': start.isoformat(), 'to': end.isoformat(), 'habits': habits, 'body': body,
        'progression': progression,
        'workouts': {'completed': workouts.filter(status=SessionStatus.COMPLETED).count(),
                     'partial': workouts.filter(status=SessionStatus.PARTIAL).count(),
                     'skipped': workouts.filter(status=SessionStatus.SKIPPED).count()},
        'focus': {'minutes': sum(f.focus_minutes for f in focus), 'sessions': focus.count(),
                  'interruptions': sum(f.interruptions for f in focus),
                  'minutes_by_start_hour': dict(sorted(by_hour.items()))},
        'routine_blocks': dict(blocks),
    }


# ── Proposals ──────────────────────────────────────────────

def propose_changes(user_id, args, client=None):
    try:
        p = P.propose(user_id, args.get('changes'), client=client)
    except P.ChangeError as e:
        raise ToolError(str(e))
    out = P.proposal_json(p)
    out['next'] = ('Show the user this summary and ask for an explicit yes. Only after they agree, call '
                   'apply_proposal with this proposal_id (it expires in 30 minutes).') if out['valid'] else \
        'Some changes failed validation (see changes[].error). Fix them and call propose_changes again.'
    return out


def apply_proposal(user_id, args, client=None):
    try:
        p = P.apply(user_id, args.get('proposal_id'))
    except (P.ChangeError, ValueError) as e:
        raise ToolError(str(e))
    return {'applied': True, 'proposal_id': str(p.id), 'undo_id': str(p.id), 'changes': p.result,
            'undo_until': (p.applied_at + P.UNDO_WINDOW).isoformat(),
            'note': 'The user can also undo this in Settings → Integrations → AI changes.'}


def undo_proposal(user_id, args, client=None):
    try:
        p = P.undo(user_id, args.get('proposal_id') or args.get('undo_id'))
    except (P.ChangeError, ValueError) as e:
        raise ToolError(str(e))
    return {'undone': True, 'proposal_id': str(p.id)}


# ── Registry ───────────────────────────────────────────────

DATE = {'type': 'string', 'description': 'YYYY-MM-DD'}
CHANGE_SCHEMA = {
    'type': 'object',
    'properties': {
        'type': {'type': 'string', 'enum': P.CHANGE_TYPES},
        'id': {'type': 'integer', 'description': 'todo / habit / routine block id (from list_* tools)'},
        'task_name': {'type': 'string'}, 'deadline': {'type': ['string', 'null']}, 'is_done': {'type': 'boolean'},
        'habit': {'type': 'string', 'description': 'habit name ("I will ___")'},
        'identity': {'type': 'string', 'description': '"so that I can become ___"'},
        'detail': {'type': 'string', 'description': 'when and where'},
        'frequency': {'type': 'array', 'items': {'type': ['integer', 'string']},
                      'description': 'weekdays: 0 = Monday … 6 = Sunday, or names'},
        'notify_at': {'type': ['string', 'null'], 'description': 'HH:MM'},
        'subtasks': {'type': 'array', 'items': {'type': ['string', 'object']}},
        'routine_type': {'type': 'string', 'enum': ['workday', 'holiday']},
        'title': {'type': 'string'}, 'time': {'type': 'string', 'description': 'HH:MM'},
        'duration_min': {'type': 'integer'}, 'tier': {'type': 'string', 'enum': ['essential', 'anchor', 'flexible']},
        'from': {'type': 'string', 'description': 'exercise id in the plan'},
        'to': {'type': 'string', 'description': 'replacement exercise id (see get_exercises)'},
        'from_weekday': {'type': ['integer', 'string']}, 'to_weekday': {'type': ['integer', 'string']},
        'exercise': {'type': 'string'},
        'reps': {'type': 'array', 'items': {'type': 'integer'}, 'minItems': 2, 'maxItems': 2},
        'seconds': {'type': 'integer'}, 'sets': {'type': 'integer'},
    },
    'required': ['type'],
}

TOOLS = [
    ('get_fitness_profile', get_fitness_profile, True,
     'The questionnaire answers, health flags, equipment and computed targets from the in-app fitness form, plus the earned fitness level (read-only).',
     {'type': 'object', 'properties': {}}),
    ('get_plan', get_plan, True,
     "The user's current fitness program: phases, weekday sessions with exercises and doses, swaps, today's day.",
     {'type': 'object', 'properties': {}}),
    ('get_today', get_today, True,
     "One day at a glance: day type, habits due and done, fitness subtasks, workouts, open todo count.",
     {'type': 'object', 'properties': {'date': DATE}}),
    ('get_exercises', get_exercises, True,
     'Search the exercise library by pattern, equipment, setting, level, contraindication or name.',
     {'type': 'object', 'properties': {
         'pattern': {'type': 'string'}, 'equipment': {'type': 'array', 'items': {'type': 'string'},
                                                      'description': 'equipment the user has'},
         'setting': {'type': 'string', 'enum': ['home', 'gym']}, 'level': {'type': 'integer', 'description': 'max level 1-3'},
         'avoid_contraindications': {'type': 'array', 'items': {'type': 'string'}},
         'query': {'type': 'string'}, 'limit': {'type': 'integer'}}}),
    ('get_logs', get_logs, True,
     'Habit, tracker, workout, focus and routine-block logs for a date range (max 92 days; default last 14).',
     {'type': 'object', 'properties': {'from': DATE, 'to': DATE}}),
    ('list_habits', list_habits, True, "The user's habits with ids, schedule, reminder, subtasks and streaks.",
     {'type': 'object', 'properties': {'include_paused': {'type': 'boolean'}}}),
    ('list_tasks', list_tasks, True, "The user's todos with ids (open only unless include_done).",
     {'type': 'object', 'properties': {'include_done': {'type': 'boolean'}}}),
    ('list_routines', list_routines, True, 'Workday and holiday routine blocks (timeline) with ids, times and tiers.',
     {'type': 'object', 'properties': {}}),
    ('get_insights', get_insights, True,
     'Pre-computed aggregates for a range (default 28 days): habit completion by weekday, streaks, weight and waist '
     'trend, exercise progression, focus minutes by hour, routine-block adherence.',
     {'type': 'object', 'properties': {'from': DATE, 'to': DATE}}),
    ('propose_changes', propose_changes, True,
     'Validate a list of changes and return a proposal id with a plain-English summary. Changes nothing; '
     'a proposal expires after 30 minutes.',
     {'type': 'object', 'properties': {'changes': {'type': 'array', 'items': CHANGE_SCHEMA, 'maxItems': P.MAX_CHANGES}},
      'required': ['changes']}),
    ('apply_proposal', apply_proposal, False,
     'Apply a pending proposal to the board. All or nothing, once, within 30 minutes of proposing; '
     'shows in the app under AI changes with Undo for 7 days.',
     {'type': 'object', 'properties': {'proposal_id': {'type': 'string'}}, 'required': ['proposal_id']}),
    ('undo_proposal', undo_proposal, False, 'Revert an applied proposal (within 7 days).',
     {'type': 'object', 'properties': {'proposal_id': {'type': 'string'}}, 'required': ['proposal_id']}),
]
# Software Prep Companion (prep_* tools)
from prep.mcp import PrepToolError, TOOLS as PREP_TOOLS  # noqa: E402

TOOLS = TOOLS + PREP_TOOLS
TOOL_MAP = {name: (fn, ro) for name, fn, ro, _, _ in TOOLS}
# Tools that take the calling OAuth client (to record which app proposed a change).
# propose_changes is one of them even though it is read-only: it only stores a pending proposal.
CLIENT_TOOLS = {'propose_changes', 'apply_proposal', 'undo_proposal'}
DESTRUCTIVE_TOOLS = {'apply_proposal', 'undo_proposal', 'prep_delete_profile'}


def tool_list():
    out = []
    for name, _, read_only, desc, schema in TOOLS:
        out.append({'name': name, 'title': name.replace('_', ' ').capitalize(), 'description': desc,
                    'inputSchema': schema,
                    'annotations': {'readOnlyHint': read_only, 'destructiveHint': name in DESTRUCTIVE_TOOLS,
                                    'idempotentHint': read_only and name not in CLIENT_TOOLS,
                                    'openWorldHint': False}})
    return out


def call(name, user_id, args, client=None):
    if name not in TOOL_MAP:
        raise KeyError(name)
    fn, _ = TOOL_MAP[name]
    try:
        return fn(user_id, args or {}, client=client) if name in CLIENT_TOOLS else fn(user_id, args or {})
    except PrepToolError as e:
        raise ToolError(str(e))
