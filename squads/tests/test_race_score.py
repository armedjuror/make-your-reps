from datetime import time, timedelta

from board.models import Habit, HabitLog, UserDetail
from board.race import race

from .base import MON, SquadTestCase, at


class SquadRaceScoreTests(SquadTestCase):
    def done(self, user, day, hour):
        habit, _ = Habit.objects.get_or_create(user=user, habit='Walk', defaults={'detail': '', 'identity': ''})
        log = HabitLog.objects.create(habit=habit, date=day, is_done=True)
        HabitLog.objects.filter(pk=log.pk).update(logged_at=at(day, hour), updated_at=at(day, hour))

    def test_the_squad_line_is_the_members_average_score(self):
        board = self.squad(self.meera, self.kabir)
        self.travel(at(MON, 20))
        detail = UserDetail.objects.get(user=self.arjun)
        self.done(self.meera, MON - timedelta(days=1), 9)
        one = race(self.arjun.id, detail, MON, squad_id=board.id)
        self.assertIsNone(one['squad'] and one['squad']['score'])     # one active member would be readable
        self.done(self.kabir, MON - timedelta(days=1), 10)
        score = race(self.arjun.id, detail, MON, squad_id=board.id)['squad']['score']
        self.assertTrue(score)
        self.assertEqual([m for m, _ in score], sorted(m for m, _ in score))
        self.assertTrue(0 < score[-1][1] <= 10)
