import json
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen

from family_os.server import App, Handler


class CaptureHttpTest(unittest.TestCase):
    def setUp(self):
        with patch("family_os.server.provider_from_environment", return_value=None):
            self.app = App(Path(":memory:"))
        self.handler = type("TrialHandler", (Handler,), {"app": self.app})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self.handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.app.store.connection.close()

    def submit(self, text):
        request = Request(
            f"http://127.0.0.1:{self.server.server_port}/api/notes",
            data=json.dumps({"text": text}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(request, timeout=5) as response:
            self.assertEqual(response.status, 201)
            return json.load(response)

    def test_last_seen_query_never_runs_model_and_returns_unknown(self):
        from family_os.core import RuleParser, now_local
        self.app.store.add_note('The red backpack is in the hall closet.', RuleParser(), now_local())
        with patch.object(self.app.engine, 'evaluate', side_effect=AssertionError('Retrieval inferred')):
            with urlopen(f'http://127.0.0.1:{self.server.server_port}/api/objects/last-seen?item=red%20backpack', timeout=5) as response:
                result = json.load(response)
            self.assertEqual(result['location'], 'hall closet')
            self.assertEqual(result['status'], 'last_seen_only')
            self.assertIn('observed_at', result)
            with urlopen(f'http://127.0.0.1:{self.server.server_port}/api/objects/last-seen?item=keys', timeout=5) as response:
                self.assertEqual(json.load(response)['status'], 'unknown')

    def test_save_returns_current_state_without_second_request(self):
        first = self.submit("The socks are in the dryer.")
        self.assertGreater(len(first["observations"]), 0)
        second = self.submit("The passport is in the drawer.")
        self.assertGreater(len(second["state"]["observations"]), len(second["observations"]))
        self.assertIn("mode", second["state"])
        self.assertIn("limitations", second["state"])

    def test_unrecognized_note_is_retained_as_raw_note(self):
        result = self.submit("A pleasant thought.")
        self.assertEqual(len(result["observations"]), 1)
        self.assertEqual(result["observations"][0]["predicate"], "raw_observation")
        self.assertEqual(result["state"]["observations"][0]["raw_text"], "A pleasant thought.")

    def test_page_polling_never_runs_reasoning(self):
        with patch.object(self.app.engine, "evaluate", side_effect=AssertionError("Polling must not invoke model")):
            for _ in range(3):
                with urlopen(f"http://127.0.0.1:{self.server.server_port}/api/state", timeout=5) as response:
                    self.assertEqual(response.status, 200)
                    self.assertIsNone(json.load(response)["suggestion"])

    def test_explicit_check_runs_reasoning(self):
        with patch.object(self.app.engine, "evaluate", return_value=None) as evaluate:
            request = Request(f"http://127.0.0.1:{self.server.server_port}/api/check", data=b"{}", headers={"Content-Type": "application/json"})
            with urlopen(request, timeout=5) as response:
                self.assertEqual(response.status, 200)
            evaluate.assert_called_once()

    def test_display_marks_historical_closure_as_expired_without_inference(self):
        from family_os.core import Fact
        from datetime import datetime
        from test_model_contract import StaticParser
        at=datetime.fromisoformat('2026-11-03T17:00:00-05:00')
        self.app.store.add_note('School is closed tomorrow.',StaticParser([Fact('state','school','status','closed',.9,source_span='School is closed tomorrow.')]),at)
        with patch('family_os.core.now_local',return_value=at.replace(day=10)),patch.object(self.app.engine,'evaluate',side_effect=AssertionError('display inferred')):
            state=self.app.state()
        self.assertEqual(state['observations'][0]['freshness'],'expired')
        self.assertIn('2026-11-04',state['observations'][0]['time_scope'])


if __name__ == "__main__":
    unittest.main()
