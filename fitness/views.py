"""Fitness tab API: overview for a day, month calendar, exercise detail."""
import calendar
import re
from datetime import date as Date, timedelta
from pathlib import Path
from urllib.parse import quote_plus

from django.conf import settings
from django.templatetags.static import static
from rest_framework import status as http
from rest_framework.views import APIView

from board import metrics as mx
from board.day_views import auth, fail, fitness_steps_payload, hidden_ids, ok, parse_date
from board.days import logical_today
from board.models import HabitKind, HabitLog, Metric
from fitness.models import DayKind, Exercise, FitnessProfile, FitnessTick, SessionStatus, WorkoutSession
from fitness.program import (
    active_program, expand, fitness_habits, program_day, program_end, refresh_user, session_exercises,
    shift_offset, shift_plan, week_of,
)


def asset_url(rel):
    """URL for a library asset: the imported copy (media) first, then the repo seed (static).
    None when neither exists."""
    if not rel:
        return None
    from fitness.library import asset_root, static_asset_root
    path = asset_root() / rel
    if path.exists():
        # mtime as a cache buster: re-imports overwrite files under the same name
        return f'{settings.MEDIA_URL}fitness/{rel}?v={int(path.stat().st_mtime)}'
    if (static_asset_root() / rel).exists():
        return static(f'fitness/{rel}')
    return None


def exercise_json(ex, full=False):
    anim = ex.animation or {}
    data = {
        'id': ex.id, 'name': ex.name, 'pattern': ex.pattern, 'measure': ex.measure,
        'default_reps': ex.default_reps, 'default_seconds': ex.default_seconds,
        'unilateral': ex.unilateral, 'level': ex.level, 'intensity': ex.intensity,
        'primary_muscles': ex.primary_muscles, 'secondary_muscles': ex.secondary_muscles,
        'still': asset_url(anim.get('still')), 'retired': ex.retired,
    }
    if full:
        data.update({
            'aliases': ex.aliases, 'equipment': ex.equipment, 'settings': ex.settings,
            'sec_per_rep': ex.sec_per_rep, 'met': ex.met, 'contraindications': ex.contraindications,
            'regression': ex.regression_id, 'progression': ex.progression_id,
            'steps': ex.steps, 'avoid': ex.avoid, 'breathing': ex.breathing,
            'video_url': f'https://www.youtube.com/results?search_query={quote_plus(ex.video_query)}' if ex.video_query else None,
            'animation': {**anim, 'clip_url': asset_url(anim.get('clip')),
                          'side': anim.get('side') or ('right' if ex.unilateral else 'both')},
            'mannequin_url': asset_url('mannequin.glb'),
        })
    return data


def day_summary(habit, d):
    """{kind, name} for an Activity habit on a date (no writes)."""
    program = active_program(habit)
    if not program:
        return {'kind': None, 'name': ''}
    _, day = program_day(program, d)
    if day is None:
        return {'kind': None, 'name': ''}
    return {'kind': day.kind, 'name': day.name or day.get_kind_display()}


# ── What happened on a day: done / partial / missed ... ──────────

_RANK = {SessionStatus.COMPLETED: 0, SessionStatus.PARTIAL: 1, SessionStatus.SKIPPED: 2}


def sessions_by_date(user_id, first, last):
    """The day's most telling session (completed > partial > skipped) for each date in range."""
    best = {}
    for s in WorkoutSession.objects.filter(user_id=user_id, date__gte=first, date__lte=last,
                                           status__in=list(_RANK)).order_by('-started_at'):
        if s.date not in best or _RANK[s.status] < _RANK[best[s.date].status]:
            best[s.date] = s
    return best


def day_status(kind, d, today, done, session):
    """done / partial / skipped / missed (a past workout day with nothing) / today / planned / rest / walk / none."""
    if done or (session and session.status == SessionStatus.COMPLETED):
        return 'done'
    if session:
        return 'partial' if session.status == SessionStatus.PARTIAL else 'skipped'
    if kind == DayKind.SESSION:
        return 'missed' if d < today else 'today' if d == today else 'planned'
    return kind or 'none'


