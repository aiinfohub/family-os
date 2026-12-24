import base64
import io
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from family_os.core import now_local
from family_os.server import App


def png(colour):
    data = io.BytesIO()
    Image.new('RGB', (8, 8), colour).save(data, 'PNG')
    return base64.b64encode(data.getvalue()).decode()


class Seeing:
    """Stands in for the vision model: records the instructions and returns fixed objects."""
    def __init__(self, objects): self.objects, self.system = objects, None
    def complete(self, system, user, schema, images):
        self.system = system
        return {'objects': self.objects}


class KnownItemsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        with patch('family_os.server.provider_from_environment', return_value=None):
            self.app = App(Path(self.tmp.name) / 'fictional.db')
        self.memory, self.photos = self.app.visual_memory, self.app.photos

    def tearDown(self):
        self.app.store.connection.close()
        self.tmp.cleanup()

    def photo(self, room, colour, hours_ago, objects):
        shot = self.photos.upload({'room': room, 'captured_at': (now_local() - timedelta(hours=hours_ago)).isoformat(), 'image': png(colour)})
        if objects: self.photos.confirm(shot['id'], objects)
        return shot

    def test_registered_name_and_purpose_reach_the_reader_and_the_evidence(self):
        self.memory.add_item(' Swim Bag ', 'red drawstring bag', "Maya's swimming class")
        self.assertEqual(self.memory.items(), [{'name': 'swim bag', 'description': 'red drawstring bag', 'used_for': "Maya's swimming class"}])
        shot = self.photo('entryway', 'red', 2, None)
        model = Seeing([{'item': 'swim bag', 'location': 'bench'}])
        self.assertEqual(self.photos.detect(shot['id'], model)['objects'][0]['item'], 'swim bag')
        self.assertIn('swim bag (red drawstring bag)', model.system)
        saved = self.photos.confirm(shot['id'], [{'item': 'swim bag', 'location': 'bench'}, {'item': 'doormat', 'location': 'floor'}])
        self.assertIn("used for Maya's swimming class", saved[0]['raw_text'])
        self.assertNotIn('registered', saved[1]['raw_text'])

    def test_reader_instructions_are_unchanged_without_registered_items(self):
        shot = self.photo('entryway', 'red', 2, None)
        model = Seeing([])
        self.photos.detect(shot['id'], model)
        self.assertNotIn('tracks these items', model.system)

    def test_last_seen_says_when_a_later_photo_of_that_room_did_not_show_the_item(self):
        self.photo('entryway', 'red', 10, [{'item': 'swim bag', 'location': 'bench'}, {'item': 'umbrella', 'location': 'corner'}])
        self.photo('laundry room', 'blue', 5, [{'item': 'socks', 'location': 'washer'}])  # another room proves nothing
        self.assertIsNone(self.memory.last_seen('swim bag', now_local())['not_in_later_photo'])
        later = self.photo('entryway', 'green', 1, [{'item': 'umbrella', 'location': 'corner'}])
        bag = self.memory.last_seen('swim bag', now_local())
        self.assertEqual((bag['location'], bag['not_in_later_photo']), ('bench', later['captured_at']))
        self.assertIsNone(self.memory.last_seen('umbrella', now_local())['not_in_later_photo'])
        scope = {f['subject']: f.get('time_scope') or '' for f in self.app.store.reasoning_facts(now_local())}  # what the reasoner is told
        self.assertIn('NOT visible in a later photo', scope['swim bag'])
        self.assertNotIn('NOT visible', scope['umbrella'] + scope['socks'])

    def test_detail_is_saved_listed_correctable_and_old_databases_gain_it(self):
        shot = self.photo('entryway', 'red', 1, [{'item': 'bottle', 'location': 'bench', 'detail': 'blue'}])
        self.assertEqual(self.photos.list_photos()[0]['objects'], [{'item': 'bottle', 'location': 'bench', 'detail': 'blue'}])
        self.photos.confirm(shot['id'], [{'item': 'bottle', 'location': 'bench', 'detail': 'green'}])  # only the color corrected
        self.assertEqual(self.memory.last_seen('bottle', now_local())['detail'], 'green')
        with self.assertRaises(ValueError): self.photos.confirm(shot['id'], [{'item': 'bottle', 'location': 'bench', 'detail': 'x' * 201}])
        self.app.store.connection.execute('ALTER TABLE image_observations DROP COLUMN detail')  # a database from before this change
        from family_os.visual_memory import VisualMemory
        self.assertEqual(VisualMemory(self.app.store).last_seen('bottle', now_local())['detail'], '')

    def test_one_thing_keeps_one_name_from_picture_to_picture(self):
        def settle(name, used, detail='', known=()):
            from family_os.photos import settle_names
            got = settle_names([{'item': name, 'location': 'desk', 'detail': detail}], used, known)[0]
            return got['item'], got['detail']
        self.assertEqual(settle('Blue bottle', {}), ('bottle', 'blue'))
        self.assertEqual(settle('bottle', {'water bottle': 'blue'}, 'blue'), ('water bottle', 'blue'))
        self.assertEqual(settle('set of keys', {'key': ''}), ('key', ''))
        self.assertEqual(settle('glass', {'glasses': ''})[0], 'glass')                                   # not the same thing
        self.assertEqual(settle('bottle', {'water bottle': 'blue'}, 'red')[0], 'bottle')                  # another color
        self.assertEqual(settle('bottle', {'water bottle': '', 'pill bottle': ''})[0], 'bottle')          # could be either
        self.assertEqual(settle('green backpack', {}, '', {'backpack'})[0], 'green backpack')             # a look-alike of a registered item
        self.assertEqual(settle('bottle', {'water bottle': ''}, '', {'water bottle'})[0], 'bottle')       # never guessed to be a registered item

    def test_a_renamed_thing_is_not_reported_as_gone(self):
        self.photo('bedroom', 'red', 3, [{'item': 'water bottle', 'location': 'desk', 'detail': 'blue'}])
        self.photo('kitchen', 'red', 3, [{'item': 'pill bottle', 'location': 'counter'}])  # another room's names do not count
        shot = self.photo('bedroom', 'blue', 1, None)
        found = self.photos.detect(shot['id'], Seeing([{'item': 'blue bottle', 'location': 'nightstand'}]))['objects']
        self.photos.confirm(shot['id'], found)
        seen = self.memory.last_seen('water bottle', now_local())
        self.assertEqual((seen['location'], seen['not_in_later_photo']), ('nightstand', None))

    def test_bad_items_are_refused_and_removal_works(self):
        for name, look in (('', 'red bag'), ('bag', ''), ('x' * 61, 'red bag')):
            with self.assertRaises(ValueError): self.memory.add_item(name, look)
        self.memory.add_item('keys', 'set of keys')
        self.assertEqual(self.memory.remove_item('KEYS'), [])


if __name__ == '__main__':
    unittest.main()
