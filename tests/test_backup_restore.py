import base64
import io
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from family_os.core import RuleParser, now_local
from family_os.server import App
from scripts.backup import backup, photos_dir, restore


def png():
    data = io.BytesIO()
    Image.new('RGB', (8, 8), 'red').save(data, 'PNG')
    return data.getvalue()


class BackupRestoreTest(unittest.TestCase):
    def open_app(self, db):
        with patch('family_os.server.provider_from_environment', return_value=None):
            return App(db)

    def test_restore_brings_back_a_note_and_a_photo(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, dest, image = Path(tmp) / 'home' / 'fictional.db', Path(tmp) / 'backups', png()
            app = self.open_app(db)
            app.store.add_note('The yellow helmet is on the shelf.', RuleParser(), now_local())
            photo = app.photos.upload({'room': 'hall', 'captured_at': now_local().isoformat(), 'image': base64.b64encode(image).decode()})
            app.photos.confirm(photo['id'], [{'item': 'helmet', 'location': 'shelf', 'detail': ''}])
            saved = backup(db, dest)  # taken while the app still has the database open
            app.store.connection.close()

            with self.assertRaises(SystemExit):  # never overwrites live data
                restore(saved, db)
            db.unlink(); shutil.rmtree(photos_dir(db))
            restore(saved, db)

            app = self.open_app(db)
            self.assertIn('The yellow helmet is on the shelf.', [row['raw_text'] for row in app.store.active()])
            self.assertEqual(app.photos.list_photos()[0]['objects'], [{'item': 'helmet', 'location': 'shelf', 'detail': ''}])
            self.assertEqual(Path(app.photos.get(photo['id'])['path']).read_bytes(), image)
            app.store.connection.close()

    def test_only_the_newest_backups_are_kept_and_other_folders_are_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, dest = Path(tmp) / 'fictional.db', Path(tmp) / 'backups'
            self.open_app(db).store.connection.close()
            (dest / 'holiday-photos').mkdir(parents=True)
            made = []
            for _ in range(3):
                made.append(backup(db, dest, keep=2)); time.sleep(1.1)
            self.assertEqual(sorted(p.name for p in dest.iterdir()), sorted(['holiday-photos', made[1].name, made[2].name]))

    def test_missing_database_or_backup_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SystemExit): backup(Path(tmp) / 'absent.db', Path(tmp) / 'backups')
            self.assertFalse((Path(tmp) / 'backups').exists())
            with self.assertRaises(SystemExit): restore(Path(tmp), Path(tmp) / 'new.db')
            self.assertFalse((Path(tmp) / 'new.db').exists())


if __name__ == '__main__':
    unittest.main()
