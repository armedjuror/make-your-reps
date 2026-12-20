"""
AI change proposals (PRD "MCP server": propose_changes → apply_proposal → undo_proposal).

An AI never writes directly. It sends a list of changes; the server validates each one with the
same rules the app uses, stores a plain-English summary, and applies the whole set only when
asked (after the user said yes in the conversation), within 30 minutes, once, all or nothing.
Every applied proposal keeps its inverse operations so it can be undone for 7 days.

Change types
  plan.swap_exercise  {from, to}
  plan.move_day       {from_weekday, to_weekday}
  plan.set_dose       {exercise, reps?: [lo, hi], seconds?, sets?}
  plan.repeat_phase   {}                       repeat the current week (start date moves 7 days later)
  task.create         {task_name, deadline?}
  task.update         {id, task_name?, deadline?, is_done?}
  task.delete         {id}
  habit.create        {habit, identity?, detail?, frequency?, notify_at?, subtasks?}
  habit.update        {id, habit?, identity?, detail?, frequency?, notify_at?, subtasks?}
  habit.pause         {id}
  routine.move_block  {id, time}
  routine.resize_block {id, duration_min}
  routine.add_block   {routine_type, title, time, duration_min?, tier?}
  routine.remove_block {id}
"""
import copy
import re
from collections import Counter
from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone

from board.models import (
    FITNESS_HABIT_KINDS, MANAGED_HABIT_KINDS, Habit, HabitStatus, HabitStep, RoutineEntry, RoutineType, Task, Tier,
    TimelineEvent, TimelineEventType,
)
from integrations.models import Proposal, ProposalStatus

PROPOSAL_TTL = timedelta(minutes=30)
UNDO_WINDOW = timedelta(days=7)
MAX_CHANGES = 25
WEEKDAYS = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']
CHANGE_TYPES = [
    'plan.swap_exercise', 'plan.move_day', 'plan.set_dose', 'plan.repeat_phase',
    'task.create', 'task.update', 'task.delete',
    'habit.create', 'habit.update', 'habit.pause',
    'routine.move_block', 'routine.resize_block', 'routine.add_block', 'routine.remove_block',
]


class ChangeError(Exception):
    pass


# ── Parsing helpers ────────────────────────────────────────

def _weekday(v, field):
    if isinstance(v, int) or (isinstance(v, str) and v.isdigit()):
        v = int(v)
        if 0 <= v <= 6:
            return v
    elif isinstance(v, str):
        name = v.strip().lower()
        for i, d in enumerate(WEEKDAYS):
            if d.startswith(name[:3]) and len(name) >= 3:
                return i
    raise ChangeError(f'{field} must be a weekday (0 = Monday … 6 = Sunday, or a name)')


def _frequency(v):
    if v is None:
        return None
    if not isinstance(v, (list, tuple)):
        raise ChangeError('frequency must be a list of weekdays')
    days = sorted({_weekday(x, 'frequency') for x in v})
    return days


def _time(v, field):
    try:
        return datetime.strptime(str(v).strip()[:5], '%H:%M').time()
    except ValueError:
        raise ChangeError(f'{field} must be HH:MM (24-hour)')


def _deadline(v):
    if v in (None, ''):
        return None
    s = str(v).strip()
    try:
        if len(s) == 10:
            d = datetime.strptime(s, '%Y-%m-%d')
            return timezone.make_aware(d.replace(hour=23, minute=59))
        d = datetime.fromisoformat(s.replace('Z', '+00:00'))
        return d if timezone.is_aware(d) else timezone.make_aware(d)
    except ValueError:
        raise ChangeError('deadline must be YYYY-MM-DD or an ISO date-time')


def _text(v, field, max_len):
    s = str(v or '').strip()
    if not s:
        raise ChangeError(f'{field} is required')
    if len(s) > max_len:
        raise ChangeError(f'{field} is longer than {max_len} characters')
    return s


def _id(v, field='id'):
    try:
        return int(v)
    except (TypeError, ValueError):
        raise ChangeError(f'{field} must be a number')


