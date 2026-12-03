from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from board.models import Achievement, Feedback, UserAchievement, UserDetail
from console import jobs
from console.models import AdminAction, JobRun
from main.models import Config, ErrorLog
from squads import flags
from squads.models import Board, BoardMembership, Challenge, Event, Report, UserPlan


def _user(name, days_ago=0, **kw):
    u = User.objects.create_user(name, f'{name}@x.com', 'pw', **kw)
    User.objects.filter(pk=u.pk).update(date_joined=timezone.now() - timedelta(days=days_ago))
    u.refresh_from_db()
    UserDetail.objects.get_or_create(user=u)
    return u


class ConsoleTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.admin = _user('root', 30, is_staff=True, is_superuser=True)
        self.ana = _user('ana', 10)
        self.client.force_login(self.admin)

    def post(self, url, data):
        return self.client.post(url, data, HTTP_REFERER='/internal/')


class AccessTests(TestCase):
    PAGES = ['/internal/', '/internal/users/', '/internal/flags/', '/internal/jobs/', '/internal/exercises/']

    def test_anonymous_redirects_to_login(self):
        for url in self.PAGES:
            res = self.client.get(url)
            self.assertEqual(res.status_code, 302, url)
            self.assertIn('/admin/login/?next=', res['Location'])

    def test_non_superuser_forbidden(self):
        self.client.force_login(_user('bob'))
        for url in self.PAGES:
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.assertEqual(self.client.post('/internal/flags/action/', {'name': 'squads', 'value': 'off'}).status_code, 403)
        self.assertTrue(flags.enabled('squads'))


class PagesRenderTests(ConsoleTestCase):
    def setUp(self):
        super().setUp()
        squad = Board.objects.create(type='squad', name='Gym bros', owner=self.ana)
        BoardMembership.objects.get_or_create(board=squad, user=self.ana, defaults={'role': 'owner'})
        cboard = Board.objects.create(type='challenge', name='30 days', owner=self.ana)
        Challenge.objects.create(board=cboard, host=self.ana, title='30 day pushups', visibility='public',
                                 start_date=timezone.localdate(), end_date=timezone.localdate() + timedelta(days=30))
        Feedback.objects.create(user=self.ana, type='bug', subject='Timer stuck', message='It froze')
        Report.objects.create(reporter=self.ana, target_type='squad', target_id=squad.id, reason='spam')
        ErrorLog.objects.create(request='GET /x', ip_address='1.1.1.1', user_agent='ua', error='KeyError: x\nmore', traceback='tb')
        UserPlan.objects.create(user=self.ana, plan='pro', paid_until=timezone.now() + timedelta(days=3), upgrade_trigger='squads_owned')
        Event.objects.create(user=self.ana, name='limit_blocked', props={'trigger': 'squads_owned', 'limit': 1})
        a = Achievement.objects.create(key='first', name='First rep', description='d', icon='fa-star')
        UserAchievement.objects.create(user=self.ana, achievement=a)
        AdminAction.objects.create(actor=self.admin, action='plan.set', target=f'user:{self.ana.id}')

    def test_every_page_renders(self):
        pages = ['/internal/', '/internal/analytics/growth/', '/internal/analytics/adoption/', '/internal/analytics/usage/',
                 '/internal/users/', f'/internal/users/{self.ana.id}/', '/internal/users/?q=ana&plan=pro&sort=points',
                 '/internal/plans/', '/internal/squads/', '/internal/squads/?q=Gym', '/internal/inbox/feedback/',
                 '/internal/inbox/feedback/?status=all&type=bug', '/internal/inbox/reports/', '/internal/inbox/uninstalls/',
                 '/internal/comms/', '/internal/badges/', '/internal/flags/', '/internal/errors/', '/internal/errors/?q=KeyError',
                 '/internal/jobs/', '/internal/audit/', '/internal/exercises/']
        for url in pages:
            res = self.client.get(url)
            self.assertEqual(res.status_code, 200, url)
            self.assertContains(res, 'nav-link', msg_prefix=url)

    def test_content_and_attention_counts(self):
        res = self.client.get('/internal/')
        for text in ('open report', 'new feedback', 'open error', 'ending within 7 days'):
            self.assertContains(res, text)
        self.assertContains(self.client.get('/internal/plans/'), 'squads_owned')
        self.assertContains(self.client.get('/internal/inbox/reports/'), 'Gym bros')
        self.assertContains(self.client.get('/internal/squads/'), '30 day pushups')
        self.assertContains(self.client.get('/internal/badges/'), 'First rep')
        self.assertContains(self.client.get(f'/internal/users/{self.ana.id}/'), 'Gym bros')


