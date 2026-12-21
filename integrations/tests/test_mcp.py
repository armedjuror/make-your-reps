"""MCP server: OAuth 2.1 + PKCE, JSON-RPC transport, read tools, proposals (validate / apply / undo), prompts."""
import base64
import hashlib
import json
from datetime import time, timedelta
from unittest import mock
from urllib.parse import parse_qs, urlparse

from django.contrib.auth.models import User
from django.utils import timezone

from board.models import Habit, HabitStatus, HabitStep, Metric, RoutineEntry, Task
from fitness.models import DayTemplate, Exercise, Program
from fitness.tests.base import WED, FitnessBase
from integrations.models import OAuthClient, OAuthToken, Proposal, ProposalStatus

REDIRECT = 'https://claude.ai/api/mcp/auth_callback'
VERIFIER = 'v' * 64
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b'=').decode()


class MCPBase(FitnessBase):
    def setUp(self):
        super().setUp()
        p = mock.patch('integrations.tasks.enqueue', side_effect=lambda task, *a, **k: None)
        p.start()
        self.addCleanup(p.stop)
        self.token = self.oauth_flow()
        self.rid = 0

    def oauth_flow(self):
        r = self.client.post('/oauth/register', json.dumps({'redirect_uris': [REDIRECT], 'client_name': 'Claude',
                                                            'token_endpoint_auth_method': 'none'}),
                             content_type='application/json')
        self.assertEqual(r.status_code, 201, r.content)
        self.client_id = r.json()['client_id']
        params = {'response_type': 'code', 'client_id': self.client_id, 'redirect_uri': REDIRECT, 'state': 'xyz',
                  'code_challenge': CHALLENGE, 'code_challenge_method': 'S256', 'scope': 'myr'}
        page = self.client.get('/oauth/authorize', params)
        self.assertContains(page, 'Connect Claude')
        r = self.client.post('/oauth/authorize', {**params, 'decision': 'allow'})
        q = parse_qs(urlparse(r['Location']).query)
        self.assertEqual(q['state'], ['xyz'])
        r = self.client.post('/oauth/token', {'grant_type': 'authorization_code', 'code': q['code'][0],
                                              'redirect_uri': REDIRECT, 'client_id': self.client_id,
                                              'code_verifier': VERIFIER})
        self.assertEqual(r.status_code, 200, r.content)
        self.refresh = r.json()['refresh_token']
        return r.json()['access_token']

    def rpc(self, method, params=None, token=None):
        self.rid += 1
        return self.client.post('/mcp', json.dumps({'jsonrpc': '2.0', 'id': self.rid, 'method': method,
                                                    'params': params or {}}),
                                content_type='application/json',
                                HTTP_AUTHORIZATION=f'Bearer {token or self.token}')

    def tool(self, name, args=None):
        r = self.rpc('tools/call', {'name': name, 'arguments': args or {}})
        self.assertEqual(r.status_code, 200, r.content)
        res = r.json()['result']
        return res.get('structuredContent'), res


