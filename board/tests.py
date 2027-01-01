from datetime import date, datetime, time, timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone
import re
from django.core import mail
from django.core.cache import cache
from board import privacy
from board.models import TimelineEvent, TimelineEventType, UserDetail

from board import metrics as mx
from board.days import resolve_day
from board.models import (
    TimelineEvent,
    BlockLog, DailyData, DayPlan, DaySummary, Habit, HabitLog, Metric, MetricEntry, RoutineEntry, Tier,
    UserDetail,
)
from board.streaks import StreakContext, close_day, close_pending_days, compute_global_streak, habit_streaks

TODAY = date(2026, 11, 5)   # a Thursday
NOW = timezone.make_aware(datetime(2026, 11, 5, 10, 0))


def at(h, m=0, day=TODAY):
    return timezone.make_aware(datetime.combine(day, time(h, m)))


class Base(TestCase):
    def setUp(self):
        patcher = mock.patch('django.utils.timezone.now', return_value=NOW)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.user = User.objects.create_user('ajwad', 'a@example.com', 'pw')
        self.other = User.objects.create_user('other', 'o@example.com', 'pw')
        self.detail = UserDetail.objects.create(user=self.user)
        UserDetail.objects.create(user=self.other)
        self.client.force_login(self.user)

    def entry(self, title, hh, mm=0, tier=Tier.ANCHOR, rtype='workday', fixed=False, user=None,
              old=True, **kw):
        e = RoutineEntry.objects.create(
            user=user or self.user, routine_type=rtype, title=title, time=time(hh, mm),
            tier=tier, fixed_time=fixed, **kw)
        if old:   # auto_now_add stamps the frozen NOW; a routine block normally predates today
            RoutineEntry.objects.filter(pk=e.pk).update(created_at=NOW - timedelta(days=30))
            e.refresh_from_db()
        return e

    def habit(self, created_at=None, **kw):
        h = Habit.objects.create(**kw)
        Habit.objects.filter(pk=h.pk).update(created_at=created_at or NOW - timedelta(days=30))
        h.refresh_from_db()
        return h

    def routine(self):
        self.wake = self.entry('Wake', 5, tier=Tier.ESSENTIAL, fixed=True)
        self.dsa = self.entry('DSA', 7, tier=Tier.ANCHOR)
        self.read = self.entry('Reading', 8, tier=Tier.FLEXIBLE)
        self.office = self.entry('Office', 9, 30, tier=Tier.ESSENTIAL, fixed=True)
        self.game = self.entry('Games', 12, tier=Tier.FLEXIBLE)

    def log(self, entry, status, day=TODAY):
        return BlockLog.objects.create(user=self.user, date=day, entry=entry, title=entry.title,
                                       scheduled_time=entry.time, tier=entry.tier, status=status)


class ResolveDayTests(Base):
    def test_default_follows_weekday_rule_and_normal_mode(self):
        r = resolve_day(self.user, TODAY, now=NOW)
        self.assertEqual((r['template'], r['mode'], r['is_default']), ('workday', 'normal', True))
        sat = resolve_day(self.user, date(2026, 11, 7), now=NOW)
        self.assertEqual(sat['template'], 'holiday')

    def test_night_shift_blocks_after_midnight_belong_to_the_same_day(self):
        from datetime import time as t
        self.detail.day_start = t(14, 0)   # a night-duty day: 14:00 to 14:00
        self.detail.save()
        self.entry('Start shift', 22)
        self.entry('Break', 2)
        self.entry('End shift', 6)
        blocks = resolve_day(self.user, TODAY, now=NOW)['blocks']
        self.assertEqual([b['title'] for b in blocks], ['Start shift', 'Break', 'End shift'])
        self.assertEqual(blocks[1]['timestamp'].date(), date(2026, 11, 6))

    def test_weekend_days_are_a_user_setting(self):
        self.detail.weekend_days = [4, 5]
        self.detail.save()
        self.assertEqual(resolve_day(self.user, date(2026, 11, 6), now=NOW)['template'], 'holiday')
        self.assertEqual(resolve_day(self.user, date(2026, 11, 8), now=NOW)['template'], 'workday')

    def test_modes_show_the_right_tiers(self):
        self.routine()
        titles = lambda r: [b['title'] for b in r['blocks']]
        self.assertEqual(len(titles(resolve_day(self.user, TODAY, now=NOW))), 5)
        DayPlan.objects.create(user=self.user, date=TODAY, template='workday', mode='light')
        self.assertEqual(titles(resolve_day(self.user, TODAY, now=NOW)), ['Wake', 'DSA', 'Office'])
        DayPlan.objects.filter(user=self.user).update(mode='disrupted')
        self.assertEqual(titles(resolve_day(self.user, TODAY, now=NOW)), ['Wake', 'Office'])

    def test_disrupted_without_essentials_falls_back_to_first_anchor(self):
        self.entry('DSA', 7)
        DayPlan.objects.create(user=self.user, date=TODAY, template='workday', mode='disrupted')
        r = resolve_day(self.user, TODAY, now=NOW)
        self.assertEqual(r['warning'], 'no_essential')
        self.assertEqual([b['title'] for b in r['blocks']], ['DSA'])

    def test_missed_is_derived_after_block_end_plus_grace(self):
        self.routine()
        r = resolve_day(self.user, TODAY, now=NOW)   # 10:00; Reading (08:00-09:30) ended > 30 min ago
        status = {b['title']: b['status'] for b in r['blocks']}
        self.assertEqual(status['DSA'], 'missed')       # 07:00-08:00, 30 min grace long gone
        self.assertEqual(status['Reading'], 'pending')   # 08:00-09:30, grace ends exactly now
        self.assertEqual(status['Games'], 'pending')

    def test_block_added_after_its_own_time_is_not_missed_today(self):
        late = self.entry('Stretch', 6, old=False)   # created "now" (10:00), after 06:00
        r = resolve_day(self.user, TODAY, now=NOW)
        self.assertEqual({b['title']: b['status'] for b in r['blocks']}['Stretch'], 'pending')

    def test_day_met_needs_all_essentials_and_half_the_anchors(self):
        self.routine()
        self.entry('Gym', 18)
        r = resolve_day(self.user, TODAY, now=NOW)
        self.assertFalse(r['met'])
        self.log(self.wake, 'done'); self.log(self.office, 'done')
        self.assertFalse(resolve_day(self.user, TODAY, now=NOW)['met'])     # 0 of 2 anchors
        self.log(self.dsa, 'done')
        self.assertTrue(resolve_day(self.user, TODAY, now=NOW)['met'])      # 1 of 2

    def test_skipped_anchor_leaves_the_denominator_but_skipped_essential_fails(self):
        self.routine()
        self.log(self.wake, 'done'); self.log(self.office, 'done'); self.log(self.dsa, 'skipped')
        self.assertTrue(resolve_day(self.user, TODAY, now=NOW)['met'])
        BlockLog.objects.filter(entry=self.office).update(status='skipped')
        self.assertFalse(resolve_day(self.user, TODAY, now=NOW)['met'])

    def test_deleted_block_keeps_its_log_for_the_day(self):
        self.routine()
        self.log(self.wake, 'done'); self.log(self.office, 'done'); self.log(self.dsa, 'done')
        self.dsa.delete()
        r = resolve_day(self.user, TODAY, now=NOW)
        self.assertIn('DSA', [b['title'] for b in r['blocks']])
        self.assertTrue(r['met'])


class RunningLateTests(Base):
    def setUp(self):
        super().setUp()
        self.wake = self.entry('Wake', 5, tier=Tier.ESSENTIAL, fixed=True)
        self.dsa = self.entry('DSA', 10, 30)
        self.read = self.entry('Reading', 11, tier=Tier.FLEXIBLE)
        self.lunch = self.entry('Lunch', 13, tier=Tier.ESSENTIAL, fixed=True)
        self.walk = self.entry('Walk', 12, 45)         # anchor right before lunch
        self.game = self.entry('Games', 14, tier=Tier.FLEXIBLE)

    def late(self, minutes, press=NOW):
        plan, _ = DayPlan.objects.get_or_create(user=self.user, date=TODAY,
                                                defaults={'template': 'workday'})
        plan.shifts = [*plan.shifts, {'at': press.isoformat(), 'minutes': minutes}]
        plan.save()

    def blocks(self):
        return {b['title']: b for b in resolve_day(self.user, TODAY, now=NOW)['blocks']}

    def test_anchors_shift_flexible_before_next_fixed_drop_essential_stays(self):
        self.late(30)
        b = self.blocks()
        self.assertEqual(b['DSA']['time'], time(11, 0))
        self.assertEqual(b['DSA']['shifted_from'], time(10, 30))
        self.assertEqual(b['Reading']['status'], 'dropped')
        self.assertEqual(b['Wake']['time'], time(5, 0))           # before the press, untouched
        self.assertEqual(b['Lunch']['time'], time(13, 0))          # essential never moves
        self.assertEqual(b['Games']['status'], 'pending')          # after the next fixed block: untouched

    def test_anchor_that_would_pass_next_fixed_block_is_dropped_not_stacked(self):
        self.late(30)
        self.assertEqual(self.blocks()['Walk']['status'], 'dropped')   # 12:45 + 30 = 13:15 > lunch

    def test_dropped_blocks_leave_the_required_count(self):
        self.late(60)
        r = resolve_day(self.user, TODAY, now=NOW)
        titles = [b['title'] for b in r['blocks'] if b['tier'] == Tier.ANCHOR and b['status'] != 'dropped']
        self.assertEqual(r['required'], 2 + len(titles))   # 2 essentials + the anchors still in play

    def test_two_shifts_apply_only_after_their_own_press_time(self):
        self.late(15, press=at(9, 0))
        self.late(30, press=at(10, 0))
        self.assertEqual(self.blocks()['DSA']['time'], time(11, 15))

    def test_undo_restores_the_day(self):
        self.late(30)
        DayPlan.objects.update(shifts=[])
        self.assertEqual(self.blocks()['Reading']['status'], 'pending')


