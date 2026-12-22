"""Software Prep Companion: connect, sync, the prep habit (schedule, progress, floors), lifecycle, MCP prep tools."""
import json
from datetime import timedelta

from board.models import DayMode, DayPlan, Habit, HabitKind, HabitLog, HabitStatus, HabitStepLog, MetricEntry, \
    RoutineEntry, TimelineEvent
from fitness.tests.base import WED, aware
from integrations.tests.test_mcp import MCPBase
from prep.lifecycle import heartbeat_sweep
from pathlib import Path

from integrations.models import OAuthClient, OAuthToken
from prep import interview as iv
from prep.models import BankRelease, ConnectionState, PrepConnection, PrepPlan, PrepProfile, SyncRecord

EXT_REDIRECT = 'https://abcdefghijklmnop.chromiumapp.org/'
D = WED.isoformat()


class PrepBase(MCPBase):
    def setUp(self):
        super().setUp()
        self.ext = self.token   # MCPBase's OAuth flow; the extension uses the same server

    def api(self, method, path, body=None, token=None):
        fn = getattr(self.client, method.lower())
        kwargs = {'HTTP_AUTHORIZATION': f'Bearer {token or self.ext}'}
        if body is not None:
            return fn(f'/api/prep/{path}', json.dumps(body), content_type='application/json', **kwargs)
        return fn(f'/api/prep/{path}', **kwargs)

    def connect(self, iid='install-1'):
        r = self.api('POST', 'connect', {'install_id': iid, 'device_id': 'dev', 'client_version': '0.1.0'})
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def plan_payload(self, **kw):
        return {'id': 'plan-1', 'name': 'Interview prep', 'why': 'offer by Feb', 'identity': 'someone who preps daily',
                'reminder_time': '09:00', 'study_days': [0, 1, 2, 3, 5, 6], 'modules': ['dsa', 'jobs'],
                'floors': {'dsa': 1, 'jobs': 1}, 'status': 'active', **kw}

    def push_habit(self, **kw):
        r = self.api('PUT', 'habit', {'plan': self.plan_payload(), **kw})
        self.assertEqual(r.status_code, 200, r.content)
        h = Habit.objects.get(pk=r.json()['habit_id'])
        Habit.objects.filter(pk=h.pk).update(created_at=aware(WED - timedelta(days=7)))
        h.refresh_from_db()
        return h

    def push_schedule(self, days):
        r = self.api('PUT', 'schedule', {'plan_id': 'plan-1', 'from': D, 'days': days})
        self.assertEqual(r.status_code, 200, r.content)

    def steps_today(self, habit):
        r = self.client.get(f'/board/api/habits/{habit.id}/steps/?date={D}')
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()['data']['steps']