def session_brief(s):
    sm = s.summary or {}
    return {'id': s.id, 'date': s.date.isoformat(), 'name': s.name, 'status': s.status, 'source': s.source,
            'xp': s.xp, 'est_kcal': s.est_kcal, 'duration_seconds': sm.get('duration_seconds', 0),
            'sets_done': sm.get('sets_done', 0), 'sets_planned': sm.get('sets_planned', 0),
            'total_reps': sm.get('total_reps', 0)}


def session_detail(s):
    """A brief plus what was done per exercise, in order."""
    out, rows = session_brief(s), {}
    for st in s.sets.select_related('exercise').order_by('logged_at', 'id'):
        if st.skipped:
            continue
        if st.reps_done is not None:
            done = f'{st.reps_done} reps'
        elif st.seconds_done:
            done = f'{st.seconds_done}s'
        else:
            done = 'done'
        if st.load:
            done += f' · {st.load}'
        rows.setdefault(st.exercise_id, {'name': st.exercise.name, 'sets': []})['sets'].append(done)
    out['exercises'] = list(rows.values())
    out['prs'] = (s.summary or {}).get('prs', [])
    return out


def session_payload(habit, d):
    program = active_program(habit)
    if not program:
        return None
    phase, day = program_day(program, d)
    if not day or day.kind != DayKind.SESSION:
        return None
    exs = session_exercises(day)
    lib = Exercise.objects.in_bulk([e for e, _, _ in exs] + [
        i.get('exercise') for b in day.blocks for i in b.get('items', []) if i.get('exercise')])
    blocks = []
    for b in day.blocks:
        items = []
        for it in b.get('items', []):
            ex = lib.get(it.get('exercise'))
            items.append({**it, 'name': ex.name if ex else it.get('exercise'),
                          'still': asset_url((ex.animation or {}).get('still')) if ex else None,
                          'dose': ex.dose_label(b.get('rounds', 1), it.get('reps'), it.get('seconds')) if ex else ''})
        blocks.append({**b, 'items': items})
    return {'name': day.name, 'phase': phase.name if phase else None, 'blocks': blocks, 'exercise_count': len(exs)}


def tracker_json(m, d):
    target = mx.effective_target(m, m.user_id, d)
    return {'id': m.id, 'key': m.fitness_key, 'name': m.name, 'unit': m.unit, 'kind': m.kind,
            'today': float(mx.day_value(m, d)), 'target': float(target) if target is not None else None,
            'quick_steps': [float(x) for x in m.quick_steps], 'is_private': m.is_private}


