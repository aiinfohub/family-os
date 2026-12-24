import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from family_os.core import ConsequenceEngine, Fact, FamilyStore
from family_os.temporal import INACTIVE, source_clock
from test_model_contract import StaticParser, FakeProvider, candidate


class TimeBoundaryTest(unittest.TestCase):
    def setUp(self):
        self.store = FamilyStore(Path(':memory:'))
        self.before = datetime.fromisoformat('2027-01-05T08:01:00-05:00')

    def tearDown(self):
        self.store.connection.close()

    def add_train(self):
        return self.store.add_note('Train tomorrow at 8:02 AM. Print tickets.', StaticParser([
            Fact('event', 'train', 'scheduled_for', '2027-01-05', .95, source_span='Train tomorrow at 8:02 AM.'),
            Fact('commitment', 'print tickets', 'status', 'pending', .95, source_span='Print tickets.')
        ]), self.before-timedelta(hours=14))

    def test_saved_card_disappears_at_explicit_start_within_cache_window(self):
        rows = self.add_train()
        provider = FakeProvider([candidate([r['id'] for r in rows], message='Consider printing the train tickets.')])
        engine = ConsequenceEngine(provider)
        self.assertIsNotNone(engine.evaluate(self.store, self.before, True))
        self.assertIsNotNone(self.store.outstanding_suggestion(self.before))
        self.assertEqual(self.store.outstanding_suggestion(self.before)['expires_at'], '2027-01-05T08:02:00-05:00')
        at_start = self.before+timedelta(minutes=1)
        self.assertIsNone(self.store.outstanding_suggestion(at_start))
        # Only the pending task remains usable; no stale cache result or new call.
        self.assertIsNone(engine.evaluate(self.store, at_start, False))
        self.assertEqual(provider.calls, 2)

    def test_weekly_start_rolls_forward_without_reusing_previous_advice(self):
        before = datetime.fromisoformat('2027-01-06T15:59:00-05:00')
        rows = self.store.add_note('Swimming every Wednesday at 4:00 PM. Pack bag before each lesson.', StaticParser([
            Fact('event', 'swimming', 'scheduled_for', 'every wednesday', .95, source_span='Swimming every Wednesday at 4:00 PM.'),
            Fact('need', 'swim bag', 'needed', 'true', .95, source_span='Pack bag before each lesson.')
        ]), before-timedelta(days=1))
        c = candidate([r['id'] for r in rows], message='Consider packing the swim bag.')['candidates'][0]
        self.assertIsNotNone(ConsequenceEngine()._validate_candidate(c, self.store.reasoning_facts(before), self.store, before, True))
        after = before+timedelta(minutes=1)
        self.assertIsNone(self.store.outstanding_suggestion(after))
        projected = self.store.reasoning_facts(after)
        self.assertTrue(all(f['occurrence_date']=='2027-01-13' and f['freshness']=='not_due' for f in projected))
        self.assertTrue(all(f['freshness'] not in INACTIVE for f in self.store.reasoning_facts(before+timedelta(days=6))))

    def test_ambiguous_times_are_not_assigned_a_clock(self):
        for text in ['after school', 'at 8', 'at 8 AM or 9 AM', 'between 8 AM and 9 AM',
                     'at 8 AM PST', 'around 8 AM', 'at 25:00', 'at 8:70 AM']:
            with self.subTest(text=text):
                self.assertIsNone(source_clock(text))
        self.assertEqual(source_clock('at 12:00 AM').hour, 0)
        self.assertEqual(source_clock('at 12 PM').hour, 12)
        self.assertEqual(source_clock('at 16:30').hour, 16)

    def test_model_only_time_is_not_treated_as_a_reported_deadline(self):
        self.store.add_note('Train tomorrow.', StaticParser([
            Fact('event', 'train', 'scheduled_for', '2027-01-05T08:00:00', .95, source_span='Train tomorrow.')
        ]), self.before-timedelta(hours=14))
        event = self.store.reasoning_facts(self.before)[0]
        self.assertNotIn('event_start', event)
        self.assertNotIn(event['freshness'], INACTIVE)

    def test_already_done_does_not_return_when_only_cooldown_expires(self):
        at = datetime.fromisoformat('2027-01-04T18:00:00-05:00')
        rows = self.store.add_note('Trip tomorrow; print tickets.', StaticParser([
            Fact('event', 'train', 'scheduled_for', '2027-01-05', .95),
            Fact('commitment', 'print tickets', 'status', 'pending', .95)
        ]), at)
        c = candidate([r['id'] for r in rows], message='Consider printing tickets.')['candidates'][0]
        engine = ConsequenceEngine()
        made = engine._validate_candidate(c, self.store.reasoning_facts(at), self.store, at, True)
        with patch('family_os.core.now_local', return_value=at+timedelta(minutes=1)):
            self.store.feedback(made['id'], 'already_done')
        later = at+timedelta(hours=13)
        self.assertIsNone(engine._validate_candidate(c, self.store.reasoning_facts(later), self.store, later, False))
        replacement = self.store.add_note('Replacement train tickets still need printing.', StaticParser([
            Fact('commitment', 'print tickets', 'status', 'pending', .95)
        ]), later)
        refreshed = {**c, 'supporting_ids': [rows[0]['id'], replacement[0]['id']]}
        self.assertIsNotNone(engine._validate_candidate(refreshed, self.store.reasoning_facts(later), self.store, later, False))


if __name__ == '__main__':
    unittest.main()
