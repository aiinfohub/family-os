import unittest
from pathlib import Path
from family_os.core import Fact, FamilyStore, ConsequenceEngine, preserve_need_uncertainty
from test_model_contract import StaticParser, EVENING, candidate


class EvidenceScopeTest(unittest.TestCase):
    def test_separate_uncertain_item_does_not_cancel_explicit_need(self):
        note = 'We need pasta. I am unsure whether we have soap.'
        fact = Fact('need', 'pasta', 'needed', 'true', .9, source_span='We need pasta.')
        self.assertEqual(preserve_need_uncertainty(fact, note), fact)

    def test_short_span_does_not_hide_surrounding_uncertainty(self):
        note = 'I am not sure whether we need pasta.'
        fact = Fact('need', 'pasta', 'needed', 'true', .9, source_span='we need pasta')
        self.assertEqual(preserve_need_uncertainty(fact, note).value, 'uncertain')

    def test_shared_uncertainty_survives_conjunction(self):
        note = 'I am unsure whether we need pasta and soap.'
        fact = Fact('need', 'soap', 'needed', 'true', .9, source_span='soap')
        self.assertEqual(preserve_need_uncertainty(fact, note).value, 'uncertain')

    def test_contrast_clauses_are_scoped(self):
        note = 'We need pasta but I am unsure whether we have soap.'
        fact = Fact('need', 'pasta', 'needed', 'true', .9, source_span='We need pasta')
        self.assertEqual(preserve_need_uncertainty(fact, note), fact)

    def test_legacy_missing_span_stays_conservative(self):
        fact = Fact('need', 'pasta', 'needed', 'true', .9)
        self.assertEqual(preserve_need_uncertainty(fact, 'We need pasta. Not sure about soap.').value, 'uncertain')

    def test_uncertainty_and_opportunity_alone_do_not_justify_action(self):
        store = FamilyStore(Path(':memory:'))
        try:
            rows = store.add_note('Unsure about soap; shop later.', StaticParser([
                Fact('consideration', 'soap', 'status', 'uncertain', .9),
                Fact('event', 'shop', 'scheduled_for', '2026-09-11', .9)]), EVENING)
            proposal = candidate([r['id'] for r in rows], message='Consider checking soap before shopping.')['candidates'][0]
            self.assertIsNone(ConsequenceEngine()._validate_candidate(proposal, store.reasoning_facts(EVENING), store, EVENING, False))
        finally:
            store.connection.close()
