from datetime import timedelta

from django.core import mail
from django.test import override_settings

from board.models import Habit, HabitLog, MetricEntry
from squads import challenges as ch_mod, core, focus, items
from squads.evaluator import evaluate_board_day
from squads.models import (Board, CalendarDelivery, Challenge, ChallengeParticipant, Contribution, FeedItem,
                           FocusSession)
from squads.tests.base import MON, SquadTestCase, at


class FocusTests(SquadTestCase):
    def schedule(self, b, **kw):
        with self.captureOnCommitCallbacks(execute=True):
            return focus.schedule(b, self.arjun.id, start_at=at(MON, 7), block_minutes=50, blocks=2, **kw)

    def test_ics_request_update_and_cancel(self):
        b = self.squad(self.meera)
        s = self.schedule(b)
        self.assertEqual(len(mail.outbox), 2)
        ics = mail.outbox[0].attachments[0][1]
        self.assertIn('METHOD:REQUEST', ics)
        self.assertIn('STATUS:CONFIRMED', ics)
        self.assertIn(f'UID:{s.ics_uid}', ics)
        self.assertIn('SEQUENCE:0', ics)
        self.assertIn('/squads/focus/rsvp/', mail.outbox[0].alternatives[0][0])   # optional RSVP links
        with self.captureOnCommitCallbacks(execute=True):
            focus.edit(s, self.arjun.id, start_at=at(MON, 8))
        self.assertIn('SEQUENCE:1', mail.outbox[-1].attachments[0][1])
        with self.captureOnCommitCallbacks(execute=True):
            focus.cancel(s, self.arjun.id)
        last = mail.outbox[-1].attachments[0][1]
        self.assertIn('METHOD:CANCEL', last)
        self.assertIn('SEQUENCE:2', last)
        self.assertEqual(CalendarDelivery.objects.filter(session=s, channel='ics_email').count(), 2)

    def test_rsvp_link_round_trip(self):
        b = self.squad(self.meera)
        s = self.schedule(b)
        token = focus.rsvp_token(s, self.meera.id, 'yes')
        resp = self.client.get(f'/squads/focus/rsvp/{token}/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(s.rsvps.get(user=self.meera).response, 'yes')

    def attend(self, s, user, minutes, start=None):
        t = start or s.start_at
        focus.heartbeat(s, user.id, now=t)
        for _ in range(0, minutes * 60, 60):
            t += timedelta(seconds=60)
            focus.heartbeat(s, user.id, now=t)

    def test_quorum_points_and_auto_log(self):
        b = self.squad(self.meera, self.kabir)
        study = Habit.objects.get(board=b)
        s = self.schedule(b, linked_habit=study)
        self.attend(s, self.arjun, 109)                     # stays for both blocks
        self.attend(s, self.meera, 50 + 10 + 40)            # 90 of 100 focus minutes: completed
        self.attend(s, self.kabir, 30)                      # leaves early
        late = self.user('late', 'Late')
        core._add_member(b, late.id)
        with self.assertRaises(focus.FocusError):     # late join closes when the first block ends
            focus.heartbeat(s, late.id, now=s.start_at + timedelta(minutes=51))
        focus.close(s, now=s.end_at + timedelta(minutes=1))
        s.refresh_from_db()
        self.assertTrue(s.quorum_met)
        done = {a.user_id: a.completed for a in s.attendance.all()}
        self.assertEqual(done, {self.arjun.id: True, self.meera.id: True, self.kabir.id: False})
        meera_copy = items.linked_copy(study, self.meera.id)
        self.assertTrue(HabitLog.objects.get(habit=meera_copy, date=MON).is_done)   # auto-logged
        self.travel(at(MON + timedelta(days=1), 11))
        evaluate_board_day(b, MON)
        self.assertEqual(Contribution.objects.get(board=b, user=self.meera, reason='focus').points, 15)
        self.assertEqual(Contribution.objects.get(board=b, user=self.arjun, reason='focus_host').points, 5)
        self.assertFalse(Contribution.objects.filter(board=b, user=self.kabir, reason='focus').exists())

    def test_solo_session_logs_without_points(self):
        b = self.squad(self.meera)
        s = self.schedule(b)
        self.attend(s, self.arjun, 109)
        focus.close(s, now=s.end_at + timedelta(minutes=1))
        self.assertTrue(FeedItem.objects.filter(board=b, text__startswith='Solo session').exists())
        self.travel(at(MON + timedelta(days=1), 11))
        evaluate_board_day(b, MON)
        self.assertFalse(Contribution.objects.filter(board=b, reason='focus').exists())

    def test_one_person_on_two_devices_counts_once(self):
        b = self.squad(self.meera)
        s = self.schedule(b)
        focus.heartbeat(s, self.arjun.id, now=s.start_at)
        focus.heartbeat(s, self.arjun.id, now=s.start_at + timedelta(seconds=30))
        self.assertEqual(s.attendance.count(), 1)


class ChallengeTests(SquadTestCase):
    start = at(MON - timedelta(days=2), 9)

    def test_streak_challenge_skip_then_drop_then_unofficial(self):
        ch = ch_mod.create_challenge(self.arjun, title='30 days of DSA', visibility='link', start_date=MON,
                                     days=5, skip_tokens=1)
        p = ch_mod.join(ch, self.meera)
        self.assertIsNotNone(p.habit)
        self.assertEqual(p.habit.board.type, 'personal')                       # lands in Today
        HabitLog.objects.create(habit=p.habit, date=MON, is_done=True)
        ch_mod.evaluate_participant(p, now=at(MON + timedelta(days=3), 11))   # day 2 missed: skip; day 3: drop
        p.refresh_from_db()
        self.assertEqual(p.days_done, 1)
        self.assertEqual(p.skips_used, 1)
        self.assertEqual(p.status, 'dropped')
        ch_mod.continue_unofficially(p)
        self.assertEqual(p.status, 'unofficial')

    def test_completion_card_and_percentile(self):
        ch = ch_mod.create_challenge(self.arjun, title='Walk', visibility='public', start_date=MON, days=2)
        p = ch_mod.join(ch, self.meera)
        q = ch_mod.join(ch, self.kabir)
        for d in (MON, MON + timedelta(days=1)):
            HabitLog.objects.create(habit=p.habit, date=d, is_done=True)
        ch_mod.evaluate_all(now=at(MON + timedelta(days=2), 11))
        p.refresh_from_db()
        q.refresh_from_db()
        self.assertEqual(p.status, 'completed')
        self.assertEqual(q.status, 'dropped')
        self.assertEqual(ch_mod.percentile(ch, p), 100)
        resp = self.client.get(f'/c/{ch.slug}/card/{p.id}/image.png')
        self.assertEqual(resp['Content-Type'], 'image/png')

    def test_log_today_from_the_board_then_leave_and_rejoin(self):
        ch = ch_mod.create_challenge(self.arjun, title='Walk', visibility='link', start_date=MON, days=5)
        p = ch_mod.join(ch, self.meera)
        self.travel(at(MON, 12))
        self.client.force_login(self.meera)
        url = f'/squads/api/challenges/{ch.slug}/'
        boards = self.client.get('/squads/api/boards/').json()['data']
        row = next(b for b in boards if b['type'] == 'challenge')
        self.assertTrue(row['can_log'] and row['can_leave'])
        self.assertFalse(row['done_today'])
        out = self.client.post(url + 'log/', {}, content_type='application/json').json()['data']
        self.assertTrue(out['done_today'])
        self.assertTrue(HabitLog.objects.get(habit=p.habit, date=MON).is_done)
        out = self.client.post(url + 'log/', {'done': False}, content_type='application/json').json()['data']
        self.assertFalse(out['done_today'])
        # Leave: off the leaderboard and the board's list
        self.client.post(url + 'leave/', {}, content_type='application/json')
        p.refresh_from_db()
        self.assertEqual(p.status, 'left')
        self.assertEqual(ch_mod.serialize(ch)['participant_count'], 0)
        self.assertFalse(any(b['type'] == 'challenge' for b in self.client.get('/squads/api/boards/').json()['data']))
        self.assertEqual(self.client.post(url + 'log/', {}, content_type='application/json').status_code, 400)
        # Rejoin while joining is open (before the deadline: none set, so only before start)
        ch.join_deadline = MON + timedelta(days=2)
        ch.save()
        p = ch_mod.join(ch, self.meera)
        self.assertEqual(p.status, 'active')

    def test_log_a_ladder_amount(self):
        ch = ch_mod.create_challenge(self.arjun, title='Pushups', kind='ladder', visibility='link', start_date=MON,
                                     days=3, item_name='Pushups', unit='reps', daily_target=10, ladder_step=5)
        ch_mod.join(ch, self.meera)
        self.travel(at(MON, 12))
        pr = ch_mod.log_today(ch, self.meera.id, 6)
        self.assertEqual(pr['value_today'], 6)
        pr = ch_mod.log_today(ch, self.meera.id, 4)
        self.assertTrue(pr['done_today'])
        with self.assertRaises(ch_mod.ChallengeError):
            ch_mod.log_today(ch, self.meera.id, 0)

    def test_deleted_habit_falls_back_or_links_another(self):
        ch = ch_mod.create_challenge(self.arjun, title='Walk', visibility='link', start_date=MON, days=5)
        p = ch_mod.join(ch, self.meera)
        self.travel(at(MON, 12))
        old = p.habit
        Habit.objects.filter(pk=old.pk).update(status='deleted')       # deleted from the board
        p.refresh_from_db()
        self.assertTrue(ch_mod.item_missing(ch, p))
        # Logging makes a fresh habit instead of writing to the deleted one
        ch_mod.log_today(ch, self.meera.id)
        p.refresh_from_db()
        self.assertNotEqual(p.habit_id, old.id)
        self.assertEqual(p.habit.status, 'active')
        self.assertTrue(HabitLog.objects.get(habit=p.habit, date=MON).is_done)
        self.assertFalse(ch_mod.item_missing(ch, p))
        # Or link one of their own habits; one tied to a squad is not offered
        mine = Habit.objects.create(user=self.meera, board=p.habit.board, habit='Evening walk')
        self.assertIn(mine.id, [o['id'] for o in ch_mod.link_options(ch, self.meera.id)])
        self.assertNotIn(p.habit_id, [o['id'] for o in ch_mod.link_options(ch, self.meera.id)])
        ch_mod.relink(ch, self.meera.id, mine.id)
        p.refresh_from_db()
        self.assertEqual(p.habit_id, mine.id)
        with self.assertRaises(ch_mod.ChallengeError):
            ch_mod.relink(ch, self.kabir.id)                         # not in it

    def test_deleted_tracker_is_recreated_through_the_api(self):
        ch = ch_mod.create_challenge(self.arjun, title='Pushups', kind='target', visibility='link', start_date=MON,
                                     days=3, item_name='Pushups', unit='reps', daily_target=10)
        p = ch_mod.join(ch, self.meera)
        self.travel(at(MON, 12))
        p.metric.delete()
        self.client.force_login(self.meera)
        url = f'/squads/api/challenges/{ch.slug}/relink/'
        row = next(b for b in self.client.get('/squads/api/boards/').json()['data'] if b['type'] == 'challenge')
        self.assertTrue(row['item_missing'])
        got = self.client.get(url).json()['data']
        self.assertEqual((got['missing'], got['item']), (True, 'tracker'))
        self.client.post(url, {}, content_type='application/json')
        p.refresh_from_db()
        self.assertIsNotNone(p.metric_id)
        self.assertEqual(ch_mod.log_today(ch, self.meera.id, 10)['done_today'], True)

    def test_host_deletes_the_challenge_and_people_keep_their_habits(self):
        ch = ch_mod.create_challenge(self.arjun, title='Walk', visibility='link', start_date=MON, days=5)
        p = ch_mod.join(ch, self.meera)
        habit_id, board_id = p.habit_id, ch.board_id
        self.client.force_login(self.arjun)
        rows = self.client.get('/squads/api/boards/').json()['data']
        row = next(b for b in rows if b['type'] == 'challenge')        # listed for the host, who didn't join
        self.assertEqual((row['status'], row['is_host']), ('hosting', True))
        url = f'/squads/api/challenges/{ch.slug}/'
        self.assertEqual(self.client.delete(url, {'confirm_title': 'nope'}, content_type='application/json').status_code, 400)
        self.client.force_login(self.meera)
        self.assertEqual(self.client.delete(url, {'confirm_title': 'Walk'}, content_type='application/json').status_code, 400)
        self.client.force_login(self.arjun)
        self.assertEqual(self.client.delete(url, {'confirm_title': 'Walk'}, content_type='application/json').status_code, 200)
        self.assertFalse(Challenge.objects.filter(pk=ch.pk).exists())
        self.assertFalse(Board.objects.filter(pk=board_id).exists())
        h = Habit.objects.get(pk=habit_id)                              # Meera's habit stays, unlinked
        self.assertIsNone(h.linked_squad_habit_id)

    def test_host_deletes_from_the_challenge_page(self):
        ch = ch_mod.create_challenge(self.arjun, title='Read', visibility='link', start_date=MON, days=5)
        self.client.force_login(self.arjun)
        self.assertContains(self.client.get(f'/c/{ch.slug}/'), 'Delete challenge')
        r = self.client.post(f'/c/{ch.slug}/', {'action': 'delete', 'confirm_title': 'Read'})
        self.assertRedirects(r, '/board/#squads', fetch_redirect_response=False)
        self.assertFalse(Challenge.objects.filter(pk=ch.pk).exists())

    def test_challenge_page_log_and_leave(self):
        ch = ch_mod.create_challenge(self.arjun, title='Read', visibility='link', start_date=MON, days=5)
        ch_mod.join(ch, self.meera)
        self.travel(at(MON, 12))
        self.client.force_login(self.meera)
        page = f'/c/{ch.slug}/'
        self.assertContains(self.client.get(page), 'Mark today done')
        self.client.post(page, {'action': 'log'})
        self.assertContains(self.client.get(page), 'Done today')
        self.client.post(page, {'action': 'leave'})
        self.assertEqual(ChallengeParticipant.objects.get(challenge=ch, user=self.meera).status, 'left')
        self.assertNotContains(self.client.get(page), 'Leave challenge')

    def test_ladder_target_climbs(self):
        ch = ch_mod.create_challenge(self.arjun, title='Pushups', kind='ladder', visibility='link', start_date=MON,
                                     days=3, item_name='Pushups', unit='reps', daily_target=10, ladder_step=5)
        p = ch_mod.join(ch, self.meera)
        MetricEntry.objects.create(metric=p.metric, date=MON, at=at(MON, 8), value=10)
        MetricEntry.objects.create(metric=p.metric, date=MON + timedelta(days=1), at=at(MON, 8), value=14)
        ch_mod.evaluate_participant(p, now=at(MON + timedelta(days=2), 11))
        p.refresh_from_db()
        self.assertEqual(p.days_done, 1)                   # day 2 needed 15
        self.assertEqual(p.status, 'dropped')

    def test_rules_lock_at_start_only_end_date_extends(self):
        ch = ch_mod.create_challenge(self.arjun, title='X', visibility='link', start_date=MON, days=5)
        self.travel(at(MON, 9))
        with self.assertRaises(ch_mod.ChallengeError):
            ch_mod.update_challenge(ch, self.arjun.id, {'skip_tokens': 3})
        ch_mod.update_challenge(ch, self.arjun.id, {'end_date': (MON + timedelta(days=10)).isoformat()})
        self.assertEqual(ch.days, 11)

    def test_late_join_rules_and_squad_visibility(self):
        b = self.squad(self.meera)
        ch = ch_mod.create_challenge(self.arjun, title='Squad only', start_date=MON, days=5, parent_board=b,
                                     join_deadline=MON + timedelta(days=1), late_join='ineligible')
        self.assertFalse(ch_mod.can_see(ch, self.kabir.id))
        with self.assertRaises(ch_mod.ChallengeError):
            ch_mod.join(ch, self.kabir)
        self.travel(at(MON + timedelta(days=1), 9))
        p = ch_mod.join(ch, self.meera)
        self.assertFalse(p.eligible)
        self.travel(at(MON + timedelta(days=2), 9))
        self.assertFalse(ch_mod.join_open(ch))

    def test_versus_team_scores(self):
        a = self.squad(self.meera)
        other = core.create_squad(self.kabir, name='Rivals')
        ch = ch_mod.create_challenge(self.arjun, title='Battle', kind='versus', visibility='link', start_date=MON,
                                     days=3, parent_board=a)
        ch_mod.enter_team(ch, a, self.arjun.id)
        ch_mod.enter_team(ch, other, self.kabir.id)
        scores = {t['name']: t['members'] for t in ch_mod.team_scores(ch)}
        self.assertEqual(scores, {'DSA grind': 2, 'Rivals': 1})

    def test_discover_and_public_page_without_account(self):
        ch = ch_mod.create_challenge(self.arjun, title='Public walk', visibility='public', start_date=MON, days=7)
        soon, popular = ch_mod.discover(today=MON - timedelta(days=1))
        self.assertIn(ch, soon)
        resp = self.client.get(f'/c/{ch.slug}/')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Public walk')
        self.assertNotContains(resp, 'arjun@example.com')          # display names only
