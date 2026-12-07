"""Poster stickers (unlock rules) and PR achievements."""
import json
from datetime import date, datetime, time, timedelta

from django.utils import timezone

from board.models import Achievement, UserAchievement
from fitness.models import SessionStatus, SetLog, StickerUnlock, WorkoutSession
from fitness.stickers import evaluate
from focus.models import FocusSession, FocusStatus

from .base import START, WED, FitnessBase, aware


def post(client, url, body=None):
    return client.post(url, json.dumps(body or {}), content_type='application/json')


class StickerTest(FitnessBase):
    def setUp(self):
        super().setUp()
        self.install_plan()

    def keys(self):
        return set(StickerUnlock.objects.filter(user=self.user).values_list('key', flat=True))

    def test_listing_shows_all_six_locked(self):
        d = self.client.get('/board/api/fitness/stickers/').json()['data']
        self.assertEqual([s['key'] for s in d], ['first_rep', 'week_one', 'band_upgrade', 'deep_work', 'early_bird',
                                                 'phase_cleared'])
        self.assertFalse(any(s['unlocked'] for s in d))

    def test_first_rep_from_finish_response(self):
        r = post(self.client, '/board/api/fitness/workouts/log/', {'as_planned': True, 'start_time': '18:00',
                                                                   'duration_min': 30})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertIn('first_rep', r.json()['data']['summary']['stickers_new'])
        self.assertIn('first_rep', self.keys())
        again = evaluate(self.user.id)
        self.assertNotIn('first_rep', again)         # unlocks once

    def test_early_bird(self):
        post(self.client, '/board/api/fitness/workouts/log/', {'as_planned': True, 'start_time': '06:00',
                                                               'duration_min': 30})
        self.assertIn('early_bird', self.keys())

    def test_deep_work_from_focus(self):
        FocusSession.objects.create(user=self.user, date=WED, started_at=aware(WED, 9), ended_at=aware(WED, 11),
                                    completed_cycles=4, focus_minutes=100, status=FocusStatus.COMPLETED)
        evaluate(self.user.id)
        self.assertIn('deep_work', self.keys())

    def test_band_upgrade_when_heavier_load_used_later(self):
        s1 = WorkoutSession.objects.create(user=self.user, date=WED, started_at=aware(WED, 7), status=SessionStatus.COMPLETED,
                                           summary={'suggestions': {'band_squat': {'type': 'up', 'exercise': 'band_squat',
                                                                                    'load': 'green band'}}})
        evaluate(self.user.id)
        self.assertNotIn('band_upgrade', self.keys())
        s2 = WorkoutSession.objects.create(user=self.user, date=WED + timedelta(days=2), started_at=aware(WED + timedelta(days=2), 7),
                                           status=SessionStatus.COMPLETED)
        SetLog.objects.create(session=s2, exercise_id='band_squat', set_index=1, reps_done=10, load='green band')
        evaluate(self.user.id)
        self.assertIn('band_upgrade', self.keys())

    def test_phase_cleared_after_first_phase_ends(self):
        from fitness.models import DayKind
        first = self.program.phases.first()
        end = START - timedelta(days=START.weekday()) + timedelta(days=7 * first.week_to - 1)
        session_days = {d.weekday for d in first.days.all() if d.kind == DayKind.SESSION}
        d = START
        while d <= end:
            if d.weekday() in session_days:
                WorkoutSession.objects.create(user=self.user, program=self.program, date=d, started_at=aware(d, 18),
                                              status=SessionStatus.COMPLETED)
            d += timedelta(days=1)
        self.set_today(end)
        evaluate(self.user.id)
        self.assertNotIn('phase_cleared', self.keys())          # the phase has not ended yet
        self.set_today(end + timedelta(days=1))
        evaluate(self.user.id)
        self.assertIn('phase_cleared', self.keys())

    def test_focus_finish_returns_new_stickers(self):
        d = post(self.client, '/board/api/focus/sessions/', {'cycles': 1}).json()['data']
        out = post(self.client, f'/board/api/focus/sessions/{d["session"]["id"]}/finish/').json()['data']
        self.assertIn('stickers_new', out)


class PRAchievementTest(FitnessBase):
    def setUp(self):
        super().setUp()
        self.install_plan()
        Achievement.objects.get_or_create(key='first_pr', defaults=dict(name='Personal Best', description='x',
                                                                        icon='fas fa-trophy', category='fitness'))

    def test_pr_becomes_achievement(self):
        from board.gamification import check_and_award_achievements
        WorkoutSession.objects.create(user=self.user, date=WED, started_at=aware(WED), status=SessionStatus.COMPLETED,
                                      summary={'prs': ['Band Squat: first time at red band']})
        check_and_award_achievements(self.user.id)
        self.assertTrue(UserAchievement.objects.filter(user=self.user, achievement__key='first_pr').exists())
