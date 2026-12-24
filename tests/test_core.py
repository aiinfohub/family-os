from datetime import datetime, timedelta
from pathlib import Path
import unittest
from zoneinfo import ZoneInfo

from family_os.core import ConsequenceEngine, FamilyStore, RuleParser


TZ = ZoneInfo("America/New_York")
EVENING = datetime(2026, 9, 8, 19, 0, tzinfo=TZ)


class FamilyOSTest(unittest.TestCase):
    def setUp(self):
        self.store = FamilyStore(Path(":memory:"))
        self.parser = RuleParser()
        self.engine = ConsequenceEngine()

    def tearDown(self):
        self.store.connection.close()

    def note(self, text, at=EVENING):
        return self.store.add_note(text, self.parser, at)

    def test_evidence_backed_dryer_preparation(self):
        self.note("I'm in the office tomorrow")
        self.note("The socks are inside a full dryer")
        result = self.engine.evaluate(self.store, EVENING, persist=False)
        self.assertIn("last noted inside a full dryer", result["message"])
        self.assertIn("when convenient tonight", result["message"])

    def test_silence_without_clothing_evidence(self):
        self.note("I'm in the office tomorrow")
        self.assertIsNone(self.engine.evaluate(self.store, EVENING, persist=False))

    def test_already_completed_preparation_is_silent(self):
        self.note("I'm in the office tomorrow")
        self.note("The socks are in a full dryer")
        self.note("I set aside the socks")
        self.assertIsNone(self.engine.evaluate(self.store, EVENING, persist=False))

    def test_corrected_evidence_is_removed(self):
        self.note("I'm in the office tomorrow")
        rows = self.note("The socks are in a full dryer")
        socks = next(row for row in rows if row["subject"] == "socks")
        self.store.mutate(socks["id"], "correct", self.parser, "The socks are on the shelf")
        self.assertIsNone(self.engine.evaluate(self.store, EVENING, persist=False))

    def test_deleted_evidence_is_removed(self):
        self.note("I'm in the office tomorrow")
        rows = self.note("The socks are in a full dryer")
        for row in rows:
            self.store.mutate(row["id"], "delete")
        self.assertIsNone(self.engine.evaluate(self.store, EVENING, persist=False))

    def test_stale_object_location_is_silent(self):
        old = EVENING - timedelta(days=3)
        self.note("The socks are in a full dryer", old)
        self.note("I'm in the office tomorrow", EVENING)
        self.assertIsNone(self.engine.evaluate(self.store, EVENING, persist=False))

    def test_temporal_relevance_changes(self):
        self.note("I'm in the office tomorrow")
        self.note("The socks are in a full dryer")
        morning = EVENING.replace(hour=10)
        self.assertIsNone(self.engine.evaluate(self.store, morning, persist=False))
        self.assertIsNotNone(self.engine.evaluate(self.store, EVENING, persist=False))

    def test_no_invented_grocery_need(self):
        self.note("I'm considering groceries because my in-laws are coming")
        self.assertIsNone(self.engine.evaluate(self.store, EVENING, persist=False))

    def test_no_financial_urgency(self):
        self.note("The home insurance paperwork is unfinished")
        self.assertIsNone(self.engine.evaluate(self.store, EVENING, persist=False))

    def test_object_memory_is_not_socks_only(self):
        row = self.note("I left my passport in the office drawer")[0]
        self.assertEqual((row["subject"], row["predicate"], row["value"]), ("passport", "last_known_location", "office drawer"))

    def test_repetition_is_suppressed(self):
        self.note("I'm in the office tomorrow")
        self.note("The socks are in a full dryer")
        self.assertIsNotNone(self.engine.evaluate(self.store, EVENING, persist=True))
        self.assertIsNone(self.engine.evaluate(self.store, EVENING + timedelta(minutes=5), persist=True))

    def test_unanswered_suggestion_remains_available_until_feedback(self):
        self.note("I'm in the office tomorrow")
        self.note("The socks are in a full dryer")
        created = self.engine.evaluate(self.store, EVENING, persist=True)
        outstanding = self.store.outstanding_suggestion(EVENING)
        self.assertEqual(created["message"], outstanding["message"])
        self.store.feedback(outstanding["id"], "useful")
        self.assertIsNone(self.store.outstanding_suggestion())


if __name__ == "__main__":
    unittest.main()