class OAuthTest(MCPBase):
    def test_public_docs_page(self):
        self.client.logout()
        r = self.client.get('/mcp-docs')
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn('/mcp</code>', body)
        for name in ('propose_changes', 'apply_proposal', 'undo_proposal', 'get_fitness_profile', 'Analyse my habits'):
            self.assertIn(name, body)
        self.assertNotIn('href="/login/', body)
        for path in ('/privacy-policy', '/release-log'):
            self.assertEqual(self.client.get(path).status_code, 200, path)
        meta = self.client.get('/.well-known/oauth-protected-resource').json()
        self.assertTrue(meta['resource_documentation'].endswith('/mcp-docs'))

    def test_discovery_documents(self):
        pr = self.client.get('/.well-known/oauth-protected-resource').json()
        self.assertTrue(pr['resource'].endswith('/mcp'))
        self.assertEqual(self.client.get('/.well-known/oauth-protected-resource/mcp').status_code, 200)
        asm = self.client.get('/.well-known/oauth-authorization-server').json()
        self.assertEqual(asm['code_challenge_methods_supported'], ['S256'])
        self.assertTrue(asm['registration_endpoint'].endswith('/oauth/register'))

    def test_unauthenticated_mcp_points_at_metadata(self):
        r = self.client.post('/mcp', '{}', content_type='application/json')
        self.assertEqual(r.status_code, 401)
        self.assertIn('resource_metadata=', r['WWW-Authenticate'])
        r = self.client.post('/mcp', '{}', content_type='application/json', HTTP_AUTHORIZATION='Bearer nope')
        self.assertEqual(r.status_code, 401)

    def test_bad_redirect_and_missing_pkce(self):
        bad = self.client.post('/oauth/register', json.dumps({'redirect_uris': ['http://evil.example/cb']}),
                               content_type='application/json')
        self.assertEqual(bad.status_code, 400)
        r = self.client.get('/oauth/authorize', {'response_type': 'code', 'client_id': self.client_id,
                                                 'redirect_uri': 'https://other.example/cb', 'code_challenge': CHALLENGE,
                                                 'code_challenge_method': 'S256'})
        self.assertEqual(r.status_code, 400)
        r = self.client.get('/oauth/authorize', {'response_type': 'code', 'client_id': self.client_id,
                                                 'redirect_uri': REDIRECT})
        self.assertIn('error=invalid_request', r['Location'])

    def test_login_required_then_deny(self):
        self.client.logout()
        params = {'response_type': 'code', 'client_id': self.client_id, 'redirect_uri': REDIRECT,
                  'code_challenge': CHALLENGE, 'code_challenge_method': 'S256', 'state': 's'}
        r = self.client.get('/oauth/authorize', params)
        self.assertTrue(r['Location'].startswith('/login/email/?next=/oauth/authorize'))
        self.client.force_login(self.user)
        r = self.client.post('/oauth/authorize', {**params, 'decision': 'deny'})
        self.assertIn('error=access_denied', r['Location'])

    def test_wrong_verifier_and_code_reuse(self):
        params = {'response_type': 'code', 'client_id': self.client_id, 'redirect_uri': REDIRECT,
                  'code_challenge': CHALLENGE, 'code_challenge_method': 'S256'}
        code = parse_qs(urlparse(self.client.post('/oauth/authorize', {**params, 'decision': 'allow'})['Location']).query)['code'][0]
        bad = self.client.post('/oauth/token', {'grant_type': 'authorization_code', 'code': code, 'client_id': self.client_id,
                                                'code_verifier': 'x' * 64, 'redirect_uri': REDIRECT})
        self.assertEqual(bad.json()['error'], 'invalid_grant')
        good = self.client.post('/oauth/token', {'grant_type': 'authorization_code', 'code': code,
                                                 'client_id': self.client_id, 'code_verifier': VERIFIER})
        self.assertEqual(good.status_code, 200)
        again = self.client.post('/oauth/token', {'grant_type': 'authorization_code', 'code': code,
                                                  'client_id': self.client_id, 'code_verifier': VERIFIER})
        self.assertEqual(again.status_code, 400)

    def test_refresh_rotates(self):
        r = self.client.post('/oauth/token', {'grant_type': 'refresh_token', 'refresh_token': self.refresh,
                                              'client_id': self.client_id})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.rpc('ping').status_code, 401)        # old access token revoked with its pair
        self.assertEqual(self.rpc('ping', token=r.json()['access_token']).status_code, 200)
        reuse = self.client.post('/oauth/token', {'grant_type': 'refresh_token', 'refresh_token': self.refresh,
                                                  'client_id': self.client_id})
        self.assertEqual(reuse.status_code, 400)

    def test_expired_access_token(self):
        OAuthToken.objects.update(access_expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.rpc('ping').status_code, 401)

    def test_settings_lists_and_disconnects_app(self):
        d = self.client.get('/board/api/integrations/ai/').json()['data']
        self.assertEqual([a['name'] for a in d['apps']], ['Claude'])
        self.assertTrue(d['mcp_url'].endswith('/mcp'))
        self.assertIn('curate_fitness_plan', d['prompts'])
        self.client.delete(f'/board/api/integrations/ai/apps/{self.client_id}/')
        self.assertEqual(self.rpc('ping').status_code, 401)


