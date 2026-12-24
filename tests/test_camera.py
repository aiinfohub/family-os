import base64
import tempfile
import unittest
from contextlib import nullcontext
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from family_os import camera
from family_os.server import App
from test_known_items import png


class Model:
    """Stands in for the local model: reports whatever the test sets."""
    objects = []

    def complete(self, **kwargs):
        return {'objects': self.objects}


class CameraTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / 'entryway'
        self.folder.mkdir()
        with patch('family_os.server.provider_from_environment', return_value=None):
            self.app = App(Path(self.tmp.name) / 'fictional.db')
        self.model = self.app.guarded_provider = Model()
        self.app.model_session = lambda **kwargs: nullcontext()
        self.app.visual_memory.add_item('keys', 'bunch of keys', '')
        self.watcher = camera.Watcher(self.app, {'entryway': self.folder})

    def tearDown(self):
        self.app.store.connection.close()
        self.tmp.cleanup()

    def frame(self, name, colour):
        (self.folder / name).write_bytes(base64.b64decode(png(colour)))

    def test_a_changed_room_is_read_and_saved_and_an_unchanged_one_is_left_alone(self):
        self.assertIn('failed: No pictures', self.watcher.look('entryway'))
        self.frame('a.png', 'red')
        self.model.objects = [{'item': 'Keys', 'location': 'on the hook'}, {'item': 'keys', 'location': 'on the hook'}]
        self.assertEqual(self.watcher.look('entryway'), 'saw keys')
        seen = self.app.visual_memory.last_seen('keys', camera.now_local())
        self.assertEqual((seen['location'], seen['image']['room'], seen['image']['reviewer']), ('on the hook', 'entryway', 'camera feed, not reviewed'))
        raw = [row['raw_text'] for row in self.app.store.active()]
        self.assertTrue(raw and all(text.startswith('Unreviewed camera picture in entryway') for text in raw), raw)  # never labelled as reviewed
        with patch.object(self.model, 'complete', side_effect=AssertionError('model must not run')):
            self.assertEqual(self.watcher.look('entryway'), 'unchanged')

    def test_an_empty_frame_records_that_the_item_left(self):
        self.frame('a.png', 'red')
        self.model.objects = [{'item': 'keys', 'location': 'on the hook'}]
        self.watcher.look('entryway')
        self.frame('b.png', 'blue')
        self.model.objects = []
        with patch('family_os.camera.now_local', return_value=camera.now_local() + timedelta(seconds=2)):
            self.assertEqual(self.watcher.look('entryway'), 'saw nothing tracked')
        self.assertTrue(self.app.visual_memory.last_seen('keys', camera.now_local() + timedelta(seconds=5))['not_in_later_photo'])

    def test_lights_off_pictures_are_never_read_and_the_last_lit_one_stands(self):
        self.frame('a.png', 'red')
        self.model.objects = [{'item': 'keys', 'location': 'on the hook', 'detail': 'brass'}]
        self.assertEqual(self.watcher.look('entryway'), 'saw keys')
        self.frame('b.png', (90, 90, 90))  # infrared: grey, nothing to see
        with patch.object(self.model, 'complete', side_effect=AssertionError('model must not run')):
            self.assertEqual(self.watcher.look('entryway'), 'lights off; keeping the last lit picture')
            later = camera.now_local() + timedelta(seconds=5)
            self.assertFalse(self.app.visual_memory.last_seen('keys', later)['not_in_later_photo'])  # still where they were
            self.frame('c.png', 'red')  # morning, nothing moved
            self.assertEqual(self.watcher.look('entryway'), 'unchanged')

    def test_a_lit_picture_the_busy_model_missed_is_read_after_lights_off_with_its_own_time(self):
        self.frame('a.png', 'red')
        taken = camera.now_local() - timedelta(minutes=10)
        with patch.object(self.app, '_qwen_ok', return_value=False), patch('family_os.camera.now_local', return_value=taken):
            self.assertEqual(self.watcher.look('entryway'), 'model busy; will retry')
        self.frame('b.png', (90, 90, 90))
        self.model.objects = [{'item': 'keys', 'location': 'on the hook'}]
        self.assertEqual(self.watcher.look('entryway'), 'saw keys')
        self.assertEqual(self.app.visual_memory.last_seen('keys', camera.now_local())['observed_at'], taken.isoformat())
        self.assertEqual(self.watcher.look('entryway'), 'lights off; keeping the last lit picture')

    def test_color_is_kept_beside_the_name_and_two_of_a_kind_are_both_remembered(self):
        from family_os.brief import ask
        self.frame('a.png', 'red')
        self.model.objects = [{'item': 'Bottle', 'location': 'on the desk', 'detail': 'blue'}, {'item': 'bottle', 'location': 'on the shelf', 'detail': 'clear glass'}]
        self.assertEqual(self.watcher.look('entryway'), 'saw bottle')
        seen = self.app.visual_memory.last_seen('bottle', camera.now_local())
        self.assertEqual((seen['location'], seen['detail']), ('on the desk and on the shelf', 'blue; clear glass'))
        self.assertIn('The bottle (blue; clear glass) was last seen on the desk and on the shelf', ask(self.app.store, self.app.visual_memory, 'where is my bottle')['answer'])

    def test_a_small_thing_moving_counts_as_a_change_and_a_brightness_drift_does_not(self):
        import io
        from PIL import Image, ImageDraw

        def picture(level, keys=False):
            image = Image.new('RGB', (1376, 768), (level, level, level))
            if keys: ImageDraw.Draw(image).ellipse((600, 400, 640, 440), fill=(30, 30, 30))  # about the size of a set of keys
            out = io.BytesIO(); image.save(out, 'PNG'); return out.getvalue()
        self.assertTrue(camera.changed(picture(180), picture(180, keys=True)))
        self.assertFalse(camera.changed(picture(180), picture(186)))        # a cloud passing
        self.assertTrue(camera.changed(picture(180), picture(60)))          # the lights went off

    def test_a_busy_model_or_a_dead_stream_fails_quietly_and_retries(self):
        self.frame('a.png', 'red')
        with patch.object(self.app, '_qwen_ok', return_value=False):
            self.assertEqual(self.watcher.look('entryway'), 'model busy; will retry')
        self.assertNotIn('entryway', self.watcher.last)  # so the next look tries again
        self.watcher.cameras['yard'] = 'rtsp://127.0.0.1:9/none'
        with patch.object(camera, 'TIMEOUT', 2):
            result = self.watcher.look('yard')
        self.assertTrue(result.startswith('failed: The camera stream'), result)
        self.assertNotIn('127.0.0.1', result)  # a stream address may hold a password


if __name__ == '__main__':
    unittest.main()