class ConnectAndHabitTests(PrepBase):
    def test_requires_bearer(self):
        self.assertEqual(self.client.get('/api/prep/state').status_code, 401)

    def test_connect_creates_connection(self):
        out = self.connect()
        self.assertIsNone(out['active_habit'])
        conn = PrepConnection.objects.get(install_id='install-1')
        self.assertEqual(conn.state, ConnectionState.ACTIVE)
        self.assertEqual(conn.user, self.user)

    def test_habit_from_plan(self):
        self.connect()
        h = self.push_habit()
        self.assertEqual(h.kind, HabitKind.PREP)
        self.assertEqual(h.frequency, [0, 1, 2, 3, 5, 6])
        self.assertEqual(h.identity, 'someone who preps daily')
        self.assertEqual(h.notify_at.strftime('%H:%M'), '09:00')
        # Same plan again updates the same habit
        r = self.api('PUT', 'habit', {'plan': self.plan_payload(name='Renamed')})
        self.assertEqual(r.json()['habit_id'], h.id)
        self.assertEqual(Habit.objects.get(pk=h.id).habit, 'Renamed')
        # A new phase (new plan id) keeps using the active habit
        r = self.api('PUT', 'habit', {'plan': self.plan_payload(id='plan-2')})
        self.assertEqual(r.json()['habit_id'], h.id)

    def test_floor_ticks_habit_full_target_shown(self):
        self.connect()
        h = self.push_habit()
        self.push_schedule([{'date': D, 'day_type': 'normal', 'targets': {'dsa': 4, 'revision': 1, 'jobs': 3}}])
        steps = self.steps_today(h)
        names = [s['name'] for s in steps]
        self.assertIn('DSA: 4 problems', names)
        self.assertIn('Applications: 3 applications', names)
        self.assertFalse(HabitLog.objects.filter(habit=h, date=WED, is_done=True).exists())
        # Minimum met for DSA only: not done yet (jobs floor 1)
        r = self.api('PUT', 'progress', {'plan_id': 'plan-1', 'days': [{'date': D, 'totals': {'dsa': 1, 'jobs': 0}}]})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(HabitLog.objects.filter(habit=h, date=WED, is_done=True).exists())
        self.api('PUT', 'progress', {'plan_id': 'plan-1', 'days': [{'date': D, 'totals': {'dsa': 1, 'jobs': 1}}]})
        self.assertTrue(HabitLog.objects.get(habit=h, date=WED).is_done)
        # Totals replace (no double counting on repeated pushes)
        self.api('PUT', 'progress', {'plan_id': 'plan-1', 'days': [{'date': D, 'totals': {'dsa': 2, 'jobs': 1}}]})
        dsa = MetricEntry.objects.filter(metric__domain='prep', metric__fitness_key='dsa', date=WED)
        self.assertEqual(sum(e.value for e in dsa), 2)

    def test_disrupted_and_light_days(self):
        self.connect()
        h = self.push_habit()
        self.push_schedule([{'date': D, 'day_type': 'disrupted', 'targets': {}}])
        self.assertEqual(self.steps_today(h), [])
        self.push_schedule([{'date': D, 'day_type': 'light', 'targets': {'dsa': 1, 'jobs': 1}}])
        self.assertEqual(len(self.steps_today(h)), 2)

    def test_prep_steps_cannot_be_edited(self):
        self.connect()
        h = self.push_habit()
        self.push_schedule([{'date': D, 'day_type': 'normal', 'targets': {'dsa': 2}}])
        step = self.steps_today(h)[0]
        r = self.client.put(f'/board/api/habits/steps/{step["id"]}/', json.dumps({'name': 'x'}), content_type='application/json')
        self.assertIn(r.status_code, (400, 404))

    def test_habits_page_lists_prep_habit(self):
        self.connect()
        h = self.push_habit()
        r = self.client.get('/board/api/habits/')
        ids = [x['id'] for x in r.json()['data']]
        self.assertIn(h.id, ids)

    def test_day_types_come_from_myr(self):
        self.connect()
        DayPlan.objects.create(user=self.user, date=WED, template='workday', mode=DayMode.LIGHT)
        r = self.api('GET', f'state?from={D}')
        self.assertEqual(r.json()['day_types'][D], 'light')

    def test_routine_link_and_create(self):
        self.connect()
        h = self.push_habit()
        r = self.api('PUT', 'routine', {'mode': 'create', 'time': '09:30', 'duration_min': 180, 'routine_types': ['workday']})
        self.assertEqual(r.status_code, 200, r.content)
        e = RoutineEntry.objects.get(user=self.user, title='Interview prep')
        self.assertEqual(e.habit_id, h.id)
        self.assertTrue(any(x['linked'] for x in self.api('GET', 'routine').json()['entries']))


class SyncTests(PrepBase):
    def test_push_pull_last_write_wins(self):
        self.connect()
        rec = {'entity_type': 'application', 'record_id': 'a1', 'payload': {'id': 'a1', 'company': 'Acme'}, 'updated_at': 100}
        r = self.api('POST', 'sync/push', {'records': [rec, {'entity_type': 'bogus', 'record_id': 'x', 'payload': {}, 'updated_at': 1}]})
        self.assertEqual(r.json(), {'accepted': 1, 'rejected': 1})
        # Older write loses
        self.api('POST', 'sync/push', {'records': [{**rec, 'payload': {'id': 'a1', 'company': 'Old'}, 'updated_at': 50}]})
        self.assertEqual(SyncRecord.objects.get(record_id='a1').payload['company'], 'Acme')
        out = self.api('GET', 'sync/pull?since=0').json()
        self.assertEqual(len(out['records']), 1)
        self.assertFalse(out['more'])
        self.assertEqual(self.api('GET', f'sync/pull?since={out["next"]}').json()['records'], [])

    def test_revision_notes_sync_and_delete(self):
        self.connect()
        note = {'entity_type': 'item_note', 'record_id': 'lc:two-sum', 'payload': {'item_id': 'lc:two-sum', 'text': '- hash map'}, 'updated_at': 10}
        self.assertEqual(self.api('POST', 'sync/push', {'records': [note]}).json(), {'accepted': 1, 'rejected': 0})
        self.api('POST', 'sync/push', {'records': [{**note, 'payload': {'item_id': 'lc:two-sum', 'text': ''}, 'updated_at': 20, 'deleted': True}]})
        rec = SyncRecord.objects.get(record_id='lc:two-sum')
        self.assertTrue(rec.deleted)
        self.assertEqual(rec.updated_at, 20)