class TransportTest(MCPBase):
    def test_initialize_lists_and_notifications(self):
        r = self.rpc('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {},
                                    'clientInfo': {'name': 'test', 'version': '1'}}).json()['result']
        self.assertEqual(r['protocolVersion'], '2025-06-18')
        self.assertIn('tools', r['capabilities'])
        self.assertIn('prompts', r['capabilities'])
        n = self.client.post('/mcp', json.dumps({'jsonrpc': '2.0', 'method': 'notifications/initialized'}),
                             content_type='application/json', HTTP_AUTHORIZATION=f'Bearer {self.token}')
        self.assertEqual(n.status_code, 202)
        tools = {t['name'] for t in self.rpc('tools/list').json()['result']['tools']}
        prep = {'prep_get_today_plan', 'prep_get_next_item', 'prep_get_revision_due', 'prep_list_weak_topics',
                'prep_get_weekly_summary', 'prep_start_session', 'prep_log_performance', 'prep_add_custom_item',
                'prep_get_profile', 'prep_save_profile', 'prep_delete_profile', 'prep_get_interview_brief', 'prep_mark_phase'}
        self.assertEqual(tools, {'get_fitness_profile', 'get_plan', 'get_today', 'get_exercises', 'get_logs',
                                 'list_habits', 'list_tasks', 'list_routines', 'get_insights', 'propose_changes',
                                 'apply_proposal', 'undo_proposal'} | prep)
        self.assertNotIn('log_tracker', tools)
        prompts = {p['name'] for p in self.rpc('prompts/list').json()['result']['prompts']}
        self.assertEqual(prompts, {'curate_fitness_plan', 'weekly_checkin', 'analyse_habits', 'routine_tuneup',
                                   'focus_review'})
        msg = self.rpc('prompts/get', {'name': 'analyse_habits', 'arguments': {'days': '14'}}).json()['result']
        self.assertIn('last 14 days', msg['messages'][0]['content']['text'])
        self.assertIn('apply_proposal', msg['messages'][0]['content']['text'])
        self.assertEqual(self.rpc('nope').json()['error']['code'], -32601)
        self.assertEqual(self.rpc('tools/call', {'name': 'nope'}).json()['error']['code'], -32602)

    def test_tool_annotations_and_descriptions(self):
        tools = {t['name']: t for t in self.rpc('tools/list').json()['result']['tools']}
        hints = {n: (t['annotations']['readOnlyHint'], t['annotations']['destructiveHint']) for n, t in tools.items()}
        self.assertEqual(hints['propose_changes'], (True, False))
        self.assertEqual(hints['apply_proposal'], (False, True))
        self.assertEqual(hints['undo_proposal'], (False, True))
        self.assertFalse(tools['propose_changes']['annotations']['idempotentHint'])   # each call stores a proposal
        # Prep tools log practice sessions and the resume profile; deleting the profile is destructive
        prep_writes = {'prep_start_session', 'prep_log_performance', 'prep_add_custom_item', 'prep_save_profile',
                       'prep_get_interview_brief', 'prep_mark_phase'}
        self.assertEqual(hints['prep_delete_profile'], (False, True))
        for name, (read_only, destructive) in hints.items():
            if name in prep_writes:
                self.assertEqual((read_only, destructive), (False, False), name)
            elif name not in ('propose_changes', 'apply_proposal', 'undo_proposal', 'prep_delete_profile'):
                self.assertEqual((read_only, destructive), (True, False), name)
        # Descriptions say what the tool does; they don't instruct the model
        for t in tools.values():
            for phrase in ('Never call', 'Show the summary', 'get an explicit yes', 'user saying yes'):
                self.assertNotIn(phrase, t['description'], t['name'])

    def test_batch(self):
        body = [{'jsonrpc': '2.0', 'id': 1, 'method': 'ping'}, {'jsonrpc': '2.0', 'method': 'notifications/x'}]
        r = self.client.post('/mcp', json.dumps(body), content_type='application/json',
                             HTTP_AUTHORIZATION=f'Bearer {self.token}')
        self.assertEqual(len(r.json()), 1)