def _days_label(days):
    if not days or len(days) == 7:
        return 'every day'
    return ', '.join(WEEKDAYS[d][:3].capitalize() for d in days)


def _hm(t):
    return t.strftime('%H:%M') if t else ''


# ── Lookups (personal items only, never private or system ones) ─────────────

def _task(user_id, pk):
    from squads.scoping import visible_items
    t = visible_items(user_id, Task, squads=False).filter(pk=pk, is_deleted=False).first()
    if not t:
        raise ChangeError(f'todo {pk} not found')
    return t


def _habit(user_id, pk, allow_paused=False):
    from squads.scoping import visible_items
    statuses = [HabitStatus.ACTIVE.value] + ([HabitStatus.PAUSED.value] if allow_paused else [])
    h = visible_items(user_id, Habit, squads=False).filter(pk=pk, status__in=statuses, is_private=False,
                                                           is_system=False).first()
    if not h:
        raise ChangeError(f'habit {pk} not found')
    if h.kind == 'prep':
        raise ChangeError('the prep habit follows the Software Prep Companion plan: change it in the extension')
    if h.kind in MANAGED_HABIT_KINDS:
        raise ChangeError('fitness habits follow the plan: use the plan.* changes instead')
    return h


def _entry(user_id, pk):
    e = RoutineEntry.objects.filter(pk=pk, user_id=user_id).first()
    if not e:
        raise ChangeError(f'routine block {pk} not found')
    return e


def _program(user_id):
    from fitness.program import active_program
    from fitness.workouts import activity_habit
    habit = activity_habit(user_id)
    program = active_program(habit) if habit else None
    if not program:
        raise ChangeError('there is no active fitness plan')
    return program


# ── Plan helpers and hard rules ────────────────────────────

def _phases_of(program, overrides=None, days_override=None):
    """The program in the builder's dict format, with swaps applied (for fitness.builder.validate)."""
    overrides = program.overrides if overrides is None else overrides
    out = []
    for ph in program.phases.all():
        days = {}
        for d in ph.days.all():
            weekday, blocks = d.weekday, d.blocks
            if days_override and d.id in days_override:
                weekday, blocks = days_override[d.id]
            new_blocks = []
            for b in blocks or []:
                items = []
                for it in b.get('items', []):
                    ex = it.get('exercise')
                    if ex and ex in overrides:
                        if overrides[ex] is None:
                            continue
                        it = {**it, 'exercise': overrides[ex]}
                    items.append(it)
                new_blocks.append({**b, 'items': items})
            days[str(weekday)] = {'kind': d.kind, 'name': d.name, 'blocks': new_blocks}
        out.append({'name': ph.name, 'weeks': [ph.week_from, ph.week_to], 'days': days})
    return out


def _ctx(user_id):
    from fitness.builder import Ctx
    from fitness.models import FitnessProfile
    p = FitnessProfile.objects.filter(user_id=user_id).first()
    if not p:
        return Ctx([], 'home')
    return Ctx(p.equipment or [], p.setting or 'home', joints=p.health_flags or [])


def _check_rules(program, before, after):
    """A plan change must not add a hard-rule violation (the plan's existing ones are not the AI's)."""
    from fitness.builder import validate
    from fitness.models import Exercise
    lib = Exercise.objects.in_bulk()
    # Compare without the weekday number, so moving a day does not make its old violations look new
    norm = lambda v: re.sub(r' day \d+:', ' day:', v)  # noqa: E731
    old = Counter(norm(v) for v in validate(before, lib))
    new = []
    for v in validate(after, lib):
        if old[norm(v)]:
            old[norm(v)] -= 1
        else:
            new.append(v)
    if new:
        raise ChangeError('breaks a plan rule: ' + '; '.join(new[:3]))


def _plan_exercise_ids(program):
    return {i.get('exercise') for ph in program.phases.all() for d in ph.days.all()
            for b in d.blocks or [] for i in b.get('items', []) if i.get('exercise')}


