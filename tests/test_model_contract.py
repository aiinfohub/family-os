from datetime import datetime, timedelta
from pathlib import Path
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from family_os.core import ConsequenceEngine, Fact, FamilyStore, ModelInterpreter, RuleParser, validate_facts
from family_os.providers import ProviderError


TZ = ZoneInfo("America/New_York")
EVENING = datetime(2026, 9, 11, 19, 0, tzinfo=TZ)


class FakeProvider:
    name = "fake-local"
    model = "fake"

    def __init__(self, replies):
        self.replies = []
        for reply in replies:
            if isinstance(reply, dict) and "candidates" in reply:
                items = reply["candidates"]
                if items:
                    c = items[0]
                    self.replies.extend([{"action": c["message"], "reason": c["reason"]}, reply])
                else:
                    self.replies.append({"action": None, "reason": "No useful connection", "supporting_ids": []})
            else:
                self.replies.append(reply)
        self.calls = 0

    def complete(self, **kwargs):
        self.calls += 1
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


class StaticParser:
    name = "static"

    def __init__(self, facts):
        self.facts = facts

    def parse(self, text, observed_at):
        return self.facts


def candidate(ids, **updates):
    result = {
        "key": "prepare-before-visit",
        "message": "Since you need milk and plan to stop at the store, consider picking it up then.",
        "reason": "This combines the explicit milk need with the explicit store stop.",
        "supporting_ids": ids,
        "assumptions": [],
        "missing_evidence": [],
        "relevance_start": None,
        "relevance_end": None,
        "importance": "medium",
    }
    result.update(updates)
    return {"candidates": [result]}


