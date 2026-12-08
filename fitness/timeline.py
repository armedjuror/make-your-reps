"""
Fitness items on the Today timeline, computed (never stored) from the Program,
targets and the onboarding times. They are timeline items, not routine blocks,
so they never move the user's own routine. Ticking here or in the Fitness tab
ticks the same trackers and subtasks.
"""
import re
from datetime import datetime, time, timedelta
from django.utils import timezone

from board import metrics as mx
from board.models import HabitKind, HabitStepLog, MetricEntry
from fitness.models import DayKind, FitnessProfile, FitnessTick, SessionStatus, WorkoutSession
from fitness.program import active_program, expand, fitness_habits, is_disrupted, program_day

DEFAULT_TIMES = {'wake': '06:00', 'workout': '18:00', 'weigh_in_day': 0,
                 'meals': {'breakfast': '08:00', 'lunch': '13:00', 'snack': '17:00', 'dinner': '20:30'}}
MEAL_LABELS = {'breakfast': 'Breakfast', 'lunch': 'Lunch', 'snack': 'Evening snack', 'dinner': 'Dinner'}
SLEEP_HOURS = 7.5
SNACK_BEFORE_MIN = 75
WATER_EVERY_H = 2


def times_for(profile, d=None):
    own = (profile.times_on(d) if d else profile.times) if profile else {}
    t = {**DEFAULT_TIMES, **(own or {})}
    t['meals'] = {**DEFAULT_TIMES['meals'], **(t.get('meals') or {})}
    return t


def _t(value):
    try:
        h, m = (int(x) for x in str(value)[:5].split(':'))
        return time(h, m)
    except (TypeError, ValueError):
        return None


def _at(d, t, minutes=0):
    return timezone.make_aware(datetime.combine(d, t)) + timedelta(minutes=minutes)


def _event(key, d, ts, text, kind, icon, action=None, done=False, notify=False, **extra):
    iso = ts.isoformat()
    return {'id': f'fit-{key}-{d}', 'timestamp': iso, 'event_type': 'fitness', 'event': text,
            'reference': {'model': 'Fitness', 'kind': kind}, 'action': None if done else action,
            'action_response': {'done': True} if done else None, 'created_at': iso, 'updated_at': iso,
            'icon': icon, 'notify': notify, 'completable': bool(action), 'fit': {'kind': kind, **extra}}


def _fmt(v):
    v = float(v)
    return f'{v:,.1f}'.rstrip('0').rstrip('.') if v != int(v) else f'{int(v):,}'


