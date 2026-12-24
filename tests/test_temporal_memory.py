import unittest
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import patch

from family_os.core import Fact,FamilyStore,ConsequenceEngine
from family_os.temporal import INACTIVE,weekly_days,source_date
from test_model_contract import StaticParser,candidate,FakeProvider


class TemporalMemoryTest(unittest.TestCase):
    def setUp(self):
        self.store=FamilyStore(Path(':memory:'))
        self.at=datetime.fromisoformat('2026-11-03T17:00:00-05:00')

    def tearDown(self):self.store.connection.close()

    def routine(self):
        return self.store.add_note('Swimming every Wednesday. Pack bag before each lesson.',StaticParser([
            Fact('event','swimming','scheduled_for','every wednesday',.9,source_span='Swimming every Wednesday.'),
            Fact('need','swim bag','needed','true',.9,source_span='Pack bag before each lesson.')]),self.at-timedelta(days=2))

    def test_closed_tomorrow_expires_relative_to_capture_not_retrieval(self):
        self.store.add_note('School is closed tomorrow.',StaticParser([
            Fact('state','school','status','closed',.9,source_span='School is closed tomorrow.')]),self.at)
        next_day=self.store.reasoning_facts(self.at+timedelta(days=1))[0]
        self.assertNotIn(next_day['freshness'],INACTIVE)
        later=self.store.reasoning_facts(self.at+timedelta(days=7))[0]
        self.assertEqual(later['freshness'],'expired')
        self.assertEqual(len(self.store.active(self.at+timedelta(days=7))),1)

    def test_past_event_without_explicit_expiry_is_not_reasoning_evidence(self):
        self.store.add_note('School tomorrow.',StaticParser([Fact('event','school','scheduled_for','2026-11-04',.9)]),self.at)
        self.assertEqual(self.store.reasoning_facts(self.at+timedelta(days=3))[0]['freshness'],'expired')

    def test_weekly_occurrence_only_enters_preparation_window(self):
        self.routine()
        sunday=self.at-timedelta(days=2)
        self.assertTrue(all(f['freshness']=='not_due' for f in self.store.reasoning_facts(sunday)))
        tuesday=self.store.reasoning_facts(self.at)
        self.assertTrue(all(f['occurrence_date']=='2026-11-04' for f in tuesday))
        self.assertTrue(all(f['freshness'] not in INACTIVE for f in tuesday))

    def test_completing_occurrence_does_not_delete_routine_or_next_week(self):
        rows=self.routine()
        with patch('family_os.core.now_local',return_value=self.at):
            self.store.mutate(rows[1]['id'],'complete')
        current=self.store.reasoning_facts(self.at)
        self.assertEqual(next(f for f in current if f['id']==rows[1]['id'])['freshness'],'completed_occurrence')
        self.assertNotIn(next(f for f in current if f['id']==rows[0]['id'])['freshness'],INACTIVE)
        following=self.store.reasoning_facts(self.at+timedelta(days=7))
        self.assertTrue(all(f['freshness'] not in INACTIVE and f['occurrence_date']=='2026-11-11' for f in following))
        self.assertTrue(all(f['status']=='active' for f in self.store.active(self.at)))

    def test_occurrence_identity_changes_next_week(self):
        from family_os.core import suggestion_identity
        rows=self.routine();ids=[r['id'] for r in rows]
        a=suggestion_identity(self.store.reasoning_facts(self.at),ids)
        b=suggestion_identity(self.store.reasoning_facts(self.at+timedelta(days=7)),ids)
        self.assertNotEqual(a,b)

    def test_saved_advice_expires_before_prose_crosses_midnight(self):
        rows=self.store.add_note('Need bread; shop tonight.',StaticParser([Fact('need','bread','needed','true',.9),Fact('event','shop','scheduled_for','2026-11-03',.9)]),self.at)
        self.store.save_suggestion({'key':'test','message':'Tonight prepare','reason':'Known need','supporting_ids':[r['id'] for r in rows]},self.at)
        self.assertIsNotNone(self.store.outstanding_suggestion(self.at))
        self.assertIsNone(self.store.outstanding_suggestion(self.at+timedelta(hours=8)))

    def test_old_saved_recurring_advice_does_not_transfer_to_next_occurrence(self):
        rows=self.routine();ids=[r['id'] for r in rows]
        facts=self.store.reasoning_facts(self.at)
        c=candidate(ids,message='If you plan to use it, pack the swimming bag.')['candidates'][0]
        made=ConsequenceEngine()._validate_candidate(c,facts,self.store,self.at,True)
        self.assertEqual(made['occurrences'][0]['date'],'2026-11-04')
        self.assertIsNone(self.store.outstanding_suggestion(self.at+timedelta(days=7)))

    def test_already_done_feedback_completes_only_current_occurrence(self):
        rows=self.routine();ids=[r['id'] for r in rows]
        c=candidate(ids,message='Pack the swimming bag.')['candidates'][0]
        made=ConsequenceEngine()._validate_candidate(c,self.store.reasoning_facts(self.at),self.store,self.at,True)
        with patch('family_os.core.now_local',return_value=self.at):self.store.feedback(made['id'],'already_done')
        current=self.store.reasoning_facts(self.at)
        self.assertEqual(next(f for f in current if f['id']==rows[1]['id'])['freshness'],'completed_occurrence')
        self.assertTrue(all(f['freshness'] not in INACTIVE for f in self.store.reasoning_facts(self.at+timedelta(days=7))))

    def test_old_relative_notes_not_sent_to_model_as_current_context(self):
        self.store.add_note('School closed tomorrow.',StaticParser([Fact('state','school','status','closed',.9,source_span='School closed tomorrow.')]),self.at-timedelta(days=7))
        self.store.add_note('Pack boots; outing tomorrow.',StaticParser([Fact('commitment','pack boots','status','pending',.9),Fact('event','outing','scheduled_for','2026-11-04',.9)]),self.at)
        class Provider:
            name=model='test'
            def complete(inner,**kwargs):
                self.assertNotIn('School closed',kwargs['user'])
                self.assertIn('reported_at',kwargs['user'])
                return {'action':None,'reason':'Quiet'}
        ConsequenceEngine(Provider()).evaluate(self.store,self.at,False)

    def test_object_last_report_is_not_a_date_bounded_task(self):
        self.store.add_note('Keys are in the drawer today.',StaticParser([Fact('object','keys','last_known_location','drawer',.9,source_span='Keys are in the drawer today.')]),self.at)
        self.assertEqual(self.store.reasoning_facts(self.at+timedelta(days=4))[0]['freshness'],'stale')

    def test_relative_date_resolution_does_not_guess_ambiguous_dates(self):
        self.assertIsNone(source_date('today or tomorrow',self.at))
        self.assertEqual(weekly_days('every Friday'),(4,))

    def test_completed_preparation_does_not_hide_other_preparation(self):
        rows=self.routine()
        extra=self.store.add_note('Swimming every Wednesday. Pack bag before each lesson.',StaticParser([
            Fact('commitment','wash swim towel','status','pending',.9,source_span='Pack bag before each lesson.')]),self.at-timedelta(days=2))[0]
        with patch('family_os.core.now_local',return_value=self.at):self.store.mutate(rows[1]['id'],'complete')
        self.assertNotIn(next(f for f in self.store.reasoning_facts(self.at) if f['id']==extra['id'])['freshness'],INACTIVE)

    def test_unrelated_need_in_routine_note_is_not_hidden_until_next_week(self):
        rows=self.routine()
        extra=self.store.add_note('Swimming every Wednesday. Pack bag before each lesson.',StaticParser([
            Fact('need','bread','needed','true',.9,source_span='Swimming every Wednesday.')]),self.at-timedelta(days=2))[0]
        sunday=self.store.reasoning_facts(self.at-timedelta(days=2))
        self.assertNotIn(next(f for f in sunday if f['id']==extra['id'])['freshness'],INACTIVE)

    def test_cancelled_task_is_not_a_positive_action_anchor(self):
        rows=self.store.add_note('Cancelled fair, upcoming choir.',StaticParser([
            Fact('commitment','pack goggles','status','cancelled',.9),Fact('event','choir','scheduled_for','2026-11-04',.9)]),self.at)
        c=candidate([r['id'] for r in rows])['candidates'][0]
        self.assertIsNone(ConsequenceEngine()._validate_candidate(c,self.store.reasoning_facts(self.at),self.store,self.at,False))

    def test_late_feedback_on_last_week_does_not_hide_this_week(self):
        rows=self.routine();ids=[r['id'] for r in rows]
        c=candidate(ids,message='Pack the swim bag.')['candidates'][0]
        engine=ConsequenceEngine()
        old=engine._validate_candidate(c,self.store.reasoning_facts(self.at),self.store,self.at,True)
        next_week=self.at+timedelta(days=7)
        new=engine._validate_candidate(c,self.store.reasoning_facts(next_week),self.store,next_week,True)
        with patch('family_os.core.now_local',return_value=next_week):self.store.feedback(old['id'],'already_done')
        self.assertEqual(self.store.outstanding_suggestion(next_week)['id'],new['id'])

    def test_date_only_expiry_includes_that_whole_day(self):
        row={'kind':'need','observed_at':self.at.isoformat(),'valid_until':'2026-11-04'}
        from family_os.core import freshness
        self.assertNotEqual(freshness(row,self.at+timedelta(days=1)),'expired')
        self.assertEqual(freshness(row,self.at+timedelta(days=2)),'expired')
