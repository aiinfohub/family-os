import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from family_os.providers import CloudCliProvider, ProviderError
from family_os.server import App


class ModelSwitchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = App(Path(self.tmp.name) / 'fictional.db')

    def tearDown(self):
        self.app.store.connection.close()
        self.tmp.cleanup()

    def test_cloud_talk_needs_no_graphics_memory_and_is_remembered(self):
        self.assertEqual(self.app.configure()['talk'], 'local')
        state = self.app.configure('cloud')
        self.assertFalse(state['pictures_leave_this_computer'])
        self.assertIsInstance(self.app.parser.provider, CloudCliProvider)
        with patch.object(self.app, 'require_capacity', side_effect=ProviderError('no VRAM')):
            self.assertTrue(self.app.allowed())            # notes and advice still run
            self.assertIsNone(self.app.picture_reader())   # pictures wait for Qwen
        with patch.object(self.app.guarded_provider, 'session', side_effect=AssertionError('Qwen must not load for text')):
            with self.app.model_session():
                pass
        self.app.store.connection.close()
        again = App(Path(self.tmp.name) / 'fictional.db')
        self.assertEqual(again.talk, 'cloud')
        again.store.connection.close()
        self.app.store = App(Path(self.tmp.name) / 'other.db').store  # tearDown closes this one

    def test_pictures_never_go_to_the_cloud_and_bad_values_are_refused(self):
        with patch('family_os.providers.subprocess.run', side_effect=AssertionError('must not call the cloud')):
            with self.assertRaises(ProviderError):
                CloudCliProvider().complete(system='s', user='u', schema={}, images=(b'\x89PNG\r\n\x1a\n',))
        with self.assertRaises(ValueError):
            self.app.configure('internet')


if __name__ == '__main__':
    unittest.main()
