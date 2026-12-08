"""Strava: connect + mapping, inbound webhook auto-log, deletes and updates, deauth, outbound upload, capacity."""
import json
from datetime import date, timedelta
from unittest import mock

from django.test import override_settings
from django.utils import timezone

from board.models import Habit, HabitLog, HabitStep, HabitStepLog
from fitness.models import SessionStatus, WorkoutSession
from fitness.tests.base import WED, FitnessBase
from integrations import strava
from integrations.crypto import decrypt
from integrations.models import StravaActivity, StravaConnection, StravaTypeMap

THU = date(2026, 12, 3)     # walk day in the seeded plan
STRAVA = dict(STRAVA_CLIENT_ID='123', STRAVA_CLIENT_SECRET='secret', STRAVA_VERIFY_TOKEN='verify',
              STRAVA_SUBSCRIPTION_ID='', STRAVA_ATHLETE_CAP=1)


def token_payload(athlete_id=999, expires_in=6 * 3600):
    return {'access_token': 'acc', 'refresh_token': 'ref',
            'expires_at': int((timezone.now() + timedelta(seconds=expires_in)).timestamp()),
            'athlete': {'id': athlete_id, 'firstname': 'Ajwad', 'lastname': 'J'}}


def activity(aid, sport='Walk', start='2026-12-03T07:10:00Z', description=''):
    return {'id': aid, 'sport_type': sport, 'start_date_local': start, 'elapsed_time': 1800,
            'distance': 4200.0, 'average_heartrate': 120, 'calories': 300, 'description': description}


def state_of(url):
    from urllib.parse import parse_qs, urlparse
    return parse_qs(urlparse(url).query)['state'][0]


def run_inline(task, *args, countdown=0):
    return task.run(*args)


@override_settings(**STRAVA)
class StravaBase(FitnessBase):
    def setUp(self):
        super().setUp()
        self.install_plan()
        p = mock.patch('integrations.tasks.enqueue', side_effect=run_inline)
        p.start()
        self.addCleanup(p.stop)

    def connect(self, athlete_id=999, scope='read,activity:read_all,activity:write'):
        with mock.patch.object(strava, '_post_token', return_value=token_payload(athlete_id)):
            state = state_of(strava.authorize_url(self.user.id))
            return self.client.get('/integrations/strava/callback/', {'code': 'c', 'scope': scope, 'state': state})

    def event(self, aid, aspect='create', data=None, object_type='activity', updates=None):
        body = {'object_type': object_type, 'object_id': aid, 'aspect_type': aspect, 'owner_id': 999,
                'subscription_id': 1, 'updates': updates or {}}
        with mock.patch.object(strava, '_get_activity', return_value=data):
            return self.client.post('/integrations/strava/webhook', json.dumps(body), content_type='application/json')