class DayApiTests(Base):
    def test_put_day_plan_sets_template_and_mode(self):
        r = self.client.put('/board/api/day_plans/2026-11-05/', {'mode': 'light', 'template': 'holiday'},
                            content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()['data']['mode'], 'light')
        self.assertFalse(r.json()['data']['is_default'])

    def test_put_day_plan_rejects_closed_and_far_future_days(self):
        self.assertEqual(self.client.put('/board/api/day_plans/2026-11-04/', {'mode': 'light'},
                                         content_type='application/json').status_code, 400)
        self.assertEqual(self.client.put('/board/api/day_plans/2026-11-20/', {'mode': 'light'},
                                         content_type='application/json').status_code, 400)

    def test_timeline_has_day_and_routine_items_with_tier_and_status(self):
        e = self.entry('Wake', 5, tier=Tier.ESSENTIAL)
        r = self.client.get('/board/api/timeline/?date=2026-11-05').json()
        self.assertEqual(r['day']['template'], 'workday')
        item = next(x for x in r['data'] if x['id'] == f'routine-{e.id}')
        self.assertEqual((item['tier'], item['status']), ('essential', 'missed'))
        self.assertEqual(item['action'], {'block': ['done', 'skipped']})
        self.assertTrue(item['ends_at'])  # blocks run until the next one starts
        self.assertFalse(any(x['id'] == 'day-checkin-2026-11-05' for x in r['data']))    # asked as a reminder
        sent = self.client.get('/board/api/reminders/?date=2026-11-05').json()['data']
        self.assertTrue(any(x['id'] == 'day-checkin-2026-11-05' for x in sent))

    def test_changing_day_template_changes_the_timeline_blocks(self):
        w = self.entry('Office', 9, rtype='workday')
        h = self.entry('Long walk', 9, rtype='holiday')
        ids = lambda: {x['id'] for x in self.client.get('/board/api/timeline/?date=2026-11-05').json()['data']}
        self.assertIn(f'routine-{w.id}', ids())
        self.assertNotIn(f'routine-{h.id}', ids())
        self.client.put('/board/api/day_plans/2026-11-05/', {'template': 'holiday'}, content_type='application/json')
        self.assertIn(f'routine-{h.id}', ids())
        self.assertNotIn(f'routine-{w.id}', ids())

    def reminders(self):
        return self.client.get('/board/api/reminders/?date=2026-11-05').json()['data']

    def test_sleep_card_is_the_sleep_tracker_reminder_half_an_hour_after_day_start(self):
        data = self.reminders()
        self.assertFalse(any(x['id'].startswith('sleep-tracker-') for x in data))
        card = next(x for x in data if x['event_type'] == 'sleep_tracker')
        self.assertTrue(card['id'].startswith('metric-'))
        self.assertEqual(timezone.localtime(datetime.fromisoformat(card['timestamp'])).strftime('%H:%M'), '04:30')
        self.assertIsNone(card['action_response'])
        self.client.put('/board/api/daily_data/2026-11-05/', {'sleep_hours': 7}, content_type='application/json')
        data = self.reminders()
        self.assertTrue(next(x for x in data if x['event_type'] == 'sleep_tracker')['action_response'])

    def test_off_day_with_reason_sets_mode_banner_and_journal(self):
        r = self.client.post('/board/api/day_plans/travel/', {'start': '2026-11-05', 'end': '2026-11-05',
                             'reason': 'night_shift', 'note': 'ward 3'}, content_type='application/json')
        self.assertEqual(r.json()['data']['applied'], ['2026-11-05'])   # Light, so no ramp after it
        day = self.client.get('/board/api/timeline/?date=2026-11-05').json()['day']
        self.assertEqual((day['mode'], day['banner']), ('light', 'Off day · Night shift: ward 3'))
        dd = self.client.get('/board/api/daily_data/2026-11-05/').json()['data']
        self.assertIn('Off day: Night shift. ward 3', dd['journal'])
        # a Disrupted off day gets the light ramp after it
        r = self.client.post('/board/api/day_plans/travel/', {'start': '2026-11-06', 'end': '2026-11-06',
                             'reason': 'travel'}, content_type='application/json')
        self.assertEqual(r.json()['data']['applied'][:2], ['2026-11-06', '2026-11-07'])

    def test_slip_counts_on_the_private_slips_tracker(self):
        self.client.post('/board/api/lapses/', {'note': 'third coffee'}, content_type='application/json')
        slip = Metric.objects.get(user=self.user, system_key='slip')
        self.assertTrue(slip.is_private and slip.is_system)
        self.assertEqual(mx.day_value(slip, date(2026, 11, 5)), 1)
        self.client.post('/board/api/private/pin/', {'pin': '4821'}, content_type='application/json')
        self.client.post('/board/api/private/unlock/', {'pin': '4821'}, content_type='application/json')
        self.assertEqual(self.client.delete(f'/board/api/metrics/{slip.id}/').status_code, 400)   # built in

    def test_journaling_habit_follows_your_own_journal_and_sets_the_reminder_time(self):
        h = Habit.objects.create(user=self.user, habit='Journal', detail='d', identity='i', notify_at=time(21, 45))
        self.client.put('/board/api/user_details/', {'journal_habit': h.id}, content_type='application/json')
        put = lambda text: self.client.put('/board/api/daily_data/2026-11-05/', {'journal': text}, content_type='application/json')
        done = lambda: HabitLog.objects.filter(habit=h, date=date(2026, 11, 5), is_done=True).exists()
        put('Off day: Night shift')          # only the line the app adds: not your journal yet
        self.assertFalse(done())
        put('Off day: Night shift\n\nQuiet shift, read a lot.')
        self.assertTrue(done())
        put('')                              # cleared again: the habit is undone
        self.assertFalse(done())
        card = next(x for x in self.client.get('/board/api/reminders/?date=2026-11-05').json()['data']
                    if str(x['id']).startswith('journal-reminder-'))
        self.assertEqual(timezone.localtime(datetime.fromisoformat(card['timestamp'])).strftime('%H:%M'), '21:45')

    def test_setup_questions_create_habits_trackers_and_a_starter_routine(self):
        from board.models import RoutineEntry
        r = self.client.post('/board/api/onboarding/setup/', {
            'seriousness': 'all_in',
            'habits': [{'habit': 'Read a page', 'notify_at': '21:00'}, {'habit': 'Write in my journal'}],
            'trackers': [{'name': 'Water', 'unit': 'l', 'kind': 'additive', 'target': 3, 'quick_steps': [0.5]}],
            'routine': {'wake': '05:30', 'sleep': '22:00', 'work_from': '09:00', 'work_to': '17:30', 'weekend_days': [4, 5]},
        }, content_type='application/json')
        self.assertEqual(r.status_code, 200)
        self.detail.refresh_from_db()
        self.assertTrue(self.detail.is_onboarded)
        self.assertEqual((self.detail.streak_rule, self.detail.weekend_days), ('routine', [4, 5]))
        self.assertEqual(self.detail.journal_habit.habit, 'Write in my journal')
        self.assertTrue(Metric.objects.filter(user=self.user, name='Water').exists())
        work = RoutineEntry.objects.get(user=self.user, routine_type='workday', title='Work')
        self.assertEqual((work.tier, work.duration_min), ('anchor', 510))

    def test_dashboard_page_is_never_cached_and_sw_is_never_cached(self):
        self.client.force_login(self.user)
        r = self.client.get('/board/')
        self.assertEqual(r.status_code, 200)
        self.assertIn('no-cache', r['Cache-Control'])
        self.assertIn('max-age=0', r['Cache-Control'])
        self.assertIn('no-store', self.client.get('/sw.js')['Cache-Control'])

    def test_journal_card_shows_done_once_written(self):
        card = lambda: next(x for x in self.client.get('/board/api/reminders/?date=2026-11-05').json()['data']
                            if str(x['id']).startswith('journal-reminder-'))
        self.assertIsNone(card()['action_response'])
        self.client.put('/board/api/daily_data/2026-11-05/', {'journal': 'Good day'}, content_type='application/json')
        self.assertTrue(card()['action_response'])

    def test_partner_check_is_10_minutes_after_habit_reminder_and_nudges_land_15_minutes_later(self):
        from board.models import AccountabilityPartner, AccountabilityPartnerStatus, TimelineEvent
        from board.views import _create_partner_habit_entry
        friend = User.objects.create_user('friend', 'f@x.com', 'pw')
        h = Habit.objects.create(user=friend, habit='Run', detail='d', identity='i', notify_at=time(18, 30))
        ap = AccountabilityPartner.objects.create(habit=h, partner=self.user, status=AccountabilityPartnerStatus.ACTIVE)
        _create_partner_habit_entry(ap, date(2026, 11, 5))
        ev = TimelineEvent.objects.get(user=self.user, reference__type='monitor')
        self.assertEqual(timezone.localtime(ev.timestamp).strftime('%H:%M'), '18:40')
        self.client.post(f'/board/api/accountability_partners/{ap.id}/remind/')
        nudge = TimelineEvent.objects.get(user=friend, reference__type='reminder')
        self.assertEqual(nudge.timestamp, NOW + timedelta(minutes=15))

    def test_answers_without_a_note_still_reach_the_journal_and_undo_removes_them(self):
        m = self.client.post('/board/api/metrics/', {'name': 'Water', 'kind': 'additive',
                             'fields': [{'key': 'where', 'label': 'where I was', 'type': 'text'}]},
                             content_type='application/json').json()['data']
        self.client.post(f"/board/api/metrics/{m['id']}/log/", {'value': 1, 'data': {'where': 'gym'}},
                         content_type='application/json')
        r = self.client.get('/board/api/journal_entries/?date=2026-11-05').json()['data']
        self.assertEqual([(e['text'], e['metric']['where']) for e in r], [('', 'gym')])
        self.client.delete(f"/board/api/metrics/{m['id']}/log/")
        self.assertEqual(self.client.get('/board/api/journal_entries/?date=2026-11-05').json()['data'], [])

    def test_tracker_notes_listed_by_date_for_the_journal_pane(self):
        m = self.client.post('/board/api/metrics/', {'name': 'Water', 'kind': 'additive'},
                             content_type='application/json').json()['data']
        self.client.post(f"/board/api/metrics/{m['id']}/log/", {'value': 1, 'note': 'after the run'},
                         content_type='application/json')
        r = self.client.get('/board/api/journal_entries/?date=2026-11-05').json()['data']
        self.assertEqual([(e['journal_name'], e['text']) for e in r], [('Water', 'after the run')])

    def test_journal_days_counted_per_month_for_the_picker(self):
        from board.models import DailyData
        DailyData.objects.create(user=self.user, date=date(2026, 11, 2), journal='Good day')
        DailyData.objects.create(user=self.user, date=date(2026, 11, 3), journal='')          # empty: not a journal day
        DailyData.objects.create(user=self.user, date=date(2026, 3, 9), journal='Exam week')
        m = self.client.post('/board/api/metrics/', {'name': 'Water', 'kind': 'additive'},
                             content_type='application/json').json()['data']
        self.client.post(f"/board/api/metrics/{m['id']}/log/", {'value': 1, 'note': 'after the run'},
                         content_type='application/json')                                    # a note on 5 Nov
        self.client.post(f"/board/api/metrics/{m['id']}/log/", {'value': 1, 'note': 'again'},
                         content_type='application/json')                                    # same day counts once
        r = self.client.get('/board/api/journal_entries/months/?year=2026').json()['data']
        self.assertEqual((r['months']['11'], r['months']['3'], r['months']['1']), (2, 1, 0))
        self.assertEqual(self.client.get('/board/api/journal_entries/months/').status_code, 400)

    def test_checkin_disappears_once_a_day_is_chosen(self):
        self.client.put('/board/api/day_plans/2026-11-05/', {'mode': 'normal', 'source': 'checkin'},
                        content_type='application/json')
        r = self.client.get('/board/api/timeline/?date=2026-11-05').json()
        self.assertFalse(any(x['id'].startswith('day-checkin') for x in r['data']))

    def test_block_log_done_skip_undo_and_closed_day_read_only(self):
        e = self.entry('Wake', 5, tier=Tier.ESSENTIAL)
        url = f'/board/api/day_plans/2026-11-05/blocks/{e.id}/'
        self.assertEqual(self.client.put(url, {'status': 'done'}, content_type='application/json').status_code, 200)
        self.assertEqual(BlockLog.objects.get().status, 'done')
        self.client.put(url, {'status': 'skipped', 'reason': 'sick'}, content_type='application/json')
        self.assertEqual(BlockLog.objects.get().reason, 'sick')
        self.assertEqual(self.client.delete(url).status_code, 200)
        self.assertFalse(BlockLog.objects.exists())
        closed = f'/board/api/day_plans/2026-11-04/blocks/{e.id}/'
        self.assertEqual(self.client.put(closed, {'status': 'done'}, content_type='application/json').status_code, 409)

    def test_block_linked_to_a_habit_logs_it(self):
        j = 'application/json'
        work = self.entry('Read', 21, tier=Tier.ANCHOR)
        off = self.entry('Read', 22, rtype='holiday')
        theirs = self.entry('Read', 21, user=self.other)
        h = self.habit(user=self.user, habit='Read a page', identity='x')
        r = self.client.put(f'/board/api/habits/{h.id}/routine_links/', {'workday': work.id, 'holiday': off.id}, content_type=j).json()
        self.assertEqual((r['data']['workday']['id'], r['data']['holiday']['id']), (work.id, off.id))
        self.assertEqual(self.client.put(f'/board/api/habits/{h.id}/routine_links/', {'workday': theirs.id}, content_type=j).status_code, 404)
        self.assertEqual(self.client.put(f'/board/api/habits/{h.id}/routine_links/', {'workday': off.id}, content_type=j).status_code, 404)
        links = next(x for x in self.client.get('/board/api/habits/').json()['data'] if x['id'] == h.id)['routine_links']
        self.assertEqual(links['workday']['title'], 'Read')

        url = f'/board/api/day_plans/2026-11-05/blocks/{work.id}/'
        self.client.put(url, {'status': 'done'}, content_type=j)
        self.assertTrue(HabitLog.objects.get(habit=h, date=date(2026, 11, 5)).is_done)
        self.client.delete(url)
        self.assertFalse(HabitLog.objects.get(habit=h, date=date(2026, 11, 5)).is_done)
        # Skipping never unticks a habit you logged yourself
        HabitLog.objects.filter(habit=h).update(is_done=True)
        self.client.put(url, {'status': 'skipped'}, content_type=j)
        self.assertTrue(HabitLog.objects.get(habit=h, date=date(2026, 11, 5)).is_done)
        # Unlink
        self.client.put(f'/board/api/habits/{h.id}/routine_links/', {'workday': None}, content_type=j)
        work.refresh_from_db()
        self.assertIsNone(work.habit)

    def test_tracker_entries_list_with_times_and_delete_one(self):
        m = Metric.objects.create(user=self.user, name='Water', unit='ml', kind='additive')
        for v in (250, 500, 250):
            self.client.post(f'/board/api/metrics/{m.id}/log/', {'value': v}, content_type='application/json')
        r = self.client.get(f'/board/api/metrics/{m.id}/entries/').json()['data']
        self.assertEqual([e['value'] for e in r['entries']], [250, 500, 250])
        self.assertIn('T', r['entries'][0]['at'])
        mid = r['entries'][1]['id']
        r = self.client.delete(f'/board/api/metrics/{m.id}/entries/{mid}/').json()
        self.assertEqual(r['data']['today'], 500)                       # the 500 is gone, both 250s stay
        other = Metric.objects.create(user=self.other, name='W', unit='ml', kind='additive')
        self.assertEqual(self.client.delete(f'/board/api/metrics/{other.id}/entries/{mid}/').status_code, 404)

    def test_due_today_item_leaves_once_the_deadline_moves_anywhere(self):
        from board.models import Task, TimelineEvent, TimelineEventType
        t = Task.objects.create(user=self.user, task_name='Make a reel', deadline=NOW)
        ev = lambda: [e for e in self.client.get(f'/board/api/timeline/?date={TODAY}').json()['data']
                      if e['event_type'] == 'todo']
        TimelineEvent.objects.create(user=self.user, timestamp=NOW, event_type=TimelineEventType.TODO,
                                     event='Due today: Make a reel', reference={'model': 'Task', 'id': t.id},
                                     action={'mark_done': [True, False]})
        self.assertEqual(len(ev()), 1)
        Task.objects.filter(pk=t.pk).update(deadline=NOW + timedelta(days=1))   # moved outside the todo list
        self.assertEqual(ev(), [])
        self.assertFalse(TimelineEvent.objects.filter(reference__id=t.id).exists())

    def test_cannot_log_another_users_block(self):
        theirs = self.entry('Wake', 5, user=self.other)
        r = self.client.put(f'/board/api/day_plans/2026-11-05/blocks/{theirs.id}/', {'status': 'done'},
                            content_type='application/json')
        self.assertEqual(r.status_code, 404)

    def test_running_late_post_and_undo(self):
        self.assertEqual(self.client.post('/board/api/day_plans/2026-11-05/late/', {'minutes': 30},
                                          content_type='application/json').status_code, 200)
        self.assertEqual(len(DayPlan.objects.get().shifts), 1)
        self.assertEqual(self.client.post('/board/api/day_plans/2026-11-05/late/', {'minutes': 20},
                                          content_type='application/json').status_code, 400)
        self.client.delete('/board/api/day_plans/2026-11-05/late/')
        self.assertEqual(DayPlan.objects.get().shifts, [])

    def test_travel_sets_disrupted_then_light_and_never_overwrites_manual(self):
        DayPlan.objects.create(user=self.user, date=date(2026, 11, 7), template='holiday',
                               mode='normal', source='manual')
        r = self.client.post('/board/api/day_plans/travel/', {'start': '2026-11-06', 'end': '2026-11-07'},
                             content_type='application/json').json()['data']
        self.assertEqual(r['skipped'], ['2026-11-07'])
        modes = {p.date.isoformat(): (p.mode, p.source) for p in DayPlan.objects.all()}
        self.assertEqual(modes['2026-11-06'], ('disrupted', 'travel'))
        self.assertEqual(modes['2026-11-07'], ('normal', 'manual'))
        self.assertEqual(modes['2026-11-08'], ('light', 'ramp'))
        self.client.delete('/board/api/day_plans/travel/?from=2026-11-06&to=2026-11-07')
        self.assertEqual(list(DayPlan.objects.values_list('source', flat=True)), ['manual'])

    def test_slip_adds_no_card_to_the_timeline(self):
        self.client.post('/board/api/lapses/', {'note': 'stress'}, content_type='application/json')
        items = self.client.get('/board/api/timeline/?date=2026-11-05').json()['data']
        self.assertFalse(any(str(x['id']).startswith('reset-') for x in items))

    def test_timeline_is_time_ordered_and_lists_only_plans_and_people(self):
        from django.utils.dateparse import parse_datetime
        self.entry('Office', 9, rtype='workday')
        self.entry('Wake', 6, rtype='workday')
        res = self.client.get('/board/api/timeline/?date=2026-11-05').json()
        stamps = [parse_datetime(x['timestamp']) for x in res['data']]
        self.assertEqual(stamps, sorted(stamps))
        self.assertTrue(all(x['event_type'] in ('routine', 'habit', 'todo', 'meeting') for x in res['data']), res['data'])
        self.assertIn('quick', res)

    def test_a_notebook_can_be_made_for_a_tracker_and_deleted_without_losing_notes(self):
        from board.models import Journal, JournalEntry
        j = 'application/json'
        m = self.client.post('/board/api/metrics/', {'name': 'Study', 'kind': 'additive', 'unit': 'min'}, content_type=j).json()['data']
        self.client.post(f"/board/api/metrics/{m['id']}/log/", {'value': 20, 'note': 'limits'}, content_type=j)
        self.assertEqual(Journal.objects.filter(metric_id=m['id']).count(), 0)
        book = self.client.post('/board/api/journal_books/', {'name': 'Study notes', 'metric': m['id']}, content_type=j).json()['data']
        self.assertEqual(JournalEntry.objects.get(text='limits').journal_id, book['id'])
        self.assertEqual(self.client.delete(f"/board/api/journal_books/{book['id']}/").status_code, 200)
        self.assertTrue(JournalEntry.objects.get(text='limits').journal.is_default)

    def test_done_habit_card_can_be_undone(self):
        h = Habit.objects.create(user=self.user, habit='Read', detail='d', identity='i')
        card = TimelineEvent.objects.create(user=self.user, event_type='habit', event='Read', timestamp=timezone.now(),
                                            reference={'model': 'Habit', 'id': h.id}, action={'mark_done': [True, False]})
        url = f'/board/api/timeline/{card.id}/respond/'
        self.client.put(url, {'action_response': {'mark_done': True}}, content_type='application/json')
        self.assertTrue(HabitLog.objects.get(habit=h).is_done)
        self.assertEqual(self.client.delete(url).status_code, 200)
        self.assertFalse(HabitLog.objects.get(habit=h).is_done)
        card.refresh_from_db()
        self.assertIsNone(card.action_response)
        self.assertEqual(self.client.delete(url).status_code, 400)

    def test_reset_with_nothing_to_reset_is_refused(self):
        self.assertEqual(self.client.put('/board/api/day_plans/2026-11-05/reset/', {}, content_type='application/json').status_code, 409)

    def test_each_slip_adds_one_to_the_slips_tracker(self):
        self.client.post('/board/api/lapses/', {'note': ''}, content_type='application/json')
        self.client.post('/board/api/lapses/', {'note': ''}, content_type='application/json')
        self.assertEqual(MetricEntry.objects.filter(metric__user=self.user, metric__system_key='slip').count(), 2)