class ReadToolsTest(MCPBase):
    def setUp(self):
        super().setUp()
        self.install_plan()

    def test_fitness_reads(self):
        prof, _ = self.tool('get_fitness_profile')
        self.assertEqual(prof['targets']['kcal'], 2350)
        plan, _ = self.tool('get_plan')
        self.assertEqual(plan['current_week'], 1)
        self.assertEqual(plan['today']['kind'], 'session')
        self.assertTrue(any(i['exercise'] == 'band_squat' for b in plan['today']['blocks'] for i in b['items']))
        ex, _ = self.tool('get_exercises', {'pattern': 'squat', 'equipment': ['band_loop', 'band_tube']})
        self.assertTrue(all(e['pattern'] == 'squat' for e in ex['exercises']))
        today, _ = self.tool('get_today')
        self.assertEqual(today['date'], WED.isoformat())
        self.assertTrue(any(f['kind'] == 'activity' for f in today['fitness']))

    def test_private_items_stay_hidden(self):
        Habit.objects.create(user=self.user, habit='Secret', identity='x', is_private=True, frequency=[])
        Habit.objects.create(user=self.user, habit='Read', identity='reader', frequency=[0, 2])
        names = [h['habit'] for h in self.tool('list_habits')[0]['habits']]
        self.assertIn('Read', names)
        self.assertNotIn('Secret', names)
        m = Metric.objects.create(user=self.user, name='Private tracker', is_private=True)
        from board import metrics as mx
        mx.log_entry(m, value=3)
        logs, _ = self.tool('get_logs')
        self.assertFalse(any(e['tracker'] == 'Private tracker' for e in logs['tracker_entries']))

    def test_logs_insights_lists(self):
        RoutineEntry.objects.create(user=self.user, routine_type='workday', title='Deep work', time=time(9))
        Task.objects.create(user=self.user, task_name='Pay rent')
        self.assertEqual(self.tool('list_routines')[0]['workday'][0]['title'], 'Deep work')
        self.assertEqual(self.tool('list_tasks')[0]['todos'][0]['task_name'], 'Pay rent')
        ins, _ = self.tool('get_insights')
        self.assertIn('habits', ins)
        self.assertIn('minutes_by_start_hour', ins['focus'])
        _, res = self.tool('get_logs', {'from': '2026-01-01', 'to': '2026-12-01'})
        self.assertTrue(res['isError'])


