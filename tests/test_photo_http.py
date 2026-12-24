import base64
import io
from PIL import Image

def valid_photo():
    output=io.BytesIO()
    Image.new("RGB",(2,2),"white").save(output,format="PNG")
    return output.getvalue()

import json
import tempfile
import threading
import unittest
from pathlib import Path
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from family_os.server import App,Handler

class PhotoHttpTest(unittest.TestCase):
    def test_capture_correct_restart_lookup_and_delete_without_inference(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch('family_os.server.provider_from_environment',return_value=None):app=App(Path(tmp)/'test.db')
            server=ThreadingHTTPServer(('127.0.0.1',0),type('PhotoHandler',(Handler,),{'app':app}))
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            base=f'http://127.0.0.1:{server.server_port}'
            def call(path,payload=None):
                req=Request(base+path,data=json.dumps(payload).encode() if payload is not None else None,headers={'Content-Type':'application/json'})
                with urlopen(req,timeout=5) as response:return json.load(response)
            try:
                with patch.object(app.engine,'evaluate',side_effect=AssertionError('Photo review must not infer')):
                    photo=call('/api/photos',{'room':'living room','captured_at':'2026-11-05T19:00:00-05:00','image':base64.b64encode(valid_photo()).decode()})
                    self.assertEqual(app.store.active(),[])
                    with self.assertRaises(HTTPError):call('/api/photos/confirm',{'id':photo['id'],'objects':[]})
                    old=call('/api/photos/confirm',{'id':photo['id'],'reviewed':True,'objects':[{'item':'helmet','location':'shelf'}]})['observations'][0]['id']
                    call('/api/photos/confirm',{'id':photo['id'],'reviewed':True,'objects':[{'item':'helmet','location':'bench'}]})
                    self.assertEqual(app.store.get_observation(old)['status'],'superseded')
                    self.assertEqual(call('/api/objects/last-seen?item=helmet')['location'],'bench')
                    photos=call('/api/photos')['photos'];self.assertEqual(photos[0]['objects'][0]['location'],'bench')
                    # Reopen the same persistent store; HTTP handler retains app identity.
                    from family_os.core import FamilyStore
                    from family_os.visual_memory import VisualMemory
                    from family_os.photos import PhotoCapture
                    app.store.connection.close();app.store=FamilyStore(Path(tmp)/'test.db');app.visual_memory=VisualMemory(app.store);app.photos=PhotoCapture(app.store,app.visual_memory,Path(tmp)/'test-photos')
                    self.assertEqual(call('/api/objects/last-seen?item=helmet')['location'],'bench')
                    self.assertTrue(call('/api/photos/delete',{'id':photo['id']})['deleted'])
                    self.assertEqual(call('/api/photos')['photos'],[])
                    self.assertEqual(call('/api/objects/last-seen?item=helmet')['status'],'unknown')
                    self.assertEqual(list((Path(tmp)/'test-photos').iterdir()),[])
                    self.assertEqual(app.store.connection.execute('SELECT count(*) FROM image_sources').fetchone()[0],0)
            finally:
                server.shutdown();server.server_close();thread.join();app.store.connection.close()