def fitness_events(user_id, d, hidden_habits=(), hidden_metrics=()):
    habits = {h.kind: h for h in fitness_habits(user_id) if h.id not in hidden_habits}
    if not habits:
        return []
    profile = FitnessProfile.objects.filter(user_id=user_id).first()
    # A plan edited later changes this day only if the edit was made on or before it
    times = times_for(profile, d)
    targets = (profile.targets_on(d) if profile else {}) or {}
    metrics = {m.fitness_key: m for m in mx.Metric.objects.filter(user_id=user_id, domain='fitness')
               .exclude(id__in=hidden_metrics)}
    wake = _t(times['wake']) or time(6)
    # Tonight's bedtime: your sleep time from Settings when set (the app already reminds you
    # then, so no second item), else wake time minus 7.5 h
    from board.metrics import get_detail
    sleep_at = getattr(get_detail(user_id), 'sleep_time', None)
    if sleep_at:
        bed_dt = _at(d, sleep_at) + (timedelta(days=1) if sleep_at <= wake else timedelta())
    else:
        bed_dt = _at(d, wake) + timedelta(days=1) - timedelta(hours=SLEEP_HOURS)
    out = []

    activity = habits.get(HabitKind.ACTIVITY)
    kind, day, program = None, None, None
    if activity:
        program = active_program(activity)
        if program:
            _, day = program_day(program, d)
            kind = day.kind if day else None
    disrupted = is_disrupted(user_id, d)
    session_day = kind == DayKind.SESSION and not disrupted

    # Workout + pre-workout snack
    if session_day:
        from fitness.workouts import program_steps
        steps = program_steps(program, day)
        est = sum(s['est_seconds'] for s in steps)
        n = len({s['exercise_id'] for s in steps if s.get('exercise_id') and not s.get('warmup')})
        wt = _t(times['workout']) or time(18)
        sess = WorkoutSession.objects.filter(user_id=user_id, date=d).exclude(status=SessionStatus.ABANDONED) \
            .order_by('-started_at').first()
        status = sess.status if sess else None
        done = status in (SessionStatus.COMPLETED, SessionStatus.SKIPPED)
        ev = _event('workout', d, _at(d, wt), f'{day.name or "Workout"} · {n} exercises · ~{max(1, round(est / 60))} min',
                    'workout', 'fas fa-dumbbell', action={'start': True, 'log': True, 'skip': True}, done=done,
                    notify=True, status=status, minutes=round(est / 60))
        ev['ends_at'] = (_at(d, wt) + timedelta(seconds=est)).isoformat()
        out.append(ev)
        snack_done = FitnessTick.objects.filter(user_id=user_id, date=d, key='snack').exists()
        out.append(_event('snack', d, _at(d, wt, -SNACK_BEFORE_MIN), 'Eat something light before your workout',
                          'snack', 'fas fa-apple-alt', action={'done': True}, done=snack_done or done))

    # Meals with a protein goal each (and calories, when you track them)
    protein = metrics.get('protein')
    kcal = metrics.get('kcal')
    if kcal and not (profile and profile.tracks_calories_on(d)) \
            and not MetricEntry.objects.filter(metric=kcal, date=d).exists():
        kcal = None                         # not tracked that day (a day with calories logged keeps them)
    if protein:
        goal = targets.get('protein_g') or (protein.target and float(protein.target)) or 0
        per = round(goal / 4) if goal else None
        today_g = mx.day_value(protein, d)
        kcal_goal = kcal and (targets.get('kcal') or (kcal.target and float(kcal.target)))
        logged_at = list(MetricEntry.objects.filter(metric__in=[m for m in (protein, kcal) if m], date=d)
                         .values_list('at', flat=True))
        ticked = set(FitnessTick.objects.filter(user_id=user_id, date=d, key__startswith='meal-')
                     .values_list('key', flat=True))
        meals = [(k, label, _at(d, mt)) for k, label in MEAL_LABELS.items() if (mt := _t(times['meals'].get(k)))]
        for i, (key, label, at) in enumerate(meals):
            # Done when you log from this meal's item, log around it (halfway from the meal
            # before to halfway to the next), or the day's protein reaches this meal's share
            lo = at - (at - meals[i - 1][2]) / 2 if i else None
            hi = at + (meals[i + 1][2] - at) / 2 if i + 1 < len(meals) else None
            done = f'meal-{key}' in ticked \
                or any((lo is None or a >= lo) and (hi is None or a < hi) for a in logged_at) \
                or bool(per and float(today_g) >= per * (i + 1))
            text = f'{label} · aim for {per} g protein' if per else label
            progress = [f'{_fmt(today_g)} / {_fmt(goal)} g' if goal else None,
                        f'{_fmt(mx.day_value(kcal, d))} / {_fmt(kcal_goal)} kcal' if kcal and kcal_goal else None]
            action = {'protein': [10, 20, 30], **({'kcal': [100, 250, 500]} if kcal else {})}
            out.append(_event(f'meal-{key}', d, at, text, 'meal', 'fas fa-utensils', action=action, done=done,
                              meal=key, metric=protein.id, kcal_metric=kcal.id if kcal else None,
                              progress=' · '.join(x for x in progress if x) + ' today' if any(progress) else None))
            out[-1]['action'] = action          # still loggable once done: a meal can take more than one entry
            out[-1]['completable'] = False      # a skipped meal is never flagged as undone

    # Water every 2 h from wake to 2 h before bed
    water = metrics.get('water')
    if water:
        target = mx.effective_target(water, user_id, d)
        target = float(target) if target is not None else None
        if target and session_day:
            target += 500                                     # +0.5 L on workout days
        value = float(mx.day_value(water, d))
        ticked = set(FitnessTick.objects.filter(user_id=user_id, date=d, key__startswith='water-')
                     .values_list('key', flat=True))
        slots, t = [], _at(d, wake)
        while t <= bed_dt - timedelta(hours=2):
            slots.append(t)
            t += timedelta(hours=WATER_EVERY_H)
        for i, ts in enumerate(slots):
            pace = target * (i + 1) / len(slots) if target else None
            # Done once you log from this slot, or the day's total is on pace for it
            done = f'water-{i}' in ticked or bool(pace and value >= pace)
            out.append(_event(f'water-{i}', d, ts, 'Water', 'water', 'fas fa-tint',
                              action={'water': [250, 500]}, done=done, notify=True, metric=water.id, slot=i,
                              progress=f'{_fmt(value / 1000)} / {_fmt(target / 1000)} L' if target else None))

    # Walk (every planned day, or the 20-minute walk on a disrupted day)
    if activity and kind:
        items = {i.key: i for i in expand(activity, d)}
        key = 'walk20' if 'walk20' in items else 'walk'
        if key in items:
            from board.models import HabitStep
            step = HabitStep.objects.filter(habit=activity, key=key).first()
            done = bool(step and HabitStepLog.objects.filter(step=step, date=d, done=True).exists())
            skipped = not done and FitnessTick.objects.filter(user_id=user_id, date=d, key='walk-skip').exists()
            lunch = _t(times['meals'].get('lunch')) or time(13)
            steps_m = metrics.get('steps')
            prog = None
            if steps_m and key == 'walk':
                st = mx.effective_target(steps_m, user_id, d)
                prog = f'{_fmt(mx.day_value(steps_m, d))} / {_fmt(st)} steps' if st else None
            out.append(_event('walk', d, _at(d, lunch, 30), items[key].name, 'walk', 'fas fa-walking',
                              action={'done': True, 'skip': True}, done=done or skipped,
                              status='skipped' if skipped else None, step=step.id if step else None,
                              metric=steps_m.id if steps_m and key == 'walk' else None, progress=prog))
        elif kind == DayKind.REST:
            # Rest day: a walk is welcome but optional, so nothing to tick
            lunch = _t(times['meals'].get('lunch')) or time(13)
            steps_m = metrics.get('steps')
            prog = None
            if steps_m:
                st = mx.effective_target(steps_m, user_id, d)
                prog = f'{_fmt(mx.day_value(steps_m, d))} / {_fmt(st)} steps' if st else None
            out.append(_event('walk', d, _at(d, lunch, 30), 'Easy walk (optional on a rest day)', 'walk',
                              'fas fa-walking', progress=prog))

    # Weigh-in day, right after waking
    weight = metrics.get('weight')
    if weight and d.weekday() == int(times.get('weigh_in_day', 0)):
        logged = MetricEntry.objects.filter(metric=weight, date=d).exists()
        last_w = MetricEntry.objects.filter(metric=weight).order_by('-date', '-at').first()
        waist = metrics.get('waist')
        last_c = MetricEntry.objects.filter(metric=waist).order_by('-date', '-at').first() if waist else None
        bits = [f'last {_fmt(last_w.value)} kg' if last_w else None, f'waist {_fmt(last_c.value)} cm' if last_c else None]
        text = 'Weigh-in' + (f' · {", ".join(b for b in bits if b)}' if any(bits) else '')
        out.append(_event('weighin', d, _at(d, wake, 10), text, 'weighin', 'fas fa-weight',
                          action={'log': True}, done=logged, metric=weight.id, waist=waist.id if waist else None))

    # Bedtime: wake time minus 7.5 h (the Sleep tracker logs the night in the morning)
    if not sleep_at:
        bed = bed_dt if bed_dt.date() == d else _at(d, time(23, 59))
        out.append(_event('bedtime', d, bed, 'Bedtime · aim for 7–8 h of sleep', 'bedtime', 'fas fa-bed',
                          time=bed_dt.strftime('%H:%M')))
    return out


