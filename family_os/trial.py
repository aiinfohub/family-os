"""Local self-reported trial observations, separate from model facts/advice."""
import json
import math
from datetime import date, datetime, time
from statistics import median
from .core import LOCAL_TZ, now_local

class TrialJournal:
    def __init__(self, store):
        self.connection=store.connection
        self.connection.execute("CREATE TABLE IF NOT EXISTS trial_days (day TEXT PRIMARY KEY, effort_minutes REAL NOT NULL, changed_action TEXT NOT NULL, problems TEXT NOT NULL, missed_opportunities TEXT NOT NULL, updated_at TEXT NOT NULL)")
        self.connection.commit()

    def save(self, payload):
        keys={'day','effort_minutes','changed_action','problems','missed_opportunities'}
        if not isinstance(payload,dict) or set(payload)!=keys:
            raise ValueError('Provide the five daily check-in fields.')
        day=payload['day']
        if not isinstance(day,str) or date.fromisoformat(day).isoformat()!=day:
            raise ValueError('Use an ISO calendar date.')
        minutes=payload['effort_minutes']
        if isinstance(minutes,bool) or not isinstance(minutes,(int,float)) or not math.isfinite(minutes) or not 0<=minutes<=180:
            raise ValueError('Effort must be between 0 and 180 minutes.')
        changed=payload['changed_action']
        if changed not in ('yes','no','unsure'):
            raise ValueError('Choose whether advice changed an action.')
        for key in ('problems','missed_opportunities'):
            if not isinstance(payload[key],str) or len(payload[key])>2000:
                raise ValueError('Keep each observation under 2000 characters.')
        with self.connection:
            self.connection.execute("INSERT INTO trial_days VALUES(?,?,?,?,?,?) ON CONFLICT(day) DO UPDATE SET effort_minutes=excluded.effort_minutes,changed_action=excluded.changed_action,problems=excluded.problems,missed_opportunities=excluded.missed_opportunities,updated_at=excluded.updated_at",(day,minutes,changed,payload['problems'].strip(),payload['missed_opportunities'].strip(),now_local().isoformat()))
        return self.review()

    def review(self):
        entries=[dict(r) for r in self.connection.execute('SELECT * FROM trial_days ORDER BY day DESC')]
        return {'entries':entries,'summary':{'days_recorded':len(entries),'effort_minutes':sum(r['effort_minutes'] for r in entries),'changed_action_counts':{value:sum(r['changed_action']==value for r in entries) for value in ('yes','no','unsure')}},'scope':'Self-reported experience; not measured time savings or proof of usefulness.'}


class MorningOutcomes:
    """What actually happened each morning: the history patterns are counted from.

    Self-reported, one row per day, never sent to the model. The day's plans are
    snapshotted at save time so later edits to plans do not rewrite history.
    """
    def __init__(self, store):
        self.store=store
        self.connection=store.connection
        self.connection.execute("CREATE TABLE IF NOT EXISTS morning_outcomes (day TEXT PRIMARY KEY, result TEXT NOT NULL, item TEXT NOT NULL, minutes REAL, suggestion_id INTEGER, plans TEXT NOT NULL, updated_at TEXT NOT NULL)")
        self.connection.commit()

    def plans_for(self, day):
        start=datetime.combine(date.fromisoformat(day),time.min,tzinfo=LOCAL_TZ)
        return sorted({f['subject'] for f in self.store.reasoning_facts(start) if f['predicate']=='scheduled_for' and f['value']==day})

    def save(self, payload):
        keys={'day','result','item','minutes','suggestion_id'}
        if not isinstance(payload,dict) or set(payload)!=keys:
            raise ValueError('Provide the five morning fields.')
        day=payload['day']
        if not isinstance(day,str) or date.fromisoformat(day).isoformat()!=day:
            raise ValueError('Use an ISO calendar date.')
        if payload['result'] not in ('smooth','scramble'):
            raise ValueError('Choose smooth or scramble.')
        item=payload['item']
        if not isinstance(item,str) or len(item)>100:
            raise ValueError('Keep the item under 100 characters.')
        minutes=payload['minutes']
        if minutes is not None and (isinstance(minutes,bool) or not isinstance(minutes,(int,float)) or not math.isfinite(minutes) or not 0<=minutes<=180):
            raise ValueError('Minutes must be between 0 and 180, or left empty.')
        suggestion_id=payload['suggestion_id']
        if suggestion_id is not None and (isinstance(suggestion_id,bool) or not isinstance(suggestion_id,int)
                                          or not self.connection.execute('SELECT 1 FROM suggestions WHERE id=?',(suggestion_id,)).fetchone()):
            raise ValueError('Choose a suggestion that exists, or none.')
        with self.connection:
            self.connection.execute("INSERT INTO morning_outcomes VALUES(?,?,?,?,?,?,?) ON CONFLICT(day) DO UPDATE SET result=excluded.result,item=excluded.item,minutes=excluded.minutes,suggestion_id=excluded.suggestion_id,plans=excluded.plans,updated_at=excluded.updated_at",
                                    (day,payload['result'],item.strip().casefold(),minutes,suggestion_id,json.dumps(self.plans_for(day)),now_local().isoformat()))
        return self.review()

    def entries(self):
        return [{**dict(r),'plans':json.loads(r['plans'])} for r in self.connection.execute('SELECT * FROM morning_outcomes ORDER BY day DESC')]

    def review(self):
        recent=[dict(r) for r in self.connection.execute('SELECT id,message,created_at,status FROM suggestions ORDER BY id DESC LIMIT 10')]
        return {'entries':self.entries(),'recent_suggestions':recent,'scope':'Self-reported mornings; kept locally and not sent to the model.'}

    def pattern(self, item, plan, limit=4):
        """Scrambles for an item over the last few mornings that had a matching plan."""
        item,plan=item.strip().casefold(),plan.strip().casefold()
        mornings=[e for e in self.entries() if any(plan in p.casefold() for p in e['plans'])][:limit]
        scrambles=[e for e in mornings if e['result']=='scramble' and item in e['item']]
        minutes=[e['minutes'] for e in scrambles if e['minutes'] is not None]
        return {'item':item,'plan':plan,'mornings':len(mornings),'scrambles':len(scrambles),
                # ponytail: three reports before any time estimate; raise if estimates prove noisy
                'median_minutes':median(minutes) if len(minutes)>=3 else None,
                'days':[e['day'] for e in scrambles],
                'summary':f"{len(scrambles)} of last {len(mornings)} {plan} mornings" if mornings else None}