def _snapshot(program):
    return {'program': program.id, 'overrides': copy.deepcopy(program.overrides or {}),
            'start_date': program.start_date.isoformat(),
            'days': [{'id': d.id, 'weekday': d.weekday, 'blocks': copy.deepcopy(d.blocks)}
                     for ph in program.phases.all() for d in ph.days.all()]}


# ── Validation: returns (summary, prepared) or raises ChangeError ──────────

def _validate(user_id, ch):
    t = ch.get('type')
    if t not in CHANGE_TYPES:
        raise ChangeError(f'unknown change type {t!r}')
    from fitness.models import Exercise

    if t == 'task.create':
        name = _text(ch.get('task_name'), 'task_name', 2000)
        dl = _deadline(ch.get('deadline'))
        return f'Add todo “{name}”' + (f', due {timezone.localtime(dl):%a %d %b}' if dl else ''), {}
    if t == 'task.update':
        task = _task(user_id, _id(ch.get('id')))
        parts = []
        if 'task_name' in ch:
            parts.append(f'rename to “{_text(ch["task_name"], "task_name", 2000)}”')
        if 'deadline' in ch:
            dl = _deadline(ch['deadline'])
            parts.append(f'due {timezone.localtime(dl):%a %d %b}' if dl else 'no deadline')
        if 'is_done' in ch:
            parts.append('mark done' if ch['is_done'] else 'mark not done')
        if not parts:
            raise ChangeError('nothing to change')
        return f'Todo “{task.task_name}”: ' + ', '.join(parts), {}
    if t == 'task.delete':
        task = _task(user_id, _id(ch.get('id')))
        return f'Delete todo “{task.task_name}”', {}

    if t in ('habit.create', 'habit.update'):
        h = _habit(user_id, _id(ch.get('id'))) if t == 'habit.update' else None
        name = _text(ch['habit'], 'habit', 255) if 'habit' in ch or not h else None
        freq = _frequency(ch.get('frequency')) if 'frequency' in ch else None
        notify = _time(ch['notify_at'], 'notify_at') if ch.get('notify_at') else None
        subtasks = ch.get('subtasks')
        if subtasks is not None:
            if not isinstance(subtasks, list) or len(subtasks) > 20:
                raise ChangeError('subtasks must be a list of up to 20 items')
            for s in subtasks:
                _text(s.get('name') if isinstance(s, dict) else s, 'subtask name', 120)
        if 'identity' in ch:
            _text(ch['identity'], 'identity', 255)
        if t == 'habit.create':
            bits = [f'Create habit “{name}”', _days_label(freq or list(range(7)))]
            if notify:
                bits.append(f'remind at {_hm(notify)}')
            if subtasks:
                bits.append(f'{len(subtasks)} subtasks')
            return ', '.join(bits), {}
        parts = []
        if name:
            parts.append(f'rename to “{name}”')
        if freq is not None:
            parts.append(_days_label(freq))
        if 'notify_at' in ch:
            parts.append(f'remind at {_hm(notify)}' if notify else 'no reminder')
        if 'identity' in ch or 'detail' in ch:
            parts.append('new wording')
        if subtasks is not None:
            parts.append(f'subtasks: {", ".join((s.get("name") if isinstance(s, dict) else s) for s in subtasks) or "none"}')
        if not parts:
            raise ChangeError('nothing to change')
        return f'Habit “{h.habit}”: ' + ', '.join(parts), {}
    if t == 'habit.pause':
        h = _habit(user_id, _id(ch.get('id')))
        return f'Pause habit “{h.habit}”', {}

    if t in ('routine.move_block', 'routine.resize_block', 'routine.remove_block'):
        e = _entry(user_id, _id(ch.get('id')))
        if t == 'routine.move_block':
            new = _time(ch.get('time'), 'time')
            clash = RoutineEntry.objects.filter(user_id=user_id, routine_type=e.routine_type, time=new,
                                                title=e.title).exclude(pk=e.pk).exists()
            if clash:
                raise ChangeError('a block with that title already starts then')
            return f'Move “{e.title}” ({e.routine_type}) from {_hm(e.time)} to {_hm(new)}', {}
        if t == 'routine.resize_block':
            m = _id(ch.get('duration_min'), 'duration_min')
            if not 5 <= m <= 600:
                raise ChangeError('duration_min must be 5–600')
            return f'Make “{e.title}” ({e.routine_type}) {m} min long', {}
        return f'Remove “{e.title}” at {_hm(e.time)} from the {e.routine_type} routine', {}
    if t == 'routine.add_block':
        rtype = ch.get('routine_type')
        if rtype not in RoutineType.values:
            raise ChangeError('routine_type must be workday or holiday')
        title = _text(ch.get('title'), 'title', 255)
        at = _time(ch.get('time'), 'time')
        tier = ch.get('tier', Tier.ANCHOR)
        if tier not in Tier.values:
            raise ChangeError('tier must be essential, anchor or flexible')
        if ch.get('duration_min') is not None and not 5 <= _id(ch['duration_min'], 'duration_min') <= 600:
            raise ChangeError('duration_min must be 5–600')
        if RoutineEntry.objects.filter(user_id=user_id, routine_type=rtype, time=at, title=title).exists():
            raise ChangeError('that block already exists')
        return f'Add “{title}” at {_hm(at)} to the {rtype} routine', {}

    # plan.*
    program = _program(user_id)
    before = _phases_of(program)
    if t == 'plan.swap_exercise':
        frm, to = str(ch.get('from') or ''), str(ch.get('to') or '')
        current = {program.overrides.get(e, e) for e in _plan_exercise_ids(program)} - {None}
        if frm not in current:
            raise ChangeError(f'{frm!r} is not in the plan')
        ex = Exercise.objects.filter(id=to, retired=False).first()
        if not ex:
            raise ChangeError(f'unknown exercise {to!r}')
        from fitness.builder import safe, usable
        ctx = _ctx(user_id)
        if not usable(ex, ctx):
            raise ChangeError(f'{ex.name} needs equipment or a setting the profile does not have')
        if not safe(ex, ctx):
            raise ChangeError(f'{ex.name} is not safe with the flagged joints ({", ".join(sorted(ctx.joints))})')
        overrides = dict(program.overrides or {})
        originals = [o for o, v in overrides.items() if v == frm] or [frm]
        for o in originals:
            overrides[o] = to
        _check_rules(program, before, _phases_of(program, overrides=overrides))
        old = Exercise.objects.filter(id=frm).first()
        return f'Plan: swap {old.name if old else frm} for {ex.name}', {'overrides': overrides}
    if t == 'plan.move_day':
        a, b = _weekday(ch.get('from_weekday'), 'from_weekday'), _weekday(ch.get('to_weekday'), 'to_weekday')
        if a == b:
            raise ChangeError('from and to are the same day')
        moves = {}
        for ph in program.phases.all():
            for d in ph.days.all():
                if d.weekday == a:
                    moves[d.id] = (b, d.blocks)
                elif d.weekday == b:
                    moves[d.id] = (a, d.blocks)
        if not moves:
            raise ChangeError('neither day is in the plan')
        _check_rules(program, before, _phases_of(program, days_override=moves))
        return f'Plan: swap {WEEKDAYS[a].capitalize()} and {WEEKDAYS[b].capitalize()}', {'moves': {str(k): v[0] for k, v in moves.items()}}
    if t == 'plan.set_dose':
        exercise = str(ch.get('exercise') or '')
        reps, secs, sets = ch.get('reps'), ch.get('seconds'), ch.get('sets')
        if reps is None and secs is None and sets is None:
            raise ChangeError('give reps, seconds or sets')
        if reps is not None:
            if not (isinstance(reps, list) and len(reps) == 2 and all(isinstance(x, int) for x in reps)
                    and 1 <= reps[0] <= reps[1] <= 50):
                raise ChangeError('reps must be [low, high] between 1 and 50')
        if secs is not None and not (isinstance(secs, int) and 5 <= secs <= 300):
            raise ChangeError('seconds must be 5–300')
        if sets is not None and not (isinstance(sets, int) and 1 <= sets <= 6):
            raise ChangeError('sets must be 1–6')
        targets = {exercise} | {o for o, v in (program.overrides or {}).items() if v == exercise}
        new_days, found = {}, False
        for ph in program.phases.all():
            for d in ph.days.all():
                blocks = copy.deepcopy(d.blocks)
                for blk in blocks:
                    hit = False
                    for it in blk.get('items', []):
                        if it.get('exercise') in targets:
                            hit = found = True
                            if reps is not None:
                                it['reps'] = reps
                                it.pop('seconds', None)
                            if secs is not None:
                                it['seconds'] = secs
                                it.pop('reps', None)
                    if hit and sets is not None and blk.get('block') not in ('warmup', 'cooldown'):
                        blk['rounds'] = sets
                if blocks != d.blocks:
                    new_days[d.id] = (d.weekday, blocks)
        if not found:
            raise ChangeError(f'{exercise!r} is not in the plan')
        _check_rules(program, before, _phases_of(program, days_override=new_days))
        ex = Exercise.objects.filter(id=exercise).first()
        dose = ', '.join(x for x in [f'{sets} sets' if sets else '', f'{reps[0]}–{reps[1]} reps' if reps else '',
                                     f'{secs} s' if secs else ''] if x)
        return f'Plan: {ex.name if ex else exercise} → {dose}', {'blocks': {str(k): v[1] for k, v in new_days.items()}}
    if t == 'plan.repeat_phase':
        return 'Plan: repeat this week (every later week moves back by 7 days)', {}
    raise ChangeError('unsupported')


