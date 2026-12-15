"""Shift the plan a day forward or back: rest on Monday pushes every later day one weekday on."""
from datetime import date

from fitness.models import DayKind
from fitness.program import program_day

from .base import FitnessBase

MON = date(2026, 12, 7)     # week 2: Mon full body, Tue walk, Wed full body, ... Sun rest


def kind(program, d):
    _, day = program_day(program, d)
    return day.kind if day else None


class ShiftTest(FitnessBase):
    today = MON

    def setUp(self):
        super().setUp()
        self.install_plan()
        self.program.refresh_from_db()

    def shift(self, direction):
        r = self.client.post('/board/api/fitness/plan/shift/', {'direction': direction}, content_type='application/json')
        self.program.refresh_from_db()
        return r

    def test_forward_makes_today_rest_and_moves_the_week(self):
        self.assertEqual(kind(self.program, MON), DayKind.SESSION)
        self.assertEqual(self.shift('forward').status_code, 200)
        self.assertEqual(kind(self.program, MON), DayKind.REST)                       # Sunday's template
        self.assertEqual(kind(self.program, date(2026, 12, 8)), DayKind.SESSION)      # Monday's, a day later
        self.assertEqual(kind(self.program, date(2026, 12, 9)), DayKind.WALK)         # Tuesday's

    def test_past_days_do_not_change(self):
        before = kind(self.program, date(2026, 12, 3))
        self.shift('forward')
        self.assertEqual(kind(self.program, date(2026, 12, 3)), before)

    def test_back_after_forward_restores_the_plan(self):
        self.shift('forward')
        self.shift('back')
        self.assertEqual(self.program.day_shifts, [])
        self.assertEqual(kind(self.program, MON), DayKind.SESSION)

    def test_back_pulls_the_next_day_in(self):
        self.shift('back')
        self.assertEqual(kind(self.program, MON), DayKind.WALK)       # Tuesday's template today

    def test_today_already_trained(self):
        from fitness.models import SessionStatus, WorkoutSession
        WorkoutSession.objects.create(user=self.user, program=self.program, date=MON, name='Full body',
                                      status=SessionStatus.COMPLETED, started_at=self.today_dt())
        self.assertEqual(self.shift('forward').status_code, 400)       # would repeat the workout
        r = self.shift('back')                                        # starts tomorrow
        self.assertEqual(r.json()['data']['from'], '2026-12-08')
        self.assertEqual(kind(self.program, MON), DayKind.SESSION)
        self.assertEqual(kind(self.program, date(2026, 12, 8)), DayKind.SESSION)   # Wednesday's, a day early

    def test_today_steps_follow_the_shift(self):
        from fitness.program import expand
        self.shift('forward')
        self.assertEqual([i.key for i in expand(self.activity, MON)], ['rest'])

    def test_bad_direction_and_no_plan(self):
        self.assertEqual(self.shift('sideways').status_code, 400)

    def today_dt(self):
        from .base import aware
        return aware(MON)
