import json
from datetime import date, timedelta

from django.test import SimpleTestCase

from fitness import levels
from fitness.builder import Ctx, build
from fitness.models import DayKind, Exercise, FitnessProfile, Program, SessionStatus, WorkoutSession
from fitness.program import program_day, program_end
from fitness.templates_data import launch_templates
from fitness.tests.base import FitnessBase, aware
from fitness.tests.test_rules import AJWAD, LIB, ex

BEGINNER = {**AJWAD, 'experience': 'none'}


class LevelApiTest(FitnessBase):
    today = date(2026, 12, 2)

    def onboard(self, **kw):
        r = self.client.post('/board/api/fitness/onboarding/', json.dumps({**BEGINNER, **kw, 'confirm': True}),
                             content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content)
        return Program.objects.get(user=self.user)

    def overview(self):
        r = self.client.get('/board/api/fitness/overview/')
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()['data']

    def complete(self, program, share):
        """Mark the first `share` of the block's session days as completed workouts."""
        days, d = [], program.start_date
        while d <= program_end(program):
            _, day = program_day(program, d)
            if day and day.kind == DayKind.SESSION:
                days.append(d)
            d += timedelta(days=1)
        for d in days[:round(len(days) * share)]:
            WorkoutSession.objects.create(user=self.user, date=d, started_at=aware(d), ended_at=aware(d, 11),
                                          status=SessionStatus.COMPLETED)
        return len(days)

    def test_new_beginner_sees_level_1_and_the_road_to_2(self):
        self.onboard()
        L = self.overview()['level']
        self.assertEqual((L['level'], L['name']), (1, 'Beginner'))
        self.assertGreater(L['block']['planned'], 0)
        self.assertEqual(L['block']['left'], L['block']['needed'])

    def test_finished_block_levels_up_and_builds_the_next_one(self):
        program = self.onboard()
        self.complete(program, 0.8)
        after = program_end(program) + timedelta(days=1)
        self.set_today(after)
        self.client.force_login(self.user)          # the login cookie predates the jump in time
        L = self.overview()['level']
        self.assertEqual(L['level'], 2)
        self.assertIn('Finished a block', L['last_change']['why'])
        new = Program.objects.get(user=self.user)
        self.assertEqual(new.start_date, after)
        self.assertEqual(FitnessProfile.objects.get(user=self.user).level, 2)
        self.assertIsNone(levels.roll_over(self.user.id))        # idempotent while the new block runs

    def test_missed_block_repeats_the_level(self):
        program = self.onboard()
        self.complete(program, 0.5)
        self.set_today(program_end(program) + timedelta(days=1))
        self.client.force_login(self.user)
        L = self.overview()['level']
        self.assertEqual(L['level'], 1)
        self.assertIn('Repeating level 1', L['last_change']['why'])

    def test_reonboarding_keeps_the_earned_level(self):
        self.onboard()
        FitnessProfile.objects.filter(user=self.user).update(level=2)
        self.onboard(days_per_week=4)
        self.assertEqual(self.overview()['level']['level'], 2)

    def test_taking_a_harder_move_levels_up_its_family(self):
        self.onboard()
        neg = Exercise.objects.create(id='negative_pull_up', name='Negative pull-up', pattern='vertical_pull',
                                      primary_muscles=['lats'], equipment=['pullup_bar'], settings=['home'], level=2)
        Exercise.objects.filter(id='band_lat_pulldown').update(progression=neg)
        r = self.client.post('/board/api/fitness/progression/', json.dumps(
            {'exercise': 'band_lat_pulldown', 'to_exercise': 'negative_pull_up'}), content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content)
        d = r.json()['data']
        self.assertTrue(d['level_up'])
        self.assertEqual(d['level']['families'][0]['family'], 'pull')
        self.assertEqual(Program.objects.get(user=self.user).overrides['band_lat_pulldown'], 'negative_pull_up')
        self.assertEqual(FitnessProfile.objects.get(user=self.user).pattern_levels, {'pull': 2})
        bad = self.client.post('/board/api/fitness/progression/', json.dumps(
            {'exercise': 'band_row', 'to_exercise': 'negative_pull_up'}), content_type='application/json')
        self.assertEqual(bad.status_code, 400)


class FamilyLevelBuildTest(SimpleTestCase):
    def test_family_ahead_gets_harder_moves_others_stay(self):
        lib = {**LIB, 'band_lat_pulldown': ex('band_lat_pulldown', 'vertical_pull', ['lats'], 'heavy', ('band_tube', 'door_anchor')),
               'negative_pull_up': ex('negative_pull_up', 'vertical_pull', ['lats'], 'heavy', ('pullup_bar',), level=2),
               'jump_squat_l': ex('jump_squat_l', 'squat', ['quads'], 'heavy', level=2)}
        tpl = dict(launch_templates())['ppl-home-bands']
        from types import SimpleNamespace
        tpl = SimpleNamespace(slug='ppl-home-bands', **tpl)
        kw = dict(equipment=['band_tube', 'door_anchor', 'mat', 'pullup_bar'], experience='none', goal='lean_muscle', minutes=45)
        base, _ = build(tpl, Ctx(**kw), lib)
        ahead, _ = build(tpl, Ctx(**kw, pattern_levels={'pull': 2}), lib)
        ids = lambda ph, wd: {i['exercise'] for b in ph[0]['days'][wd]['blocks'] for i in b['items']}
        self.assertNotIn('negative_pull_up', ids(base, '1'))
        self.assertIn('negative_pull_up', ids(ahead, '1'))          # pull day
        self.assertNotIn('jump_squat_l', ids(ahead, '2'))           # legs stay at level 1
