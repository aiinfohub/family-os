"""Conservative date/weekly projections. Stored observations remain historical.

Supports explicit ISO dates, today/tonight/tomorrow/yesterday, and weekly named
weekdays. Ambiguous timing stays unresolved; no departure time is invented.
"""
import re
from datetime import datetime, timedelta, time

WEEKDAYS = ('monday','tuesday','wednesday','thursday','friday','saturday','sunday')
INACTIVE = {'stale','expired','not_due','completed_occurrence'}


def weekly_days(text):
    text = text.casefold()
    if not re.search(r'\b(every|each|weekly|normally)\b|\b(?:mondays|tuesdays|wednesdays|thursdays|fridays|saturdays|sundays)\b',text):
        return ()
    return tuple(i for i, day in enumerate(WEEKDAYS) if re.search(r'\b'+day+r's?\b',text))


def occurrence_day(days, at):
    return min((at.date()+timedelta(days=(d-at.weekday())%7) for d in days))


def source_date(text, observed):
    lower=text.casefold()
    # Multiple dates need an interval parser, not an arbitrary choice.
    explicit=re.findall(r'\b\d{4}-\d{2}-\d{2}\b',lower)
    if len(set(explicit))>1:return None
    if len(set(explicit))==1:
        try:return datetime.fromisoformat(explicit[0]).date()
        except ValueError:return None
    relatives=[word for word in ('today','tonight','tomorrow','yesterday') if re.search(r'\b'+word+r'\b',lower)]
    offsets={0 if w in ('today','tonight') else 1 if w=='tomorrow' else -1 for w in relatives}
    if len(offsets)==1:return observed.date()+timedelta(days=offsets.pop())
    return None


def date_end(day, tz):
    return datetime.combine(day,time.max,tzinfo=tz)


def source_clock(text):
    """One explicit local start clock, never an inferred time of day or range."""
    text = text.casefold()
    if re.search(r'\b(?:utc|gmt|[pecm][sd]t|maybe|around|approximately|before|after|between)\b|\?', text):
        return None
    clocks = []
    for match in re.finditer(r'(?<![\w:])(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m\.?(?!\w)', text):
        hour, minute = int(match[1]), int(match[2] or 0)
        if not 1 <= hour <= 12 or minute > 59:
            return None
        clocks.append(time(hour % 12 + (12 if match[3] == 'p' else 0), minute))
    for match in re.finditer(r'\bat\s+(\d{1,2}):(\d{2})(?!\s*[ap]\.?m)', text):
        hour, minute = int(match[1]), int(match[2])
        if hour > 23 or minute > 59:
            return None
        clocks.append(time(hour, minute))
    return clocks[0] if len(clocks) == 1 else None


def project_time(item, at, parse_time):
    result=dict(item)
    observed=parse_time(item['observed_at'])
    span=item.get('source_span') or ''
    value=item['value']
    if item['predicate']=='scheduled_for':
        days=weekly_days(value) or weekly_days(span)
        if days:
            day=occurrence_day(days,at)
            clock=source_clock(span)
            if clock and at >= datetime.combine(day,clock,tzinfo=at.tzinfo):
                day=occurrence_day(days,at+timedelta(days=1))
            result.update(value=day.isoformat(), occurrence_date=day.isoformat(), recurrence_event_id=item['id'],
                          recurrence_rule=span if weekly_days(span) else value, time_scope=f'Weekly occurrence on {day.isoformat()}')
            if clock:
                result['event_start']=datetime.combine(day,clock,tzinfo=at.tzinfo).isoformat()
                result['time_scope']+=f"; preparation ends at {result['event_start']}"
            if (day-at.date()).days>1:result['freshness']='not_due'
            # Existing explicit expiry still applies. End-dated recurrences
            # require richer parsing; do not silently extend their validity.
            return result
        day=source_date(span,observed) or source_date(value,observed)
        if day:
            model_day=source_date(value,observed)
            if model_day and model_day!=day:
                result['temporal_conflict']={'stored_value':value,'source_resolved_date':day.isoformat()}
            result['value']=day.isoformat()
            result['time_scope']=f'Event on {day.isoformat()}'
            if day<at.date():result['freshness']='expired'
            clock=source_clock(span)
            if clock:
                start=datetime.combine(day,clock,tzinfo=at.tzinfo)
                result['event_start']=start.isoformat()
                result['time_scope']+=f'; preparation ends at {start.isoformat()}'
                if at>=start:result['freshness']='expired'
    scoped=source_date(span,observed) if not weekly_days(span) and item['kind'] not in {'object','note'} else None
    if scoped:
        result['time_scope']=f'Source clause applies to {scoped.isoformat()}; reported {observed.isoformat()}'
        if at>date_end(scoped,at.tzinfo):result['freshness']='expired'
    return result


def display_expiry(at):
    # Relative prose is no longer safe after midnight without regeneration.
    midnight=datetime.combine(at.date()+timedelta(days=1),time.min,tzinfo=at.tzinfo)
    return min(at+timedelta(hours=12),midnight)
