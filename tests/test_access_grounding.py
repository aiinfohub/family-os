import unittest
from pathlib import Path
from family_os.core import FamilyStore, Fact, ConsequenceEngine
from test_model_contract import FakeProvider, StaticParser, candidate, EVENING

class AccessGroundingTest(unittest.TestCase):
    def test_rejected_comparison_is_rewritten_without_losing_preparation(self):
        store=FamilyStore(Path(':memory:'))
        rows=store.add_note('Office tomorrow. The work bag is on the chair.',StaticParser([
            Fact('event','office day','scheduled_for','2026-09-12',.9),
            Fact('object','work bag','last_known_location','chair',.9)]),EVENING)
        ids=[r['id'] for r in rows]
        provider=FakeProvider([candidate(ids,message='Move the work bag to a more accessible spot.',reason='Prepare for office'),candidate(ids,message='If using the work bag tomorrow, set it aside tonight; it was last noted on the chair.',reason='Optional preparation for the upcoming office day')])
        result=ConsequenceEngine(provider).evaluate(store,EVENING,persist=False)
        self.assertIsNotNone(result)
        self.assertIn('set it aside',result['message'])
        self.assertEqual(provider.calls,4)
        store.connection.close()

    def test_neutral_preparation_does_not_need_repair(self):
        store=FamilyStore(Path(':memory:'))
        rows=store.add_note('Office tomorrow. Work bag on chair.',StaticParser([
            Fact('event','office day','scheduled_for','2026-09-12',.9),Fact('object','work bag','last_known_location','chair',.9)]),EVENING)
        provider=FakeProvider([candidate([r['id'] for r in rows],message='Set aside the work bag if using it tomorrow.',reason='Office preparation')])
        self.assertIsNotNone(ConsequenceEngine(provider).evaluate(store,EVENING,persist=False))
        self.assertEqual(provider.calls,2)
        store.connection.close()

    def test_benefit_is_shown_in_brackets_unless_it_carries_a_number_or_an_access_claim(self):
        for benefit, shown in (('no hunting for the bag at the door', True), ('saves 10 minutes', False), ('easier morning', False), ('', False)):
            store=FamilyStore(Path(':memory:'))
            rows=store.add_note('Office tomorrow. Work bag on chair.',StaticParser([
                Fact('event','office day','scheduled_for','2026-09-12',.9),Fact('object','work bag','last_known_location','chair',.9)]),EVENING)
            proposal=candidate([r['id'] for r in rows],message='Set aside the work bag if using it tomorrow.',reason='Office preparation')
            proposal['candidates'][0]['benefit']=benefit
            message=ConsequenceEngine(FakeProvider([proposal])).evaluate(store,EVENING,persist=False)['message']
            self.assertEqual(message,'Set aside the work bag if using it tomorrow.'+(f' ({benefit})' if shown else ''))
            store.connection.close()

    def test_easy_to_find_paraphrase_also_requires_grounding(self):
        from unittest.mock import Mock
        from test_model_contract import candidate
        facts=[{'id':1,'kind':'event','subject':'pottery','predicate':'scheduled_for','value':'2026-09-12','raw_text':'Pottery tomorrow','freshness':'current'}, {'id':2,'kind':'object','subject':'apron','predicate':'last_known_location','value':'chair','raw_text':'Apron on spare-room chair','freshness':'current'}]
        c=candidate([1,2],message='Move the apron to a spot that is easy to find.',reason='Prepare for pottery')['candidates'][0]
        engine=ConsequenceEngine()
        self.assertIsNone(engine._validate_candidate(c,facts,Mock(),EVENING,False))
        self.assertIn('access problem',engine._grounding_rejection)