class RoutineApiTests(Base):
    def test_bulk_create_is_an_upsert_so_ids_survive_edits(self):
        a = self.entry('Wake', 5)
        b = self.entry('Read', 8)
        body = {'routine_type': 'workday', 'entries': [
            {'id': a.id, 'title': 'Wake up', 'time': '05:00:00', 'tier': 'essential', 'fixed_time': True},
            {'title': 'Gym', 'time': '18:00:00'},
        ]}
        r = self.client.post('/board/api/routine_entries/bulk_create/', body, content_type='application/json')
        self.assertEqual(r.status_code, 201, r.content)
        a.refresh_from_db()
        self.assertEqual((a.title, a.tier, a.fixed_time), ('Wake up', 'essential', True))
        self.assertFalse(RoutineEntry.objects.filter(pk=b.id).exists())         # missing from payload
        self.assertEqual(RoutineEntry.objects.filter(user=self.user).count(), 2)

    def test_logs_survive_a_routine_edit(self):
        a = self.entry('Wake', 5)
        BlockLog.objects.create(user=self.user, date=TODAY, entry=a, title='Wake', scheduled_time=a.time,
                                tier='anchor', status='done')
        self.client.post('/board/api/routine_entries/bulk_create/', {'routine_type': 'workday', 'entries': [
            {'id': a.id, 'title': 'Wake', 'time': '05:30:00'}]}, content_type='application/json')
        self.assertEqual(BlockLog.objects.get().entry_id, a.id)

    def test_empty_list_clears_the_routine(self):
        self.entry('Wake', 5)
        self.client.post('/board/api/routine_entries/bulk_create/', {'routine_type': 'workday', 'entries': []},
                         content_type='application/json')
        self.assertFalse(RoutineEntry.objects.exists())

    def test_payload_cannot_reach_another_users_entry(self):
        theirs = self.entry('Secret', 5, user=self.other)
        r = self.client.post('/board/api/routine_entries/bulk_create/', {'routine_type': 'workday', 'entries': [
            {'id': theirs.id, 'title': 'Mine now', 'time': '05:00:00'}]}, content_type='application/json')
        self.assertEqual(r.status_code, 404)
        theirs.refresh_from_db()
        self.assertEqual(theirs.title, 'Secret')