MEAL_WORDS = {'breakfast': ('breakfast',), 'lunch': ('lunch',), 'snack': ('snack',), 'dinner': ('dinner', 'supper')}


# A routine block that IS the workout: its title is made only of these words ("Exercise",
# "Gym", "Workout / Gym"). "DSA Gym" is something else and keeps its own item.
WORKOUT_WORDS = {'exercise', 'exercises', 'workout', 'workouts', 'gym'}


def _is_workout_block(title):
    words = re.findall(r'[a-z]+', (title or '').lower())
    return bool(words) and all(w in WORKOUT_WORDS for w in words)


def merge_meals_into_routine(events):
    """A routine block named after a meal ("Breakfast", "Duhr, Lunch and walk") takes over
    that meal's protein (and calorie) logging, so the day shows one item per meal, not two;
    an "Exercise" / "Gym" / "Workout" block takes over the day's workout the same way.
    The block keeps its own time, tier and done/skip; meals with no such block stay as they are."""
    blocks = [e for e in events if e.get('event_type') == 'routine']
    if not blocks:
        return events
    out = []
    for e in events:
        fit = e.get('fit') if e.get('event_type') == 'fitness' else None
        if fit and fit.get('kind') == 'meal':
            words = MEAL_WORDS.get(fit.get('meal'), ())
            named = [b for b in blocks if 'fit_meal' not in b
                     and any(re.search(rf'\b{w}', b.get('event') or '', re.I) for w in words)]
            if named:
                at = datetime.fromisoformat(e['timestamp'])
                block = min(named, key=lambda b: abs(datetime.fromisoformat(b['timestamp']) - at))
                block['fit_meal'] = {'fit': fit, 'action': e['action'], 'done': bool(e['action_response']),
                                     'date': e['id'][-10:], 'aim': e['event'].split(' · ', 1)[1] if ' · ' in e['event'] else ''}
                continue
        if fit and fit.get('kind') == 'workout':
            # The routine's Exercise / Gym / Workout block carries the day's workout
            named = [b for b in blocks if 'fit_workout' not in b and _is_workout_block(b.get('event'))]
            if named:
                at = datetime.fromisoformat(e['timestamp'])
                block = min(named, key=lambda b: abs(datetime.fromisoformat(b['timestamp']) - at))
                block['fit_workout'] = e
                continue
        out.append(e)
    return out
