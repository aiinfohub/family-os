import json
import tempfile
import threading
import unittest
from pathlib import Path
from http.server import ThreadingHTTPServer
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from unittest.mock import patch
from family_os.server import App,Handler

class TrialHttpTest(unittest.TestCase):
    def test_checkin_and_review_never_infer_or_create_household_facts(self):
        with tempfile.TemporaryDirectory() as tmp,patch('family_os.server.provider_from_environment',return_value=None):
            app=App(Path(tmp)/'fictional.db')
            server=ThreadingHTTPServer(('127.0.0.1',0),type('TrialHandler',(Handler,),{'app':app}))
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            def call(payload=None):
                req=Request(f'http://127.0.0.1:{server.server_port}/api/trial',data=json.dumps(payload).encode() if payload is not None else None,headers={'Content-Type':'application/json'})
                with urlopen(req,timeout=5) as response:return json.load(response)
            try:
                with patch.object(app.engine,'evaluate',side_effect=AssertionError('Journal invoked inference')):
                    self.assertEqual(call()['entries'],[])
                    entry={'day':'2026-11-07','effort_minutes':5,'changed_action':'no','problems':'Too late','missed_opportunities':'Bag prep'}
                    call(entry)
                    result=call({**entry,'effort_minutes':2.5,'changed_action':'yes'})
                    self.assertEqual(result['summary']['days_recorded'],1)
                    self.assertEqual(result['summary']['changed_action_counts']['yes'],1)
                    with self.assertRaises(HTTPError) as error:call({**entry,'effort_minutes':-1})
                    self.assertEqual(error.exception.code,400)
                    self.assertEqual(call()['summary']['effort_minutes'],2.5)
                    self.assertEqual(app.store.active(),[])
            finally:server.shutdown();server.server_close();thread.join();app.store.connection.close()