class ModelContractTest(unittest.TestCase):
    def setUp(self):
        self.store = FamilyStore(Path(":memory:"))

    def tearDown(self):
        self.store.connection.close()

    def add(self, facts, text="synthetic note", at=EVENING):
        return self.store.add_note(text, StaticParser(facts), at)

    def test_interpreter_accepts_arbitrary_grounded_object_location(self):
        reply = {"facts": [{"kind": "object", "subject": "passport", "predicate": "last_known_location", "value": "blue desk drawer", "confidence": .91, "valid_until": None, "source_span": "passport is in the blue desk drawer"}]}
        parser = ModelInterpreter(FakeProvider([reply]))
        facts = parser.parse("My passport is in the blue desk drawer", EVENING)
        self.assertEqual((facts[0].subject, facts[0].value), ("passport", "blue desk drawer"))

    def test_interpreter_rejects_fabricated_source_span(self):
        with self.assertRaises(ValueError):
            validate_facts({"facts": [{"kind": "object", "subject": "socks", "predicate": "last_known_location", "value": "dryer", "confidence": .9, "valid_until": None, "source_span": "socks in dryer"}]}, "I cannot find my socks")

    def test_inventory_check_is_uncertainty_even_if_model_claims_need(self):
        note = "Need to check if there is milk in the fridge."
        reply = {"facts": [{"kind": "need", "subject": "milk", "predicate": "needed", "value": "true", "confidence": .9, "valid_until": None, "source_span": note}]}
        fact = validate_facts(reply, note)[0]
        self.assertEqual((fact.kind, fact.predicate, fact.value), ("consideration", "status", "uncertain"))

    def test_explicit_milk_need_remains_a_need(self):
        note = "We need milk."
        reply = {"facts": [{"kind": "need", "subject": "milk", "predicate": "needed", "value": "true", "confidence": .9, "valid_until": None, "source_span": note}]}
        self.assertEqual(validate_facts(reply, note)[0].kind, "need")

    def test_saved_wrong_need_is_repaired_and_suggestion_invalidated(self):
        note = "Need to check if there is milk in the fridge."
        row = self.add([Fact("need", "milk", "needed", "true", .9)], "We need milk.")[0]
        self.store.connection.execute("UPDATE observations SET raw_text=? WHERE id=?", (note, row["id"]))
        self.store.connection.commit()
        suggestion = {"key": "buy-milk", "message": "Buy milk", "reason": "Milk needed", "supporting_ids": [row["id"]]}
        self.store.save_suggestion(suggestion, EVENING)
        with patch("family_os.core.sqlite3.connect", return_value=self.store.connection):
            repaired = FamilyStore(Path(":memory:"))
        self.assertEqual(repaired.get_observation(row["id"])["value"], "uncertain")
        self.assertEqual(repaired.get_observation(row["id"])["raw_text"], note)
        self.assertIsNone(repaired.outstanding_suggestion(EVENING))

    def test_repeated_click_does_not_duplicate_observation(self):
        parser = StaticParser([Fact("event", "office", "scheduled_for", "2026-09-12", .95)])
        first = self.store.add_note("Office tomorrow", parser, EVENING)
        second = self.store.add_note("Office tomorrow", parser, EVENING + timedelta(seconds=10))
        self.assertEqual(first[0]["id"], second[0]["id"])
        self.assertEqual(len(self.store.active(EVENING)), 1)

    def test_later_location_report_refreshes_evidence(self):
        parser = StaticParser([Fact("object", "socks", "last_known_location", "dryer", .95)])
        first = self.store.add_note("Socks in dryer", parser, EVENING)
        second = self.store.add_note("Socks in dryer", parser, EVENING + timedelta(days=3))
        self.assertNotEqual(first[0]["id"], second[0]["id"])
        active = self.store.active(EVENING + timedelta(days=3))
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]["freshness"], "current")

    def test_backend_failure_falls_back_honestly(self):
        parser = ModelInterpreter(FakeProvider([ProviderError("offline")]), fallback=RuleParser())
        facts = parser.parse("The insurance paperwork is unfinished", EVENING)
        self.assertEqual(facts[0].subject, "insurance paperwork")
        self.assertIsNotNone(parser.last_error)

    def test_explicit_supply_need_and_store_opportunity_can_produce_action(self):
        rows = self.add([Fact("need", "milk", "status", "needed", .98, source_span="need milk"), Fact("opportunity", "store", "scheduled_for", "tonight", .96, source_span="store tonight")], "We need milk and I will stop at the store tonight")
        provider = FakeProvider([candidate([row["id"] for row in rows])])
        result = ConsequenceEngine(provider).evaluate(self.store, EVENING, persist=False)
        self.assertIn("picking it up", result["message"])

    def test_model_silence_still_preserves_grounded_normalized_dryer_anchor(self):
        rows = self.add([
            Fact("event", "going to the office", "scheduled_for", "2026-09-12", 1.0),
            Fact("object", "socks", "last_known_location", "dryer", 1.0),
            Fact("state", "dryer", "load_state", "full", 1.0),
        ])
        result = ConsequenceEngine(FakeProvider([{"candidates": []}])).evaluate(self.store, EVENING, persist=False)
        self.assertIn("setting them aside", result["message"])
        self.assertEqual(set(result["supporting_ids"]), {row["id"] for row in rows})

    def test_unknown_grocery_need_is_silent(self):
        rows = self.add([Fact("event", "in-laws", "status", "coming", .9), Fact("consideration", "groceries", "status", "considering", .8)])
        reply = candidate([row["id"] for row in rows], missing_evidence=["which groceries are needed"])
        self.assertIsNone(ConsequenceEngine(FakeProvider([reply])).evaluate(self.store, EVENING, persist=False))

    def test_paperwork_without_deadline_rejects_urgency(self):
        rows = self.add([Fact("commitment", "insurance paperwork", "status", "pending", .95), Fact("opportunity", "desk time", "scheduled_for", "tonight", .8)])
        reply = candidate([row["id"] for row in rows], message="Urgent: finish the overdue insurance deadline tonight.")
        engine = ConsequenceEngine(FakeProvider([reply]))
        self.assertIsNone(engine.evaluate(self.store, EVENING, persist=False))
        self.assertIsNotNone(engine.last_error)

    def test_stale_location_cannot_support_candidate(self):
        old = EVENING - timedelta(days=3)
        rows = self.add([Fact("object", "keys", "last_known_location", "hall table", .9), Fact("event", "departure", "scheduled_for", "tomorrow", .9)], at=old)
        provider = FakeProvider([candidate([row["id"] for row in rows])])
        self.assertIsNone(ConsequenceEngine(provider).evaluate(self.store, EVENING, persist=False))
        self.assertEqual(provider.calls, 0)

    def test_candidate_waits_for_relevance_window(self):
        rows = self.add([Fact("commitment", "lunch", "status", "pending", .95), Fact("event", "office", "scheduled_for", "tomorrow", .95)])
        reply = candidate([row["id"] for row in rows], relevance_start=(EVENING + timedelta(hours=1)).isoformat())
        self.assertIsNone(ConsequenceEngine(FakeProvider([reply])).evaluate(self.store, EVENING, persist=False))

    def test_same_hour_unchanged_state_does_not_call_model_again(self):
        rows = self.add([Fact("need", "milk", "status", "needed", .98), Fact("opportunity", "store", "scheduled_for", "tonight", .96)])
        provider = FakeProvider([{"candidates": []}])
        engine = ConsequenceEngine(provider)
        self.assertIsNone(engine.evaluate(self.store, EVENING, persist=False))
        self.assertIsNone(engine.evaluate(self.store, EVENING + timedelta(minutes=1), persist=False))
        self.assertEqual(provider.calls, 1)

    def test_feedback_prevents_cached_suggestion_reappearing(self):
        rows = self.add([Fact("need", "milk", "status", "needed", .98), Fact("opportunity", "store", "scheduled_for", "tonight", .96)])
        provider = FakeProvider([candidate([row["id"] for row in rows]), {"candidates": []}])
        engine = ConsequenceEngine(provider)
        made = engine.evaluate(self.store, EVENING, persist=True)
        self.store.feedback(made["id"], "not_useful")
        self.assertIsNone(engine.evaluate(self.store, EVENING, persist=True))

    def test_correction_invalidates_pending_suggestion(self):
        rows = self.add([Fact("need", "milk", "status", "needed", .98), Fact("opportunity", "store", "scheduled_for", "tonight", .96)])
        provider = FakeProvider([candidate([row["id"] for row in rows])])
        made = ConsequenceEngine(provider).evaluate(self.store, EVENING, persist=True)
        self.assertIsNotNone(made)
        self.store.mutate(rows[0]["id"], "complete")
        self.assertIsNone(self.store.outstanding_suggestion())

    def test_new_conflicting_fact_replaces_reasoning_value(self):
        old = self.add([Fact("object", "keys", "last_known_location", "hall table", .9)])[0]
        new = self.add([Fact("object", "keys", "last_known_location", "backpack", .9)], at=EVENING + timedelta(minutes=1))[0]
        facts = self.store.reasoning_facts(EVENING + timedelta(minutes=1))
        locations = [f for f in facts if f["subject"] == "keys" and f["predicate"] == "last_known_location"]
        self.assertEqual([f["id"] for f in locations], [new["id"]])
        self.assertNotEqual(old["id"], new["id"])


    def test_proposal_is_reviewed_before_showing(self):
        rows = self.add([Fact("need", "milk", "needed", "true", .98), Fact("opportunity", "store", "scheduled_for", "tonight", .96)])
        provider = FakeProvider([candidate([r["id"] for r in rows], assumptions=["milk may have been purchased already"])])
        engine = ConsequenceEngine(provider)
        self.assertIsNone(engine.evaluate(self.store, EVENING, persist=False))
        self.assertIsNotNone(engine.last_proposal)
        self.assertEqual(provider.calls, 2)

    def test_low_importance_does_not_hide_grounded_optional_advice(self):
        rows = self.add([Fact("need", "milk", "needed", "true", .98), Fact("opportunity", "store", "scheduled_for", "tonight", .96)])
        provider = FakeProvider([candidate([r["id"] for r in rows], importance="low")])
        self.assertIsNotNone(ConsequenceEngine(provider).evaluate(self.store, EVENING, persist=False))

    def test_invalid_proposal_never_reaches_reviewer(self):
        self.add([Fact("event", "office", "scheduled_for", "2026-09-12", .95), Fact("object", "socks", "last_known_location", "dryer", .95)])
        provider = FakeProvider([{"action": "x" * 361, "reason": "Office tomorrow"}])
        self.assertIsNone(ConsequenceEngine(provider).evaluate(self.store, EVENING, persist=False))
        self.assertEqual(provider.calls, 1)

    def test_textual_silence_does_not_become_a_suggestion(self):
        self.add([Fact("event", "office", "scheduled_for", "2026-09-12", .95), Fact("object", "shovel", "last_known_location", "shed", .95)])
        provider = FakeProvider([{"action": "No action is supported.", "reason": "Unrelated", "supporting_ids": []}])
        self.assertIsNone(ConsequenceEngine(provider).evaluate(self.store, EVENING, persist=False))
        self.assertEqual(provider.calls, 1)

    def household_with_two_preparations(self):
        office, socks = self.add([Fact("event", "office", "scheduled_for", "2026-09-12", .95),
                                  Fact("object", "socks", "last_known_location", "dryer", .95)])
        lunch = self.add([Fact("commitment", "lunch", "status", "pending", .95)], text="lunch note", at=EVENING + timedelta(minutes=1))[0]
        return [office["id"], socks["id"]], [office["id"], lunch["id"]]

    def test_already_done_advice_does_not_hide_a_different_preparation(self):
        socks_ids, lunch_ids = self.household_with_two_preparations()
        socks = candidate(socks_ids, message="Consider setting the socks aside tonight.")
        lunch = candidate(lunch_ids, message="Consider packing lunch tonight.")
        # The model sees unchanged facts and repeats its top pick before the retry.
        provider = FakeProvider([socks, socks, lunch])
        sent = []
        complete = provider.complete
        provider.complete = lambda **kwargs: sent.append(kwargs) or complete(**kwargs)
        engine = ConsequenceEngine(provider)
        at = EVENING + timedelta(minutes=2)
        made = engine.evaluate(self.store, at, persist=True)
        with patch("family_os.core.now_local", return_value=at + timedelta(minutes=1)):
            self.store.feedback(made["id"], "already_done")
        later = at + timedelta(minutes=10)
        self.assertEqual(engine.evaluate(self.store, later, persist=True)["message"], "Consider packing lunch tonight.")
        self.assertNotIn("already_handled", sent[2]["user"])
        self.assertIn("Consider setting the socks aside tonight.", sent[4]["user"])
        self.assertEqual(self.store.outstanding_suggestion(later)["message"], "Consider packing lunch tonight.")

    def test_pending_card_is_not_replaced_by_retrying_for_alternatives(self):
        socks_ids, _ = self.household_with_two_preparations()
        socks = candidate(socks_ids, message="Consider setting the socks aside tonight.")
        provider = FakeProvider([socks, socks])
        engine = ConsequenceEngine(provider)
        at = EVENING + timedelta(minutes=2)
        engine.evaluate(self.store, at, persist=True)
        self.assertIsNone(engine.evaluate(self.store, at + timedelta(minutes=10), persist=True))
        self.assertEqual(provider.calls, 4)
        self.assertEqual(self.store.outstanding_suggestion(at + timedelta(minutes=10))["message"], "Consider setting the socks aside tonight.")

    def test_rules_offer_lunch_after_socks_advice_is_already_done(self):
        self.store.add_note("Office tomorrow.", RuleParser(), EVENING)
        self.store.add_note("The socks are in the full dryer.", RuleParser(), EVENING)
        self.store.add_note("Lunch still needs packing.", RuleParser(), EVENING)
        made = ConsequenceEngine().evaluate(self.store, EVENING, persist=True)
        self.assertIn("socks", made["message"])
        with patch("family_os.core.now_local", return_value=EVENING + timedelta(minutes=1)):
            self.store.feedback(made["id"], "already_done")
        self.assertIn("Lunch", ConsequenceEngine().evaluate(self.store, EVENING + timedelta(minutes=10), persist=True)["message"])

    def test_rule_office_day_lasts_until_local_midnight_in_winter(self):
        winter = datetime(2026, 12, 7, 19, 0, tzinfo=TZ)
        office = self.store.add_note("Office tomorrow.", RuleParser(), winter)[0]
        late = datetime(2026, 12, 8, 23, 30, tzinfo=TZ)
        self.assertEqual(next(f for f in self.store.active(late) if f["id"] == office["id"])["freshness"], "current")


if __name__ == "__main__":
    unittest.main()