# ── Apply: returns (result, undo op) ───────────────────────

def _apply(user_id, ch, prepared):
    t = ch['type']
    if t == 'task.create':
        task = Task.objects.create(user_id=user_id, task_name=_text(ch['task_name'], 'task_name', 2000),
                                   deadline=_deadline(ch.get('deadline')))
        _timeline('todo', task.id)
        return {'todo_id': task.id}, {'op': 'task.delete', 'id': task.id}
    if t == 'task.update':
        task = _task(user_id, _id(ch['id']))
        prev = {'task_name': task.task_name, 'deadline': task.deadline.isoformat() if task.deadline else None,
                'is_done': task.is_done}
        if 'task_name' in ch:
            task.task_name = _text(ch['task_name'], 'task_name', 2000)
        if 'deadline' in ch:
            task.deadline = _deadline(ch['deadline'])
        if 'is_done' in ch:
            task.is_done = bool(ch['is_done'])
        task.save()
        if 'deadline' in ch:                       # its "Due today" item moves with it
            TimelineEvent.objects.filter(event_type=TimelineEventType.TODO, reference__model='Task',
                                         reference__id=task.id, action_response__isnull=True).delete()
            _timeline('todo', task.id)
        return {'todo_id': task.id}, {'op': 'task.restore', 'id': task.id, 'fields': prev}
    if t == 'task.delete':
        task = _task(user_id, _id(ch['id']))
        task.is_deleted = True
        task.save(update_fields=['is_deleted', 'updated_at'])
        return {'todo_id': task.id}, {'op': 'task.undelete', 'id': task.id}

    if t == 'habit.create':
        h = Habit.objects.create(
            user_id=user_id, habit=_text(ch['habit'], 'habit', 255), detail=str(ch.get('detail') or '')[:2000],
            identity=str(ch.get('identity') or '')[:255], frequency=_frequency(ch.get('frequency')) or list(range(7)),
            notify_at=_time(ch['notify_at'], 'notify_at') if ch.get('notify_at') else None)
        _set_subtasks(h, ch.get('subtasks') or [])
        _timeline('habit', h.id)
        return {'habit_id': h.id}, {'op': 'habit.delete', 'id': h.id}
    if t == 'habit.update':
        h = _habit(user_id, _id(ch['id']))
        prev = {'habit': h.habit, 'identity': h.identity, 'detail': h.detail, 'frequency': list(h.frequency),
                'notify_at': _hm(h.notify_at) or None,
                'subtasks': [{'name': s.name, 'target': s.target, 'how_to': s.how_to, 'stage': s.stage}
                             for s in h.steps.all()]}
        if 'habit' in ch:
            h.habit = _text(ch['habit'], 'habit', 255)
        if 'identity' in ch:
            h.identity = _text(ch['identity'], 'identity', 255)
        if 'detail' in ch:
            h.detail = str(ch['detail'] or '')[:2000]
        if 'frequency' in ch:
            h.frequency = _frequency(ch['frequency']) or list(range(7))
        if 'notify_at' in ch:
            h.notify_at = _time(ch['notify_at'], 'notify_at') if ch['notify_at'] else None
        h.save()
        if ch.get('subtasks') is not None:
            _set_subtasks(h, ch['subtasks'])
        else:
            prev.pop('subtasks')
        return {'habit_id': h.id}, {'op': 'habit.restore', 'id': h.id, 'fields': prev}
    if t == 'habit.pause':
        h = _habit(user_id, _id(ch['id']))
        h.status = HabitStatus.PAUSED.value
        h.save(update_fields=['status'])
        return {'habit_id': h.id}, {'op': 'habit.resume', 'id': h.id}

    if t == 'routine.move_block':
        e = _entry(user_id, _id(ch['id']))
        prev = _hm(e.time)
        e.time = _time(ch['time'], 'time')
        e.save(update_fields=['time', 'updated_at'])
        return {'block_id': e.id}, {'op': 'routine.set', 'id': e.id, 'fields': {'time': prev}}
    if t == 'routine.resize_block':
        e = _entry(user_id, _id(ch['id']))
        prev = e.duration_min
        e.duration_min = _id(ch['duration_min'], 'duration_min')
        e.save(update_fields=['duration_min', 'updated_at'])
        return {'block_id': e.id}, {'op': 'routine.set', 'id': e.id, 'fields': {'duration_min': prev}}
    if t == 'routine.add_block':
        e = RoutineEntry.objects.create(
            user_id=user_id, routine_type=ch['routine_type'], title=_text(ch['title'], 'title', 255),
            time=_time(ch['time'], 'time'), tier=ch.get('tier', Tier.ANCHOR),
            duration_min=_id(ch['duration_min'], 'duration_min') if ch.get('duration_min') is not None else None)
        return {'block_id': e.id}, {'op': 'routine.delete', 'id': e.id}
    if t == 'routine.remove_block':
        e = _entry(user_id, _id(ch['id']))
        snap = {'routine_type': e.routine_type, 'title': e.title, 'time': _hm(e.time), 'tier': e.tier,
                'fixed_time': e.fixed_time, 'duration_min': e.duration_min}
        e.delete()
        return {'removed': True}, {'op': 'routine.create', 'fields': snap}

    # plan.*
    program = _program(user_id)
    undo = {'op': 'plan.restore', **_snapshot(program)}
    if t == 'plan.swap_exercise':
        program.overrides = prepared['overrides']
        program.save(update_fields=['overrides', 'updated_at'])
    elif t == 'plan.move_day':
        from fitness.models import DayTemplate
        moves = {int(k): v for k, v in prepared['moves'].items()}
        days = list(DayTemplate.objects.filter(id__in=moves))
        # Two passes so the (phase, weekday) unique constraint never sees a duplicate
        for d in days:
            d.weekday = 100 + moves[d.id]
            d.save(update_fields=['weekday'])
        for d in days:
            d.weekday = moves[d.id]
            d.save(update_fields=['weekday'])
    elif t == 'plan.set_dose':
        from fitness.models import DayTemplate
        for pk, blocks in prepared['blocks'].items():
            DayTemplate.objects.filter(id=int(pk)).update(blocks=blocks)
    elif t == 'plan.repeat_phase':
        program.start_date = program.start_date + timedelta(days=7)
        program.save(update_fields=['start_date', 'updated_at'])
    _refresh_fitness(user_id)
    return {'program_id': program.id}, undo