class ConnectChoiceTests(PrepBase):
    def test_existing_habit_means_ask_not_create(self):
        own = Habit.objects.create(user_id=self.user.id, habit='Read', identity='a reader', frequency=[0, 1, 2])
        out = self.connect()
        self.assertEqual([(c['id'], c['kind']) for c in out['candidate_habits']], [(own.id, 'own')])
        before = Habit.objects.count()
        r = self.api('PUT', 'habit', {'plan': self.plan_payload()})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()['error'], 'habit_choice_required')
        self.assertEqual(Habit.objects.count(), before)
        self.assertEqual(Habit.objects.get(pk=own.pk).kind, '')

    def test_adopt_existing_habit(self):
        own = Habit.objects.create(user_id=self.user.id, habit='Read', identity='a reader', frequency=[0])
        self.connect()
        r = self.api('PUT', 'habit', {'plan': self.plan_payload(), 'reuse_habit_id': own.id})
        self.assertEqual(r.status_code, 200, r.content)
        own.refresh_from_db()
        self.assertEqual(own.kind, 'prep')
        self.assertEqual(own.habit, 'Interview prep')

    def test_create_new_when_asked(self):
        own = Habit.objects.create(user_id=self.user.id, habit='Read', identity='a reader', frequency=[0])
        self.connect()
        r = self.api('PUT', 'habit', {'plan': self.plan_payload(), 'create_new': True})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertNotEqual(r.json()['habit_id'], own.id)
        self.assertEqual(Habit.objects.get(pk=own.pk).kind, '')

    def test_no_habits_creates_without_asking(self):
        self.connect()
        self.assertEqual(self.api('PUT', 'habit', {'plan': self.plan_payload()}).status_code, 200)

    def test_weekday_and_weekend_blocks(self):
        self.connect()
        self.push_habit()
        r = self.api('PUT', 'routine', {'mode': 'assign',
                                        'workday': {'create': {'time': '19:00', 'duration_min': 120}},
                                        'holiday': {'create': {'time': '10:00', 'duration_min': 180}}})
        self.assertEqual(r.status_code, 200, r.content)
        linked = {e['routine_type'] for e in self.api('GET', 'routine').json()['entries'] if e['linked']}
        self.assertEqual(linked, {'workday', 'holiday'})
        # Unlink the weekend block, leave weekdays alone
        self.api('PUT', 'routine', {'mode': 'assign', 'holiday': None})
        linked = {e['routine_type'] for e in self.api('GET', 'routine').json()['entries'] if e['linked']}
        self.assertEqual(linked, {'workday'})


