"""Conservative reconciliation of directly stated, dated event cancellations.

Only exact normalized event names with an explicit day are reconciled. Questions,
negations, hypotheticals and ambiguous matches remain ordinary notes.
"""
import re
from datetime import timedelta

def target(text, at):
    match = re.fullmatch(r"(.+?) (?:is|has been|was) (?:cancelled|canceled|called off)[.!]?", text.strip(), re.I)
    if not match or re.search(r"\b(if|maybe|might|not|never|whether|possibly)\b|[?]", text, re.I):
        return None
    name = match[1]
    days = re.findall(r"\b(?:tomorrow|today|tonight|\d{4}-\d{2}-\d{2})\b", name, re.I)
    if len(days) != 1:
        return None
    day = days[0].lower()
    day = (at.date() + timedelta(days=1)).isoformat() if day == 'tomorrow' else at.date().isoformat() if day in {'today','tonight'} else day
    return normalize(re.sub(r"\b(?:tomorrow|today|tonight|\d{4}-\d{2}-\d{2})\b", '', name, flags=re.I)), day

def normalize(text):
    text = re.sub(r"['’]s\b", '', text.casefold())
    return tuple(w for w in re.findall(r"[a-z0-9]+", text) if w not in {'the','a','an','has','have','is','on','for'})

def reconcile(store, text, at):
    parsed = target(text, at)
    if not parsed:
        return
    name, day = parsed
    if len(name) < 2:
        return
    matches = [f for f in store.reasoning_facts(at)
        if f['predicate'] == 'scheduled_for' and f['value'] == day
        and not f.get('recurrence_event_id') and normalize(f['subject']) == name]
    if len(matches) != 1:
        return
    event = matches[0]
    store.connection.execute("UPDATE observations SET status='cancelled' WHERE id=?", (event['id'],))
    store.connection.commit()
    store.invalidate_suggestions_for(event['id'])