class ProposalTest(MCPBase):
    def setUp(self):
        super().setUp()
        self.install_plan()
        self.habit = Habit.objects.create(user=self.user, habit='Read 10 pages', identity='reader',
                                          frequency=[0, 1, 2, 3, 4, 5, 6])
        self.task = Task.objects.create(user=self.user, task_name='Pay rent')
        self.block = RoutineEntry.objects.create(user=self.user, routine_type='workday', title='Deep work', time=time(9))

    def propose(self, changes):
        out, res = self.tool('propose_changes', {'changes': changes})
        return out

    def test_propose_changes_nothing_then_apply_and_undo(self):
        p = self.propose([
            {'type': 'task.create', 'task_name': 'Book dentist', 'deadline': '2026-12-10'},
            {'type': 'task.update', 'id': self.task.id, 'is_done': True},
            {'type': 'habit.update', 'id': self.habit.id, 'frequency': ['Mon', 'Wed', 'Fri'], 'notify_at': '21:00',
             'subtasks': ['Open the book', {'name': 'Read', 'target': '10 pages'}]},
            {'type': 'routine.move_block', 'id': self.block.id, 'time': '10:30'},
            {'type': 'routine.resize_block', 'id': self.block.id, 'duration_min': 90},
            {'type': 'routine.add_block', 'routine_type': 'holiday', 'title': 'Long walk', 'time': '07:00'},
        ])
        self.assertTrue(p['valid'], p)
        self.assertIn('Add todo “Book dentist”', p['summary'])
        self.assertIn('Mon, Wed, Fri', p['summary'])
        self.assertFalse(Task.objects.filter(task_name='Book dentist').exists())     # nothing changed yet
        self.assertIsNotNone(Proposal.objects.get(pk=p['proposal_id']).client_id)   # proposing app recorded
        out, _ = self.tool('apply_proposal', {'proposal_id': p['proposal_id']})
        self.assertTrue(out['applied'])
        self.habit.refresh_from_db()
        self.assertEqual(self.habit.frequency, [0, 2, 4])
        self.assertEqual(list(self.habit.steps.values_list('name', flat=True)), ['Open the book', 'Read'])
        self.assertTrue(Task.objects.get(pk=self.task.pk).is_done)
        self.assertEqual(RoutineEntry.objects.get(pk=self.block.pk).time, time(10, 30))
        self.assertEqual(RoutineEntry.objects.get(pk=self.block.pk).duration_min, 90)
        self.assertTrue(RoutineEntry.objects.filter(title='Long walk').exists())
        # Applies once
        _, res = self.tool('apply_proposal', {'proposal_id': p['proposal_id']})
        self.assertTrue(res['isError'])
        # Undo from settings restores everything
        r = self.client.post(f'/board/api/integrations/ai/changes/{p["proposal_id"]}/undo/')
        self.assertEqual(r.status_code, 200, r.content)
        self.habit.refresh_from_db()
        self.assertEqual(self.habit.frequency, [0, 1, 2, 3, 4, 5, 6])
        self.assertEqual(HabitStep.objects.filter(habit=self.habit).count(), 0)
        self.assertFalse(Task.objects.get(pk=self.task.pk).is_done)
        self.assertTrue(Task.objects.get(task_name='Book dentist').is_deleted)
        self.assertEqual(RoutineEntry.objects.get(pk=self.block.pk).time, time(9))
        self.assertIsNone(RoutineEntry.objects.get(pk=self.block.pk).duration_min)
        self.assertFalse(RoutineEntry.objects.filter(title='Long walk').exists())
        self.assertEqual(Proposal.objects.get(pk=p['proposal_id']).status, ProposalStatus.UNDONE)

    def test_invalid_change_rejects_whole_proposal(self):
        p = self.propose([{'type': 'task.create', 'task_name': 'ok'},
                          {'type': 'habit.update', 'id': 99999, 'habit': 'x'}])
        self.assertFalse(p['valid'])
        self.assertIn('not found', p['changes'][1]['error'])
        _, res = self.tool('apply_proposal', {'proposal_id': p['proposal_id']})
        self.assertTrue(res['isError'])
        self.assertFalse(Task.objects.filter(task_name='ok').exists())

    def test_expires_after_30_minutes(self):
        p = self.propose([{'type': 'task.delete', 'id': self.task.id}])
        Proposal.objects.filter(pk=p['proposal_id']).update(expires_at=timezone.now() - timedelta(seconds=1))
        _, res = self.tool('apply_proposal', {'proposal_id': p['proposal_id']})
        self.assertTrue(res['isError'])
        self.assertIn('expired', res['content'][0]['text'])

    def test_other_users_items_are_invisible(self):
        other = User.objects.create_user('o', 'o@example.com', 'pw')
        t = Task.objects.create(user=other, task_name='theirs')
        p = self.propose([{'type': 'task.delete', 'id': t.id}])
        self.assertFalse(p['valid'])
        p2 = Proposal.objects.create(user=other, changes=[], expires_at=timezone.now() + timedelta(minutes=5))
        _, res = self.tool('apply_proposal', {'proposal_id': str(p2.id)})
        self.assertTrue(res['isError'])

    def test_habit_pause_and_fitness_habits_protected(self):
        p = self.propose([{'type': 'habit.pause', 'id': self.habit.id}])
        self.tool('apply_proposal', {'proposal_id': p['proposal_id']})
        self.assertEqual(Habit.objects.get(pk=self.habit.pk).status, HabitStatus.PAUSED)
        self.tool('undo_proposal', {'proposal_id': p['proposal_id']})
        self.assertEqual(Habit.objects.get(pk=self.habit.pk).status, HabitStatus.ACTIVE)
        bad = self.propose([{'type': 'habit.update', 'id': self.activity.id, 'habit': 'x'}])
        self.assertIn('fitness habits follow the plan', bad['changes'][0]['error'])

    def ex(self, id, pattern='squat', equipment=('band_tube',), settings=('home', 'gym'), **kw):
        return Exercise.objects.create(id=id, name=id.replace('_', ' ').title(), pattern=pattern,
                                       primary_muscles=kw.pop('muscles', ['quads', 'glutes']), equipment=list(equipment),
                                       settings=list(settings), intensity=kw.pop('intensity', 'heavy'), **kw)

    def test_plan_swap_validated_against_profile_and_rules(self):
        from fitness.models import FitnessProfile
        FitnessProfile.objects.filter(user=self.user).update(equipment=['band_tube', 'door_anchor', 'mat'], setting='home')
        self.ex('test_barbell_squat', equipment=['barbell'], settings=['gym'])
        missing = self.propose([{'type': 'plan.swap_exercise', 'from': 'band_squat', 'to': 'test_barbell_squat'}])
        self.assertFalse(missing['valid'])
        self.assertIn('equipment', missing['changes'][0]['error'])
        unknown = self.propose([{'type': 'plan.swap_exercise', 'from': 'band_squat', 'to': 'no_such_move'}])
        self.assertIn('unknown exercise', unknown['changes'][0]['error'])
        self.ex('test_band_squat', intensity='heavy')
        ok = self.propose([{'type': 'plan.swap_exercise', 'from': 'band_squat', 'to': 'test_band_squat'}])
        self.assertTrue(ok['valid'], ok)
        self.tool('apply_proposal', {'proposal_id': ok['proposal_id']})
        self.assertEqual(Program.objects.get(pk=self.program.pk).overrides['band_squat'], 'test_band_squat')
        keys = set(HabitStep.objects.filter(habit=self.activity).values_list('key', flat=True))
        self.assertIn('ex:test_band_squat', keys)
        self.tool('undo_proposal', {'proposal_id': ok['proposal_id']})
        self.assertNotIn('band_squat', Program.objects.get(pk=self.program.pk).overrides)
        FitnessProfile.objects.filter(user=self.user).update(health_flags=['knee'])
        self.ex('test_knee_squat', contraindications=['knee'])
        unsafe = self.propose([{'type': 'plan.swap_exercise', 'from': 'band_squat', 'to': 'test_knee_squat'}])
        self.assertFalse(unsafe['valid'])
        self.assertIn('knee', unsafe['changes'][0]['error'])

    def test_plan_hard_rule_breach_rejected(self):
        # Swapping the row (pull) for a press (push) throws push/pull balance off by more than 20%
        from fitness.models import FitnessProfile
        FitnessProfile.objects.filter(user=self.user).update(equipment=['band_tube', 'door_anchor', 'mat'], setting='home')
        p = self.propose([{'type': 'plan.swap_exercise', 'from': 'band_row', 'to': 'band_overhead_press'}])
        self.assertFalse(p['valid'])
        self.assertIn('breaks a plan rule', p['changes'][0]['error'])

    def test_plan_move_day_dose_and_repeat(self):
        wed = DayTemplate.objects.filter(phase__program=self.program, weekday=2).first()
        p = self.propose([{'type': 'plan.move_day', 'from_weekday': 'Wednesday', 'to_weekday': 3},
                          {'type': 'plan.set_dose', 'exercise': 'band_squat', 'reps': [12, 15]},
                          {'type': 'plan.repeat_phase'}])
        self.assertTrue(p['valid'], p)
        start = self.program.start_date
        self.tool('apply_proposal', {'proposal_id': p['proposal_id']})
        wed.refresh_from_db()
        self.assertEqual(wed.weekday, 3)
        items = [i for d in DayTemplate.objects.filter(phase__program=self.program) for b in d.blocks
                 for i in b['items'] if i.get('exercise') == 'band_squat']
        self.assertTrue(items and all(i['reps'] == [12, 15] for i in items))
        self.assertEqual(Program.objects.get(pk=self.program.pk).start_date, start + timedelta(days=7))
        self.tool('undo_proposal', {'proposal_id': p['proposal_id']})
        wed.refresh_from_db()
        self.assertEqual(wed.weekday, 2)
        self.assertEqual(Program.objects.get(pk=self.program.pk).start_date, start)

    def test_undo_window(self):
        p = self.propose([{'type': 'task.delete', 'id': self.task.id}])
        self.tool('apply_proposal', {'proposal_id': p['proposal_id']})
        Proposal.objects.filter(pk=p['proposal_id']).update(applied_at=timezone.now() - timedelta(days=8))
        _, res = self.tool('undo_proposal', {'proposal_id': p['proposal_id']})
        self.assertTrue(res['isError'])
        d = self.client.get('/board/api/integrations/ai/').json()['data']
        self.assertFalse(d['changes'][0]['can_undo'])