class ConnectTest(StravaBase):
    def test_connect_stores_encrypted_tokens_and_default_maps(self):
        r = self.connect()
        self.assertRedirects(r, '/board/?pane=settings&strava=connected', fetch_redirect_response=False)
        conn = StravaConnection.objects.get(user=self.user)
        self.assertEqual(conn.athlete_id, 999)
        self.assertNotIn('acc', conn.access_token_enc)
        self.assertEqual(decrypt(conn.access_token_enc), 'acc')
        maps = {m.sport_type: (m.habit_id, m.subtask_key) for m in StravaTypeMap.objects.filter(user=self.user)}
        self.assertEqual(maps['WeightTraining'], (self.activity.id, 'finish'))
        self.assertEqual(maps['Walk'], (self.activity.id, 'walk'))
        self.assertNotIn('Run', maps)

    def test_run_habit_gets_mapped(self):
        Habit.objects.create(user=self.user, habit='Morning run', identity='runner', frequency=[0, 1, 2, 3, 4, 5, 6])
        self.connect()
        self.assertTrue(StravaTypeMap.objects.filter(user=self.user, sport_type='Run', subtask_key='').exists())

    def test_bad_state_and_missing_scope(self):
        r = self.client.get('/integrations/strava/callback/', {'code': 'c', 'scope': 'read', 'state': 'forged'})
        self.assertIn('strava=error', r['Location'])
        state = state_of(strava.authorize_url(self.user.id))
        r = self.client.get('/integrations/strava/callback/', {'code': 'c', 'scope': 'read', 'state': state})
        self.assertIn('strava=scope', r['Location'])
        self.assertFalse(StravaConnection.objects.exists())

    def test_asks_for_private_activities(self):
        from urllib.parse import parse_qs, urlparse
        scope = parse_qs(urlparse(strava.authorize_url(self.user.id)).query)['scope'][0]
        self.assertEqual(scope.split(','), ['read', 'activity:read_all', 'activity:write'])
        self.connect()
        self.assertTrue(self.client.get('/board/api/integrations/strava/').json()['data']['can_read_private'])

    def test_public_only_grant_still_connects_but_flags_it(self):
        self.connect(scope='read,activity:read,activity:write')
        d = self.client.get('/board/api/integrations/strava/').json()['data']
        self.assertTrue(d['connected'])
        self.assertFalse(d['can_read_private'])

    def test_read_all_alone_is_enough_to_connect(self):
        r = self.connect(scope='read,activity:read_all')
        self.assertIn('strava=connected', r['Location'])
        self.assertFalse(self.client.get('/board/api/integrations/strava/').json()['data']['can_upload'])

    def test_capacity_cap_shows_limited_beta(self):
        from django.contrib.auth.models import User
        other = User.objects.create_user('other', 'o@example.com', 'pw')
        StravaConnection.objects.create(user=other, athlete_id=1, access_token_enc='x', refresh_token_enc='y',
                                        expires_at=timezone.now())
        r = self.client.get('/board/api/integrations/strava/auth/')
        self.assertEqual(r.status_code, 400)
        self.assertTrue(r.json()['limited'])
        self.assertTrue(self.client.get('/board/api/integrations/strava/').json()['data']['limited'])
        self.assertIn('strava=limited', self.connect()['Location'])

    def test_token_refreshed_before_expiry(self):
        self.connect()
        conn = StravaConnection.objects.get(user=self.user)
        conn.expires_at = timezone.now() + timedelta(minutes=2)
        conn.save()
        fresh = dict(token_payload(), access_token='acc2', refresh_token='ref2')
        with mock.patch.object(strava, '_post_token', return_value=fresh) as post:
            self.assertEqual(strava.access_token(conn), 'acc2')
            self.assertEqual(post.call_args[0][0]['grant_type'], 'refresh_token')
        conn.refresh_from_db()
        self.assertEqual(conn.refresh_token, 'ref2')

    def test_status_and_mapping_screen(self):
        self.connect()
        d = self.client.get('/board/api/integrations/strava/').json()['data']
        self.assertTrue(d['connected'])
        self.assertIn('Walk', d['sport_types'])
        self.assertIn(f'step:{self.activity.id}:finish', [o['value'] for o in d['options']])
        h = Habit.objects.create(user=self.user, habit='Yoga', identity='calm', frequency=[0, 1, 2, 3, 4, 5, 6])
        r = self.client.put('/board/api/integrations/strava/', json.dumps({'maps': {'Yoga': f'habit:{h.id}', 'Walk': ''}}),
                            content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(set(StravaTypeMap.objects.filter(user=self.user).values_list('sport_type', flat=True)), {'Yoga'})
        bad = self.client.put('/board/api/integrations/strava/', json.dumps({'maps': {'Yoga': f'step:{h.id}:finish'}}),
                              content_type='application/json')
        self.assertEqual(bad.status_code, 400)


class InboundTest(StravaBase):
    def setUp(self):
        super().setUp()
        self.connect()
        self.set_today(THU)

    def walk_log(self, d=THU):
        step = HabitStep.objects.filter(habit=self.activity, key='walk').first()
        return HabitStepLog.objects.filter(step=step, date=d).first() if step else None

    def test_webhook_validation_handshake(self):
        r = self.client.get('/integrations/strava/webhook', {'hub.mode': 'subscribe', 'hub.challenge': 'abc',
                                                             'hub.verify_token': 'verify'})
        self.assertEqual(r.json(), {'hub.challenge': 'abc'})
        r = self.client.get('/integrations/strava/webhook', {'hub.mode': 'subscribe', 'hub.challenge': 'abc',
                                                             'hub.verify_token': 'nope'})
        self.assertEqual(r.status_code, 403)

    def test_walk_ticks_walk_subtask_and_completes_walk_day(self):
        r = self.event(1, data=activity(1))
        self.assertEqual(r.status_code, 200)
        log = self.walk_log()
        self.assertTrue(log.done)
        self.assertEqual(log.source, 'strava')
        self.assertTrue(HabitLog.objects.get(habit=self.activity, date=THU).is_done)
        row = StravaActivity.objects.get(activity_id=1)
        self.assertEqual((row.sport_type, row.elapsed_time, row.result), ('Walk', 1800, 'ticked'))
        # Nothing beyond type, start and duration is kept
        self.assertFalse(any(hasattr(row, f) for f in ('distance', 'average_heartrate', 'calories')))

    def test_idempotent_on_repeat_event(self):
        self.event(1, data=activity(1))
        self.event(1, data=activity(1))
        self.assertEqual(StravaActivity.objects.count(), 1)
        self.assertTrue(self.walk_log().done)

    def test_delete_removes_the_log_it_created(self):
        self.event(1, data=activity(1))
        self.event(1, aspect='delete')
        self.assertFalse(self.walk_log().done)
        self.assertFalse(HabitLog.objects.get(habit=self.activity, date=THU).is_done)
        self.assertFalse(StravaActivity.objects.exists())

    def test_delete_keeps_a_manual_tick(self):
        step = HabitStep.objects.get(habit=self.activity, key='walk') if HabitStep.objects.filter(
            habit=self.activity, key='walk').exists() else None
        if step is None:
            self.steps(self.activity)
            step = HabitStep.objects.get(habit=self.activity, key='walk')
        self.tick(step.id)
        self.event(1, data=activity(1))
        self.assertEqual(StravaActivity.objects.get(activity_id=1).result, 'already_done')
        self.event(1, aspect='delete')
        self.assertTrue(self.walk_log().done)

    def test_second_activity_takes_over_after_delete(self):
        self.event(1, data=activity(1))
        self.event(2, data=activity(2, start='2026-12-03T18:00:00Z'))
        self.event(1, aspect='delete')
        self.assertTrue(self.walk_log().done)
        self.assertEqual(StravaActivity.objects.get(activity_id=2).result, 'ticked')

    def test_update_reruns_mapping_when_type_changes(self):
        self.event(1, data=activity(1))
        self.event(1, aspect='update', data=activity(1, sport='Ride'))
        self.assertFalse(self.walk_log().done)
        self.assertEqual(StravaActivity.objects.get(activity_id=1).result, 'unmapped')

    def test_weight_training_finishes_the_session_day(self):
        self.set_today(WED)
        self.event(5, data=activity(5, sport='WeightTraining', start='2026-12-02T07:00:00Z'))
        done = set(HabitStepLog.objects.filter(step__habit=self.activity, date=WED, done=True)
                   .values_list('step__key', flat=True))
        self.assertIn('finish', done)
        self.assertIn('ex:band_squat', done)

    def test_weight_training_on_walk_day_ticks_nothing(self):
        self.event(5, data=activity(5, sport='WeightTraining'))
        self.assertEqual(StravaActivity.objects.get(activity_id=5).result, 'nothing_today')

    def test_early_morning_belongs_to_yesterday(self):
        self.event(1, data=activity(1, start='2026-12-04T02:00:00Z'))   # before the 04:00 day start
        self.assertEqual(StravaActivity.objects.get(activity_id=1).date, THU)

    def test_regular_habit_mapping(self):
        h = Habit.objects.create(user=self.user, habit='Run', identity='runner', frequency=[0, 1, 2, 3, 4, 5, 6])
        StravaTypeMap.objects.create(user=self.user, sport_type='Run', habit=h)
        self.event(3, data=activity(3, sport='Run'))
        log = HabitLog.objects.get(habit=h, date=THU)
        self.assertTrue(log.is_done)
        self.assertEqual(log.source, 'strava')
        self.event(3, aspect='delete')
        self.assertFalse(HabitLog.objects.get(habit=h, date=THU).is_done)

    def test_own_uploads_are_skipped(self):
        self.event(7, data=activity(7, description=f'Band squat: 2 × 12\n{strava.MYR_MARK}'))
        self.assertFalse(StravaActivity.objects.filter(activity_id=7).exists())
        self.assertIsNone(self.walk_log())

    def test_private_or_missing_activity(self):
        self.event(8, data=None)
        self.assertFalse(StravaActivity.objects.exists())

    def test_deauthorization_deletes_tokens_keeps_logs(self):
        self.event(1, data=activity(1))
        self.event(999, object_type='athlete', aspect='update', updates={'authorized': 'false'})
        self.assertFalse(StravaConnection.objects.exists())
        self.assertFalse(StravaTypeMap.objects.exists())
        self.assertTrue(self.walk_log().done)

    @override_settings(STRAVA_SUBSCRIPTION_ID='42')
    def test_foreign_subscription_rejected(self):
        r = self.event(1, data=activity(1))
        self.assertEqual(r.status_code, 403)


class OutboundTest(StravaBase):
    def setUp(self):
        super().setUp()
        self.connect()
        r = self.client.post('/board/api/fitness/workouts/log/', json.dumps(
            {'as_planned': True, 'start_time': '07:00', 'duration_min': 30,
             'sets': [{'exercise': 'band_squat', 'set_index': 1, 'reps_done': 12, 'load': 'red band'}]}),
            content_type='application/json')
        self.session = WorkoutSession.objects.get(id=r.json()['data']['id'])

    def test_upload_creates_weight_training_activity(self):
        with mock.patch.object(strava, '_create_activity', return_value={'id': 555}) as create:
            r = self.client.post(f'/board/api/integrations/strava/workouts/{self.session.id}/')
        self.assertEqual(r.status_code, 200, r.content)
        payload = create.call_args[0][1]
        self.assertEqual(payload['sport_type'], 'WeightTraining')
        self.assertTrue(payload['name'].startswith('MYR · '))
        self.assertEqual(payload['start_date_local'], '2026-12-02T07:00:00')
        self.assertEqual(payload['elapsed_time'], 1800)
        self.assertIn('Band Squat: 2 × 12, 12 · red band', payload['description'])
        self.assertIn(strava.MYR_MARK, payload['description'])
        self.session.refresh_from_db()
        self.assertEqual(self.session.strava_activity_id, 555)
        # The webhook for our own upload never double-counts
        self.event(555, data=activity(555, sport='WeightTraining'))
        self.assertEqual(StravaActivity.objects.get(activity_id=555).direction, 'outbound')
        # Uploading again returns the same activity
        with mock.patch.object(strava, '_create_activity') as create2:
            self.client.post(f'/board/api/integrations/strava/workouts/{self.session.id}/')
            create2.assert_not_called()

    def test_upload_needs_write_scope_and_a_finished_workout(self):
        StravaConnection.objects.filter(user=self.user).update(scopes='read,activity:read_all')
        r = self.client.post(f'/board/api/integrations/strava/workouts/{self.session.id}/')
        self.assertEqual(r.status_code, 400)
        StravaConnection.objects.filter(user=self.user).update(scopes='read,activity:read_all,activity:write')
        WorkoutSession.objects.filter(id=self.session.id).update(status=SessionStatus.SKIPPED)
        r = self.client.post(f'/board/api/integrations/strava/workouts/{self.session.id}/')
        self.assertEqual(r.status_code, 400)

    def test_always_upload_setting(self):
        self.client.patch('/board/api/integrations/strava/', json.dumps({'always_upload': True}),
                          content_type='application/json')
        self.set_today(date(2026, 12, 7))      # Monday, a session day
        with mock.patch.object(strava, '_create_activity', return_value={'id': 777}), \
                self.captureOnCommitCallbacks(execute=True):
            r = self.client.post('/board/api/fitness/workouts/log/', json.dumps({'as_planned': True}),
                                 content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(WorkoutSession.objects.get(id=r.json()['data']['id']).strava_activity_id, 777)

    def test_disconnect(self):
        with mock.patch('integrations.strava.requests.post') as post:
            r = self.client.delete('/board/api/integrations/strava/')
        self.assertEqual(r.status_code, 200)
        post.assert_called_once()
        self.assertFalse(StravaConnection.objects.exists())


class LateFitnessPlanTest(StravaBase):
    """Strava connected before the fitness plan existed: nothing was mapped to the plan."""

    def setUp(self):
        super().setUp()
        self.connect()
        self.set_today(THU)

    def test_plan_installed_after_connecting_maps_walks_and_reruns_the_week(self):
        StravaTypeMap.objects.filter(user=self.user).delete()          # as if connected before the plan
        StravaTypeMap.objects.create(user=self.user, sport_type='Yoga', habit=self.activity, subtask_key='finish')
        self.event(1, data=activity(1))
        self.assertEqual(StravaActivity.objects.get(activity_id=1).result, 'unmapped')
        strava.fitness_plan_ready(self.user.id)
        maps = dict(StravaTypeMap.objects.filter(user=self.user).values_list('sport_type', 'subtask_key'))
        self.assertEqual((maps['Walk'], maps['Yoga']), ('walk', 'finish'))   # added, own choice kept
        self.assertEqual(StravaActivity.objects.get(activity_id=1).result, 'ticked')

    def test_sync_pulls_activities_the_webhook_missed(self):
        resp = mock.Mock(status_code=200)
        resp.json.return_value = [activity(7), activity(8, sport='Yoga')]
        with mock.patch.object(strava.requests, 'get', return_value=resp), \
                mock.patch.object(strava, 'access_token', return_value='acc'):
            r = self.client.post('/board/api/integrations/strava/sync/', content_type='application/json').json()
        self.assertEqual(r['status'], 'success')
        self.assertEqual(StravaActivity.objects.get(activity_id=7).result, 'ticked')
        self.assertEqual(StravaActivity.objects.get(activity_id=8).result, 'unmapped')
        with mock.patch.object(strava.requests, 'get', return_value=resp), \
                mock.patch.object(strava, 'access_token', return_value='acc'):
            self.client.post('/board/api/integrations/strava/sync/', content_type='application/json')
        self.assertEqual(StravaActivity.objects.filter(activity_id__in=[7, 8]).count(), 2)   # no duplicates


class StepsFromDistanceTest(StravaBase):
    def setUp(self):
        super().setUp()
        self.connect()
        self.set_today(THU)

    def steps(self):
        from board.models import MetricEntry
        from fitness.program import fitness_metric
        e = MetricEntry.objects.filter(metric=fitness_metric(self.user.id, 'steps'), date=THU).first()
        return float(e.value) if e else None

    def test_walk_adds_a_step_estimate_and_delete_takes_it_back(self):
        self.event(1, data={**activity(1), 'distance': 2210.0})
        self.assertEqual(self.steps(), 2870)                     # 2.21 km × 1,300, to the nearest 10
        self.assertEqual(StravaActivity.objects.get(activity_id=1).steps, 2870)
        self.event(1, data={**activity(1), 'distance': 2210.0}, aspect='update')
        self.assertEqual(self.steps(), 2870)                     # an update doesn't count it twice
        self.event(2, data={**activity(2, start='2026-12-03T18:00:00Z'), 'distance': 1000.0})
        self.assertEqual(self.steps(), 2870 + 1300)
        self.event(1, aspect='delete')
        self.assertEqual(self.steps(), 1300)
        self.event(2, aspect='delete')
        self.assertIsNone(self.steps())

    def test_steps_typed_in_later_replace_the_estimate(self):
        from board import metrics as mx
        from fitness.program import fitness_metric
        self.event(1, data={**activity(1), 'distance': 2210.0})
        mx.log_entry(fitness_metric(self.user.id, 'steps'), value=8000)
        self.event(1, aspect='delete')
        self.assertEqual(self.steps(), 8000)                     # the phone's count stays

    def test_weight_training_adds_no_steps(self):
        self.event(3, data={**activity(3, sport='WeightTraining'), 'distance': 0})
        self.assertIsNone(self.steps())
