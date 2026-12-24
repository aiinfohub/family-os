"""Reviewed image observations connected to the existing household store.

Automatic model output is not accepted here: callers explicitly supply reviewed
object/location pairs. A photo cannot establish ownership or device compatibility.
"""
import hashlib
import json
from datetime import datetime
from pathlib import Path
from .core import LOCAL_TZ


class VisualMemory:
    def __init__(self, store):
        self.store = store
        store.connection.execute('CREATE TABLE IF NOT EXISTS image_sources (id INTEGER PRIMARY KEY, sha256 TEXT NOT NULL, path TEXT NOT NULL, captured_at TEXT NOT NULL, room TEXT NOT NULL, reviewer TEXT NOT NULL, UNIQUE(sha256,captured_at,room))')
        store.connection.execute('CREATE TABLE IF NOT EXISTS image_observations (observation_id INTEGER PRIMARY KEY, image_id INTEGER NOT NULL)')
        if 'detail' not in {r[1] for r in store.connection.execute('PRAGMA table_info(image_observations)')}:
            store.connection.execute("ALTER TABLE image_observations ADD COLUMN detail TEXT NOT NULL DEFAULT ''")
        store.connection.execute('CREATE TABLE IF NOT EXISTS known_items (name TEXT PRIMARY KEY, description TEXT NOT NULL, used_for TEXT NOT NULL)')
        store.connection.commit()

    def items(self):
        return [dict(r) for r in self.store.connection.execute('SELECT * FROM known_items ORDER BY name')]

    def add_item(self, name, description, used_for=''):
        """A household-registered item: one stable name the photo reader reuses, plus what it is for."""
        values = [str(v or '').strip() for v in (name, description, used_for)]
        if not 1 <= len(values[0]) <= 60 or not 1 <= len(values[1]) <= 200 or len(values[2]) > 200:
            raise ValueError('An item needs a name (up to 60 characters) and what it looks like (up to 200)')
        values[0] = values[0].casefold()
        with self.store.connection as con:
            con.execute('INSERT OR REPLACE INTO known_items VALUES(?,?,?)', values)
        return self.items()

    def remove_item(self, name):
        with self.store.connection as con:
            con.execute('DELETE FROM known_items WHERE name=?', (str(name).strip().casefold(),))
        return self.items()

    def import_reviewed(self, image: Path, captured_at: datetime, room: str, objects: list[dict], *, reviewer: str):
        if captured_at.tzinfo is None or not room.strip() or not reviewer.strip():
            raise ValueError('Capture timezone, room and explicit reviewer are required')
        captured_at = captured_at.astimezone(LOCAL_TZ)
        normalized = []
        for obj in objects:
            if set(obj) - {'detail'} != {'item', 'location'} or any(not isinstance(v, str) or not v.strip() for v in (obj['item'], obj['location'])):
                raise ValueError('Reviewed observations require item and location')
            item, location = obj['item'].strip().casefold(), obj['location'].strip()
            if location.casefold() in {'unknown', 'unseen', 'null', 'not visible'}:
                raise ValueError('Absence is not an observed location')
            if item in [x[0] for x in normalized]:
                raise ValueError('Duplicate item in a capture requires disambiguation')
            normalized.append((item, location, str(obj.get('detail') or '').strip()))
        digest = hashlib.sha256(image.read_bytes()).hexdigest()
        con = self.store.connection
        with con:
            existing = con.execute('SELECT id FROM image_sources WHERE sha256=? AND captured_at=? AND room=?', (digest, captured_at.isoformat(), room)).fetchone()
            if existing:
                image_id = existing[0]
                current = con.execute("SELECT o.*,i.detail FROM observations o JOIN image_observations i ON i.observation_id=o.id WHERE i.image_id=? AND o.status='active' AND o.deleted_at IS NULL ORDER BY o.id", (image_id,)).fetchall()
                if [(r['subject'], r['value'], r['detail']) for r in current] == normalized:
                    return [dict(r) for r in current]
                old_ids = {r['id'] for r in current}
                for suggestion in con.execute("SELECT id,supporting_ids FROM suggestions WHERE status='shown'").fetchall():
                    if old_ids.intersection(json.loads(suggestion['supporting_ids'])):
                        con.execute("UPDATE suggestions SET status='invalidated' WHERE id=?", (suggestion['id'],))
                for observation_id in old_ids:
                    con.execute("UPDATE observations SET status='superseded' WHERE id=?", (observation_id,))
            else:
                image_id = con.execute('INSERT INTO image_sources(sha256,path,captured_at,room,reviewer) VALUES(?,?,?,?,?)', (digest, str(image.resolve()), captured_at.isoformat(), room, reviewer)).lastrowid
            ids = []
            for item, location, detail in normalized:
                evidence = f'{"Unreviewed camera picture" if "not reviewed" in reviewer else "Reviewed photo"} in {room}, captured {captured_at.isoformat()}: {item} was visible at {location}. This is last-seen evidence, not a guarantee of current location.'
                known = con.execute('SELECT * FROM known_items WHERE name=?', (item,)).fetchone()
                if known:  # the purpose travels with the sighting so advice can connect it to a plan
                    evidence += f' The household registered "{item}" as: {known["description"]}' + (f'; used for {known["used_for"]}.' if known['used_for'] else '.')
                previous = [r[0] for r in con.execute("SELECT id FROM observations WHERE subject=? AND predicate='last_known_location' AND status='active' AND deleted_at IS NULL AND observed_at<=?", (item, captured_at.isoformat()))]
                observation_id = con.execute("INSERT INTO observations(raw_text,kind,subject,predicate,value,confidence,observed_at,source,source_span) VALUES(?,?,?,?,?,?,?,?,?)", (evidence, 'object', item, 'last_known_location', location, 0.9, captured_at.isoformat(), 'reviewed_image', evidence)).lastrowid
                con.execute('INSERT INTO image_observations(observation_id,image_id,detail) VALUES(?,?,?)', (observation_id, image_id, detail))
                ids.append(observation_id)
                for suggestion in con.execute("SELECT id,supporting_ids FROM suggestions WHERE status='shown'").fetchall():
                    if set(previous).intersection(json.loads(suggestion['supporting_ids'])):
                        con.execute("UPDATE suggestions SET status='invalidated' WHERE id=?", (suggestion['id'],))
        return [self.store.get_observation(i) for i in ids]

    def last_seen(self, item, at):
        rows = [r for r in self.store.reasoning_facts(at) if r['subject'].casefold() == item.casefold() and r['predicate'] == 'last_known_location']
        if not rows:
            return {'item': item, 'location': None, 'status': 'unknown'}
        row = rows[0]
        source = self.store.connection.execute('SELECT s.*,o.detail FROM image_sources s JOIN image_observations o ON o.image_id=s.id WHERE o.observation_id=?', (row['id'],)).fetchone()
        source = dict(source) if source else None
        detail = source.pop('detail') if source else ''  # what it looked like (color, label); never part of the name
        # This is the newest sighting, so any later photo of the same room did not show the item.
        later = source and self.store.connection.execute('SELECT MAX(captured_at) FROM image_sources WHERE room=? AND captured_at>?', (source['room'], row['observed_at'])).fetchone()[0]
        return {'item': item, 'location': row['value'], 'detail': detail, 'observed_at': row['observed_at'], 'freshness': row['freshness'], 'source': row['source'], 'image': source, 'not_in_later_photo': later or None, 'status': 'last_seen_only'}