class HabitHeatmapTests(Base):
    def test_past_day_needs_a_reason_and_keeps_it(self):
        from datetime import timedelta
        from board.days import logical_today
        habit = self.habit(user=self.user, habit='Read', identity='Reader')
        j = 'application/json'
        today = logical_today(self.user.id)
        past = (today - timedelta(days=3)).isoformat()
        url = f'/board/api/habits/{habit.id}/toggle/'
        # Today needs no reason
        self.assertEqual(self.client.put(url, {'date': today.isoformat(), 'done': True}, content_type=j).json()['status'], 'success')
        # Another day does
        r = self.client.put(url, {'date': past, 'done': True}, content_type=j)
        self.assertEqual(r.status_code, 400)
        r = self.client.put(url, {'date': past, 'done': True, 'reason': 'Did it on the train'}, content_type=j)
        self.assertEqual(r.json()['status'], 'success')
        self.assertEqual(HabitLog.objects.get(habit=habit, date=past).note, 'Did it on the train')
        # Explicit done is idempotent (no accidental un-tick)
        self.client.put(url, {'date': today.isoformat(), 'done': True}, content_type=j)
        self.assertTrue(HabitLog.objects.get(habit=habit, date=today).is_done)
        r = self.client.get('/board/api/habits/heatmap/', {'start': (today - timedelta(days=10)).isoformat(), 'end': today.isoformat()})
        data = r.json()['data'][str(habit.id)]
        self.assertEqual(sorted(data['done']), sorted([past, today.isoformat()]))
        self.assertEqual(data['notes'][past], 'Did it on the train')

    def test_heatmap_range_is_validated_and_scoped(self):
        other = self.habit(user=self.other, habit='Secret', identity='x')
        HabitLog.objects.create(habit=other, date='2026-11-05', is_done=True)
        r = self.client.get('/board/api/habits/heatmap/', {'start': '2026-11-01', 'end': '2026-11-30'})
        self.assertEqual(r.json()['data'], {})
        self.assertEqual(self.client.get('/board/api/habits/heatmap/', {'start': '2020-01-01', 'end': '2026-11-30'}).status_code, 400)
        self.assertEqual(self.client.get('/board/api/habits/heatmap/').status_code, 400)


class OwnershipTests(Base):
    def test_cannot_edit_delete_or_toggle_another_users_routine_or_habit(self):
        theirs = self.entry('Secret', 5, user=self.other)
        habit = self.habit(user=self.other, habit='Run', identity='Runner')
        j = 'application/json'
        self.assertEqual(self.client.put(f'/board/api/routine_entries/{theirs.id}/', {'title': 'x'}, content_type=j).status_code, 404)
        self.assertEqual(self.client.delete(f'/board/api/routine_entries/{theirs.id}/').status_code, 404)
        self.assertEqual(self.client.put(f'/board/api/habits/{habit.id}/', {'habit': 'x'}, content_type=j).status_code, 404)
        self.assertEqual(self.client.put(f'/board/api/habits/{habit.id}/toggle/', {'date': '2026-11-05'}, content_type=j).status_code, 404)
        self.assertEqual(self.client.get(f'/board/api/habits/{habit.id}/logs/').status_code, 404)
        self.assertEqual(self.client.delete(f'/board/api/habits/{habit.id}/').status_code, 404)
        self.assertFalse(HabitLog.objects.exists())
        theirs.refresh_from_db(); habit.refresh_from_db()
        self.assertEqual((theirs.title, habit.habit, habit.status), ('Secret', 'Run', 'active'))

    def test_timeline_respond_cannot_mark_another_users_task_or_habit(self):
        from board.models import Task, TimelineEvent
        task = Task.objects.create(user=self.other, task_name='t')
        ev = TimelineEvent.objects.create(user=self.user, timestamp=NOW, event_type='todo', event='x',
                                          reference={'model': 'Task', 'id': task.id}, action={'mark_done': [True, False]})
        r = self.client.put(f'/board/api/timeline/{ev.id}/respond/', {'action_response': {'mark_done': True}},
                            content_type='application/json')
        self.assertFalse(r.json()['propagation']['propagated'])
        task.refresh_from_db()
        self.assertFalse(task.is_done)

    def test_habit_card_answered_late_logs_the_events_own_date(self):
        from board.models import TimelineEvent
        habit = self.habit(user=self.user, habit='Run', identity='Runner',
                                     created_at=at(8, day=date(2026, 11, 1)))
        ev = TimelineEvent.objects.create(user=self.user, timestamp=at(6, day=date(2026, 11, 3)),
                                          event_type='habit', event='x',
                                          reference={'model': 'Habit', 'id': habit.id}, action={'mark_done': [True, False]})
        self.client.put(f'/board/api/timeline/{ev.id}/respond/', {'action_response': {'mark_done': True}},
                        content_type='application/json')
        self.assertEqual(list(HabitLog.objects.values_list('date', flat=True)), [date(2026, 11, 3)])


def summary(user, day, outcome, mode='normal'):
    return DaySummary.objects.create(user=user, date=day, mode=mode, required=1, required_done=1, outcome=outcome)


