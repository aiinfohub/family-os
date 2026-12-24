import base64
import io
from PIL import Image

def valid_photo():
    output=io.BytesIO()
    Image.new("RGB",(2,2),"white").save(output,format="PNG")
    return output.getvalue()

import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock
from zoneinfo import ZoneInfo
from family_os.core import FamilyStore
from family_os.photos import PhotoCapture
from family_os.visual_memory import VisualMemory

class PhotoCaptureTest(unittest.TestCase):
    def test_upload_review_persistence_without_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=FamilyStore(Path(tmp)/'test.db')
            memory=VisualMemory(store)
            photos=PhotoCapture(store,memory,Path(tmp)/'photos')
            data={'room':'room','captured_at':'2026-11-05T19:00:00-05:00','image':base64.b64encode(valid_photo()).decode()}
            result=photos.upload(data)
            self.assertEqual(store.active(),[])
            rows=photos.confirm(result['id'],[{'item':'helmet','location':'shelf'}])
            self.assertEqual(rows[0]['source'],'reviewed_image')
            self.assertEqual(memory.last_seen('helmet',datetime(2026,11,5,20,tzinfo=ZoneInfo('America/New_York')))['image']['room'],'room')
            store.connection.close()

    def test_detection_is_draft_only_and_malformed_output_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=FamilyStore(Path(tmp)/'test.db')
            photos=PhotoCapture(store,VisualMemory(store),Path(tmp)/'photos')
            result=photos.upload({'room':'room','captured_at':'2026-11-05T19:00:00-05:00','image':base64.b64encode(valid_photo()).decode()})
            provider=Mock();provider.complete.return_value={'objects':[{'item':'helmet','location':'shelf'}]}
            self.assertTrue(photos.detect(result['id'],provider)['review_required'])
            self.assertEqual(store.active(),[])
            provider.complete.return_value={'objects':[{'item':'keys','location':'unknown'}]}
            with self.assertRaises(ValueError):photos.detect(result['id'],provider)
            store.connection.close()

    def test_corrupt_png_header_is_rejected_before_storage(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=FamilyStore(Path(tmp)/'test.db')
            photos=PhotoCapture(store,VisualMemory(store),Path(tmp)/'photos')
            with self.assertRaises(ValueError):
                photos.upload({'room':'room','captured_at':'2026-11-05T19:00:00-05:00','image':base64.b64encode(b'\x89PNG\r\n\x1a\ncorrupt').decode()})
            self.assertEqual(photos.list_photos(),[])
            self.assertFalse((Path(tmp)/'photos').exists())
            store.connection.close()

    def test_reject_unknown_id_and_unsupported_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=FamilyStore(Path(tmp)/'test.db')
            photos=PhotoCapture(store,VisualMemory(store),Path(tmp)/'photos')
            with self.assertRaises(ValueError):photos.get('../../secrets')
            with self.assertRaises(ValueError):photos.upload({'room':'room','captured_at':'2026-11-05T19:00:00-05:00','image':base64.b64encode(b'<script>').decode()})
            store.connection.close()


class BrightenTest(unittest.TestCase):
    def test_only_dark_photos_are_brightened_for_the_model(self):
        from family_os.photos import brighten
        from PIL import ImageStat
        def png(level):
            out = io.BytesIO(); image = Image.new('RGB', (40, 40), (level,) * 3)
            image.paste((level + 30,) * 3, (0, 0, 20, 40)); image.save(out, 'PNG'); return out.getvalue()
        bright = png(150)
        self.assertEqual(brighten(bright), bright)
        lifted = Image.open(io.BytesIO(brighten(png(20))))
        self.assertGreater(ImageStat.Stat(lifted.convert('L')).mean[0], 80)
