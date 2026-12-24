import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from family_os.server import App
from family_os.providers import LocalChatProvider, ProviderError
from family_os.guarded_inference import GuardedLocalProvider

class AppInferenceGuardTest(unittest.TestCase):
    def test_notes_and_advice_share_guard_and_hot_gpu_never_starts_worker(self):
        with tempfile.TemporaryDirectory() as tmp, patch('family_os.server.provider_from_environment', return_value=LocalChatProvider()):
            app = App(Path(tmp) / 'fictional.db')
            self.assertIsInstance(app.parser.provider, GuardedLocalProvider)
            self.assertIs(app.engine.provider, app.parser.provider)
            self.assertIn('ollama', app.parser.name)
            with patch.object(app.provider, 'preflight', None), patch('family_os.guarded_inference.resident_models', return_value=[]), patch('family_os.guarded_inference.sample_gpu', return_value={'temperature_c':81,'used_mib':1000,'free_mib':30000}), patch('family_os.guarded_inference.mp.get_context') as spawn:
                for caller in (app.parser.provider, app.engine.provider):
                    with self.assertRaises(ProviderError):
                        caller.complete(system='fictional', user='fictional', schema={})
                spawn.assert_not_called()
            app.store.connection.close()

    def test_failed_queue_interpretation_is_retained_then_retried(self):
        from family_os.server import PendingParser
        from family_os.core import now_local
        with tempfile.TemporaryDirectory() as tmp, patch('family_os.server.provider_from_environment', return_value=LocalChatProvider()):
            app = App(Path(tmp) / 'fictional.db')
            at = now_local()
            original = app.store.add_note('The yellow helmet is on the shelf.', PendingParser(), at)[0]
            with patch.object(app, 'allowed', return_value=True), patch.object(app.guarded_provider, 'complete', side_effect=ProviderError('temperature stop')):
                app.interpret_pending()
                app.interpret_pending()
            self.assertEqual(len(app.store.active()), 1)
            self.assertEqual(app.store.get_observation(original['id'])['status'], 'active')
            payload = {'facts':[{'kind':'object','subject':'yellow helmet','predicate':'last_known_location','value':'shelf','confidence':.9,'source_span':'yellow helmet is on the shelf','valid_until':None}]}
            with patch.object(app, 'allowed', return_value=True), patch.object(app.guarded_provider, 'complete', return_value=payload):
                app.interpret_pending()
            self.assertEqual(app.store.get_observation(original['id'])['status'], 'completed')
            rows = app.store.active()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['predicate'], 'last_known_location')
            self.assertEqual(rows[0]['observed_at'], at.isoformat())
            app.store.connection.close()

    def test_new_note_failure_is_queued_without_second_model_attempt(self):
        with tempfile.TemporaryDirectory() as tmp, patch('family_os.server.provider_from_environment', return_value=LocalChatProvider()):
            app = App(Path(tmp) / 'fictional.db')
            text = 'The yellow helmet is on the shelf.'
            with patch.object(app, 'allowed', return_value=True), patch.object(app.guarded_provider, 'complete', side_effect=ProviderError('VRAM changed')) as complete, patch.object(app.engine, 'evaluate') as evaluate:
                rows, suggestion = app.capture(text)
                complete.assert_called_once()
                evaluate.assert_not_called()
            self.assertIsNone(suggestion)
            self.assertEqual(rows[0]['predicate'], 'pending_interpretation')
            self.assertEqual(rows[0]['raw_text'], text)
            app.store.connection.close()
            app = App(Path(tmp) / 'fictional.db')
            self.assertEqual(app.store.active()[0]['predicate'], 'pending_interpretation')
            app.store.connection.close()
