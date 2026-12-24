"""Fill data/demo.db with a made-up family, so you can look around without a graphics card.

    python -m scripts.demo
    python -m family_os.server --db data/demo.db

The two pictures are generated, and their items are typed in here, not read by a model.
"""
import base64
import os
import sys
from datetime import timedelta
from pathlib import Path

os.environ['FAMILY_OS_PROVIDER'] = 'rules'  # never load a model for the demo

from family_os.brief import add_event
from family_os.core import now_local
from family_os.server import App

ROOT = Path(__file__).resolve().parents[1]
PHOTOS = [
    ('nightstand', 'guest room', 2, [('keys', 'on the nightstand, next to the wallet', 'small bunch'), ('wallet', 'on the nightstand', 'brown leather')]),
    ('bedroom', 'bedroom', 1, [('swim bag', 'on top of the dresser', 'red'), ('backpack', 'on the floor by the wardrobe', 'blue')]),
]


def fill(path):
    if path.exists():
        raise SystemExit(f'{path} already exists. Delete it first if you want a fresh demo.')
    app, now = App(path), now_local()
    memory = app.visual_memory
    memory.add_item('keys', 'small bunch of keys', '')
    memory.add_item('swim bag', 'red drawstring bag', "Maya's swimming class")
    memory.add_item('backpack', 'blue school backpack', 'school')
    for picture, room, hours_ago, items in PHOTOS:
        image = base64.b64encode((ROOT / 'docs' / 'demo' / f'{picture}.jpg').read_bytes()).decode()
        shot = app.photos.upload({'room': room, 'captured_at': (now - timedelta(hours=hours_ago)).isoformat(),
                                  'image': image})
        app.photos.confirm(shot['id'], [dict(zip(('item', 'location', 'detail'), item)) for item in items])
    tomorrow = (now + timedelta(days=1)).date().isoformat()
    for title, clock in (('School run', '08:00'), ('Maya swimming class', '16:00')):
        add_event(app.store, title, tomorrow, clock)
    return app


if __name__ == '__main__':
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / 'data' / 'demo.db'
    fill(target).store.connection.close()
    print(f'Made {target}. Now run: python -m family_os.server --db {target}')
