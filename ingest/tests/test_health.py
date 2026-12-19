import sys, unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from health import retain, health

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
LO, HI = '2026-12-18', '2027-01-16'
SRC = [{'id': 'a.com', 'name': 'A'}, {'id': 'b.com', 'name': 'B'}]

def ev(sid, n, hours_old=3, **kw):
    e = {'id': f'{sid}:{n}', 'title': f'{sid} show {n}', 'date': '2026-12-20', 'time': '8:00 PM', 'venue': f'{sid} venue',
         'ingestSource': sid, 'lastVerified': (NOW - timedelta(hours=hours_old)).isoformat(), 'retained': False}
    e.update(kw); return e

def run(prev_events, live, report):
    return retain({'events': prev_events}, live, report, SRC, NOW, LO, HI)

class RetainTests(unittest.TestCase):
    def test_partial_source_keeps_unseen_events(self):
        out = run([ev('a.com', 1)], [], [{'id': 'a.com', 'status': 'partial', 'events': 0}])
        self.assertEqual(len(out), 1); self.assertTrue(out[0]['retained']); self.assertNotIn('missedRuns', out[0])

    def test_suspect_checked_source_is_retained(self):
        prev = [ev('a.com', i) for i in range(6)]
        rep = [{'id': 'a.com', 'status': 'checked', 'events': 0}]
        out = run(prev, [], rep)
        self.assertEqual(len(out), 6)
        self.assertIn('far fewer', out[0]['statusLabel']); self.assertIn('suspect', rep[0])

    def test_suspect_retention_expires_after_max_days(self):
        prev = [ev('a.com', i, hours_old=24 * 8) for i in range(6)]
        self.assertEqual(run(prev, [], [{'id': 'a.com', 'status': 'checked', 'events': 0}]), [])

    def test_healthy_checked_source_two_strikes(self):
        prev = [ev('a.com', i) for i in range(6)]
        live = [ev('a.com', i) for i in range(1, 6)]            # event 0 vanished, 5/6 still present
        rep = [{'id': 'a.com', 'status': 'checked', 'events': 5}]
        first = run(prev, live, rep)
        self.assertEqual([e['id'] for e in first], ['a.com:0']); self.assertEqual(first[0]['missedRuns'], 1)
        second = run(first + live, live, rep)                   # next run: still missing
        self.assertEqual(second, [])

    def test_event_that_returns_is_not_retained(self):
        prev = [ev('a.com', i) for i in range(6)]
        rep = [{'id': 'a.com', 'status': 'checked', 'events': 6}]
        self.assertEqual(run(prev, [ev('a.com', i) for i in range(6)], rep), [])

    def test_small_source_dropping_to_zero_is_not_suspect(self):
        prev = [ev('a.com', 1), ev('a.com', 2)]                 # below SUSPECT_MIN: treated as normal
        out = run(prev, [], [{'id': 'a.com', 'status': 'checked', 'events': 0}])
        self.assertEqual(len(out), 2); self.assertTrue(all(e['missedRuns'] == 1 for e in out))

    def test_past_and_out_of_window_events_dropped(self):
        old = ev('a.com', 1, date='2026-12-10'); far = ev('a.com', 2, date='2027-03-01')
        self.assertEqual(run([old, far], [], [{'id': 'a.com', 'status': 'partial', 'events': 0}]), [])

    def test_missing_lastverified_or_unidentifiable_source_dropped(self):
        a = ev('a.com', 1); del a['lastVerified']
        b = ev('zzz.com', 1); del b['ingestSource']; b['source'] = 'Unknown venue'
        self.assertEqual(run([a, b], [], [{'id': 'a.com', 'status': 'partial', 'events': 0}]), [])

    def test_source_absent_from_report_is_retained(self):       # e.g. run with --only
        out = run([ev('b.com', 1)], [], [{'id': 'a.com', 'status': 'checked', 'events': 3}])
        self.assertEqual(len(out), 1)

    def test_health_warnings(self):
        rep = [{'id': 'a.com', 'status': 'checked', 'events': 0, 'suspect': 'yielded 0 events; previously 6'}]
        health(rep, {}, [dict(ev('a.com', 1), retained=True)])
        self.assertIn('suspect', rep[0]['warning']); self.assertEqual(rep[0]['retainedEvents'], 1)

if __name__ == '__main__':
    unittest.main()