class StreakTests(Base):
    def test_global_streak_walks_summaries_skips_frozen_and_stops_at_missed(self):
        d = lambda n: TODAY - timedelta(days=n)
        for n, o in [(1, 'met'), (2, 'reset'), (3, 'frozen'), (4, 'met'), (5, 'legacy'), (6, 'missed'), (7, 'met')]:
            summary(self.user, d(n), o)
        self.assertEqual(compute_global_streak(self.user.id, now=NOW), 4)   # frozen adds nothing

    def test_idle_days_show_a_lapsed_streak_once_closed(self):
        self.detail.streak_rule = 'routine'
        self.detail.freezes = 0
        self.detail.save()
        self.entry('Wake', 5, tier=Tier.ESSENTIAL)
        for n in range(8, 4, -1):
            summary(self.user, TODAY - timedelta(days=n), 'met')
        close_pending_days(self.user.id, now=NOW)                    # days 4,3,2,1 all missed
        self.assertEqual(compute_global_streak(self.user.id, now=NOW), 0)

    def test_freeze_is_consumed_in_date_order_and_never_twice_in_a_row(self):
        self.detail.streak_rule = 'routine'
        self.detail.freezes = 2
        self.detail.save()
        self.entry('Wake', 5, tier=Tier.ESSENTIAL)
        summary(self.user, TODAY - timedelta(days=4), 'met')
        close_pending_days(self.user.id, now=NOW)
        outcomes = list(DaySummary.objects.filter(date__gt=TODAY - timedelta(days=4)).order_by('date')
                        .values_list('outcome', flat=True))
        self.assertEqual(outcomes, ['frozen', 'missed', 'frozen'])      # second miss in a row breaks
        self.detail.refresh_from_db()
        self.assertEqual(self.detail.freezes, 0)

    def test_close_day_is_idempotent_and_met_days_earn_a_freeze_every_seven(self):
        self.detail.streak_rule = 'routine'
        self.detail.freezes = 0
        self.detail.save()
        wake = self.entry('Wake', 5, tier=Tier.ESSENTIAL)
        for n in range(7, 1, -1):
            summary(self.user, TODAY - timedelta(days=n), 'met')      # six counted days
        self.log(wake, 'done', day=TODAY - timedelta(days=1))
        close_day(self.user.id, TODAY - timedelta(days=1), now=NOW)
        close_day(self.user.id, TODAY - timedelta(days=1), now=NOW)
        self.assertEqual(DaySummary.objects.filter(date=TODAY - timedelta(days=1)).count(), 1)
        self.detail.refresh_from_db()
        self.assertEqual(self.detail.freezes, 1)                      # seventh counted day

    def test_freezes_are_capped(self):
        self.detail.streak_rule = 'routine'
        self.detail.freezes = 5
        self.detail.save()
        wake = self.entry('Wake', 5, tier=Tier.ESSENTIAL)
        for n in range(7, 1, -1):
            summary(self.user, TODAY - timedelta(days=n), 'met')
        self.log(wake, 'done', day=TODAY - timedelta(days=1))
        close_day(self.user.id, TODAY - timedelta(days=1), now=NOW)
        self.detail.refresh_from_db()
        self.assertEqual(self.detail.freezes, 5)

    def test_activity_rule_keeps_todays_behaviour(self):
        habit = self.habit(user=self.user, habit='Run', identity='r', created_at=at(8, day=TODAY - timedelta(days=10)))
        HabitLog.objects.create(habit=habit, date=TODAY - timedelta(days=1), is_done=True)
        close_pending_days(self.user.id, now=NOW)
        self.assertEqual(DaySummary.objects.get(date=TODAY - timedelta(days=1)).outcome, 'legacy')

    def habit_fixture(self):
        """14 days: done, done, frozen miss, light-day miss (excused), done, ..., then a real miss."""
        start = TODAY - timedelta(days=13)
        habit = self.habit(user=self.user, habit='Read', identity='r', on_light='excused',
                                     on_disrupted='required', created_at=at(8, day=start))
        done = {1, 2, 5, 6, 7, 8, 9, 10, 12, 13}     # day offsets from start that are done
        for n in done:
            HabitLog.objects.create(habit=habit, date=start + timedelta(days=n), is_done=True)
        DaySummary.objects.create(user=self.user, date=start + timedelta(days=3), mode='normal',
                                  required=0, required_done=0, outcome='frozen')
        DayPlan.objects.create(user=self.user, date=start + timedelta(days=4), template='workday', mode='light')
        DayPlan.objects.create(user=self.user, date=start + timedelta(days=11), template='workday', mode='disrupted')
        return habit, start

    def test_habit_streak_fixture_with_frozen_excused_and_missed_days(self):
        habit, start = self.habit_fixture()
        logs = {l.date: l.is_done for l in habit.habitlog_set.all()}
        current, best = habit_streaks(habit, logs, StreakContext(self.user.id, today=TODAY))
        # day 11 is disrupted but on_disrupted=required, so it breaks: current is days 12, 13, plus today pending = 2
        self.assertEqual(current, 2)
        # offsets 1,2 | 3 frozen | 4 excused | 5..10 -> 2 + 6 = 8 done in one run
        self.assertEqual(best, 8)

    def test_habit_streak_excusal_follows_the_setting(self):
        habit, start = self.habit_fixture()
        habit.on_disrupted = 'excused'
        logs = {l.date: l.is_done for l in habit.habitlog_set.all()}
        current, _ = habit_streaks(habit, logs, StreakContext(self.user.id, today=TODAY))
        self.assertEqual(current, 10)      # 12, 13 + day 11 excused + 5..10 (6) + frozen/excused + 1,2 = 10

    def test_done_on_an_excused_day_still_adds_one(self):
        start = TODAY - timedelta(days=2)
        habit = self.habit(user=self.user, habit='Read', identity='r', on_light='excused',
                                     created_at=at(8, day=start))
        for n in (0, 1):
            HabitLog.objects.create(habit=habit, date=start + timedelta(days=n), is_done=True)
        DayPlan.objects.create(user=self.user, date=start + timedelta(days=1), template='workday', mode='light')
        current, _ = habit_streaks(habit, {start: True, start + timedelta(days=1): True},
                                   StreakContext(self.user.id, today=TODAY))
        self.assertEqual(current, 2)

    def test_habit_list_runs_a_bounded_number_of_queries(self):
        for i in range(8):
            h = self.habit(user=self.user, habit=f'h{i}', identity='x', created_at=at(8, day=TODAY - timedelta(days=30)))
            for n in range(1, 20):
                HabitLog.objects.create(habit=h, date=TODAY - timedelta(days=n), is_done=True)
        with self.assertNumQueries(14):   # session + user + context + habits + logs; flat in the number of habits
            r = self.client.get('/board/api/habits/')
        self.assertEqual(len(r.json()['data']), 8)
        self.assertEqual(r.json()['data'][0]['stats']['streak'], 19)

    def test_habit_list_shows_a_past_month_and_the_picker_counts_reps(self):
        h = self.habit(user=self.user, habit='Read', identity='x', created_at=at(8, day=date(2025, 1, 1)))
        HabitLog.objects.create(habit=h, date=date(2025, 2, 3), is_done=True)
        HabitLog.objects.create(habit=h, date=date(2025, 2, 4), is_done=True)
        HabitLog.objects.create(habit=h, date=date(2025, 2, 5), is_done=False)
        HabitLog.objects.create(habit=h, date=date(2025, 5, 1), is_done=True)
        r = self.client.get('/board/api/habits/?month=2025-02').json()
        self.assertEqual(r['month'], '2025-02')
        logs = r['data'][0]['stats']['logs']
        self.assertEqual(len(logs), 28)
        self.assertTrue(logs['2025-02-03']['is_done'])
        self.assertFalse(logs['2025-02-05']['is_done'])
        self.assertEqual(self.client.get('/board/api/habits/?month=2025-13').status_code, 400)
        months = self.client.get('/board/api/habits/months/?year=2025').json()['data']['months']
        self.assertEqual((months['2'], months['5'], months['1']), (2, 1, 0))
        self.assertEqual(self.client.get('/board/api/habits/months/').status_code, 400)

    def test_gamification_view_shows_a_lapsed_streak_not_the_old_number(self):
        self.detail.current_streak = 40
        self.detail.freezes = 0
        self.detail.streak_rule = 'routine'
        self.detail.save()
        self.entry('Wake', 5, tier=Tier.ESSENTIAL)
        for n in range(6, 3, -1):
            summary(self.user, TODAY - timedelta(days=n), 'met')
        r = self.client.get('/board/api/gamification/').json()['data']
        self.assertEqual(r['current_streak'], 0)

    def test_reset_completes_a_day_that_would_have_missed(self):
        self.detail.streak_rule = 'routine'
        self.detail.save()
        wake = self.entry('Wake', 5, tier=Tier.ESSENTIAL)
        y = TODAY - timedelta(days=1)
        DayPlan.objects.create(user=self.user, date=y, template='workday', mode='light', source='reset',
                               reset_done_at=at(9, day=y))
        self.log(wake, 'done', day=y)
        close_day(self.user.id, y, now=NOW)
        self.assertEqual(DaySummary.objects.get(date=y).outcome, 'reset')