def _set_subtasks(habit, subtasks):
    HabitStep.objects.filter(habit=habit).delete()
    for order, s in enumerate(subtasks or []):
        if isinstance(s, dict):
            HabitStep.objects.create(habit=habit, order=order, name=str(s.get('name'))[:120],
                                     target=str(s.get('target') or '')[:60], how_to=str(s.get('how_to') or ''),
                                     stage=int(s.get('stage') or 1))
        else:
            HabitStep.objects.create(habit=habit, order=order, name=str(s)[:120])


def _timeline(kind, pk):
    try:
        from board.tasks import generate_timeline_for_new_item
        from integrations.tasks import enqueue
        transaction.on_commit(lambda: enqueue(generate_timeline_for_new_item, kind, pk))
    except Exception:
        pass


def _refresh_fitness(user_id):
    from board.days import logical_today
    from fitness.program import refresh_user
    refresh_user(user_id, logical_today(user_id))


# ── Undo ───────────────────────────────────────────────────

def _revert(user_id, op):
    o = op['op']
    if o == 'task.delete':
        Task.objects.filter(pk=op['id'], user_id=user_id).update(is_deleted=True)
    elif o == 'task.undelete':
        Task.objects.filter(pk=op['id'], user_id=user_id).update(is_deleted=False)
    elif o == 'task.restore':
        f = op['fields']
        Task.objects.filter(pk=op['id'], user_id=user_id).update(
            task_name=f['task_name'], is_done=f['is_done'],
            deadline=datetime.fromisoformat(f['deadline']) if f['deadline'] else None)
    elif o == 'habit.delete':
        Habit.objects.filter(pk=op['id'], user_id=user_id).update(status=HabitStatus.DELETED.value)
    elif o == 'habit.resume':
        Habit.objects.filter(pk=op['id'], user_id=user_id).update(status=HabitStatus.ACTIVE.value)
    elif o == 'habit.restore':
        h = Habit.objects.filter(pk=op['id'], user_id=user_id).first()
        if h:
            f = op['fields']
            h.habit, h.identity, h.detail, h.frequency = f['habit'], f['identity'], f['detail'], f['frequency']
            h.notify_at = _time(f['notify_at'], 'notify_at') if f['notify_at'] else None
            h.save()
            if 'subtasks' in f:
                _set_subtasks(h, f['subtasks'])
    elif o == 'routine.set':
        e = RoutineEntry.objects.filter(pk=op['id'], user_id=user_id).first()
        if e:
            if 'time' in op['fields']:
                e.time = _time(op['fields']['time'], 'time')
            if 'duration_min' in op['fields']:
                e.duration_min = op['fields']['duration_min']
            e.save()
    elif o == 'routine.delete':
        RoutineEntry.objects.filter(pk=op['id'], user_id=user_id).delete()
    elif o == 'routine.create':
        f = op['fields']
        RoutineEntry.objects.get_or_create(user_id=user_id, routine_type=f['routine_type'], title=f['title'],
                                           time=_time(f['time'], 'time'),
                                           defaults=dict(tier=f['tier'], fixed_time=f['fixed_time'],
                                                         duration_min=f['duration_min']))
    elif o == 'plan.restore':
        from fitness.models import DayTemplate, Program
        program = Program.objects.filter(pk=op['program'], user_id=user_id).first()
        if not program:
            return
        program.overrides = op['overrides']
        program.start_date = datetime.strptime(op['start_date'], '%Y-%m-%d').date()
        program.save(update_fields=['overrides', 'start_date', 'updated_at'])
        days = {d['id']: d for d in op['days']}
        rows = list(DayTemplate.objects.filter(id__in=days))
        for d in rows:
            d.weekday = 100 + days[d.id]['weekday']
            d.save(update_fields=['weekday'])
        for d in rows:
            d.weekday, d.blocks = days[d.id]['weekday'], days[d.id]['blocks']
            d.save(update_fields=['weekday', 'blocks'])
        _refresh_fitness(user_id)


