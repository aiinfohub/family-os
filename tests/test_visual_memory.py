import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from family_os.core import FamilyStore, RuleParser
from family_os.visual_memory import VisualMemory

class VisualMemoryTest(unittest.TestCase):
    def test_persistence_move_and_old_photo_do_not_revert_location(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / 'fixture.png'
            image.write_bytes(b'fixture bytes; no image model used')
            at = datetime(2026,11,5,19,tzinfo=ZoneInfo('America/New_York'))
            db = root / 'test.db'
            store = FamilyStore(db)
            memory = VisualMemory(store)
            args = (image, at, 'living room', [{'item':'red backpack','location':'bench'}])
            first = memory.import_reviewed(*args, reviewer='test')
            self.assertEqual(memory.import_reviewed(*args, reviewer='test')[0]['id'], first[0]['id'])
            store.add_note('The red backpack is in the hall closet.', RuleParser(), at+timedelta(hours=1))
            self.assertEqual(memory.last_seen('red backpack',at+timedelta(hours=2))['location'],'hall closet')
            store.connection.close()
            store = FamilyStore(db)
            memory = VisualMemory(store)
            self.assertEqual(memory.last_seen('red backpack',at+timedelta(hours=2))['source'],'text_note')
            memory.import_reviewed(image,at-timedelta(days=1),'living room',[{'item':'red backpack','location':'old shelf'}],reviewer='test')
            self.assertEqual(memory.last_seen('red backpack',at+timedelta(hours=2))['location'],'hall closet')
            self.assertIsNone(memory.last_seen('keys',at)['location'])
            memory.import_reviewed(image,at+timedelta(hours=3),'living room',[],reviewer='test')
            self.assertEqual(memory.last_seen('red backpack',at+timedelta(hours=4))['location'],'hall closet')
            store.connection.close()

    def test_review_and_known_location_required(self):
        store = FamilyStore(Path(':memory:'))
        memory = VisualMemory(store)
        with self.assertRaises(ValueError):
            memory.import_reviewed(Path('unused'),datetime.now(),'room',[],reviewer='')
        with self.assertRaises(ValueError):
            memory.import_reviewed(Path('unused'),datetime.now(ZoneInfo('America/New_York')),'room',[{'item':'keys','location':'unknown'}],reviewer='test')
        store.connection.close()
