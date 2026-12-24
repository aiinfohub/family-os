import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from family_os.core import suggestion_identity, ConsequenceEngine, Fact
from family_os.providers import LocalChatProvider, ProviderError
import test_server_capture as http_tests
from test_model_contract import StaticParser, EVENING, candidate


class RuntimeSafetyTest(http_tests.CaptureHttpTest):
    def configure_model(self):
        self.app.provider = LocalChatProvider()
        self.app.provider.preflight = self.app.require_capacity
        self.app.parser = type('NoInferenceParser', (), {'name': 'test', 'parse': lambda *args: (_ for _ in ()).throw(AssertionError('Unexpected inference'))})()

    def post(self, path, body=None):
        request = Request(f'http://127.0.0.1:{self.server.server_port}{path}', data=json.dumps(body or {}).encode(), headers={'Content-Type': 'application/json'})
        with urlopen(request, timeout=5) as response:
            return json.load(response)

    def test_low_vram_saves_original_note_without_interpretation(self):
        self.configure_model()
        with patch('family_os.server.model_resources.gpu_memory', return_value={'total_mib': 32607, 'used_mib': 30000, 'free_mib': 2607}), patch('family_os.server.model_resources.resident_models', return_value=[]):
            result = self.submit('New unseen note: train tomorrow; scarf on shelf.')
        self.assertEqual(result['observations'][0]['predicate'], 'pending_interpretation')
        self.assertEqual(result['observations'][0]['raw_text'], 'New unseen note: train tomorrow; scarf on shelf.')
        self.assertIsNone(result['suggestion'])

    def test_release_pauses_and_later_capture_or_check_does_not_reload(self):
        self.configure_model()
        with patch('family_os.server.model_resources.unload_model', return_value={'unloaded': True}) as unload, patch.object(self.app, 'resources', return_value={'paused': True, 'can_run': False}):
            self.assertTrue(self.post('/api/model/release')['paused'])
            self.submit('Keys on shelf.')
            self.post('/api/check')
        unload.assert_called_once_with('http://127.0.0.1:11434', 'qwen3.8:27b')
        self.assertEqual(self.app.store.setting('model_paused'), 'true')

    def test_failed_release_keeps_pause_enabled(self):
        self.configure_model()
        with patch('family_os.server.model_resources.unload_model', side_effect=RuntimeError('still resident')):
            with self.assertRaises(HTTPError) as error:
                self.post('/api/model/release')
        self.assertEqual(error.exception.code, 503)
        self.assertEqual(self.app.store.setting('model_paused'), 'true')

    def test_resume_does_not_call_model_or_unload(self):
        self.configure_model()
        self.app.store.set_setting('model_paused', 'true')
        with patch.object(self.app, 'resources', return_value={'paused': False, 'can_run': True}), patch.object(self.app.provider, 'complete', side_effect=AssertionError('resume loaded model')):
            self.post('/api/model/resume')
        self.assertEqual(self.app.store.setting('model_paused'), 'false')

    def test_saved_briefing_does_not_evaluate_or_interpret(self):
        with patch.object(self.app.engine, 'evaluate', side_effect=AssertionError('dry run inferred')):
            with urlopen(f'http://127.0.0.1:{self.server.server_port}/api/briefing', timeout=5) as response:
                result = json.load(response)
        self.assertTrue(result['dry_run'])
        self.assertFalse(result['delivery_enabled'])

    def test_pending_interpretation_uses_original_capture_time(self):
        from family_os.server import PendingParser
        row = self.app.store.add_note('original note', PendingParser(), EVENING)[0]
        self.app.parser = StaticParser([Fact('event', 'train', 'scheduled_for', '2026-09-12', .9)])
        self.app.interpret_pending()
        rows = self.app.store.active()
        self.assertFalse(any(r['predicate'] == 'pending_interpretation' for r in rows))
        self.assertEqual(rows[0]['observed_at'], row['observed_at'])

    def test_pause_survives_restart(self):
        from family_os.server import App
        with tempfile.TemporaryDirectory() as folder, patch('family_os.server.provider_from_environment', return_value=None):
            path = Path(folder) / 'trial.db'
            first = App(path)
            first.store.set_setting('model_paused', 'true')
            first.store.connection.close()
            second = App(path)
            self.assertEqual(second.store.setting('model_paused'), 'true')
            second.store.connection.close()

    def test_resident_model_does_not_count_against_own_load_budget(self):
        self.configure_model()
        with patch('family_os.server.model_resources.gpu_memory', return_value={'total_mib': 32607, 'used_mib': 18000, 'free_mib': 14607}), patch('family_os.server.model_resources.resident_models', return_value=[{'name': 'qwen3.8:27b', 'size_vram': 17000*1048576}]):
            self.assertTrue(self.app.resources()['can_run'])

    def test_provider_preflight_stops_before_http_inference(self):
        provider = LocalChatProvider(preflight=lambda: (_ for _ in ()).throw(ProviderError('blocked')))
        with patch('family_os.providers.urlopen') as http:
            with self.assertRaisesRegex(ProviderError, 'blocked'):
                provider.complete(system='test', user='test', schema={})
        http.assert_not_called()

    def test_unavailable_telemetry_blocks_capture_inference(self):
        self.configure_model()
        with patch('family_os.server.model_resources.gpu_memory', side_effect=RuntimeError('telemetry unavailable')):
            result = self.submit('Remember this without inference.')
        self.assertEqual(result['observations'][0]['predicate'], 'pending_interpretation')

    def test_legacy_suggestion_keys_are_migrated_on_restart(self):
        from family_os.core import FamilyStore
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'legacy.db'
            store = FamilyStore(path)
            rows = store.add_note('Synthetic legacy', StaticParser([Fact('need', 'milk', 'needed', 'true', .9), Fact('event', 'store', 'scheduled_for', '2026-09-12', .9)]), EVENING)
            ids = [r['id'] for r in rows]
            store.save_suggestion({'key':'legacy-key','message':'Optional','reason':'Evidence','supporting_ids':ids}, EVENING)
            expected = suggestion_identity(rows, ids)
            store.connection.close()
            reopened = FamilyStore(path)
            self.assertIsNotNone(reopened.last_suggestion(expected))
            reopened.connection.close()

    def test_equivalent_recapture_with_different_model_key_stays_suppressed(self):
        facts = [Fact('need', 'milk', 'needed', 'true', .9), Fact('event', 'store', 'scheduled_for', '2026-09-12', .9)]
        first = self.app.store.add_note('First note', StaticParser(facts), EVENING)
        engine = ConsequenceEngine()
        c = candidate([r['id'] for r in first])['candidates'][0]
        shown = engine._validate_candidate(c, self.app.store.reasoning_facts(EVENING), self.app.store, EVENING, True)
        self.app.store.feedback(shown['id'], 'already_done')
        later = EVENING + timedelta(minutes=8)
        new = self.app.store.add_note('Same facts, different wording', StaticParser(facts), later)
        c2 = candidate([r['id'] for r in new], key='a-different-model-key')['candidates'][0]
        self.assertIsNone(engine._validate_candidate(c2, self.app.store.reasoning_facts(later), self.app.store, later, True))
        self.assertEqual(shown['evidence'][0]['text'], 'First note')

    def test_new_event_occurrence_has_different_identity(self):
        a = [{'id': 1, 'subject': 'office', 'predicate': 'scheduled_for', 'value': '2026-10-10'}]
        b = [{**a[0], 'value': '2026-10-11'}]
        self.assertNotEqual(suggestion_identity(a, [1]), suggestion_identity(b, [1]))

    def test_current_location_assertion_is_rejected(self):
        rows = self.app.store.add_note('Synthetic', StaticParser([Fact('object', 'scarf', 'last_known_location', 'shelf', .9), Fact('event', 'train', 'scheduled_for', '2026-09-12', .9)]), EVENING)
        c = candidate([r['id'] for r in rows], message='Your scarf is on the shelf.')['candidates'][0]
        with self.assertRaisesRegex(ValueError, 'reported state'):
            ConsequenceEngine()._validate_candidate(c, self.app.store.reasoning_facts(EVENING), self.app.store, EVENING, False)
