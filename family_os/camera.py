"""Camera feed: every few minutes take one frame per room and, when the room looks different,
let the local model read it and save what it sees WITHOUT human review.

Off unless the server is started with --camera. A source is a stream address (rtsp:// or http://,
read with ffmpeg), a folder (its newest picture is used) or a single picture file. Frames are read
only by the local model on this computer. Lights-off (infrared) pictures are never read: the last lit
picture of the evening stands until the light is back.
"""
import base64
import io
import os
import shutil
import subprocess
import threading
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

from .core import now_local
from .photos import lit
from .providers import ProviderError

# ponytail: the biggest brightness change in any one of 144 patches of the picture, after evening out
# overall brightness. A whole-picture average missed small things moving (keys, glasses). Measured on
# generated frames: camera grain and compression reach 5, an object the size of a set of keys 5 to 8,
# a real change 30+. Moving shadows will still trigger a read (costs a model load, nothing else);
# raise this if the model runs too often on an unchanged room.
THRESHOLD = float(os.environ.get('FAMILY_OS_CAMERA_THRESHOLD', '6'))
TIMEOUT = 30  # seconds to wait for a stream to hand over one picture


def grab(source):
    """One still picture from a camera source, as PNG or JPEG bytes."""
    source = str(source)
    if '://' in source:
        ffmpeg = shutil.which('ffmpeg')
        if not ffmpeg:
            raise OSError('ffmpeg is needed to read a camera stream and was not found')
        command = [ffmpeg, '-loglevel', 'error'] + (['-rtsp_transport', 'tcp'] if source.startswith('rtsp') else []) + ['-i', source, '-frames:v', '1', '-f', 'image2pipe', '-vcodec', 'mjpeg', '-']
        # The address may hold a password, so no error here ever echoes it or the command.
        try:
            done = subprocess.run(command, capture_output=True, timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            raise OSError('The camera stream did not answer') from None
        if done.returncode or not done.stdout:
            raise OSError('The camera stream gave no picture')
        return done.stdout
    path = Path(source)
    if path.is_dir():
        pictures = [p for p in path.iterdir() if p.suffix.lower() in ('.png', '.jpg', '.jpeg')]
        if not pictures:
            raise OSError('No pictures in the camera folder yet')
        path = max(pictures, key=lambda p: p.stat().st_mtime)
    return path.read_bytes()


def _thumb(data):
    return Image.open(io.BytesIO(data)).convert('L').resize((160, 90))


def difference(before, after):
    a, b = _thumb(before), _thumb(after)
    shift = ImageStat.Stat(a).mean[0] - ImageStat.Stat(b).mean[0]
    if abs(shift) > 25:  # lights switched on or off: look again
        return abs(shift)
    # a smaller overall shift (a cloud passing) is evened out so it does not count as a change
    return ImageChops.difference(a, b.point(lambda v: v + shift)).resize((16, 9), Image.BOX).getextrema()[1]


def changed(before, after):
    return before is None or difference(before, after) > THRESHOLD


def merge(objects):
    """One entry per item name. Two bottles in one room share a name, so their places and looks are joined."""
    found = {}
    for o in objects:
        one = found.setdefault(o['item'].strip().casefold(), {'item': o['item'].strip().casefold(), 'location': [], 'detail': []})
        for field in ('location', 'detail'):
            if o.get(field) and o[field] not in one[field]: one[field].append(o[field])
    return [{'item': o['item'], 'location': ' and '.join(o['location']), 'detail': '; '.join(o['detail'])} for o in found.values()]


class Watcher:
    def __init__(self, app, cameras, every=300):
        self.app, self.cameras, self.every = app, dict(cameras), every
        self.last, self.status, self.stop = {}, {}, threading.Event()
        self.waiting = {}  # room: (lit picture not read yet, when it was taken)

    def look(self, room):
        """Read one room once. Returns what happened, for the log and the tests."""
        try:
            frame = grab(self.cameras[room])
            if lit(frame):
                if not changed(self.last.get(room), frame):
                    self.waiting.pop(room, None)
                    return 'unchanged'
                self.waiting[room] = (frame, now_local())
            elif room not in self.waiting:
                return 'lights off; keeping the last lit picture'
            # With the lights off, a lit picture the busy model could not read yet is still read, with its own time.
            frame, at = self.waiting[room]
            app = self.app
            with app.inference_lock, app.lock:
                reader = app.picture_reader(in_session=True)
                if not reader:
                    return 'model busy; will retry'
                photo = app.photos.upload({'room': room, 'captured_at': at.isoformat(), 'image': base64.b64encode(frame).decode()})
                with app.model_session(pictures=True):
                    seen = app.photos.detect(photo['id'], reader)['objects']
                # An empty frame is still saved so things that left are noticed.
                objects = merge(seen)
                app.visual_memory.import_reviewed(Path(app.photos.get(photo['id'])['path']), at, room, objects, reviewer='camera feed, not reviewed')
            self.last[room] = frame
            self.waiting.pop(room, None)
            return 'saw ' + (', '.join(o['item'] for o in objects) or 'nothing tracked')
        except (OSError, ValueError, ProviderError) as error:
            return f'failed: {error}'

    def run(self):
        while not self.stop.is_set():
            for room in self.cameras:
                self.status[room] = {'at': now_local().isoformat(), 'result': self.look(room)}
                print(f"camera {room}: {self.status[room]['result']}", flush=True)
            self.stop.wait(self.every)

    def start(self):
        threading.Thread(target=self.run, daemon=True).start()
        return self
