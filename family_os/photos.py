"""Local deliberate photo capture. Detection stays a draft until explicit review."""
import base64
import hashlib
import json
import io
import re
import warnings
from PIL import Image, ImageOps, ImageStat, UnidentifiedImageError
from datetime import timedelta
from pathlib import Path
from .core import now_local, parse_time
from .providers import ProviderError

def brighten(data):
    """What the model sees: a dark photo (average brightness under 80 of 255) with its contrast stretched; others unchanged.
    On generated dark pictures this lifted Qwen from 99 to 101 of 109 items with wrong yes answers 30 -> 14
    (docs/PICTURE_MODELS_2026-12-11.md). The stored photo is never changed."""
    with Image.open(io.BytesIO(data)) as image:
        image = image.convert('RGB')
        if ImageStat.Stat(image.convert('L')).mean[0] >= 80: return data
        out = io.BytesIO(); ImageOps.autocontrast(image, cutoff=1).save(out, 'JPEG', quality=90)
    return out.getvalue()

PHOTO_SCHEMA = {'type':'object','properties':{'objects':{'type':'array','maxItems':40,'items':{'type':'object','properties':{'item':{'type':'string'},'location':{'type':'string'},'detail':{'type':'string'}},'required':['item','location','detail'],'additionalProperties':False}}},'required':['objects'],'additionalProperties':False}

def lit(data):
    """False for a lights-off (infrared) picture. Those are grey: measured on the 176 test pictures and their darkened
    copies, at most 2% of an infrared picture has color; lit ones, even dim, at least 5% (the first real one 4.5%)."""
    # ponytail: one color threshold. A lit room with nothing colored in it would be skipped, and a camera whose
    # night pictures have a tint would not be; tune it on a real lights-off picture.
    with Image.open(io.BytesIO(brighten(data))) as image:
        _, blue, red = image.convert('RGB').resize((160, 90)).convert('YCbCr').split()
    return sum(max(abs(b-128), abs(r-128)) > 6 for b, r in zip(blue.tobytes(), red.tobytes())) > 0.03*160*90

COLORS=set('black white gray grey silver blue navy red green yellow orange brown tan beige pink purple gold cream clear dark light'.split())
LOOKS=COLORS|set('small large big tiny long short wooden plastic metal woven closed folded rolled coiled'.split())

def settle_names(objects, used, known=()):
    """One thing, one name. Looks move from the name to detail ("blue bottle" -> "bottle", "blue"), then a name that only
    says more or less than one used in this room lately ("bottle", "water bottle") becomes that one.

    Done here, not by telling the model the earlier names: that kept names steady but it then repeated the old list and
    missed small things (fictional house, 678 things reported -> 534)."""
    # ponytail: shared words only, so "eyeglasses" and "glasses" stay two things; registering an item gives it one name.
    def words(name): return [w if w.endswith('ss') else w.rstrip('s') for w in name.split()]
    def colors(text): return {w.replace('grey','gray') for w in re.findall('[a-z]+',text.casefold())}&COLORS-{'dark','light','grey'}
    out=[]
    for obj in objects:
        name,detail=' '.join(obj['item'].split()),obj.get('detail','').strip()
        if name.casefold() not in known:
            rest=re.sub(r'^(pair|set|bunch) of ','',name.casefold()).split(); looks=[]
            while len(rest)>1 and (rest[0] in LOOKS or rest[0]=='and' and looks): looks.append(rest.pop(0))
            # A look-alike of a registered item ("green backpack") keeps its own name, or it would count as that item.
            if ' '.join(rest) not in known:
                name=' '.join(rest)
                if not set(looks)-{'and'}<=set(re.findall('[a-z]+',detail.casefold())): detail=(' '.join(looks)+(', '+detail if detail else ''))[:200]
        out.append({**obj,'item':name,'detail':detail})
    here={o['item'].casefold() for o in out}
    for obj in out:
        name=obj['item'].casefold()
        if name in known or name in used: continue
        mine=words(name)
        def fits(other):
            theirs=words(other); both=colors(obj['detail']),colors(used[other])
            return theirs[-1]==mine[-1] and (set(theirs)<=set(mine) or set(mine)<=set(theirs)) and not (all(both) and both[0].isdisjoint(both[1]))
        found=[u for u in used if u not in known and u not in here and fits(u)]
        found=[u for u in found if words(u)==mine] or found
        if len(found)==1: obj['item']=found[0]; here.add(found[0])  # two candidates: a guess could move the wrong thing
    return out