class OverviewView(APIView):
    @auth
    def get(self, request, user_id):
        today = logical_today(user_id)
        d = parse_date(request.GET.get('date')) or today
        hidden_habits, hidden_metrics = hidden_ids(request, user_id)
        from fitness import levels
        if d == today:
            levels.roll_over(user_id)       # the scheduled task may not have run yet today
        profile = FitnessProfile.objects.filter(user_id=user_id).first()
        out = {'date': d.isoformat(), 'today': today.isoformat(), 'onboarded': bool(profile),
               'profile': {'targets': profile.targets, 'why': profile.why, 'explanation': profile.explanation,
                           'track_calories': profile.track_calories, 'times': profile.times,
                           'answered': bool(profile.answers)} if profile else None,
               'program': None, 'activity': None, 'health': None, 'trackers': [], 'preview': []}
        for habit in fitness_habits(user_id):
            if habit.id in hidden_habits:
                continue
            block = {'habit_id': habit.id, 'name': habit.habit, 'streak': habit.current_streak,
                     **fitness_steps_payload(habit, d)}
            if habit.kind == HabitKind.ACTIVITY:
                block['day'] = day_summary(habit, d)
                block['session'] = session_payload(habit, d)
                if block['session']:
                    from fitness.workouts import expire_stale, program_steps
                    expire_stale(user_id)
                    program = active_program(habit)
                    _, day = program_day(program, d)
                    block['session']['minutes'] = max(1, round(sum(x['est_seconds'] for x in program_steps(program, day)) / 60))
                    last = WorkoutSession.objects.filter(user_id=user_id, date=d).exclude(
                        status=SessionStatus.ABANDONED).order_by('-started_at').first()
                    block['workout'] = session_brief(last) if last else None
                out['activity'] = block
                program = active_program(habit)
                if program:
                    phase, _ = program_day(program, d)
                    end = program_end(program)
                    out['program'] = {'id': program.id, 'name': program.name,
                                      'start_date': program.start_date.isoformat(),
                                      'end_date': end.isoformat() if end else None,
                                      'week': week_of(program, d), 'phase': phase.name if phase else None,
                                      'shift': shift_offset(program, d)}
                out['preview'] = [{'date': (today + timedelta(days=i)).isoformat(),
                                   **day_summary(habit, today + timedelta(days=i))} for i in range(1, 7)]
                # The last 7 days, today included: what was done and what was missed
                start = today - timedelta(days=6)
                done = set(HabitLog.objects.filter(habit=habit, date__gte=start, date__lte=today, is_done=True)
                           .values_list('date', flat=True))
                sessions = sessions_by_date(user_id, start, today)
                week = []
                for i in range(7):
                    day = start + timedelta(days=i)
                    summary = day_summary(habit, day)
                    week.append({'date': day.isoformat(), **summary,
                                 'status': day_status(summary['kind'], day, today, day in done, sessions.get(day))})
                out['week'] = week
                out['recent'] = [session_brief(s) for s in WorkoutSession.objects.filter(
                    user_id=user_id, status__in=[SessionStatus.COMPLETED, SessionStatus.PARTIAL]).order_by('-date', '-started_at')[:8]]
            else:
                out['health'] = block
        out['trackers'] = [tracker_json(m, d) for m in
                           Metric.objects.filter(user_id=user_id, domain='fitness').exclude(id__in=hidden_metrics)]
        out['level'] = levels.status(user_id)
        return ok(out)


class ProgressionView(APIView):
    """Take a "Ready for <harder move>" suggestion: swap it into the plan; its family may level up."""

    @auth
    def post(self, request, user_id):
        from fitness import levels
        try:
            out = levels.accept_progression(user_id, request.data.get('exercise'), request.data.get('to_exercise'))
        except ValueError as e:
            return fail(str(e))
        return ok({**out, 'level': levels.status(user_id)})


class CalendarView(APIView):
    """Month calendar of the Activity program: {date, kind, name, done} per day."""

    @auth
    def get(self, request, user_id):
        month = request.GET.get('month') or logical_today(user_id).strftime('%Y-%m')
        try:
            y, m = (int(x) for x in month.split('-'))
            first = Date(y, m, 1)
        except ValueError:
            return fail('month must be YYYY-MM')
        habit = fitness_habits(user_id).filter(kind=HabitKind.ACTIVITY).first()
        if not habit:
            return ok({'month': month, 'days': []})
        last = Date(y, m, calendar.monthrange(y, m)[1])
        done = set(HabitLog.objects.filter(habit=habit, date__gte=first, date__lte=last, is_done=True)
                   .values_list('date', flat=True))
        sessions = sessions_by_date(user_id, first, last)
        today = logical_today(user_id)
        days = []
        d = first
        while d <= last:
            summary = day_summary(habit, d)
            s = sessions.get(d)
            days.append({'date': d.isoformat(), **summary, 'done': d in done,
                         'status': day_status(summary['kind'], d, today, d in done, s),
                         'xp': s.xp if s else 0})
            d += timedelta(days=1)
        return ok({'month': month, 'days': days})


