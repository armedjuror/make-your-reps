from datetime import date
from decimal import Decimal

from board import metrics as mx
from board.models import HabitLog, Metric, MetricEntry
from board.tests import Base, TODAY, at
from board.views import _compute_productivity_score

JSON = 'application/json'


class TrackerPeriodTests(Base):
    """TODAY is Thursday 5 November 2026."""

    def make(self, **kw):
        defaults = dict(user=self.user, name='Books', unit='books', kind='additive', target=24,
                        period='yearly', quick_steps=[1])
        defaults.update(kw)
        return Metric.objects.create(**defaults)

    def entry(self, m, day, value, hour=10):
        return MetricEntry.objects.create(metric=m, date=day, at=at(hour, day=day), value=value)

    def get(self, m):
        return self.client.get(f'/board/api/metrics/{m.id}/').json()['data']

    def test_period_bounds(self):
        expect = {
            'daily': (TODAY, TODAY),
            'weekly': (date(2026, 11, 2), date(2026, 11, 8)),
            'monthly': (date(2026, 11, 1), date(2026, 11, 30)),
            'quarterly': (date(2026, 10, 1), date(2026, 12, 31)),
            'yearly': (date(2026, 1, 1), date(2026, 12, 31)),
        }
        for period, bounds in expect.items():
            self.assertEqual(mx.period_bounds(Metric(period=period), TODAY), bounds, period)
        self.assertEqual(mx.period_bounds(Metric(period='monthly'), date(2026, 12, 31))[1], date(2026, 12, 31))
        fortnight = Metric(period='biweekly', created_at=at(9, day=date(2026, 10, 21)))
        self.assertEqual(mx.period_bounds(fortnight, TODAY), (date(2026, 11, 2), date(2026, 11, 15)))

    def test_total_adds_up_within_its_period(self):
        m = self.make()
        self.entry(m, date(2025, 12, 30), 7)
        self.entry(m, date(2026, 2, 1), 2)
        self.entry(m, TODAY, 1)
        d = self.get(m)
        self.assertEqual((d['period'], d['today'], d['previous'], d['entries_in_period']),
                         ('yearly', 3.0, 7.0, 2))

    def test_balance_carries_forward_and_compares_with_last_period(self):
        m = self.make(name='Debt', kind='single', period='monthly', direction='at_most', target=0)
        self.entry(m, date(2026, 9, 3), 500000)
        self.entry(m, date(2026, 10, 4), 450000)
        d = self.get(m)
        self.assertEqual((d['today'], d['previous'], d['start_value'], d['entries_in_period']),
                         (450000.0, 450000.0, 500000.0, 0))

    def test_ever_balance_takes_amounts_over_ten_lakh(self):
        m = self.make(name='Savings', kind='single', period='ever', target=5000000, quick_steps=[])
        self.entry(m, date(2026, 3, 1), 1200000)
        r = self.client.post(f'/board/api/metrics/{m.id}/log/', {'value': 2500000}, content_type=JSON)
        self.assertEqual(r.status_code, 201, r.content)
        d = r.json()['data']
        self.assertEqual((d['today'], d['previous']), (2500000.0, 1200000.0))

    def test_undo_and_entries_cover_the_whole_period(self):
        m = self.make(period='monthly')
        self.entry(m, date(2026, 11, 2), 1)
        rows = self.client.get(f'/board/api/metrics/{m.id}/entries/').json()['data']['entries']
        self.assertEqual(len(rows), 1)
        self.client.delete(f'/board/api/metrics/{m.id}/log/')
        self.assertFalse(MetricEntry.objects.exists())

    def test_longer_trackers_stay_out_of_the_day_score_and_habits(self):
        before = _compute_productivity_score(self.user.id, TODAY)['breakdown']['trackers_due']
        m = self.make(target=1)
        h = self.habit(user=self.user, habit='Read', identity='r', metric=m)
        self.client.post(f'/board/api/metrics/{m.id}/log/', {'value': 1}, content_type=JSON)
        self.assertEqual(_compute_productivity_score(self.user.id, TODAY)['breakdown']['trackers_due'], before)
        self.assertFalse(HabitLog.objects.filter(habit=h, is_done=True).exists())

    def test_reminder_only_on_the_last_day_of_the_period(self):
        m = self.make(period='weekly')
        self.assertIsNone(mx.reminder_due(m, TODAY, []))
        sunday = date(2026, 11, 8)
        self.assertFalse(mx.reminder_due(m, sunday, []))
        self.assertTrue(mx.reminder_due(m, sunday, [self.entry(m, TODAY, 1)]))

    def test_insights_give_one_point_per_period(self):
        m = self.make(period='monthly', target=2)
        self.entry(m, date(2026, 9, 10), 1)
        self.entry(m, TODAY, 2)
        data = self.client.get(f'/board/api/metrics/{m.id}/insights/?days=14').json()['data']
        self.assertEqual([(p['date'], p['value']) for p in data['daily']],
                         [('2026-09-01', 1.0), ('2026-10-01', 0.0), ('2026-11-01', 2.0)])

    def test_period_is_set_through_the_api_and_built_ins_stay_daily(self):
        r = self.client.post('/board/api/metrics/', {'name': 'Debt', 'kind': 'single', 'period': 'ever',
                                                     'direction': 'at_most', 'target': 0}, content_type=JSON)
        self.assertEqual(r.json()['data']['period'], 'ever', r.content)
        self.assertEqual(Metric.objects.get(name='Debt').target, Decimal('0'))
        sleep = mx.ensure_sleep_metric(self.user.id)
        r = self.client.put(f'/board/api/metrics/{sleep.id}/', {'period': 'yearly'}, content_type=JSON)
        self.assertEqual(r.status_code, 400)
