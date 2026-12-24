import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from family_os.server import App, Handler, require_safe_exposure

PASSCODE = 'fictional household code'  # test value for this app only


class HomeAccessTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        with patch('family_os.server.provider_from_environment', return_value=None):
            self.app = App(Path(self.tmp.name) / 'fictional.db')
        self.app.set_passcode(PASSCODE)
        # LOOPBACK=() treats this test client like a phone on the home network.
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), type('H', (Handler,), {'app': self.app, 'LOOPBACK': ()}))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True); self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join()
        self.app.store.connection.close(); self.tmp.cleanup()

    def call(self, path, payload=None, headers=None):
        request = Request(self.base + path, data=json.dumps(payload).encode() if payload is not None else None,
                          headers={'Content-Type': 'application/json', **(headers or {})})
        return urlopen(request, timeout=5)

    def status(self, *args, **kwargs):
        try:
            with self.call(*args, **kwargs) as response: return response.status
        except HTTPError as error:
            return error.code

    def login(self, passcode):
        with self.call('/api/login', {'passcode': passcode}) as response:
            return response.headers['Set-Cookie'].split(';')[0]

    def test_everything_is_refused_without_the_passcode(self):
        self.assertEqual(self.status('/api/state'), 401)
        self.assertEqual(self.status('/api/photos'), 401)
        self.assertEqual(self.status('/api/notes', {'text': 'Fictional note.'}), 401)
        self.assertEqual(self.app.store.active(), [])
        with self.call('/') as response:  # pages lead to the login form, not household data
            self.assertIn(b'passcode', response.read().lower())
        self.assertEqual(self.status('/api/login', {'passcode': 'wrong'}), 401)

    def test_passcode_opens_the_app_and_cookie_is_browser_only(self):
        with self.call('/api/login', {'passcode': PASSCODE}) as response:
            cookie = response.headers['Set-Cookie']
        self.assertIn('HttpOnly', cookie); self.assertIn('SameSite=Strict', cookie)
        self.assertNotIn(PASSCODE, cookie)
        session = {'Cookie': cookie.split(';')[0]}
        self.assertEqual(self.status('/api/state', headers=session), 200)
        self.assertEqual(self.status('/api/state', headers={'Cookie': 'fos=guess'}), 401)

    def test_repeated_wrong_passcodes_are_locked_out(self):
        for _ in range(5):
            self.assertEqual(self.status('/api/login', {'passcode': 'wrong'}), 401)
        self.assertEqual(self.status('/api/login', {'passcode': PASSCODE}), 429)

    def test_changing_the_passcode_ends_old_sessions(self):
        session = {'Cookie': self.login(PASSCODE)}
        self.app.set_passcode('another fictional code')
        self.assertEqual(self.status('/api/state', headers=session), 401)

    def test_posts_from_another_website_are_refused(self):
        session = {'Cookie': self.login(PASSCODE)}
        self.assertEqual(self.status('/api/notes', {'text': 'Fictional note.'}, {**session, 'Origin': 'http://evil.example'}), 403)
        self.assertEqual(self.app.store.active(), [])
        self.assertEqual(self.status('/api/trial', {'day': 'bad'}, {**session, 'Origin': self.base}), 400)

    def test_this_computer_needs_no_passcode(self):
        self.server.RequestHandlerClass.LOOPBACK = Handler.LOOPBACK
        self.assertEqual(self.status('/api/state'), 200)

    def test_network_exposure_requires_a_real_passcode(self):
        require_safe_exposure('127.0.0.1', None)
        require_safe_exposure('0.0.0.0', PASSCODE)
        for host, passcode in [('0.0.0.0', None), ('192.168.1.20', ''), ('0.0.0.0', 'short')]:
            with self.subTest(host=host, passcode=passcode), self.assertRaises(SystemExit):
                require_safe_exposure(host, passcode)


if __name__ == '__main__':
    unittest.main()