# ── Public API ─────────────────────────────────────────────

def expire_old(user_id):
    Proposal.objects.filter(user_id=user_id, status=ProposalStatus.PENDING, expires_at__lt=timezone.now()) \
        .update(status=ProposalStatus.EXPIRED)


def propose(user_id, changes, client=None):
    if not isinstance(changes, list) or not changes:
        raise ChangeError('changes must be a non-empty list')
    if len(changes) > MAX_CHANGES:
        raise ChangeError(f'at most {MAX_CHANGES} changes per proposal')
    results, lines = [], []
    for i, ch in enumerate(changes):
        if not isinstance(ch, dict):
            results.append({'index': i, 'ok': False, 'error': 'each change must be an object'})
            continue
        try:
            summary, _ = _validate(user_id, ch)
            results.append({'index': i, 'type': ch.get('type'), 'ok': True, 'summary': summary})
            lines.append(summary)
        except ChangeError as e:
            results.append({'index': i, 'type': ch.get('type'), 'ok': False, 'error': str(e)})
    valid = all(r['ok'] for r in results)
    p = Proposal.objects.create(
        user_id=user_id, client=client, changes=changes, validation=results,
        summary='\n'.join(f'• {x}' for x in lines),
        status=ProposalStatus.PENDING if valid else ProposalStatus.REJECTED,
        expires_at=timezone.now() + PROPOSAL_TTL)
    return p


