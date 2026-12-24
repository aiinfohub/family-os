import tempfile
import unittest
from pathlib import Path
from family_os.core import FamilyStore
from family_os.trial import TrialJournal

class TrialJournalTest(unittest.TestCase):
    def test_save_update_reopen_and_separation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'fictional.db'
            store=FamilyStore(path);journal=TrialJournal(store)
            entry={'day':'2026-11-07','effort_minutes':4.5,'changed_action':'unsure','problems':'Too late','missed_opportunities':'Forgot bag'}
            journal.save(entry)
            journal.save({**entry,'changed_action':'yes','effort_minutes':3})
            self.assertEqual(store.active(),[])
            store.connection.close()
            store=FamilyStore(path);result=TrialJournal(store).review()
            self.assertEqual(result['summary']['days_recorded'],1)
            self.assertEqual(result['summary']['effort_minutes'],3)
            self.assertEqual(result['entries'][0]['problems'],'Too late')
            store.connection.close()

    def test_invalid_entries_leave_no_records(self):
        store=FamilyStore(Path(':memory:'));journal=TrialJournal(store)
        base={'day':'2026-11-07','effort_minutes':2,'changed_action':'no','problems':'','missed_opportunities':''}
        for update in [{'day':'bad'},{'effort_minutes':float('nan')},{'effort_minutes':True},{'effort_minutes':-1},{'changed_action':'maybe'},{'problems':'x'*2001}]:
            with self.subTest(update=update),self.assertRaises(ValueError):journal.save({**base,**update})
        self.assertEqual(journal.review()['entries'],[])
        store.connection.close()
