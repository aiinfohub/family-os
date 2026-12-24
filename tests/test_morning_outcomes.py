import json
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from family_os.core import ConsequenceEngine, Fact, FamilyStore
from family_os.server import App, Handler
from family_os.trial import MorningOutcomes

TZ = ZoneInfo('America/New_York')


class Static:
    name = 'static'

    def __init__(self, facts): self.facts = facts

    def parse(self, text, at): return self.facts


def office_on(store, day):
    """Fictional one-off office plan noted the evening before."""
    noted = datetime.fromisoformat(day).replace(hour=19, tzinfo=TZ) - timedelta(days=1)
    store.add_note(f'Office on {day}.', Static([Fact('event', 'office day', 'scheduled_for', day, .95, source_span=f'Office on {day}.')]), noted)


def entry(day, result='scramble', item='socks', minutes=5, suggestion_id=None):
    return {'day': day, 'result': result, 'item': item, 'minutes': minutes, 'suggestion_id': suggestion_id}


class MorningOutcomesTest(unittest.TestCase):
    def test_pattern_counts_scrambles_on_matching_mornings_and_survives_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'fictional.db'
            store = FamilyStore(path); outcomes = MorningOutcomes(store)
            for day in ('2026-11-03', '2026-11-05', '2026-11-10', '2026-11-12'):
                office_on(store, day)
            outcomes.save(entry('2026-11-03', minutes=4))
            outcomes.save(entry('2026-11-05', minutes=6))
            outcomes.save(entry('2026-11-10', result='smooth', item='', minutes=None))
            outcomes.save(entry('2026-11-12', minutes=5))
            outcomes.save(entry('2026-11-07', minutes=30))  # a home day: not an office morning
            outcomes.save(entry('2026-11-12', minutes=5))   # saving a day again updates it
            self.assertEqual(store.active()[0]['kind'], 'event')
            self.assertEqual(len(store.active()), 4)
            store.connection.close()

            store = FamilyStore(path); pattern = MorningOutcomes(store).pattern('socks', 'office')
            self.assertEqual(pattern['summary'], '3 of last 4 office mornings')
            self.assertEqual((pattern['scrambles'], pattern['mornings']), (3, 4))
            self.assertEqual(pattern['median_minutes'], 5)
            self.assertEqual(MorningOutcomes(store).pattern('keys', 'office')['scrambles'], 0)
            self.assertIsNone(MorningOutcomes(store).pattern('socks', 'swimming')['summary'])
            store.connection.close()

    def test_no_time_estimate_from_fewer_than_three_reports(self):
        store = FamilyStore(Path(':memory:')); outcomes = MorningOutcomes(store)
        for day in ('2026-11-03', '2026-11-05'):
            office_on(store, day); outcomes.save(entry(day))
        self.assertIsNone(outcomes.pattern('socks', 'office')['median_minutes'])
        store.connection.close()

    def test_invalid_entries_leave_no_records(self):
        store = FamilyStore(Path(':memory:')); outcomes = MorningOutcomes(store)
        for update in [{'day': 'bad'}, {'result': 'fine'}, {'minutes': -1}, {'minutes': True}, {'minutes': float('nan')},
                       {'item': 'x' * 101}, {'suggestion_id': 999}, {'suggestion_id': 'one'}]:
            with self.subTest(update=update), self.assertRaises(ValueError):
                outcomes.save({**entry('2026-11-03'), **update})
        with self.assertRaises(ValueError):
            outcomes.save({'day': '2026-11-03'})
        self.assertEqual(outcomes.review()['entries'], [])
        store.connection.close()

    def test_outcome_links_a_suggestion_and_never_reaches_the_model(self):
        store = FamilyStore(Path(':memory:')); outcomes = MorningOutcomes(store)
        at = datetime(2026, 11, 9, 19, tzinfo=TZ)
        rows = store.add_note('fictional', Static([Fact('event', 'office day', 'scheduled_for', '2026-11-10', .95),
                                                   Fact('commitment', 'lunch', 'status', 'pending', .95)]), at)
        made = store.save_suggestion({'key': 'k', 'message': 'Consider packing lunch.', 'reason': 'r',
                                      'supporting_ids': [r['id'] for r in rows]}, at)
        saved = outcomes.save(entry('2026-11-10', item='zebra socks', suggestion_id=made['id']))
        self.assertEqual(saved['entries'][0]['suggestion_id'], made['id'])
        self.assertEqual(saved['entries'][0]['plans'], ['office day'])

        sent = []

        class Recording:
            name = model = 'fake'

            def complete(self, **kwargs):
                sent.append(json.dumps(kwargs, default=str))
                return {'action': None, 'reason': 'none'}

        ConsequenceEngine(Recording()).evaluate(store, at + timedelta(minutes=10), persist=False)
        self.assertTrue(sent)
        self.assertFalse(any('zebra' in text or 'scramble' in text for text in sent))
        store.connection.close()

    def test_http_save_pattern_and_bad_input(self):
        with tempfile.TemporaryDirectory() as tmp, patch('family_os.server.provider_from_environment', return_value=None):
            app = App(Path(tmp) / 'fictional.db')
            server = ThreadingHTTPServer(('127.0.0.1', 0), type('H', (Handler,), {'app': app}))
            thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
            base = f'http://127.0.0.1:{server.server_port}'

            def call(path, payload=None):
                request = Request(base + path, data=json.dumps(payload).encode() if payload is not None else None,
                                  headers={'Content-Type': 'application/json'})
                with urlopen(request, timeout=5) as response: return json.load(response)
            try:
                office_on(app.store, '2026-11-03')
                with patch.object(app.engine, 'evaluate', side_effect=AssertionError('Outcome log invoked inference')):
                    self.assertEqual(call('/api/outcomes')['entries'], [])
                    call('/api/outcomes', entry('2026-11-03'))
                    with self.assertRaises(HTTPError) as error: call('/api/outcomes', entry('2026-11-03', result='fine'))
                    self.assertEqual(error.exception.code, 400)
                    self.assertEqual(call('/api/outcomes/pattern?item=socks&plan=office')['summary'], '1 of last 1 office mornings')
            finally:
                server.shutdown(); server.server_close(); thread.join(); app.store.connection.close()


if __name__ == '__main__':
    unittest.main()
