"""
Earned fitness levels (1 Beginner, 2 Intermediate, 3 Advanced).

Two ways up, and the higher one wins for every slot the builder fills:

  Block level   Finishing a 4-week block with >= 75% of its sessions completed moves the whole
                plan up one level; the next block is built automatically the day after the old
                one ends (roll_over). Below 75% the next block repeats the level.
  Family level  Taking a "Ready for <harder move>" suggestion moves that one movement family
                (push, pull, legs, core, cardio) up to the new move's level right away, so a
                strong puller gets negative pull-ups while legs stay where they are.

The experience answer only sets where you start (rules.level_for_week). Levels never drop on
their own: missed blocks repeat, and "too hard" goes through regressions and swaps instead.
"""
import math
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from board.days import logical_today
from fitness import rules

MAX_LEVEL = 3
PROMOTE_SHARE = 0.75
NAMES = {1: 'Beginner', 2: 'Intermediate', 3: 'Advanced'}
FAMILIES = {
    'horizontal_push': 'push', 'vertical_push': 'push',
    'horizontal_pull': 'pull', 'vertical_pull': 'pull',
    'squat': 'legs', 'hinge': 'legs', 'lunge': 'legs', 'isolation_lower': 'legs',
    'core_anti_extension': 'core', 'core_anti_rotation': 'core', 'core_lateral': 'core', 'core_flexion': 'core',
    'cardio': 'cardio',
}
FAMILY_NAMES = {'push': 'Push', 'pull': 'Pull', 'legs': 'Legs', 'core': 'Core', 'cardio': 'Cardio'}


def family(pattern):
    return FAMILIES.get(pattern)


def _activity(user_id):
    from fitness.program import active_program
    from fitness.workouts import activity_habit
    habit = activity_habit(user_id)
    return habit, (active_program(habit) if habit else None)


def current_level(profile, program=None, today=None):
    """The block level in force today: the experience start for this week, or the earned level."""
    from fitness.program import week_of
    a = profile.latest_answers() if profile else {}
    week = (week_of(program, today) if program and today else None) or 1
    return rules.level_for_week(a.get('experience', 'none'), week, profile.level if profile else 0)


def block_progress(program, user_id):
    """Session days in the block (from its start date) and how many were completed."""
    from fitness.models import DayKind, SessionStatus, WorkoutSession
    from fitness.program import program_day, program_end
    end = program_end(program)
    if not end:
        return {'planned': 0, 'done': 0, 'needed': 0, 'end': None}
    planned = 0
    d = program.start_date
    while d <= end:
        _, day = program_day(program, d)
        planned += bool(day and day.kind == DayKind.SESSION)
        d += timedelta(days=1)
    done = (WorkoutSession.objects.filter(user_id=user_id, date__gte=program.start_date, date__lte=end,
                                          status=SessionStatus.COMPLETED).values('date').distinct().count())
    return {'planned': planned, 'done': done, 'needed': math.ceil(planned * PROMOTE_SHARE), 'end': end}


def status(user_id):
    """What the Fitness tab shows: the level, the families ahead of it and the road to the next one."""
    from fitness.models import FitnessProfile
    profile = FitnessProfile.objects.filter(user_id=user_id).first()
    if not profile:
        return None
    _, program = _activity(user_id)
    today = logical_today(user_id)
    level = current_level(profile, program, today)
    ahead = {f: lv for f, lv in (profile.pattern_levels or {}).items() if lv > level}
    out = {'level': level, 'name': NAMES[level], 'max': level >= MAX_LEVEL,
           'families': [{'family': f, 'name': FAMILY_NAMES.get(f, f.title()), 'level': lv, 'level_name': NAMES[lv]}
                        for f, lv in sorted(ahead.items())],
           'last_change': (profile.level_history or [None])[-1]}
    if program:
        p = block_progress(program, user_id)
        out['block'] = {'done': p['done'], 'planned': p['planned'], 'needed': p['needed'],
                        'left': max(0, p['needed'] - p['done']), 'ends': p['end'].isoformat() if p['end'] else None}
    return out


def _log(profile, level, fam, why):
    hist = list(profile.level_history or [])
    hist.append({'at': timezone.now().date().isoformat(), 'level': level, 'family': fam, 'why': why})
    profile.level_history = hist[-30:]


@transaction.atomic
def accept_progression(user_id, exercise_id, to_id):
    """
    Take a "Ready for <move>" suggestion: swap the move in the rest of the plan and, when the new
    move is harder than its family's level, move the family up. Returns what changed.
    """
    from fitness.models import Exercise, FitnessProfile
    ex = Exercise.objects.filter(id=exercise_id).first()
    if not ex or not ex.progression_id or ex.progression_id != to_id:
        raise ValueError('That move has no such progression')
    to = ex.progression
    habit, program = _activity(user_id)
    if program:
        program.overrides = {**(program.overrides or {}), ex.id: to.id}
        program.save(update_fields=['overrides'])
    profile, _ = FitnessProfile.objects.get_or_create(user_id=user_id)
    fam = family(to.pattern) or family(ex.pattern)
    base = current_level(profile, program, logical_today(user_id))
    levels = dict(profile.pattern_levels or {})
    up = bool(fam) and to.level > max(base, levels.get(fam, 0))
    if up:
        levels[fam] = min(MAX_LEVEL, to.level)
        profile.pattern_levels = levels
        _log(profile, levels[fam], fam, f'Moved up to {to.name}')
        profile.save(update_fields=['pattern_levels', 'level_history'])
    return {'swapped': {ex.id: to.id}, 'family': fam, 'family_level': levels.get(fam) if fam else None,
            'level_up': up, 'name': to.name}


@transaction.atomic
def roll_over(user_id):
    """
    The day after a block ends: decide the next level and build the next 4-week block from the
    latest answers, keeping the user's swaps. Idempotent: a running block does nothing.
    Returns {'level', 'promoted', 'program'} or None.
    """
    from fitness.builder import Ctx, build
    from fitness.models import Exercise, FitnessProfile
    from fitness.program import program_end
    from fitness.setup import install_program
    from fitness.templates_data import ensure_templates
    habit, program = _activity(user_id)
    if not program:
        return None
    end = program_end(program)
    today = logical_today(user_id)
    if not end or today <= end:
        return None
    profile = FitnessProfile.objects.select_for_update().filter(user_id=user_id).first()
    a = profile.latest_answers() if profile else None
    if not a:
        return None
    last_week = max((p.week_to for p in program.phases.all()), default=1)
    was = rules.level_for_week(a.get('experience', 'none'), last_week, profile.level)
    p = block_progress(program, user_id)
    promoted = was < MAX_LEVEL and p['planned'] > 0 and p['done'] >= p['needed']
    level = was + 1 if promoted else was
    profile.level = level
    profile.pattern_levels = {f: lv for f, lv in (profile.pattern_levels or {}).items() if lv > level}
    _log(profile, level, None, f'Finished a block: {p["done"]} of {p["planned"]} workouts'
         if promoted else f'Repeating level {level}: {p["done"]} of {p["needed"]} workouts needed')
    profile.save(update_fields=['level', 'pattern_levels', 'level_history'])
    template, _ = rules.pick_template(a, list(ensure_templates()))
    if template is None:
        return None
    library = Exercise.objects.filter(retired=False).in_bulk()
    phases, _ = build(template, Ctx.from_answers(a, profile), library)
    overrides = program.overrides or {}
    new = install_program(habit, template, today, name=template.name, phases=phases)
    if overrides:
        new.overrides = overrides
        new.save(update_fields=['overrides'])
    return {'level': level, 'promoted': promoted, 'program': new}