class LifecycleTests(PrepBase):
    def test_explicit_disconnect_archives(self):
        self.connect()
        h = self.push_habit()
        self.api('POST', 'disconnect', {})
        self.assertEqual(Habit.objects.get(pk=h.pk).status, HabitStatus.ARCHIVED.value)
        # Reconnect: offered back, and the habit PUT asks for a choice
        token = self.oauth_flow()
        self.ext = token
        out = self.connect('install-2')
        self.assertEqual([x['id'] for x in out['archived_habits']], [h.id])
        r = self.api('PUT', 'habit', {'plan': self.plan_payload(id='plan-9')})
        self.assertEqual(r.status_code, 409)
        r = self.api('PUT', 'habit', {'plan': self.plan_payload(id='plan-9'), 'reuse_habit_id': h.id})
        self.assertEqual(r.json()['habit_id'], h.id)
        self.assertEqual(Habit.objects.get(pk=h.pk).status, HabitStatus.ACTIVE.value)

    def test_uninstall_pauses_then_archives(self):
        self.connect()
        h = self.push_habit()
        r = self.client.get('/prep/uninstalled?iid=install-1')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Habit.objects.get(pk=h.pk).status, HabitStatus.PAUSED.value)
        ev = TimelineEvent.objects.get(user=self.user, reference__model='PrepConnection')
        self.assertIn('decision', ev.action)
        self.set_today(WED + timedelta(days=8))
        heartbeat_sweep()
        self.assertEqual(Habit.objects.get(pk=h.pk).status, HabitStatus.ARCHIVED.value)

    def test_stale_sync_disconnects_and_timeline_answer_archives(self):
        self.connect()
        h = self.push_habit()
        PrepConnection.objects.update(last_sync_at=aware(WED - timedelta(days=6)))
        heartbeat_sweep()
        self.assertEqual(Habit.objects.get(pk=h.pk).status, HabitStatus.PAUSED.value)
        ev = TimelineEvent.objects.get(user=self.user, reference__model='PrepConnection')
        r = self.client.put(f'/board/api/timeline/{ev.id}/respond/',
                            json.dumps({'action_response': {'decision': 'Archive the prep habit'}}), content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(Habit.objects.get(pk=h.pk).status, HabitStatus.ARCHIVED.value)

    def test_reconnect_resumes_paused(self):
        self.connect()
        h = self.push_habit()
        self.client.get('/prep/uninstalled?iid=install-1')
        self.connect()
        self.assertEqual(Habit.objects.get(pk=h.pk).status, HabitStatus.ACTIVE.value)

    def test_hallmark(self):
        self.connect()
        h = self.push_habit()
        self.api('POST', 'lifecycle', {'plan_id': 'plan-1', 'action': 'hallmark'})
        self.assertEqual(Habit.objects.get(pk=h.pk).status, HabitStatus.COMPLETED.value)
        # The next phase gets a new habit
        r = self.api('PUT', 'habit', {'plan': self.plan_payload(id='plan-2')})
        self.assertNotEqual(r.json()['habit_id'], h.id)


class PrepMCPTests(PrepBase):
    def tool(self, name, args=None):
        data, res = super().tool(name, args)
        self.assertFalse(res.get('isError'), res)
        return data

    def setUp(self):
        super().setUp()
        self.connect()
        self.habit = self.push_habit()
        self.push_schedule([{'date': D, 'day_type': 'normal', 'targets': {'system_design': 1}}])
        PrepPlan.objects.filter(plan_id='plan-1').update(data={'floors': {'system_design': 1}, 'modules': ['system_design']})

    def test_tools_listed(self):
        names = {t['name'] for t in self.rpc('tools/list').json()['result']['tools']}
        self.assertTrue({'prep_get_today_plan', 'prep_log_performance', 'prep_save_profile'} <= names)

    def test_log_performance_counts_once(self):
        s = self.tool('prep_start_session', {'item_id': 'sd:url-shortener'})
        args = {'item_id': 'sd:url-shortener', 'session_id': s['session_id'], 'verdict': 'pass', 'minutes': 45, 'rating': 4}
        out = self.tool('prep_log_performance', args)
        self.assertTrue(out['logged'])
        again = self.tool('prep_log_performance', args)
        self.assertFalse(again['logged'])
        rec = SyncRecord.objects.get(entity_type='attempt', record_id=s['session_id'])
        self.assertEqual(rec.payload['result'], 'self_done')
        self.assertEqual(rec.payload['source'], 'ai')
        self.assertEqual(rec.source, 'mcp')
        self.assertTrue(HabitLog.objects.get(habit=self.habit, date=WED).is_done)

    def test_profile_round_trip(self):
        self.tool('prep_save_profile', {'profile': {'yoe': 4, 'skills': ['Django'], 'junk': 1}})
        out = self.tool('prep_get_profile')
        self.assertEqual(out['profile'], {'yoe': 4, 'skills': ['Django']})
        self.tool('prep_save_profile', {'profile': {'yoe': 5}})
        self.assertEqual(PrepProfile.objects.get(user=self.user).version, 2)
        r = self.client.get('/board/api/prep/profile/?download=1')
        self.assertEqual(json.loads(r.content)['profile'], {'yoe': 5})
        self.client.delete('/board/api/prep/profile/')
        self.assertFalse(PrepProfile.objects.exists())

    def test_today_plan_reads_synced_records(self):
        self.api('POST', 'sync/push', {'records': [
            {'entity_type': 'plan', 'record_id': 'plan-1', 'updated_at': 1,
             'payload': {'id': 'plan-1', 'status': 'active', 'name': 'Interview prep', 'modules': ['system_design']}},
            {'entity_type': 'plan_day', 'record_id': f'plan-1:{D}', 'updated_at': 1,
             'payload': {'id': f'plan-1:{D}', 'plan_id': 'plan-1', 'date': D, 'day_type': 'normal',
                         'targets': {'system_design': 1}, 'slots': [{'module': 'system_design', 'kind': 'new',
                                                                     'item_id': 'sd:url-shortener', 'est_minutes': 60}]}},
        ]})
        out = self.tool('prep_get_today_plan')
        self.assertEqual(out['slots'][0]['id'], 'sd:url-shortener')
        self.assertEqual(self.tool('prep_get_next_item', {'module': 'system_design'})['item']['id'], 'sd:url-shortener')


RUBRICS = json.loads((Path(__file__).parent / 'testdata' / 'rubrics.json').read_text())
SD_ITEM = {'id': 'sd:url-shortener', 'type': 'manual', 'track': 'system_design', 'kind': 'design',
           'title': 'Design a URL shortener / Pastebin', 'difficulty': 'medium', 'topics': ['sd_classic'],
           'brief': {'statement': 'Design a URL shortener.', 'requirements': ['Redirect fast'], 'scale': ['100M links a month'],
                     'out_of_scope': []}, 'key_points': ['Base62 keys', 'Cache the read path']}


class MockInterviewTests(PrepMCPTests):
    def setUp(self):
        super().setUp()
        BankRelease.objects.create(version='9.9.9', data={'version': '9.9.9', 'items': [SD_ITEM], 'topics': [],
                                                          'rubrics': RUBRICS})

    def report(self, score=4, **kw):
        dims = iv.dimensions(RUBRICS, 'design')
        return {'spc_report': 1, 'item_id': 'sd:url-shortener', 'mode': 'text', 'scores': {d['id']: score for d in dims},
                'strengths': ['clear API'], 'improvements': ['estimate first'], 'follow_up_topics': ['caching'],
                'summary': 'Solid.', 'hints_used': 1, **kw}

    def test_brief_uses_the_extension_session_and_renders_the_rubric(self):
        out = self.tool('prep_get_interview_brief', {'item_id': 'sd:url-shortener', 'session_id': 'ext-attempt-1'})
        self.assertEqual(out['session_id'], 'ext-attempt-1')
        ins = out['instructions']
        for s in ('Design a URL shortener.', '100M links a month', 'Base62 keys', 'tradeoffs (Trade-off reasoning',
                  'prep_mark_phase', 'prep_log_performance with session_id "ext-attempt-1"', 'articulation'):
            self.assertIn(s, ins)
        self.assertNotIn('{{', ins)
        rec = SyncRecord.objects.get(entity_type='attempt', record_id='ext-attempt-1')
        self.assertEqual(rec.payload['result'], 'open')
        self.assertEqual(out['phases'][0]['id'], 'requirements')

    def test_brief_rejects_dsa_and_other_items_sessions(self):
        _, res = MCPBase.tool(self, 'prep_get_interview_brief', {'item_id': 'lc:two-sum'})
        self.assertTrue(res['isError'])
        self.tool('prep_get_interview_brief', {'item_id': 'sd:url-shortener', 'session_id': 's1'})
        BankRelease.objects.update(data={'version': '9.9.9', 'items': [SD_ITEM, {**SD_ITEM, 'id': 'sd:other'}], 'rubrics': RUBRICS})
        _, res = MCPBase.tool(self, 'prep_get_interview_brief', {'item_id': 'sd:other', 'session_id': 's1'})
        self.assertTrue(res['isError'])

    def test_phase_marks_time_the_round_and_the_report_is_cleaned(self):
        self.tool('prep_get_interview_brief', {'item_id': 'sd:url-shortener', 'session_id': 's2'})
        self.tool('prep_mark_phase', {'session_id': 's2', 'phase': 'requirements'})
        rec = SyncRecord.objects.get(record_id='s2')
        marks = rec.payload['phases']
        marks[0]['at'] -= 30 * 60000   # pretend requirements started 30 minutes ago
        rec.payload['phases'] = marks
        rec.save()
        self.tool('prep_mark_phase', {'session_id': 's2', 'phase': 'estimation'})
        bad = self.report(scores={'api': 3})
        _, res = MCPBase.tool(self, 'prep_log_performance', {'item_id': 'sd:url-shortener', 'session_id': 's2',
                                                             'verdict': 'pass', 'report': bad})
        self.assertTrue(res['isError'])
        out = self.tool('prep_log_performance', {'item_id': 'sd:url-shortener', 'session_id': 's2', 'verdict': 'pass',
                                                 'report': self.report(5, overall=1, verdict='strong_no')})
        self.assertTrue(out['logged'])
        p = SyncRecord.objects.get(record_id='s2').payload
        self.assertEqual(p['report']['overall'], 5.0)
        self.assertEqual(p['report']['verdict'], 'strong_yes')
        self.assertGreaterEqual(p['report']['phase_minutes']['requirements'], 29.9)
        self.assertGreaterEqual(p['active_seconds'], 30 * 60)
        self.assertEqual(p['self_rating'], 5)
        self.assertEqual(p['mode'], 'interview_ai')
        self.assertEqual(p['hints_used'], 1)
        self.assertFalse(self.tool('prep_mark_phase', {'session_id': 's2', 'phase': 'api'})['marked'])

    def test_prompt_matches_the_extension_format(self):
        p = iv.interviewer_prompt(RUBRICS, SD_ITEM, 'paste', 'S1')
        self.assertIn('estimation (Estimation, weight 0.7)', p)
        self.assertIn('requirements (Requirements and scoping, weight 1)', p)
        self.assertIn('```json', p)

    def test_state_reports_the_connected_ai_app(self):
        self.assertEqual(self.api('GET', 'state').json()['ai_client'], None)   # only the extension's client so far
        c = OAuthClient.objects.create(client_id='gpt', name='ChatGPT', redirect_uris=['https://chatgpt.com/connector_platform_oauth_redirect'])
        OAuthToken.objects.create(access_hash='a' * 64, refresh_hash='b' * 64, client=c, user=self.user,
                                  access_expires_at=aware(WED), refresh_expires_at=aware(WED), last_used_at=aware(WED))
        self.assertEqual(self.api('GET', 'state').json()['ai_client'], 'chatgpt')

    def test_quiz_stats_sync(self):
        r = self.api('POST', 'sync/push', {'records': [{'entity_type': 'quiz_stat', 'record_id': 'sd:url-shortener#ab12cd34',
                                                        'updated_at': 5, 'payload': {'qid': 'sd:url-shortener#ab12cd34', 'box': 2}}]})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(SyncRecord.objects.filter(entity_type='quiz_stat').exists())


class WebAppTests(PrepBase):
    def login(self):
        from django.contrib.auth.models import User
        self.client.force_login(User.objects.get(pk=self.user.pk))
        s = self.client.session
        s['user_id'] = self.user.pk
        s.save()

    def test_page_needs_a_login_and_carries_config(self):
        self.client.logout()
        self.assertEqual(self.client.get('/prep/app/').status_code, 302)
        self.login()
        r = self.client.get('/prep/app/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'prep_app/app.js')
        self.assertContains(r, '/prep/app/token')

    def test_token_is_post_only_csrf_checked_and_works_on_the_prep_api(self):
        self.client.logout()
        self.assertEqual(self.client.post('/prep/app/token').status_code, 302)
        self.login()
        self.assertEqual(self.client.get('/prep/app/token').status_code, 405)
        from django.test import Client
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.user)
        self.assertEqual(strict.post('/prep/app/token').status_code, 403)
        r = self.client.post('/prep/app/token')
        self.assertEqual(r.status_code, 200)
        tok = r.json()['access_token']
        self.assertEqual(r.json()['expires_in'], 3600)
        self.assertEqual(self.api('GET', f'state?from={D}', token=tok).status_code, 200)

    def test_prep_bookmark_only_while_connected(self):
        self.login()
        names = lambda: [i['name'] for i in self.client.get('/board/api/reading_list/?featured=1').json()['data']]
        self.assertNotIn('Prep', names())
        self.connect()
        item = [i for i in self.client.get('/board/api/reading_list/?featured=1').json()['data'] if i['name'] == 'Prep'][0]
        self.assertTrue(item['url'].endswith('/prep/app/'))
        self.assertTrue(item['virtual'])
        from integrations.models import OAuthClient
        from prep.models import PrepConnection
        ext = 'abcdefghijklmnop' * 2
        client = OAuthClient.objects.create(client_id='prep-ext', redirect_uris=[f'https://{ext}.chromiumapp.org/'])
        PrepConnection.objects.update(client=client)
        item = [i for i in self.client.get('/board/api/reading_list/?featured=1').json()['data'] if i['name'] == 'Prep'][0]
        self.assertEqual(item['extension_ids'], [ext])
