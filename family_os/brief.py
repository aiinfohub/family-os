"""Calendar entries and the evening brief: tomorrow's plans, the tracked items they use, heavy days ahead.

No model calls. A calendar entry is stored as an ordinary event observation, so the
existing advice, recurrence and cancellation logic sees it exactly like a typed note.
"""
import re
from datetime import datetime, time, timedelta
from types import SimpleNamespace

from .core import Fact, now_local
from .temporal import WEEKDAYS

# Cameras miss small things (a charger, keys); a phone close-up of the spot is far more reliable, so ask for one.
PHOTO_ASK = 'If you spot it, a quick phone photo of where it is will update me.'
HEAVY = 3  # ponytail: a fixed count of plans; tune from morning outcomes once the trial has data
STOP = {'the', 'and', 'for', 'with', 'class', 'lesson', 'practice', 'day', 'trip', 'visit', 'appointment', 'meeting', 'time'}


def add_event(store, title, day, clock='', weekly=False, at=None):
    title = ' '.join(str(title or '').split())
    if not 1 <= len(title) <= 80:
        raise ValueError('An event needs a title of up to 80 characters')
    try:
        date = datetime.strptime(str(day), '%Y-%m-%d').date()
        if clock: clock = datetime.strptime(str(clock), '%H:%M').strftime('%H:%M')
    except ValueError:
        raise ValueError('Use a date like 2026-11-16 and an optional time like 08:30')
    # The span holds only the timing, so words in the title can never be read as a date or clock.
    span = (f'every {WEEKDAYS[date.weekday()]}' if weekly else f'on {date.isoformat()}') + (f' at {clock}' if clock else '')
    fact = Fact('event', title.casefold(), 'scheduled_for', span.split(' at ')[0] if weekly else date.isoformat(), 1.0, source_span=span)
    rows = store.add_note(f'{title} {span}', SimpleNamespace(parse=lambda text, at: [fact]), at or now_local())
    with store.connection as con:
        con.executemany("UPDATE observations SET source='calendar' WHERE id=?", [(r['id'],) for r in rows])
    return rows


def events_on(store, day, tz):
    found = [f for f in store.reasoning_facts(datetime.combine(day, time.min, tzinfo=tz))
             if f['predicate'] == 'scheduled_for' and f['value'] == day.isoformat() and f['freshness'] not in ('expired', 'completed_occurrence')]
    return sorted(found, key=lambda f: f.get('event_start') or '9')


def _words(text):
    # ponytail: first-four-letter word overlap ("swim" ~ "swimming"); a person's name in the
    # possessive ("Maya's") is dropped so it cannot link unrelated plans. Upgrade: let the model match.
    return {w[:4] for w in re.findall(r'[a-z]{3,}', re.sub(r"\b\w+'s\b", ' ', text.casefold()))} - {w[:4] for w in STOP}


def _when(stamp, at):
    seen = datetime.fromisoformat(stamp).astimezone(at.tzinfo)
    days = (at.date() - seen.date()).days
    day = 'today' if days == 0 else 'yesterday' if days == 1 else f'on {WEEKDAYS[seen.weekday()].title()}' if days < 7 else f'on {seen.date().isoformat()}'
    return f"{day} at {seen.strftime('%I:%M %p').lstrip('0').lower()}"


