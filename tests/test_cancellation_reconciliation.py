import unittest
from datetime import datetime
from pathlib import Path
from family_os.core import FamilyStore, Fact
from family_os.server import PendingParser

class Parser:
    def parse(self, text, at):
        return [Fact('event','maya school outing','scheduled_for','2026-11-08',.9)]

class CancellationReconciliationTest(unittest.TestCase):
    def test_explicit_raw_cancellation_invalidates_linked_advice(self):
        at=datetime.fromisoformat('2026-11-07T10:00:00-05:00')
        store=FamilyStore(Path(':memory:'))
        event=store.add_note('Maya has a school outing tomorrow.',Parser(),at)[0]
        store.save_suggestion({'key':'test','message':'Set aside lunchbox','reason':'outing','supporting_ids':[event['id']]},at)
        self.assertIsNotNone(store.outstanding_suggestion(at))
        store.add_note("Maya's school outing tomorrow is cancelled.",PendingParser(),at)
        self.assertIsNone(store.outstanding_suggestion(at))
        self.assertEqual(store.get_observation(event['id'])['status'],'cancelled')
        store.connection.close()

    def test_unrelated_uncertain_wrong_day_and_negated_notes_preserve_event(self):
        at=datetime.fromisoformat('2026-11-07T10:00:00-05:00')
        for text in ["Dev's school outing tomorrow is cancelled.", "Maya's school outing today is cancelled.", "Maya's school outing tomorrow is not cancelled.", "Maybe Maya's school outing tomorrow is cancelled.", "If Maya's school outing tomorrow is cancelled.", "Is Maya's school outing tomorrow cancelled?", "Maya's school outing is cancelled."]:
            with self.subTest(text=text):
                store=FamilyStore(Path(':memory:'))
                event=store.add_note('Maya has a school outing tomorrow.',Parser(),at)[0]
                store.add_note(text,PendingParser(),at)
                self.assertEqual(store.get_observation(event['id'])['status'],'active')
                store.connection.close()