class MetricTests(Base):
    def make(self, **kw):
        defaults = dict(user=self.user, name='Walk', unit='min', kind='additive', target=30,
                        quick_steps=[10, 15, 30])
        defaults.update(kw)
        return Metric.objects.create(**defaults)

    def test_tracker_reminder_is_sent_not_listed_until_logged(self):
        m = self.client.post('/board/api/metrics/', {'name': 'Water', 'kind': 'additive', 'unit': 'l',
                                                      'remind_at': '10:30'}, content_type='application/json').json()['data']
        self.assertEqual(m['remind_at'], '10:30')
        r = self.client.get('/board/api/reminders/?date=2026-11-05').json()
        card = next(x for x in r['data'] if x['id'] == f"metric-{m['id']}-2026-11-05")
        self.assertEqual(card['action'], {'metric': ['log']})
        self.client.post(f"/board/api/metrics/{m['id']}/log/", {'value': 1}, content_type='application/json')
        r = self.client.get('/board/api/reminders/?date=2026-11-05').json()
        card = next(x for x in r['data'] if x['id'] == f"metric-{m['id']}-2026-11-05")
        self.assertIsNone(card['action'])

    def test_additive_sums_and_marks_a_linked_habit_done_at_target(self):
        m = self.make()
        h = self.habit(user=self.user, habit='Walk', identity='w', metric=m,
                                 created_at=at(8, day=TODAY - timedelta(days=5)))
        j = 'application/json'
        self.client.post(f'/board/api/metrics/{m.id}/log/', {'value': 15}, content_type=j)
        self.assertFalse(HabitLog.objects.filter(habit=h, is_done=True).exists())
        self.client.post(f'/board/api/metrics/{m.id}/log/', {'value': 15}, content_type=j)
        self.assertTrue(HabitLog.objects.get(habit=h, date=TODAY).is_done)
        self.client.delete(f'/board/api/metrics/{m.id}/log/')
        self.assertFalse(HabitLog.objects.get(habit=h, date=TODAY).is_done)

    def test_counter_logs_one_entry_with_fields_and_note_into_its_journal(self):
        self.client.post('/board/api/private/pin/', {'pin': '4821'}, content_type='application/json')
        self.client.post('/board/api/private/unlock/', {'pin': '4821'}, content_type='application/json')
        m = self.make(name='Coffee', kind='counter', unit='', direction='at_most', target=3,
                      quick_steps=[1], is_private=True,
                      fields=[{'key': 'trigger', 'label': 'Trigger', 'type': 'choice',
                               'options': ['after meal', 'stress'], 'allow_other': True},
                              {'key': 'urge', 'label': 'Urge', 'type': 'scale', 'max': 10}])
        r = self.client.post(f'/board/api/metrics/{m.id}/log/', {'data': {'trigger': 'stress', 'urge': 4},
                                                           'note': 'long call'}, content_type='application/json')
        self.assertEqual(r.status_code, 201, r.content)
        e = MetricEntry.objects.get()
        self.assertEqual((e.value, e.data), (Decimal('1'), {'trigger': 'stress', 'urge': 4}))
        note = e.journalentry
        self.assertTrue(note.journal.is_default)          # no notebook appears by itself
        self.assertEqual(note.text, 'long call')
        self.assertEqual(r.json()['data']['today'], 1.0)
        seen = lambda: [x['text'] for x in self.client.get('/board/api/journal_entries/?date=2026-11-05').json()['data']]
        self.assertEqual(seen(), ['long call'])
        self.client.post('/board/api/private/lock/')
        self.assertEqual(seen(), [])                      # a private tracker's note stays hidden

    def test_field_validation_rejects_bad_scale(self):
        m = self.make(kind='counter', fields=[{'key': 'urge', 'label': 'Urge', 'type': 'scale', 'max': 10}])
        r = self.client.post(f'/board/api/metrics/{m.id}/log/', {'data': {'urge': 11}}, content_type='application/json')
        self.assertEqual(r.status_code, 400)

    def test_single_overwrites_and_keeps_previous(self):
        m = self.make(name='Weight', kind='single', unit='kg', target=None, quick_steps=[])
        j = 'application/json'
        self.client.post(f'/board/api/metrics/{m.id}/log/', {'value': 70}, content_type=j)
        self.client.post(f'/board/api/metrics/{m.id}/log/', {'value': 69.5}, content_type=j)
        e = MetricEntry.objects.get()
        self.assertEqual((e.value, e.data['previous']), (Decimal('69.5'), 70.0))
        self.client.delete(f'/board/api/metrics/{m.id}/log/')
        self.assertFalse(MetricEntry.objects.exists())

    def test_at_most_habit_is_settled_at_day_close_and_target_light_applies_on_light_days(self):
        m = self.make(name='Coffee', kind='counter', direction='at_most', target=3, target_light=5,
                      quick_steps=[1], unit='')
        y = TODAY - timedelta(days=1)
        h = self.habit(user=self.user, habit='Limit', identity='x', metric=m,
                                 created_at=at(8, day=y - timedelta(days=3)))
        for i in range(4):
            MetricEntry.objects.create(metric=m, date=y, at=at(10 + i, day=y), value=1)
        close_day(self.user.id, y, now=NOW)
        self.assertFalse(HabitLog.objects.get(habit=h, date=y).is_done)      # 4 > 3
        d2 = y - timedelta(days=1)
        for i in range(4):
            MetricEntry.objects.create(metric=m, date=d2, at=at(10 + i, day=d2), value=1)
        DayPlan.objects.create(user=self.user, date=d2, template='workday', mode='light')
        close_day(self.user.id, d2, now=NOW)
        self.assertTrue(HabitLog.objects.get(habit=h, date=d2).is_done)      # 4 <= 5 on a light day

    def test_insights_group_triggers_and_time_of_day(self):
        m = self.make(kind='counter', quick_steps=[1],
                      fields=[{'key': 'trigger', 'label': 'T', 'type': 'choice', 'options': ['a', 'b']}])
        for t in ('a', 'a', 'b'):
            mx.log_entry(m, data={'trigger': t})
        r = self.client.get(f'/board/api/metrics/{m.id}/insights/?days=7').json()['data']
        self.assertEqual(r['triggers']['trigger'], {'a': 2, 'b': 1})
        self.assertEqual(sum(r['time_of_day']), 3)
        self.assertEqual(r['daily'][-1]['value'], 3.0)

    def test_metrics_are_owner_scoped(self):
        theirs = self.make(user=self.other)
        self.assertEqual(self.client.post(f'/board/api/metrics/{theirs.id}/log/', {'value': 1}, content_type='application/json').status_code, 404)

    def test_sleep_card_mirrors_into_sleep_metric_and_journal_text_into_default_journal(self):
        r = self.client.put('/board/api/daily_data/2026-11-05/', {'sleep_hours': '7.5', 'journal': 'good day'},
                            content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content)
        sleep = Metric.objects.get(user=self.user, is_system=True)
        self.assertEqual(MetricEntry.objects.get(metric=sleep).value, Decimal('7.5'))
        self.assertEqual(sleep.journal.entries.get().text, 'good day')
        self.client.put('/board/api/daily_data/2026-11-05/', {'journal': ''}, content_type='application/json')
        self.assertFalse(sleep.journal.entries.exists())

    def test_habit_checklist_steps_and_stages_mark_the_habit_done(self):
        h = self.habit(user=self.user, habit='Rehab', identity='x',
                                 created_at=at(8, day=TODAY - timedelta(days=3)))
        j = 'application/json'
        s1 = self.client.post(f'/board/api/habits/{h.id}/steps/', {'name': 'Glute bridges', 'target': '2 x 10', 'stage': 1}, content_type=j).json()['data']
        s2 = self.client.post(f'/board/api/habits/{h.id}/steps/', {'name': 'Strength set', 'stage': 2}, content_type=j).json()['data']
        steps = self.client.get(f'/board/api/habits/{h.id}/steps/').json()['data']['steps']
        self.assertEqual([s['visible'] for s in steps], [True, False])
        self.client.put(f'/board/api/habit_steps/{s1["id"]}/log/', {'done': True}, content_type=j)
        self.assertTrue(HabitLog.objects.get(habit=h, date=TODAY).is_done)       # only stage 1 is required
        h.current_stage = 2
        h.save()
        self.client.put(f'/board/api/habit_steps/{s2["id"]}/log/', {'done': False}, content_type=j)
        self.assertFalse(HabitLog.objects.get(habit=h, date=TODAY).is_done)

    def test_other_users_habit_steps_are_not_reachable(self):
        h = self.habit(user=self.other, habit='Rehab', identity='x')
        self.assertEqual(self.client.get(f'/board/api/habits/{h.id}/steps/').status_code, 404)