def ask(store, memory, question, at=None):
    """A spoken-style answer to "where is X?" or "what's on tomorrow?". A lookup, no model call."""
    at = at or now_local()
    question = ' '.join(str(question or '').split())
    if not 1 <= len(question) <= 200:
        raise ValueError('Ask a question of up to 200 characters')
    # ponytail: word overlap against item names, not understanding. Upgrade: let the model pick the item.
    asked = _words(question)
    names = {i['name'] for i in memory.items()} | {f['subject'] for f in store.reasoning_facts(at) if f['predicate'] == 'last_known_location'}
    score = {name: len(asked & _words(name)) for name in names}
    best = max(score.values(), default=0)
    if not best:
        if asked & _words('tomorrow plans calendar schedule week'):
            return {'answer': ' '.join(evening_brief(store, memory, at)['say']), 'items': [], 'found': True}
        known = ', '.join(sorted(names)) or 'nothing yet'
        return {'answer': f"I have no record matching that. I can tell you where these were last seen: {known}. Or ask what is on tomorrow.", 'items': [], 'found': False}
    lines, found = [], sorted(n for n in names if score[n] == best)
    for name in found:
        seen = memory.last_seen(name, at)
        if not seen['location']:
            lines.append(f"I have no recorded place for the {name} yet. {PHOTO_ASK}")
            continue
        when = _when(seen['observed_at'], at)
        if seen.get('image'):  # a camera sighting reads as a place ("on the bench")
            # ponytail: "were" for names ending in s (keys, socks); wrong for "glass". Fix if such an item appears.
            look = f" ({seen['detail']})" if seen['detail'] else ''
            line = f"The {name}{look} {'were' if name.endswith('s') else 'was'} last seen {seen['location']} in the {seen['image']['room']}, {when}."
        else:  # a typed or spoken note is stored as a bare place ("car"), so say whose word it is
            line = f"The last note about the {name} says: {seen['location']}, {when}."
        if seen.get('not_in_later_photo'):
            line += f' A later photo of that room no longer shows the {name} there, so check elsewhere first. {PHOTO_ASK}'
        lines.append(line)
    return {'answer': ' '.join(lines), 'items': found, 'found': True}


def evening_brief(store, memory, at=None):
    at = at or now_local()
    items = memory.items()

    def bring(event):
        wanted, out = _words(event['subject']), []
        for item in items:
            if wanted & (_words(item['used_for']) | _words(item['name'])):
                seen = memory.last_seen(item['name'], at)
                out.append({'item': item['name'], 'location': seen.get('location'), 'room': (seen.get('image') or {}).get('room'),
                            'seen': seen.get('observed_at'), 'moved_since': seen.get('not_in_later_photo')})
        return out

    days = []
    for offset in range(1, 8):
        day = at.date() + timedelta(days=offset)
        events = [{'id': e.get('recurrence_event_id') or e['id'], 'title': e['subject'], 'start': e.get('event_start'),
                   'weekly': bool(e.get('recurrence_event_id')), 'bring': bring(e)} for e in events_on(store, day, at.tzinfo)]
        days.append({'date': day.isoformat(), 'weekday': WEEKDAYS[day.weekday()].title(), 'events': events, 'heavy': len(events) >= HEAVY})

    tomorrow, say = days[0], []
    if not tomorrow['events']:
        say.append('Nothing is on the calendar for tomorrow.')
    else:
        plans = '; '.join((e['start'][11:16] + ' ' if e['start'] else '') + e['title'] for e in tomorrow['events'])
        say.append(f"Tomorrow, {tomorrow['weekday']}, has {len(tomorrow['events'])} plan{'s' if len(tomorrow['events']) != 1 else ''}: {plans}.")
        for event in tomorrow['events']:
            for b in event['bring']:
                where = f"{b['location']}{' in the ' + b['room'] if b['room'] else ''}"
                if not b['location']:
                    say.append(f"For {event['title']}: there is no recorded place for the {b['item']}. {PHOTO_ASK}")
                elif b['moved_since']:
                    say.append(f"For {event['title']}: the {b['item']} was last seen {where}, but a later photo no longer shows it there. Worth finding tonight. {PHOTO_ASK}")
                else:
                    say.append(f"For {event['title']}: the {b['item']} was last seen {where}. Setting it out tonight may spare a search in the morning.")
        if tomorrow['heavy']:
            say.append('Tomorrow is a heavy day. Anything set out tonight is one less thing in the morning.')
    for before, day in zip(days, days[1:]):
        if day['heavy']:
            say.append(f"{day['weekday']} looks heavy with {len(day['events'])} plans. {before['weekday']} evening is the time to prepare.")
    return {'at': at.isoformat(), 'tomorrow': tomorrow, 'week': days, 'say': say}