class DayView(APIView):
    """One day's session and subtasks (calendar tap); future dates are a preview."""

    @auth
    def get(self, request, user_id, date):
        d = parse_date(date)
        if not d:
            return fail('Invalid date')
        habit = fitness_habits(user_id).filter(kind=HabitKind.ACTIVITY).first()
        if not habit:
            return fail('No fitness plan yet', http.HTTP_404_NOT_FOUND)
        from fitness.workouts import MANUAL_DAYS_BACK
        today = logical_today(user_id)
        summary = day_summary(habit, d)
        done = HabitLog.objects.filter(habit=habit, date=d, is_done=True).exists()
        best = sessions_by_date(user_id, d, d).get(d)
        workouts = [session_detail(s) for s in WorkoutSession.objects.filter(
            user_id=user_id, date=d, status__in=[SessionStatus.COMPLETED, SessionStatus.PARTIAL]).order_by('started_at')]
        status = day_status(summary['kind'], d, today, done, best)
        return ok({'date': d.isoformat(), 'day': summary, 'session': session_payload(habit, d),
                   'status': status, 'workouts': workouts,
                   'can_log': summary['kind'] == DayKind.SESSION and status != 'done'
                   and today - timedelta(days=MANUAL_DAYS_BACK) <= d <= today,
                   'steps': [{'key': i.key, 'name': i.name, 'target': i.target} for i in expand(habit, d)]})


class ExerciseView(APIView):
    @auth
    def get(self, request, user_id, pk):
        ex = Exercise.objects.filter(pk=pk).first()
        if not ex:
            return fail('Exercise not found', http.HTTP_404_NOT_FOUND)
        return ok(exercise_json(ex, full=True))


class ExerciseListView(APIView):
    @auth
    def get(self, request, user_id):
        qs = Exercise.objects.filter(retired=False)
        if request.GET.get('pattern'):
            qs = qs.filter(pattern=request.GET['pattern'])
        return ok([exercise_json(e) for e in qs])


class TickView(APIView):
    """Tick a timeline-only fitness item (the pre-workout snack, or a meal / water slot you logged from)."""

    @auth
    def post(self, request, user_id):
        key = request.data.get('key')
        if key not in ('snack', 'walk-skip', 'meal-breakfast', 'meal-lunch', 'meal-snack', 'meal-dinner') \
                and not re.fullmatch(r'water-\d{1,2}', str(key)):
            return fail('Unknown item')
        d = parse_date(request.data.get('date')) or logical_today(user_id)
        if request.data.get('done', True):
            FitnessTick.objects.get_or_create(user_id=user_id, date=d, key=key)
        else:
            FitnessTick.objects.filter(user_id=user_id, date=d, key=key).delete()
        return ok(message='Saved')


class OnboardingView(APIView):
    """GET: the latest answers (Edit my answers). POST: preview, or install with confirm=true."""

    @auth
    def get(self, request, user_id):
        from fitness.onboarding import latest_answers
        return ok({'answers': latest_answers(user_id)})

    @auth
    def post(self, request, user_id):
        from fitness import onboarding
        from fitness.rules import AnswerError
        data = dict(request.data)
        confirm = bool(data.pop('confirm', False))
        try:
            out = onboarding.confirm(user_id, data) if confirm else onboarding.plan(data, user_id)[-1]
        except AnswerError as e:
            return fail(str(e))
        return ok(out)


class StickersView(APIView):
    """GET: the six poster stickers with their unlock state (rules re-checked on read)."""

    @auth
    def get(self, request, user_id):
        from fitness.stickers import listing
        return ok(listing(user_id))


class PlanShiftView(APIView):
    """Move the weekly pattern one day forward or back (rest on Monday -> Mon rest, Tue push ...).
    Takes effect today (back: tomorrow once today has a workout logged); earlier days never change."""

    @auth
    def post(self, request, user_id):
        direction = request.data.get('direction')
        if direction not in ('forward', 'back'):
            return fail('direction must be forward or back')
        habit = fitness_habits(user_id).filter(kind=HabitKind.ACTIVITY).first()
        program = active_program(habit) if habit else None
        if not program:
            return fail('No active plan')
        today = logical_today(user_id)
        start = max(today, program.start_date)
        if WorkoutSession.objects.filter(user_id=user_id, date=start, status__in=list(_RANK)).exists():
            if direction == 'forward':      # tomorrow would repeat what was just done
                return fail("Today's workout is already logged, so there is nothing to push back")
            start += timedelta(days=1)
        shift_plan(program, 1 if direction == 'forward' else -1, start)
        refresh_user(user_id, today)
        return ok({'from': start.isoformat(), 'shift': shift_offset(program, today)})
