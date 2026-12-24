import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from types import SimpleNamespace

from family_os.brief import add_event, ask, evening_brief
from family_os.core import Fact
from family_os.server import App
from test_known_items import png

TZ = ZoneInfo('America/New_York')
SUNDAY_EVENING = datetime(2026, 11, 15, 19, tzinfo=TZ)


class BriefTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        with patch('family_os.server.provider_from_environment', return_value=None):
            self.app = App(Path(self.tmp.name) / 'fictional.db')
        self.store, self.memory = self.app.store, self.app.visual_memory

    def tearDown(self):
        self.store.connection.close()
        self.tmp.cleanup()

    def brief(self, at=SUNDAY_EVENING):
        return evening_brief(self.store, self.memory, at)

    def photo(self, room, colour, hour, objects):
        with patch('family_os.core.now_local', return_value=SUNDAY_EVENING), patch('family_os.photos.now_local', return_value=SUNDAY_EVENING):
            shot = self.app.photos.upload({'room': room, 'captured_at': SUNDAY_EVENING.replace(hour=hour).isoformat(), 'image': png(colour)})
            self.app.photos.confirm(shot['id'], objects)

    def test_tomorrow_lists_plans_in_time_order_with_the_item_each_needs(self):
        self.memory.add_item('swim bag', 'red drawstring bag', "Maya's swimming class")
        self.memory.add_item('bike helmet', 'yellow helmet', 'cycling')
        self.photo('entryway', 'red', 17, [{'item': 'swim bag', 'location': 'on the bench'}])
        add_event(self.store, 'Dentist before lunch', '2026-11-16', '11:00', at=SUNDAY_EVENING)
        add_event(self.store, 'Maya swimming class', '2026-11-16', '08:30', at=SUNDAY_EVENING)
        tomorrow = self.brief()['tomorrow']
        self.assertEqual([(e['title'], e['start'][11:16]) for e in tomorrow['events']], [('maya swimming class', '08:30'), ('dentist before lunch', '11:00')])
        self.assertEqual([[b['item'] for b in e['bring']] for e in tomorrow['events']], [['swim bag'], []])
        self.assertEqual(tomorrow['events'][0]['bring'][0]['location'], 'on the bench')
        self.assertIn('swim bag was last seen on the bench in the entryway', ' '.join(self.brief()['say']))
        self.assertFalse(tomorrow['heavy'])

    def test_item_that_left_its_spot_and_item_never_seen_are_said_plainly(self):
        self.memory.add_item('swim bag', 'red drawstring bag', "Maya's swimming class")
        self.memory.add_item('goggles', 'blue goggles', 'swimming')
        self.photo('entryway', 'red', 15, [{'item': 'swim bag', 'location': 'on the bench'}])
        self.photo('entryway', 'blue', 17, [{'item': 'umbrella', 'location': 'corner'}])
        add_event(self.store, 'Swimming', '2026-11-16', at=SUNDAY_EVENING)
        said = ' '.join(self.brief()['say'])
        self.assertIn('a later photo no longer shows it there', said)
        self.assertIn('no recorded place for the goggles', said)

    def test_weekly_event_repeats_and_a_heavy_day_is_flagged_the_evening_before(self):
        add_event(self.store, 'Piano', '2026-11-18', '16:00', weekly=True, at=SUNDAY_EVENING)  # Wednesdays
        for title in ('Office', 'School play'):
            add_event(self.store, title, '2026-11-18', at=SUNDAY_EVENING)
        brief = self.brief()
        wednesday = brief['week'][2]
        self.assertEqual((wednesday['weekday'], len(wednesday['events']), wednesday['heavy']), ('Wednesday', 3, True))
        self.assertIn('Wednesday looks heavy with 3 plans. Tuesday evening is the time to prepare.', brief['say'])
        self.assertEqual(brief['say'][0], 'Nothing is on the calendar for tomorrow.')
        following = evening_brief(self.store, self.memory, datetime(2026, 11, 24, 19, tzinfo=TZ))['tomorrow']  # next Tuesday evening
        self.assertEqual([e['title'] for e in following['events']], ['piano'])

    def test_ask_answers_where_an_item_is_what_is_on_tomorrow_and_admits_what_it_does_not_know(self):
        self.memory.add_item('keys', 'bunch of keys', '')
        self.memory.add_item('swim bag', 'red drawstring bag', 'swimming')
        self.photo('laundry room', 'red', 17, [{'item': 'keys', 'location': 'on the shelf'}])
        say = lambda q: ask(self.store, self.memory, q, SUNDAY_EVENING)
        self.assertEqual(say('Hey, where are my keys?'), {'answer': 'The keys were last seen on the shelf in the laundry room, today at 5:00 pm.', 'items': ['keys'], 'found': True})
        self.assertIn('no recorded place for the swim bag', say('where is the swim bag')['answer'])
        self.assertIn('Nothing is on the calendar for tomorrow.', say("What's on tomorrow?")['answer'])
        self.assertIn('keys, swim bag', say('where is my passport')['answer'])
        self.photo('laundry room', 'blue', 18, [{'item': 'umbrella', 'location': 'corner'}])
        self.assertIn('no longer shows the keys there', say('keys')['answer'])
        with self.assertRaises(ValueError): say('')
        note = SimpleNamespace(parse=lambda text, at: [Fact('object', 'swim bag', 'last_known_location', 'car', 0.9)])
        self.store.add_note('the swim bag is in the car', note, SUNDAY_EVENING.replace(hour=18, minute=30))
        self.assertEqual(say('swim bag?')['answer'], 'The last note about the swim bag says: car, today at 6:30 pm.')

    def test_bad_entries_are_refused(self):
        for title, day, clock in (('', '2026-11-16', ''), ('Swim', 'next week', ''), ('Swim', '2026-11-16', '25:00'), ('x' * 81, '2026-11-16', '')):
            with self.assertRaises(ValueError): add_event(self.store, title, day, clock)


if __name__ == '__main__':
    unittest.main()