class UserActionTests(ConsoleTestCase):
    def url(self):
        return f'/internal/users/{self.ana.id}/action/'

    def test_set_plan_extend_and_audit(self):
        self.post(self.url(), {'op': 'set_plan', 'plan': 'pro', 'paid_until': '2030-01-31'})
        state = UserPlan.objects.get(user=self.ana)
        self.assertEqual(state.plan, 'pro')
        self.assertEqual(timezone.localtime(state.paid_until).date().isoformat(), '2030-01-31')
        before = state.paid_until
        self.post(self.url(), {'op': 'extend', 'days': '10'})
        state.refresh_from_db()
        self.assertEqual(state.paid_until - before, timedelta(days=10))
        self.assertEqual(list(AdminAction.objects.filter(target=f'user:{self.ana.id}').values_list('action', flat=True)),
                         ['plan.extend', 'plan.set'])

    def test_comp_plan_and_free_clears_date(self):
        self.post(self.url(), {'op': 'set_plan', 'plan': 'squad', 'paid_until': ''})
        self.assertIsNone(UserPlan.objects.get(user=self.ana).paid_until)
        self.post(self.url(), {'op': 'set_plan', 'plan': 'free', 'paid_until': '2030-01-01'})
        state = UserPlan.objects.get(user=self.ana)
        self.assertEqual((state.plan, state.paid_until), ('free', None))

    def test_rejects_unknown_plan(self):
        self.post(self.url(), {'op': 'set_plan', 'plan': 'platinum'})
        self.assertFalse(UserPlan.objects.filter(user=self.ana).exists())

    def test_verify_host_toggles(self):
        self.post(self.url(), {'op': 'verify_host'})
        self.assertTrue(UserPlan.objects.get(user=self.ana).verified_host)
        self.post(self.url(), {'op': 'verify_host'})
        self.assertFalse(UserPlan.objects.get(user=self.ana).verified_host)

    def test_deactivate_signs_out_and_reactivate(self):
        other = self.client_class()
        other.force_login(self.ana)
        self.post(self.url(), {'op': 'deactivate'})
        self.ana.refresh_from_db()
        self.assertFalse(self.ana.is_active)
        self.assertEqual(other.get('/internal/').status_code, 302)   # session gone
        self.post(self.url(), {'op': 'reactivate'})
        self.ana.refresh_from_db()
        self.assertTrue(self.ana.is_active)

    def test_cannot_deactivate_self(self):
        self.post(f'/internal/users/{self.admin.id}/action/', {'op': 'deactivate'})
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)

    def test_get_not_allowed(self):
        self.assertEqual(self.client.get(self.url()).status_code, 405)


class FlagTests(ConsoleTestCase):
    def test_override_and_reset(self):
        self.assertTrue(flags.enabled('challenges'))
        self.post('/internal/flags/action/', {'name': 'challenges', 'value': 'off'})
        self.assertFalse(flags.enabled('challenges'))
        self.assertEqual(Config.objects.get(key='flag_challenges').value, 'off')
        self.post('/internal/flags/action/', {'name': 'challenges', 'value': 'default'})
        self.assertTrue(flags.enabled('challenges'))
        self.assertFalse(Config.objects.filter(key='flag_challenges').exists())
        self.assertEqual(AdminAction.objects.filter(action__startswith='flag.').count(), 2)

    def test_unknown_flag_rejected(self):
        self.post('/internal/flags/action/', {'name': 'nope', 'value': 'on'})
        self.assertFalse(Config.objects.filter(key='flag_nope').exists())

    def test_cache_cleared_when_config_saved_elsewhere(self):
        self.assertTrue(flags.enabled('share'))          # warms the cache
        Config.objects.create(key='flag_share', value='off')   # e.g. Django admin
        self.assertFalse(flags.enabled('share'))
        with self.assertNumQueries(0):
            flags.enabled('share')

    @override_settings(FEATURE_FLAGS={'focus': False})
    def test_env_default(self):
        flags.clear_cache()
        self.assertFalse(flags.enabled('focus'))
        self.assertFalse(flags.default('focus'))