class PrivacyTests(Base):
    def setUp(self):
        super().setUp()
        self.secret = self.habit(user=self.user, habit='Quit sugar', identity='x', is_private=True,
                                           created_at=at(8, day=TODAY - timedelta(days=3)))
        self.plain = self.habit(user=self.user, habit='Read', identity='x',
                                          created_at=at(8, day=TODAY - timedelta(days=3)))
        self.metric = Metric.objects.create(user=self.user, name='Coffee', kind='counter', quick_steps=[1],
                                            is_private=True)
        self.j = 'application/json'

    def unlock(self):
        self.client.post('/board/api/private/pin/', {'pin': '4821'}, content_type=self.j)
        return self.client.post('/board/api/private/unlock/', {'pin': '4821'}, content_type=self.j)

    def names(self):
        return [h['habit'] for h in self.client.get('/board/api/habits/').json()['data']]

    def test_pin_validation_and_hash_never_exposed(self):
        self.assertEqual(self.client.post('/board/api/private/pin/', {'pin': '12'}, content_type=self.j).status_code, 400)
        self.assertEqual(self.client.post('/board/api/private/pin/', {'pin': 'abcd'}, content_type=self.j).status_code, 400)
        self.client.post('/board/api/private/pin/', {'pin': '4821'}, content_type=self.j)
        ud = self.client.get('/board/api/user_details/').json()['data']
        self.assertNotIn('private_pin_hash', ud)
        self.assertTrue(ud['has_private_pin'])

    def test_locked_hides_every_private_row_with_no_placeholder(self):
        self.client.post('/board/api/private/pin/', {'pin': '4821'}, content_type=self.j)
        self.assertEqual(self.names(), ['Read'])
        # Only the visible built-in Sleep tracker is left; the private ones are gone
        self.assertEqual([x['name'] for x in self.client.get('/board/api/metrics/').json()['data']], ['Sleep'])
        self.assertEqual(self.client.get(f'/board/api/metrics/{self.metric.id}/').status_code, 404)
        self.assertEqual(self.client.get(f'/board/api/habits/{self.secret.id}/steps/').status_code, 404)
        self.assertEqual(self.client.put(f'/board/api/habits/{self.secret.id}/toggle/', {'date': '2026-11-05'},
                                         content_type=self.j).status_code, 404)
        self.assertEqual(self.client.post(f'/board/api/metrics/{self.metric.id}/log/', {}, content_type=self.j).status_code, 404)
        from board.models import Journal
        Journal.objects.create(user=self.user, name='Quit diary', is_private=True)
        self.assertEqual([x['name'] for x in self.client.get('/board/api/journal_books/').json()['data']], ['Journal'])

    def test_unlock_shows_them_and_lock_hides_them_again(self):
        self.assertEqual(self.unlock().status_code, 200)
        self.assertEqual(sorted(self.names()), ['Quit sugar', 'Read'])
        self.assertIn(self.metric.name, [x['name'] for x in self.client.get('/board/api/metrics/').json()['data']])
        self.client.post('/board/api/private/lock/', {}, content_type=self.j)
        self.assertEqual(self.names(), ['Read'])

    def test_unlock_expires_after_the_window(self):
        import time as _time
        self.unlock()
        # The unlock window runs on the real clock, so check against it (not the frozen NOW)
        later = _time.time() + 11 * 60
        with mock.patch('time.time', return_value=later):
            self.assertEqual(self.names(), ['Read'])

    def test_five_wrong_pins_lock_unlocking_for_fifteen_minutes(self):
        self.client.post('/board/api/private/pin/', {'pin': '4821'}, content_type=self.j)
        for _ in range(4):
            self.assertEqual(self.client.post('/board/api/private/unlock/', {'pin': '0000'}, content_type=self.j).status_code, 403)
        r = self.client.post('/board/api/private/unlock/', {'pin': '0000'}, content_type=self.j)
        self.assertEqual(r.status_code, 429)
        self.assertEqual(self.client.post('/board/api/private/unlock/', {'pin': '4821'}, content_type=self.j).status_code, 429)

    def test_timeline_hides_private_habit_events_until_unlocked(self):
        from board.models import TimelineEvent
        TimelineEvent.objects.create(user=self.user, timestamp=at(9), event_type='habit', event='Time to: Quit sugar',
                                     reference={'model': 'Habit', 'id': self.secret.id}, action={'mark_done': [True, False]})
        events = lambda: [e['event'] for e in self.client.get('/board/api/timeline/?date=2026-11-05').json()['data']]
        self.client.post('/board/api/private/pin/', {'pin': '4821'}, content_type=self.j)
        self.assertNotIn('Time to: Quit sugar', events())
        self.assertNotIn('Reminder', events())
        self.secret.private_reminder = True
        self.secret.save()
        self.assertIn('Reminder', events())
        self.assertNotIn('Time to: Quit sugar', events())
        self.client.post('/board/api/private/unlock/', {'pin': '4821'}, content_type=self.j)
        self.assertIn('Time to: Quit sugar', events())

    def test_score_and_achievements_leave_private_habits_out_while_locked(self):
        HabitLog.objects.create(habit=self.plain, date=TODAY, is_done=True)
        self.client.post('/board/api/private/pin/', {'pin': '4821'}, content_type=self.j)
        locked = self.client.get('/board/api/productivity_score/?date=2026-11-05').json()['data']['breakdown']
        self.assertEqual(locked['habits_due'], 1)
        self.unlock()
        unlocked = self.client.get('/board/api/productivity_score/?date=2026-11-05').json()['data']['breakdown']
        self.assertEqual(unlocked['habits_due'], 2)

    def test_streaks_still_count_private_activity(self):
        HabitLog.objects.create(habit=self.secret, date=TODAY - timedelta(days=1), is_done=True)
        close_pending_days(self.user.id, now=NOW)
        self.assertEqual(DaySummary.objects.get(date=TODAY - timedelta(days=1)).outcome, 'legacy')

    def test_forgotten_pin_resets_through_an_email_code(self):
        from django.core import mail
        self.client.post('/board/api/private/pin/', {'pin': '4821'}, content_type=self.j)
        self.assertEqual(self.client.post('/board/api/private/reset/request/', {}, content_type=self.j).status_code, 200)
        code = mail.outbox[0].body.split('code is ')[1][:6]
        self.assertEqual(self.client.post('/board/api/private/reset/confirm/', {'code': '000000', 'pin': '9999'},
                                          content_type=self.j).status_code, 403)
        self.assertEqual(self.client.post('/board/api/private/reset/confirm/', {'code': code, 'pin': '9999'},
                                          content_type=self.j).status_code, 200)
        self.assertEqual(self.client.post('/board/api/private/unlock/', {'pin': '9999'}, content_type=self.j).status_code, 200)

    def test_private_habit_cannot_be_shared_with_a_partner(self):
        r = self.client.post('/board/api/accountability_partners/', {'habit_id': self.secret.id, 'email': 'x@example.com'},
                             content_type=self.j)
        self.assertEqual(r.status_code, 400)



class RoutineScoreTests(Base):
    def score(self):
        return self.client.get('/board/api/productivity_score/?date=2026-11-05').json()['data']

    def test_routine_counts_done_over_the_days_blocks_and_leaves_skipped_out(self):
        self.routine()
        self.log(self.read, 'done')
        self.log(self.dsa, 'skipped')
        # Wake, Reading, Office, Games make the day (DSA skipped); Reading is done
        d = self.score()
        self.assertEqual((d['breakdown']['routine_done'], d['breakdown']['routine_due']), (1, 4))

    def test_score_starts_at_zero_and_reaches_ten_only_when_the_day_is_done(self):
        self.assertEqual(self.score()['total'], 0.0)        # nothing to do but the journal, not written
        self.routine()
        self.assertEqual(self.score()['total'], 0.0)        # free points for an empty day are gone
        for e in (self.wake, self.dsa, self.read, self.office, self.game):
            self.log(e, 'done')
        self.assertEqual(self.score()['total'], 7.5)        # routine 3 of the 4 available
        DailyData.objects.create(user=self.user, date=TODAY, journal='good day')
        self.assertEqual(self.score()['total'], 10.0)

    def test_parts_say_what_made_the_score_and_whats_open(self):
        self.routine()
        self.log(self.read, 'done')
        d = self.score()
        parts = {p['key']: p for p in d['parts']}
        self.assertEqual(set(parts), {'routine', 'journal'})
        self.assertEqual((parts['routine']['done'], parts['routine']['of']), (1, 5))
        self.assertIn('Wake', parts['routine']['open'])
        self.assertEqual(parts['journal']['open'], ['Write today’s journal'])
        self.assertAlmostEqual(sum(p['max'] for p in d['parts']), 10, delta=0.1)

    def test_skipped_workout_and_the_health_habit_stay_out_of_habits(self):
        from board.models import HabitKind
        from fitness.models import SessionStatus, WorkoutSession
        self.habit(user=self.user, habit='Health', identity='x', kind=HabitKind.HEALTH, frequency=[])
        self.habit(user=self.user, habit='Activity', identity='x', kind=HabitKind.ACTIVITY, frequency=[])
        self.assertEqual(self.score()['breakdown']['habits_due'], 1)       # Activity only
        WorkoutSession.objects.create(user=self.user, date=TODAY, status=SessionStatus.SKIPPED, started_at=NOW)
        self.assertEqual(self.score()['breakdown']['habits_due'], 0)

    def test_trackers_count_logged_over_due_and_slips_earn_nothing(self):
        from board.metrics import ensure_slip_metric
        walk = Metric.objects.create(user=self.user, name='Walk', remind_at=time(8))
        Metric.objects.create(user=self.user, name='Water', remind_at=time(20))   # not due yet at 10:00
        Metric.objects.filter(user=self.user).update(created_at=NOW - timedelta(days=3))
        slip = ensure_slip_metric(self.user.id)
        MetricEntry.objects.create(metric=slip, date=TODAY, at=NOW, value=1)
        d = self.score()
        self.assertEqual((d['breakdown']['trackers_done'], d['breakdown']['trackers_due']), (0, 2))   # both are part of the day
        MetricEntry.objects.create(metric=walk, date=TODAY, at=NOW, value=2)
        self.assertEqual(self.score()['breakdown']['trackers_done'], 1)

    def test_a_done_routine_block_keeps_the_activity_streak(self):
        self.routine()
        self.log(self.wake, 'done', day=TODAY - timedelta(days=1))
        close_pending_days(self.user.id, now=NOW)
        self.assertEqual(DaySummary.objects.get(user=self.user, date=TODAY - timedelta(days=1)).outcome, 'legacy')

    def test_at_most_trackers_earn_by_default_and_at_least_on_reaching_target(self):
        tea = Metric.objects.create(user=self.user, name='Tea', unit='cups', direction='at_most', target=2)
        walk = Metric.objects.create(user=self.user, name='Walk', unit='km', direction='at_least', target=3,
                                     remind_at=time(20))   # reminder not passed at 10:00
        Metric.objects.filter(user=self.user).update(created_at=NOW - timedelta(days=3))
        b = lambda: (self.score()['breakdown']['trackers_done'], self.score()['breakdown']['trackers_due'])
        self.assertEqual(b(), (1, 2))                      # under the limit; walk not reached yet
        MetricEntry.objects.create(metric=tea, date=TODAY, at=NOW, value=3)
        self.assertEqual(b(), (0, 2))                      # over the limit: point taken
        MetricEntry.objects.create(metric=walk, date=TODAY, at=NOW, value=3)
        self.assertEqual(b(), (1, 2))                      # target reached: walk earns its share


