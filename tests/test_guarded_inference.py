import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from unittest.mock import patch
from family_os.guarded_inference import GuardedPhotoProvider,verify_sample
from family_os.providers import LocalChatProvider,ProviderError

class FakeModelHandler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_POST(self):
        self.rfile.read(int(self.headers['Content-Length']))
        self.send_response(200);self.end_headers()
        self.wfile.write(json.dumps({'message':{'content':'{"objects": []}'}}).encode())

class GuardedInferenceTest(unittest.TestCase):
    def test_temperature_and_memory_stop(self):
        for value in [{'temperature_c':80.01,'free_mib':30000},{'temperature_c':35,'free_mib':500},{'temperature_c':float('nan'),'free_mib':30000}]:
            with self.assertRaises(ProviderError):verify_sample(value)

    def test_scoped_release_and_existing_model_preservation(self):
        server=ThreadingHTTPServer(('127.0.0.1',0),FakeModelHandler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            provider=LocalChatProvider(base_url=f'http://127.0.0.1:{server.server_port}',model='fake')
            for residents,should_release in [([],True),([{'name':'fake','size_vram':1024}],False)]:
                with self.subTest(residents=residents),patch('family_os.guarded_inference.resident_models',return_value=residents),patch('family_os.guarded_inference.sample_gpu',return_value={'temperature_c':35,'used_mib':1000,'free_mib':30000}),patch('family_os.guarded_inference.unload_model') as unload:
                    guarded=GuardedPhotoProvider(provider)
                    result=guarded.complete(system='test',user='test',schema={'type':'object'})
                    self.assertEqual(result,{'objects':[]})
                    self.assertEqual(unload.call_count,int(should_release))
                    self.assertEqual(guarded.last_resources['unloaded'],should_release)
                    self.assertGreater(guarded.last_resources['duration_seconds'],0)
                    self.assertEqual(guarded.last_resources['peak_temperature_c'],35)
        finally:server.shutdown();server.server_close();thread.join()

    def test_hot_gpu_does_not_start_worker_or_unload_other_session(self):
        with patch('family_os.guarded_inference.resident_models',return_value=[]),patch('family_os.guarded_inference.sample_gpu',return_value={'temperature_c':81,'used_mib':1000,'free_mib':30000}),patch('family_os.guarded_inference.unload_model') as unload,patch('family_os.guarded_inference.mp.get_context') as spawn:
            with self.assertRaises(ProviderError):GuardedPhotoProvider(LocalChatProvider()).complete()
            spawn.assert_not_called();unload.assert_not_called()

    def test_terminal_reply_arriving_between_poll_and_exit_check_is_consumed(self):
        from unittest.mock import Mock
        receiver=Mock();sender=Mock();process=Mock();context=Mock()
        receiver.poll.side_effect=[False,True]
        receiver.recv.return_value={'value':{'ok':True},'metrics':{}}
        process.is_alive.return_value=False
        context.Pipe.return_value=(receiver,sender);context.Process.return_value=process
        with patch('family_os.guarded_inference.mp.get_context',return_value=context),patch('family_os.guarded_inference.resident_models',return_value=[]),patch('family_os.guarded_inference.sample_gpu',return_value={'temperature_c':35,'used_mib':1000,'free_mib':30000}),patch('family_os.guarded_inference.unload_model'):
            self.assertEqual(GuardedPhotoProvider(LocalChatProvider()).complete(),{'ok':True})
            receiver.recv.assert_called_once()