class InboxActionTests(ConsoleTestCase):
    def test_feedback_status_and_note(self):
        f1 = Feedback.objects.create(user=self.ana, subject='a', message='m')
        f2 = Feedback.objects.create(user=self.ana, subject='b', message='m')
        self.post('/internal/inbox/feedback/action/', {'ids': [f1.id, f2.id], 'status': 'done'})
        self.assertEqual(set(Feedback.objects.values_list('status', flat=True)), {'done'})
        self.post('/internal/inbox/feedback/action/', {'ids': [f1.id], 'status': 'planned', 'note': 'next sprint'})
        f1.refresh_from_db()
        self.assertEqual((f1.status, f1.note), ('planned', 'next sprint'))

    def test_report_status(self):
        r = Report.objects.create(reporter=self.ana, target_type='user', target_id=self.ana.id, reason='x')
        self.post(f'/internal/inbox/reports/{r.id}/action/', {'status': 'dismissed'})
        r.refresh_from_db()
        self.assertEqual(r.status, 'dismissed')

    def test_errors_bulk_and_by_group(self):
        mk = lambda err: ErrorLog.objects.create(request='r', ip_address='1.1.1.1', user_agent='u', error=err, traceback='t')
        a, b, c = mk('KeyError: x\n1'), mk('KeyError: x\n2'), mk('ValueError: y')
        self.post('/internal/errors/action/', {'match': 'KeyError: x', 'status': 'solved'})
        self.assertEqual(list(ErrorLog.objects.filter(status='solved').order_by('id').values_list('id', flat=True)), [a.id, b.id])
        self.post('/internal/errors/action/', {'ids': [c.id], 'status': 'ignored'})
        c.refresh_from_db()
        self.assertEqual(c.status, 'ignored')

    def test_squad_archive_and_challenge_end(self):
        squad = Board.objects.create(type='squad', name='S', owner=self.ana)
        self.post('/internal/squads/action/', {'op': 'archive', 'board_id': squad.id})
        squad.refresh_from_db()
        self.assertEqual(squad.status, 'archived')
        cb = Board.objects.create(type='challenge', name='C', owner=self.ana)
        ch = Challenge.objects.create(board=cb, title='C', visibility='public', start_date=timezone.localdate(),
                                      end_date=timezone.localdate())
        self.post('/internal/squads/action/', {'op': 'unlist_challenge', 'challenge_id': ch.id})
        self.post('/internal/squads/action/', {'op': 'end_challenge', 'challenge_id': ch.id})
        ch.refresh_from_db()
        self.assertEqual((ch.visibility, ch.ended), ('squad', True))
        # personal boards can't be archived from here
        personal = Board.personal_for(self.ana)
        res = self.post('/internal/squads/action/', {'op': 'archive', 'board_id': personal.id})
        self.assertEqual(res.status_code, 404)


class JobHealthTests(ConsoleTestCase):
    def fake_task(self, name):
        task = mock.Mock(**{'request.id': 'abc'})
        task.name = name
        return task

    def test_signals_record_success_and_failure(self):
        t = self.fake_task('board.tasks.close_days')
        jobs.on_prerun(sender=t, task_id='abc', task=t)
        jobs.on_success(sender=t)
        run = JobRun.objects.get(task='board.tasks.close_days')
        self.assertEqual((run.runs, run.failures), (1, 0))
        self.assertIsNotNone(run.last_success_at)
        jobs.on_failure(sender=t, task_id='abc', exception=RuntimeError('db down'))
        run.refresh_from_db()
        self.assertEqual((run.runs, run.failures), (2, 1))
        self.assertIn('db down', run.last_error)
        states = {r['task']: r['state'] for r in jobs.job_rows()}
        self.assertEqual(states['board.tasks.close_days'], 'failing')

    def test_overdue_and_never(self):
        from django_celery_beat.models import IntervalSchedule, PeriodicTask
        every5 = IntervalSchedule.objects.create(every=5, period='minutes')
        PeriodicTask.objects.create(name='late', task='x.late', interval=every5,
                                    last_run_at=timezone.now() - timedelta(hours=3))
        PeriodicTask.objects.create(name='fresh', task='x.fresh', interval=every5, last_run_at=timezone.now())
        JobRun.objects.create(task='x.late', last_success_at=timezone.now() - timedelta(hours=3), runs=1)
        states = {r['task']: r['state'] for r in jobs.job_rows()}
        self.assertEqual(states['x.late'], 'overdue')
        self.assertEqual(states['x.fresh'], 'never')
        self.assertContains(self.client.get('/internal/jobs/'), 'overdue')

    def test_toggle_schedule(self):
        from django_celery_beat.models import IntervalSchedule, PeriodicTask
        pt = PeriodicTask.objects.create(name='j', task='x.j', interval=IntervalSchedule.objects.create(every=1, period='hours'))
        self.post('/internal/jobs/action/', {'pt_id': pt.id, 'op': 'disable'})
        pt.refresh_from_db()
        self.assertFalse(pt.enabled)

    def test_run_now_reports_broker_errors(self):
        from django_celery_beat.models import IntervalSchedule, PeriodicTask
        pt = PeriodicTask.objects.create(name='j', task='x.j', interval=IntervalSchedule.objects.create(every=1, period='hours'))
        with mock.patch('StepsWeb.celery.app.send_task', side_effect=OSError('no broker')):
            res = self.client.post('/internal/jobs/action/', {'pt_id': pt.id, 'op': 'run'}, follow=True)
        self.assertContains(res, 'no broker')
        with mock.patch('StepsWeb.celery.app.send_task') as send:
            self.client.post('/internal/jobs/action/', {'pt_id': pt.id, 'op': 'run'})
        send.assert_called_once()