def apply(user_id, proposal_id):
    expire_old(user_id)
    p = Proposal.objects.filter(pk=proposal_id, user_id=user_id).first()
    if not p:
        raise ChangeError('proposal not found')
    if p.status == ProposalStatus.APPLIED:
        raise ChangeError('this proposal was already applied')
    if p.status == ProposalStatus.EXPIRED:
        raise ChangeError('this proposal expired (30 minutes); propose the changes again')
    if p.status != ProposalStatus.PENDING:
        raise ChangeError(f'this proposal is {p.status} and cannot be applied')
    with transaction.atomic():
        locked = Proposal.objects.select_for_update().get(pk=p.pk)
        if locked.status != ProposalStatus.PENDING:
            raise ChangeError('this proposal was already applied')
        results, undo = [], []
        try:
            for ch in locked.changes:
                # Re-validate against the data as it is now; anything stale fails the whole set
                summary, prepared = _validate(user_id, ch)
                result, inverse = _apply(user_id, ch, prepared)
                results.append({'type': ch['type'], 'summary': summary, **result})
                undo.append(inverse)
        except ChangeError as e:
            transaction.set_rollback(True)
            raise ChangeError(f'nothing was changed: {e}')
        locked.status, locked.applied_at = ProposalStatus.APPLIED, timezone.now()
        locked.result, locked.undo = results, undo
        locked.save(update_fields=['status', 'applied_at', 'result', 'undo'])
    return locked


def undo(user_id, proposal_id):
    p = Proposal.objects.filter(pk=proposal_id, user_id=user_id).first()
    if not p:
        raise ChangeError('proposal not found')
    if p.status != ProposalStatus.APPLIED:
        raise ChangeError('only an applied proposal can be undone')
    if timezone.now() - p.applied_at > UNDO_WINDOW:
        raise ChangeError('undo is available for 7 days after a change')
    with transaction.atomic():
        for op in reversed(p.undo or []):
            _revert(user_id, op)
        p.status, p.undone_at = ProposalStatus.UNDONE, timezone.now()
        p.save(update_fields=['status', 'undone_at'])
    return p


def proposal_json(p):
    return {'proposal_id': str(p.id), 'status': p.status, 'summary': p.summary, 'changes': p.validation,
            'valid': p.status != ProposalStatus.REJECTED, 'created_at': p.created_at.isoformat(),
            'expires_at': p.expires_at.isoformat(),
            'applied_at': p.applied_at.isoformat() if p.applied_at else None,
            'undo_until': (p.applied_at + UNDO_WINDOW).isoformat() if p.applied_at else None,
            'client': p.client.name if p.client_id else None}
