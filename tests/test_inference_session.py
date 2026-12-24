import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen

from family_os.guarded_inference import GuardedLocalProvider
from family_os.providers import LocalChatProvider, ProviderError
from family_os.server import App, Handler

COOL = {'temperature_c': 35, 'used_mib': 1000, 'free_mib': 30000}
RESIDENT = [{'name': 'fake', 'size_vram': 1024}]


class FakeModelHandler(BaseHTTPRequestHandler):
    def log_message(self, *args): pass

    def do_POST(self):
        self.rfile.read(int(self.headers['Content-Length']))
        self.send_response(200); self.end_headers()
        self.wfile.write(json.dumps({'message': {'content': '{"objects": []}'}}).encode())


class InferenceSessionTest(unittest.TestCase):
    def setUp(self):
        self.model = ThreadingHTTPServer(('127.0.0.1', 0), FakeModelHandler)
        self.thread = threading.Thread(target=self.model.serve_forever, daemon=True); self.thread.start()
        self.guarded = GuardedLocalProvider(LocalChatProvider(base_url=f'http://127.0.0.1:{self.model.server_port}', model='fake'))

    def tearDown(self):
        self.model.shutdown(); self.model.server_close(); self.thread.join()

    def call(self):
        return self.guarded.complete(system='test', user='test', schema={'type': 'object'})

    def test_one_load_and_one_release_for_several_calls(self):
        # Not resident before the first call; resident (kept alive) for the later ones.
        with patch('family_os.guarded_inference.resident_models', side_effect=[[], RESIDENT, RESIDENT]), \
                patch('family_os.guarded_inference.sample_gpu', return_value=COOL), \
                patch('family_os.guarded_inference.unload_model') as unload:
            with self.guarded.session():
                for _ in range(3):
                    self.call()
                    unload.assert_not_called()
            unload.assert_called_once()
        self.assertEqual({k: self.guarded.last_session[k] for k in ('calls', 'loads', 'unloaded')},
                         {'calls': 3, 'loads': 1, 'unloaded': True})

    def test_model_loaded_by_someone_else_is_left_loaded(self):
        with patch('family_os.guarded_inference.resident_models', return_value=RESIDENT), \
                patch('family_os.guarded_inference.sample_gpu', return_value=COOL), \
                patch('family_os.guarded_inference.unload_model') as unload:
            with self.guarded.session():
                self.call(); self.call()
            unload.assert_not_called()
        self.assertEqual(self.guarded.last_session['loads'], 0)
        self.assertFalse(self.guarded.last_session['unloaded'])

    def test_failure_after_loading_still_releases_once(self):
        gpu = dict(COOL)
        with patch('family_os.guarded_inference.resident_models', side_effect=[[], RESIDENT]), \
                patch('family_os.guarded_inference.sample_gpu', side_effect=lambda: dict(gpu)), \
                patch('family_os.guarded_inference.unload_model') as unload:
            with self.assertRaises(ProviderError), self.guarded.session():
                self.call()
                gpu['temperature_c'] = 81
                self.call()  # stops before starting: GPU is hot
            unload.assert_called_once()

    def test_unverified_release_is_reported_not_raised(self):
        with patch('family_os.guarded_inference.resident_models', return_value=[]), \
                patch('family_os.guarded_inference.sample_gpu', return_value=COOL), \
                patch('family_os.guarded_inference.unload_model', side_effect=RuntimeError('still resident')):
            with self.guarded.session():
                self.call()
        self.assertFalse(self.guarded.last_session['unloaded'])
        self.assertIn('still resident', self.guarded.last_session['release_error'])


class ResponsiveDuringInferenceTest(unittest.TestCase):
    def test_page_state_answers_while_a_save_waits_for_the_model(self):
        with tempfile.TemporaryDirectory() as tmp, patch('family_os.server.provider_from_environment', return_value=LocalChatProvider()):
            app = App(Path(tmp) / 'fictional.db')
            app.provider.preflight = None
            server = ThreadingHTTPServer(('127.0.0.1', 0), type('H', (Handler,), {'app': app}))
            thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
            base = f'http://127.0.0.1:{server.server_port}'
            entered, finish = threading.Event(), threading.Event()
            facts = {'facts': [{'kind': 'object', 'subject': 'yellow helmet', 'predicate': 'last_known_location', 'value': 'shelf',
                                'confidence': .9, 'source_span': 'yellow helmet is on the shelf', 'valid_until': None}]}

            def slow_model(kwargs):
                entered.set()
                if not finish.wait(10): raise ProviderError('test model never released')
                return facts

            def save():
                request = Request(base + '/api/notes', data=json.dumps({'text': 'The yellow helmet is on the shelf.'}).encode(),
                                  headers={'Content-Type': 'application/json'})
                with urlopen(request, timeout=15) as response: saved.append(json.load(response))

            saved = []
            try:
                with patch.object(app, 'allowed', return_value=True), patch.object(app.guarded_provider, '_run', side_effect=slow_model):
                    worker = threading.Thread(target=save); worker.start()
                    self.assertTrue(entered.wait(5))
                    with urlopen(base + '/api/state', timeout=3) as response:
                        self.assertEqual(json.load(response)['observations'], [])
                    finish.set(); worker.join(10)
                self.assertEqual(saved[0]['observations'][0]['predicate'], 'last_known_location')
            finally:
                finish.set(); server.shutdown(); server.server_close(); thread.join(); app.store.connection.close()


if __name__ == '__main__':
    unittest.main()