class RaceTests(Base):
    """Reps through the day against a past day (board/race.py)."""

    def rep(self, habit, hh, day=TODAY, **kw):
        log = HabitLog.objects.create(habit=habit, date=day, is_done=True, **kw)
        HabitLog.objects.filter(pk=log.pk).update(logged_at=at(hh, day=day), updated_at=at(hh, day=day))
        return log

    def block(self, entry, hh, day=TODAY):
        BlockLog.objects.filter(pk=self.log(entry, 'done', day).pk).update(logged_at=at(hh, day=day))

    def race(self, **params):
        res = self.client.get('/board/api/race/', params)
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()['data']

    def test_points_are_minutes_of_the_day(self):
        h = self.habit(user=self.user, habit='Walk', detail='', identity='')
        self.rep(h, 6)
        self.block(self.entry('Build', 7), 8)
        data = self.race()
        self.assertEqual(data['points'], [360, 480])
        self.assertIsNone(data['last'])
        self.assertIsNone(data['best'])

    def test_a_block_that_ticks_a_habit_is_one_rep(self):
        h = self.habit(user=self.user, habit='Walk', detail='', identity='')
        self.rep(h, 6)
        self.block(self.entry('Morning walk', 6, habit=h), 6)
        self.assertEqual(self.race()['points'], [360])

    def test_last_is_the_same_weekday_then_the_latest_day(self):
        h = self.habit(user=self.user, habit='Walk', detail='', identity='')
        self.rep(h, 9, TODAY - timedelta(days=2))
        self.assertEqual(self.race()['last']['date'], (TODAY - timedelta(days=2)).isoformat())
        self.rep(h, 7, TODAY - timedelta(days=7))
        last = self.race()['last']
        self.assertEqual((last['date'], last['points']), ((TODAY - timedelta(days=7)).isoformat(), [420]))

    def test_best_is_the_highest_score_not_the_longest_list(self):
        a, b = (self.habit(user=self.user, habit=n, detail='', identity='') for n in 'ab')
        self.rep(a, 9, TODAY - timedelta(days=3))
        self.rep(b, 10, TODAY - timedelta(days=3))
        self.rep(a, 9, TODAY - timedelta(days=1))
        best = self.race()['best']
        self.assertEqual((best['date'], best['points']), ((TODAY - timedelta(days=3)).isoformat(), [540, 600]))
        # A day with only its one habit due, and done, beats two reps out of a longer list
        today = TODAY.weekday()
        only = (TODAY - timedelta(days=2)).weekday()
        for habit in (a, b):
            habit.frequency = [d for d in range(7) if d not in (only, today)]
            habit.save()
        c = self.habit(user=self.user, habit='c', detail='', identity='', frequency=[only])
        self.rep(c, 9, TODAY - timedelta(days=2))
        best = self.race()['best']
        self.assertEqual(best['date'], (TODAY - timedelta(days=2)).isoformat())
        self.assertEqual(len(best['points']), 1)
        self.assertEqual(best['score'][-1][1], self.client.get(
            '/board/api/productivity_score/', {'date': best['date']}).json()['data']['total'])

    def test_private_and_other_people_stay_out(self):
        self.rep(self.habit(user=self.user, habit='Secret', detail='', identity='', is_private=True), 6)
        self.rep(self.habit(user=self.other, habit='Theirs', detail='', identity=''), 6)
        self.assertEqual(self.race()['points'], [])

    def test_bad_input_and_foreign_squad(self):
        self.assertEqual(self.client.get('/board/api/race/', {'date': 'soon'}).status_code, 400)
        self.assertIsNone(self.race(squad=999)['squad'])


class ReminderPushTests(TestCase):
    def test_due_reminder_is_pushed_once_to_people_with_push_on(self):
        from unittest import mock
        from board.tasks import send_reminders
        from squads.models import NotificationLog, PushSubscription
        user = User.objects.create_user('push-me', 'p@example.com', 'x')
        UserDetail.objects.update_or_create(user=user, defaults={'is_onboarded': True})
        at = timezone.make_aware(datetime(2026, 11, 5, 10, 32))
        Metric.objects.create(user=user, name='Water', unit='l', kind='additive', remind_at=time(10, 30))
        with mock.patch('squads.flags.enabled', return_value=True), mock.patch('squads.notify.send_webpush', return_value=True) as push, \
                mock.patch('squads.notify.in_quiet_hours', return_value=(False, None)):
            self.assertEqual(send_reminders(now=at), 0)              # nobody has push on
            PushSubscription.objects.create(user=user, endpoint='https://push.example/1', keys={})
            send_reminders(now=at)
            send_reminders(now=at)
        self.assertEqual(push.call_count, 1)
        log = NotificationLog.objects.get(user=user)
        self.assertEqual((log.kind, log.title, log.channels), ('reminder', 'Tracker reminder', ['push']))
        self.assertIn('log=trackers', log.url)


class StreakEventTests(Base):
    """What the streak animations are told to play."""

    def events(self):
        from board.streak_events import pending_events
        return pending_events(self.user.id)['events']

    def run_of(self, n, ending):
        for i in range(n):
            summary(self.user, TODAY - timedelta(days=ending + i), 'met')

    def done_today(self):
        DailyData.objects.update_or_create(user=self.user, date=TODAY, defaults={'journal': 'x'})

    def seen(self, **body):
        return self.client.post('/board/api/streak_events/', {'today': TODAY.isoformat(), **body},
                                content_type='application/json')

    def test_a_rise_plays_once(self):
        self.run_of(3, ending=1)
        self.done_today()
        self.assertEqual(self.events(), [{'type': 'up', 'from': 3, 'to': 4}])
        self.assertEqual(self.seen(up=True).status_code, 200)
        self.assertEqual(self.events(), [])

    def test_a_freeze_covering_yesterday(self):
        self.run_of(3, ending=2)
        summary(self.user, TODAY - timedelta(days=1), 'frozen')
        [event] = self.events()
        self.assertEqual((event['type'], event['streak']), ('freeze', 3))
        self.seen()
        self.assertEqual(self.events(), [])

    def test_a_break_reports_what_was_lost_even_after_a_freeze(self):
        self.run_of(4, ending=3)
        summary(self.user, TODAY - timedelta(days=2), 'frozen')
        summary(self.user, TODAY - timedelta(days=1), 'missed')
        [event] = self.events()
        self.assertEqual((event['type'], event['lost'], len(event['saved'])), ('broken', 4, 1))

    def test_missing_with_no_streak_says_nothing(self):
        summary(self.user, TODAY - timedelta(days=2), 'missed')
        summary(self.user, TODAY - timedelta(days=1), 'missed')
        self.assertEqual(self.events(), [])


class InboxZeroTests(Base):
    fixtures = ['achievements']

    def unlocked(self):
        from board.gamification import check_and_award_achievements
        return 'inbox_zero' in [a['key'] for a in check_and_award_achievements(self.user.id)]

    def task(self, **kw):
        from board.models import Task
        return Task.objects.create(user=self.user, task_name='t', **kw)

    def test_deleting_the_rest_of_the_list_earns_nothing(self):
        self.task(is_done=True)
        self.task(is_deleted=True)
        self.assertFalse(self.unlocked())

    def test_finishing_the_list_earns_it(self):
        self.task(is_done=True)
        self.assertTrue(self.unlocked())


class FreezeRewardTests(Base):
    fixtures = ['achievements']

    def freezes(self):
        self.detail.refresh_from_db()
        return self.detail.freezes

    def test_a_level_pays_one_freeze_once_even_if_undone_and_redone(self):
        from board.gamification import award_points, deduct_points
        UserDetail.objects.filter(pk=self.detail.pk).update(total_points=495, level=1, freezes=0)
        with mock.patch('board.gamification.check_and_award_achievements', return_value=[]):
            award_points(self.user.id, 'habit')
            deduct_points(self.user.id, 'habit')
            award_points(self.user.id, 'habit')
        self.assertEqual(self.freezes(), 1)

    def test_a_trophy_pays_a_freeze_and_moves_to_its_next_level(self):
        from board.gamification import check_and_award_achievements, trophy_board
        from board.models import Task
        UserDetail.objects.filter(pk=self.detail.pk).update(freezes=0)
        Task.objects.create(user=self.user, task_name='t', is_done=True)
        got = check_and_award_achievements(self.user.id)
        self.assertEqual(self.freezes(), min(len(got), 5))
        tasks = next(t for t in trophy_board(self.user.id) if t['name'] == 'Tasks')
        self.assertEqual((tasks['level'], tasks['levels'], tasks['next']['have'], tasks['next']['target']), (1, 2, 1, 100))

    def test_score_history_covers_the_range_asked_for(self):
        User.objects.filter(pk=self.user.pk).update(date_joined=NOW - timedelta(days=200))
        get = lambda n: len(self.client.get(f'/board/api/productivity_score_history/?days={n}').json()['data'])
        self.assertEqual((get(30), get(90), get(365)), (30, 90, 201))


class MeetingTickTests(TestCase):
    def test_a_meeting_can_be_marked_done_and_unmarked(self):
        user = User.objects.create_user('meet', 'meet@example.com', 'x')
        self.client.force_login(user)
        session = self.client.session
        session['user_id'] = user.id
        session.save()
        event = TimelineEvent.objects.create(user=user, timestamp=timezone.now(), event_type=TimelineEventType.MEETING,
                                             event='Standup', reference={'gcal_event_id': 'g1'})
        url = f'/board/api/timeline/{event.pk}/respond/'
        res = self.client.put(url, {'action_response': {'mark_done': True}}, content_type='application/json')
        self.assertEqual(res.status_code, 200)
        event.refresh_from_db()
        self.assertEqual(event.action_response, {'mark_done': True})
        self.assertEqual(self.client.delete(url).status_code, 200)
        event.refresh_from_db()
        self.assertIsNone(event.action_response)


class PinResetCodeTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('pin', 'pin@example.com', 'x')
        UserDetail.objects.get_or_create(user=self.user)

    def code(self):
        privacy.send_reset_code(self.user)
        return re.search(r'code is (\d{6})', mail.outbox[-1].body).group(1)

    def test_code_outlives_the_server_process_and_works_once(self):
        code = self.code()
        cache.clear()
        self.assertTrue(privacy.check_reset_code(self.user.id, f' {code} '))
        self.assertFalse(privacy.check_reset_code(self.user.id, code))

    def test_code_stops_working_after_five_wrong_tries_or_15_minutes(self):
        code = self.code()
        wrong = '000000' if code != '000000' else '000001'
        for _ in range(5):
            self.assertFalse(privacy.check_reset_code(self.user.id, wrong))
        self.assertFalse(privacy.check_reset_code(self.user.id, code))
        code = self.code()
        UserDetail.objects.filter(user=self.user).update(pin_reset_expires=timezone.now())
        self.assertFalse(privacy.check_reset_code(self.user.id, code))
