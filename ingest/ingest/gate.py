#!/usr/bin/env python3
"""Deploy gate: refuse to publish a feed that is dramatically smaller than the one already live.

  python ingest/gate.py --new public/events.json --old previous/events.json --report public/ingest-report.json [--force]

Exit 0 = safe to deploy, 1 = blocked (the previously published feed stays live). Stdlib only.
Checks: total events >= MIN_TOTAL_RATIO of the previous total (only if the previous had >= MIN_PREVIOUS events), and no
source that published >= BIG_SOURCE events last time now publishes none (live + retained). Writes a summary to
$GITHUB_STEP_SUMMARY when available.
"""
import argparse, json, os, sys
from pathlib import Path

MIN_TOTAL_RATIO = 0.7
MIN_PREVIOUS = 50
BIG_SOURCE = 10


def load(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError):
        return None


def by_source(events):
    out = {}
    for e in events:
        sid = e.get('ingestSource')
        if sid:
            out[sid] = out.get(sid, 0) + 1
    return out


def evaluate(new, old, report=None):
    """Return (problems, notes). `new` / `old` are parsed feeds; old may be None."""
    problems, notes = [], []
    n = new.get('events', [])
    if not n:
        problems.append('new feed has no events')
    if old is None:
        notes.append('no previous feed to compare with; gate skipped')
        return problems, notes
    o = old.get('events', [])
    if len(o) >= MIN_PREVIOUS and len(n) < MIN_TOTAL_RATIO * len(o):
        problems.append(f'total events fell from {len(o)} to {len(n)} (below {int(MIN_TOTAL_RATIO*100)}%)')
    nb, ob = by_source(n), by_source(o)
    for sid, count in sorted(ob.items()):
        if count >= BIG_SOURCE and nb.get(sid, 0) == 0:
            problems.append(f'source {sid} had {count} events and now has none')
    for r in (report or {}).get('sources', []):
        if r.get('warning'):
            notes.append(f"{r['id']}: {r['warning']} (live {r.get('events')}, retained {r.get('retainedEvents')})")
    return problems, notes


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--new', required=True)
    ap.add_argument('--old')
    ap.add_argument('--report')
    ap.add_argument('--force', action='store_true')
    a = ap.parse_args(argv)
    new = load(a.new)
    if new is None:
        print('::error::new feed missing or unreadable')
        return 1
    old = load(a.old) if a.old else None
    problems, notes = evaluate(new, old, load(a.report) if a.report else None)
    lines = [f'### Feed gate', f'- new events: {len(new.get("events", []))}', f'- previous events: {len(old.get("events", [])) if old else "n/a"}']
    lines += [f'- BLOCKER: {p}' for p in problems] + [f'- note: {x}' for x in notes]
    text = '\n'.join(lines)
    print(text)
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a', encoding='utf-8') as f:
            f.write(text + '\n')
    if problems and not a.force:
        print('::error::Deploy blocked; the previously published feed stays live. Re-run with force_deploy to override.')
        return 1
    if problems:
        print('::warning::Problems overridden by --force.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