class PhotoCapture:
    def __init__(self, store, memory, directory):
        self.store, self.memory, self.directory = store, memory, Path(directory)
        store.connection.execute('CREATE TABLE IF NOT EXISTS photo_drafts (id TEXT PRIMARY KEY,path TEXT NOT NULL,room TEXT NOT NULL,captured_at TEXT NOT NULL)')
        store.connection.commit()

    def upload(self, payload):
        room = str(payload.get('room','')).strip()
        if not room or len(room)>100: raise ValueError('A room name of up to 100 characters is required')
        supplied = payload.get('captured_at')
        if not supplied or not isinstance(supplied,str): raise ValueError('Capture time is required')
        at = parse_time(supplied)
        if at > now_local()+timedelta(minutes=5): raise ValueError('Capture time cannot be in the future')
        encoded=payload.get('image','')
        if not isinstance(encoded,str) or len(encoded)>12*1024*1024: raise ValueError('Photo must be under 8 MiB')
        try: data=base64.b64decode(encoded,validate=True)
        except (ValueError,TypeError) as exc: raise ValueError('Invalid photo encoding') from exc
        if len(data)>8*1024*1024: raise ValueError('Photo must be under 8 MiB')
        suffix='.png' if data.startswith(b'\x89PNG\r\n\x1a\n') else '.jpg' if data.startswith(b'\xff\xd8\xff') else None
        if suffix is None: raise ValueError('Choose a PNG or JPEG photo')
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('error', Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(data)) as decoded:
                    if decoded.format not in {'PNG', 'JPEG'} or decoded.width * decoded.height > 20_000_000:
                        raise ValueError('Photo must be PNG/JPEG and at most 20 megapixels')
                    if getattr(decoded, 'n_frames', 1) != 1:
                        raise ValueError('Choose a still photo, not an animation')
                    decoded.verify()
                with Image.open(io.BytesIO(data)) as decoded:
                    decoded.load()
        except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
            raise ValueError('Photo is corrupt or exceeds safe decoding limits') from exc
        # User-controlled filenames are never used as storage paths.
        digest=hashlib.sha256(data).hexdigest()
        photo_id=hashlib.sha256((digest+at.isoformat()+room).encode()).hexdigest()
        self.directory.mkdir(parents=True,exist_ok=True)
        path=self.directory/(photo_id+suffix)
        path.write_bytes(data)
        self.store.connection.execute('INSERT OR IGNORE INTO photo_drafts VALUES(?,?,?,?)',(photo_id,str(path.resolve()),room,at.isoformat()))
        self.store.connection.commit()
        return {'id':photo_id,'room':room,'captured_at':at.isoformat(),'image_url':'/api/photos/'+photo_id}

    def get(self, photo_id):
        row=self.store.connection.execute('SELECT * FROM photo_drafts WHERE id=?',(photo_id,)).fetchone()
        if not row: raise ValueError('Photo not found')
        return dict(row)

    def detect(self, photo_id, provider):
        if provider is None: raise ProviderError('A vision-capable local model is required; you can enter items manually')
        row=self.get(photo_id)
        system='Describe only clearly visible portable objects and their physical locations. Return objects with item and location. Do not include plans, unseen objects, people, ownership, compatibility, or advice. Use distinct descriptive item names. Omit uncertain detections. These are drafts for human review.'
        known=self.memory.items()
        if known: system+=' The household tracks these items: '+'; '.join(f"{k['name']} ({k['description']})" for k in known)+'. When a visible object matches one of them, use exactly that name as the item. Never report a tracked item that is not clearly visible.'
        layout=self.room_layout(row['room'])
        if layout: system+=f' The household describes this room as: {layout} Name places with these words (for example "on top of the dryer"), not with other names for the same furniture.'
        system+=' Give the full location as always. Then add detail: a few words on color, size or a readable label, or empty if unsure. Keep color out of the item name.'
        result=provider.complete(system=system,user=f"Room: {row['room']}. Capture: {row['captured_at']}.",schema=PHOTO_SCHEMA,images=(brighten(Path(row['path']).read_bytes()),))
        objects=result.get('objects') if isinstance(result,dict) else None
        self.validate_objects(objects)
        objects=settle_names(objects,self.names_used(row['room'],row['captured_at']),{k['name'] for k in known})
        return {'objects':objects,'review_required':True}

    def names_used(self, room, before):
        """What things in this room were called in its pictures of the last two weeks, with how each last looked."""
        since=(parse_time(before)-timedelta(days=14)).isoformat()
        rows=self.store.connection.execute("SELECT o.subject,io.detail,MAX(s.captured_at) FROM observations o JOIN image_observations io ON io.observation_id=o.id JOIN image_sources s ON s.id=io.image_id WHERE s.room=? AND s.captured_at<? AND s.captured_at>=? AND o.status='active' AND o.deleted_at IS NULL GROUP BY o.subject",(room,before,since))
        return {r[0]:r[1] for r in rows}

    def room_layout(self, room, text=None):
        """The household's own one-line description of a room's furniture, used to name places consistently."""
        key='room_layout:'+str(room).strip().casefold()
        if text is not None:
            text=str(text).strip()
            if len(text)>400: raise ValueError('Keep the room description under 400 characters')
            self.store.set_setting(key,text)
        return self.store.setting(key)

    @staticmethod
    def validate_objects(objects):
        if not isinstance(objects,list) or len(objects)>40: raise ValueError('Invalid object list')
        for obj in objects:
            if not isinstance(obj,dict) or set(obj)-{'detail'}!={'item','location'}: raise ValueError('Invalid object fields')
            if not isinstance(obj.get('detail',''),str) or len(obj.get('detail',''))>200: raise ValueError('Details must be at most 200 characters')
            if any(not isinstance(v,str) or not v.strip() or len(v)>200 for v in (obj['item'],obj['location'])): raise ValueError('Item and location must be 1 to 200 characters')
            if obj['location'].strip().casefold() in {'unknown','null','unseen','not visible'}: raise ValueError('Only observed locations can be saved')

    def confirm(self, photo_id, objects):
        self.validate_objects(objects)
        row=self.get(photo_id)
        return self.memory.import_reviewed(Path(row['path']),parse_time(row['captured_at']),row['room'],objects,reviewer='user confirmed in photo review')

    def list_photos(self):
        result=[]
        for row in self.store.connection.execute('SELECT * FROM photo_drafts ORDER BY captured_at DESC'):
            item=dict(row)
            objects=self.store.connection.execute("SELECT o.subject AS item,o.value AS location,io.detail AS detail FROM observations o JOIN image_observations io ON io.observation_id=o.id JOIN image_sources s ON s.id=io.image_id WHERE s.path=? AND o.status='active' AND o.deleted_at IS NULL ORDER BY o.id",(item['path'],)).fetchall()
            result.append({'id':item['id'],'room':item['room'],'captured_at':item['captured_at'],'image_url':'/api/photos/'+item['id'],'objects':[dict(o) for o in objects]})
        return result

    def delete(self, photo_id):
        row=self.get(photo_id)
        path=Path(row['path']).resolve()
        if path.parent != self.directory.resolve():
            raise ValueError('Photo path is outside its storage directory')
        # Never remove arbitrary files referenced by manually reviewed experiments.
        # Remove the managed upload first; a filesystem failure leaves DB evidence intact.
        path.unlink(missing_ok=True)
        con=self.store.connection
        with con:
            sources=[r[0] for r in con.execute('SELECT id FROM image_sources WHERE path=?',(str(path),))]
            ids=set()
            for source_id in sources:
                ids.update(r[0] for r in con.execute('SELECT observation_id FROM image_observations WHERE image_id=?',(source_id,)))
            for suggestion in con.execute('SELECT id,supporting_ids FROM suggestions').fetchall():
                if ids.intersection(json.loads(suggestion['supporting_ids'])):
                    con.execute('DELETE FROM feedback WHERE suggestion_id=?',(suggestion['id'],))
                    con.execute('DELETE FROM suggestions WHERE id=?',(suggestion['id'],))
            for observation_id in ids:
                con.execute('DELETE FROM image_observations WHERE observation_id=?',(observation_id,))
                con.execute('DELETE FROM observations WHERE id=?',(observation_id,))
            for source_id in sources:con.execute('DELETE FROM image_sources WHERE id=?',(source_id,))
            con.execute('DELETE FROM photo_drafts WHERE id=?',(photo_id,))
        return {'deleted':True}
