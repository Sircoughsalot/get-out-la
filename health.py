"""Conservative retention and source health reporting.

Rules (feed-retention-2):
  1. A source that did NOT finish cleanly (partial / inaccessible / not-checked): its previously published
     events that were not seen live are kept for up to max_days after their last verification.
  2. A source that finished "checked" but looks broken (previously had >= SUSPECT_MIN events and now yields at
     most SUSPECT_RATIO of them, including zero) is treated like rule 1. A redesigned site that still answers
     HTTP 200 but parses to nothing must not wipe a venue's events.
  3. A source that finished "checked" and looks healthy: an event missing from it is kept for ONE more run
     (missedRuns=1) and dropped on the second consecutive miss, so one flaky fetch cannot delete a valid event.
Retained rows keep their original lastVerified, so nothing is kept longer than max_days past its last live sighting.
"""
from lib import event_key

SUSPECT_RATIO = 0.5
SUSPECT_MIN = 3
LABEL = 'Previously listed; not reverified'
LABEL_SUSPECT = 'Previously listed; source returned far fewer events than usual, not reverified'


def _count_by_source(events):
    out = {}
    for e in events:
        sid = e.get('ingestSource')
        if sid:
            out[sid] = out.get(sid, 0) + 1
    return out


def retain(previous, live, report, sources, stamp, lo, hi, max_days=7):
    from datetime import datetime, timedelta
    names = {s['name']: s['id'] for s in sources}
    statuses = {r['id']: r['status'] for r in report}
    reports = {r['id']: r for r in report}
    seen = {event_key(e) for e in live}
    prev_in_window = [e for e in previous.get('events', []) if lo <= e.get('date', '') <= hi]
    prev_counts = _count_by_source(prev_in_window)
    live_counts = _count_by_source(live)

    suspect = set()
    for sid, status in statuses.items():
        if status != 'checked':
            continue
        before, now = prev_counts.get(sid, 0), live_counts.get(sid, 0)
        if before >= SUSPECT_MIN and now <= before * SUSPECT_RATIO:
            suspect.add(sid)
            reports[sid]['suspect'] = f'yielded {now} events; previously {before}'

    result = []
    for e in prev_in_window:
        if event_key(e) in seen:
            continue
        sid = e.get('ingestSource') or names.get(e.get('source'))
        if not sid:
            continue
        clean_checked = statuses.get(sid) == 'checked' and sid not in suspect
        misses = int(e.get('missedRuns') or 0)
        if clean_checked and misses >= 1:
            continue  # second consecutive miss from a healthy source: genuinely gone
        verified = e.get('lastVerified')
        if not verified:
            continue
        try:
            age = stamp - datetime.fromisoformat(verified)
            if age < timedelta(0) or age > timedelta(days=max_days):
                continue
        except (ValueError, TypeError):
            continue
        row = dict(e, statusLabel=LABEL_SUSPECT if sid in suspect else LABEL, retained=True)
        if clean_checked:
            row['missedRuns'] = misses + 1
        result.append(row)
    return result


def health(report, previous, out):
    old = {r['id']: r for r in previous.get('sources', [])}
    for r in report:
        p = old.get(r['id'], {}).get('events')
        r['previousEvents'] = p
        r['publishedEvents'] = sum(e.get('ingestSource') == r['id'] and not e.get('retained') for e in out)
        r['retainedEvents'] = sum(e.get('ingestSource') == r['id'] and bool(e.get('retained')) for e in out)
        r['warning'] = ('access or retrieval failure' if r['status'] == 'inaccessible'
                        else 'suspect: ' + r['suspect'] + '; previous events retained' if r.get('suspect')
                        else 'zero events; coverage unverified' if not r['events'] and r['status'] != 'checked'
                        else 'count decreased by at least half' if p and r['events'] * 2 <= p else '')
    return report
