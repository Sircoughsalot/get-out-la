"""Conservative retention and source health reporting."""
from lib import event_key

def retain(previous, live, report, sources, stamp, lo, hi, max_days=7):
    from datetime import datetime, timedelta
    names = {s['name']: s['id'] for s in sources}
    statuses = {r['id']: r['status'] for r in report}
    seen = {event_key(e) for e in live}
    result = []
    for e in previous.get('events', []):
        if not lo <= e.get('date','') <= hi or event_key(e) in seen: continue
        sid = e.get('ingestSource') or names.get(e.get('source'))
        if not sid or statuses.get(sid) == 'checked': continue
        verified = e.get('lastVerified')
        if not verified: continue
        try:
            age = stamp - datetime.fromisoformat(verified)
            if age < timedelta(0) or age > timedelta(days=max_days): continue
        except (ValueError, TypeError): continue
        result.append(dict(e, statusLabel='Previously listed; not reverified', retained=True))
    return result

def health(report, previous, out):
    old = {r['id']:r for r in previous.get('sources',[])}
    for r in report:
        p = old.get(r['id'],{}).get('events')
        r['previousEvents'] = p
        r['publishedEvents'] = sum(e.get('ingestSource') == r['id'] and not e.get('retained') for e in out)
        r['retainedEvents'] = sum(e.get('ingestSource') == r['id'] and bool(e.get('retained')) for e in out)
        r['warning'] = ('access or retrieval failure' if r['status']=='inaccessible' else 'zero events; coverage unverified' if not r['events'] and r['status']!='checked' else 'count decreased by at least half' if p and r['events']*2 <= p else '')
    return report
