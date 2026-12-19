import json, sys, tempfile, unittest
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import feeds
from lib import Ctx

CATS = ['Electronic music, DJs & underground', 'Concerts & live music', 'Independent cinema & screenings',
        'Comedy, improv & magic', 'Theater, musicals & independent performance', 'Art, galleries, workshops & makerspaces',
        'Markets, festivals, food & social events', 'Sports, outdoors & recreation', 'Trivia & Karaoke']
LO, HI = date(2026, 12, 18), date(2027, 1, 16)

class FakeHttp:
    def __init__(self, pages): self.pages, self.calls = pages, []
    def get(self, url):
        self.calls.append(url)
        for k, v in self.pages.items():
            if url.startswith(k):
                if isinstance(v, Exception): raise v
                return v, url
        raise RuntimeError('unexpected url ' + url)

def ctx(http=None): return Ctx(http, LO, HI, LO, CATS)
def cal(*events): return 'BEGIN:VCALENDAR\r\nVERSION:2.0\r\n' + ''.join(f'BEGIN:VEVENT\r\n{e}\r\nEND:VEVENT\r\n' for e in events) + 'END:VCALENDAR\r\n'
def occ(*events, lo=LO, hi=HI): return feeds.ics_occurrences(cal(*events), lo, hi)

class IcsParsingTests(unittest.TestCase):
    def test_time_zones(self):
        items, _ = occ('UID:1\r\nSUMMARY:Utc\r\nDTSTART:20261219T040000Z',                      # 8:00 PM Dec 18 in LA
                       'UID:2\r\nSUMMARY:Tzid\r\nDTSTART;TZID=America/Los_Angeles:20261218T193000',
                       'UID:3\r\nSUMMARY:Floating\r\nDTSTART:20261218T210000',
                       'UID:4\r\nSUMMARY:NewYork\r\nDTSTART;TZID=America/New_York:20261218T230000')  # 8 PM LA
        got = {i['title']: (i['date'], i['at']) for i in items}
        self.assertEqual(got['Utc'], (date(2026, 12, 18), (20, 0)))
        self.assertEqual(got['Tzid'], (date(2026, 12, 18), (19, 30)))
        self.assertEqual(got['Floating'], (date(2026, 12, 18), (21, 0)))
        self.assertEqual(got['NewYork'], (date(2026, 12, 18), (20, 0)))
    def test_window_cancelled_folded_escaped_alarm(self):
        items, st = occ('UID:a\r\nSUMMARY:Folded\r\n  title\\, with comma\r\nDESCRIPTION:Line one\\nLine two\r\nDTSTART:20261220T200000\r\nBEGIN:VALARM\r\nDESCRIPTION:ALARM TEXT\r\nEND:VALARM',
                        'UID:b\r\nSUMMARY:Cancelled\r\nSTATUS:CANCELLED\r\nDTSTART:20261220T200000',
                        'UID:c\r\nSUMMARY:Past\r\nDTSTART:20261201T200000',
                        'UID:d\r\nSUMMARY:Far\r\nDTSTART:20270301T200000',
                        'UID:e\r\nSUMMARY:\r\nDTSTART:20261220T200000')
        self.assertEqual([i['title'] for i in items], ['Folded  title, with comma'.replace('  ', ' ')])
        self.assertEqual(items[0]['description'], 'Line one Line two'); self.assertEqual((st['cancelled'], st['bad']), (1, 1))
    def test_all_day_multi_day_exclusive_end(self):
        items, _ = occ('UID:f\r\nSUMMARY:Fest\r\nDTSTART;VALUE=DATE:20261218\r\nDTEND;VALUE=DATE:20261221')
        self.assertEqual([i['date'].day for i in items], [18, 19, 20]); self.assertTrue(all(i['at'] is None for i in items))
    def test_weekly_byday_interval_and_exdate(self):
        base = 'UID:w\r\nSUMMARY:Trivia\r\nDTSTART;TZID=America/Los_Angeles:20260101T190000\r\n'
        items, _ = occ(base + 'RRULE:FREQ=WEEKLY;BYDAY=TH,SA')
        self.assertEqual([i['date'].isoformat() for i in items][:4], ['2026-12-19', '2026-12-24', '2026-12-26', '2026-12-31'])
        items, _ = occ(base + 'RRULE:FREQ=WEEKLY;INTERVAL=2;BYDAY=TH\r\nEXDATE;TZID=America/Los_Angeles:20261231T190000')
        # Jan 1 2026 is a Thursday; every 2nd Thursday -> Dec 17 (before window), Dec 31 (excluded), Jan 14
        self.assertEqual([i['date'].isoformat() for i in items], ['2027-01-14'])
    def test_monthly_nth_weekday_and_last(self):
        items, _ = occ('UID:m\r\nSUMMARY:First Fri\r\nDTSTART:20260102T200000\r\nRRULE:FREQ=MONTHLY;BYDAY=1FR')
        self.assertEqual([i['date'].isoformat() for i in items], ['2027-01-01'])
        items, _ = occ('UID:l\r\nSUMMARY:Last Sat\r\nDTSTART:20260131T200000\r\nRRULE:FREQ=MONTHLY;BYDAY=-1SA')
        self.assertEqual([i['date'].isoformat() for i in items], ['2026-12-26'])
        items, _ = occ('UID:d\r\nSUMMARY:The 20th\r\nDTSTART:20260120T200000\r\nRRULE:FREQ=MONTHLY;BYMONTHDAY=20')
        self.assertEqual([i['date'].isoformat() for i in items], ['2026-12-20'])
    def test_count_until_daily(self):
        items, _ = occ('UID:c\r\nSUMMARY:Run\r\nDTSTART:20261216T200000\r\nRRULE:FREQ=DAILY;COUNT=5')      # Dec 16..20
        self.assertEqual([i['date'].day for i in items], [18, 19, 20])
        items, _ = occ('UID:u\r\nSUMMARY:Until\r\nDTSTART:20261216T200000\r\nRRULE:FREQ=DAILY;UNTIL=20261219T000000Z')  # until = Dec 18 8pm LA
        self.assertEqual([i['date'].day for i in items], [18])
    def test_override_moves_and_cancelled_override_removes(self):
        series = 'UID:s\r\nSUMMARY:Weekly\r\nDTSTART:20261218T200000\r\nRRULE:FREQ=WEEKLY'
        moved = 'UID:s\r\nSUMMARY:Weekly (moved)\r\nRECURRENCE-ID:20261225T200000\r\nDTSTART:20261226T180000'
        gone = 'UID:s\r\nSUMMARY:Weekly\r\nRECURRENCE-ID:20270101T200000\r\nSTATUS:CANCELLED\r\nDTSTART:20270101T200000'
        items, _ = occ(series, moved, gone)
        self.assertEqual([(i['date'].isoformat(), i['title']) for i in items],
                         [('2026-12-18', 'Weekly'), ('2026-12-26', 'Weekly (moved)'), ('2027-01-08', 'Weekly'), ('2027-01-15', 'Weekly')])
    def test_unsupported_rule_is_reported_not_guessed(self):
        items, st = occ('UID:x\r\nSUMMARY:Odd\r\nDTSTART:20261220T200000\r\nRRULE:FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1')
        self.assertEqual(st['unsupported'], 1); self.assertEqual(len(items), 1)   # only its own first date, nothing invented

class IcsAdapterTests(unittest.TestCase):
    SRC = {'id': 'venue.com', 'name': 'The Venue', 'url': 'https://venue.com/events'}
    def run_ics(self, body, **cfg):
        c = {'url': 'https://venue.com/cal.ics', 'category': 'Comedy, improv & magic', **cfg}
        return feeds.run_ics(self.SRC, c, ctx(FakeHttp({'https://venue.com/cal.ics': body})))
    def test_events_built_and_checked(self):
        r = self.run_ics(cal('UID:1\r\nSUMMARY:Stand-up Night\r\nDTSTART:20261219T040000Z\r\nURL:https://venue.com/e/1\r\nLOCATION:123 Main St, Los Angeles'))
        self.assertTrue(r.events, r.detail)
        e = r.events[0]
        self.assertEqual((e['title'], e['date'], e['time'], e['venue'], e['category'], e['url']),
                         ('Stand-up Night', '2026-12-18', '8:00 PM', 'The Venue', 'Comedy, improv & magic', 'https://venue.com/e/1'))
        self.assertEqual(e['address'], '123 Main St, Los Angeles'); self.assertEqual(r.status, 'checked')
    def test_venue_from_location_and_page_fallback_link(self):
        r = self.run_ics(cal('UID:1\r\nSUMMARY:Show\r\nDTSTART:20261220T200000\r\nLOCATION:The Echo, 1822 Sunset Blvd'), venue_from='event')
        self.assertTrue(r.events, r.detail); self.assertEqual(r.events[0]['venue'], 'The Echo'); self.assertEqual(r.events[0]['url'], 'https://venue.com/cal.ics')
    def test_unsupported_series_downgrades_to_partial(self):
        r = self.run_ics(cal('UID:x\r\nSUMMARY:Odd\r\nDTSTART:20261220T200000\r\nRRULE:FREQ=YEARLY'))
        self.assertEqual(r.status, 'partial'); self.assertIn('NOT expanded', r.detail)
    def test_empty_calendar_is_partial_and_html_is_an_error(self):
        self.assertEqual(self.run_ics(cal()).status, 'partial')
        with self.assertRaises(ValueError): self.run_ics('<html>not a calendar</html>')
    def test_invalid_category_fails_loudly(self):
        with self.assertRaises(ValueError): self.run_ics(cal('UID:1\r\nSUMMARY:S\r\nDTSTART:20261220T200000'), category='Nonsense')
    def test_default_category_is_markets(self):
        r = feeds.run_ics(self.SRC, {'url': 'https://venue.com/cal.ics'}, ctx(FakeHttp({'https://venue.com/cal.ics': cal('UID:1\r\nSUMMARY:S\r\nDTSTART:20261220T200000')})))
        self.assertTrue(r.events, r.detail); self.assertTrue(r.events[0]['category'].startswith('Markets'))

def tribe_page(events, total, nxt=None):
    return json.dumps({'events': events, 'total': total, 'next_rest_url': nxt})
def tribe_event(i, **kw):
    return {'id': i, 'title': f'Show &#038; Tell {i}', 'start_date': f'2026-12-2{i} 20:00:00', 'all_day': False, 'cost': '$15 - $25',
            'url': f'https://wp.example/e/{i}', 'venue': {'venue': 'Wp Hall', 'address': '5 Oak St', 'city': 'Pasadena', 'state': 'CA'},
            'description': '<p>Fun &amp; games</p>', **kw}

class TribeTests(unittest.TestCase):
    SRC = {'id': 'wp.example', 'name': 'WP Venue', 'url': 'https://wp.example/events/'}
    BASE = 'https://wp.example/wp-json/tribe/events/v1/events'
    def test_pagination_entities_price_and_venue(self):
        nxt = self.BASE + '?page=2'
        http = FakeHttp({self.BASE + '?start_date': tribe_page([tribe_event(1)], 2, nxt), self.BASE + '?page=2': tribe_page([tribe_event(2, venue=[])], 2)})
        r = feeds.run_tribe(self.SRC, {'url': self.SRC['url'], 'category': 'Concerts & live music', 'venue': 'Fallback Venue'}, ctx(http))
        self.assertEqual(len(r.events), 2, r.detail); self.assertEqual(r.status, 'checked', r.detail)
        a, b = sorted(r.events, key=lambda e: e['date'])
        self.assertEqual((a['title'], a['venue'], a['price'], a['time'], a['description']), ('Show & Tell 1', 'Wp Hall', 15.0, '8:00 PM', 'Fun & games'))
        self.assertEqual(b['venue'], 'Fallback Venue')   # venue came back as [] -> config fallback
        self.assertIn('5 Oak St, Pasadena, CA', a['address'])
    def test_second_page_failure_is_partial_not_fatal(self):
        http = FakeHttp({self.BASE + '?start_date': tribe_page([tribe_event(1)], 3, self.BASE + '?page=2'), self.BASE + '?page=2': RuntimeError('boom')})
        r = feeds.run_tribe(self.SRC, {'url': self.SRC['url']}, ctx(http))
        self.assertEqual(len(r.events), 1, r.detail); self.assertEqual(r.status, 'partial')
    def test_cancelled_skipped_and_next_url_on_other_host_ignored(self):
        http = FakeHttp({self.BASE + '?start_date': tribe_page([tribe_event(1, status='canceled'), tribe_event(2)], 2, 'https://evil.example/x')})
        r = feeds.run_tribe(self.SRC, {'url': self.SRC['url']}, ctx(http))
        self.assertEqual([e['title'] for e in r.events], ['Show & Tell 2'], r.detail); self.assertEqual(len(http.calls), 1)
    def test_first_page_failure_propagates_for_inaccessible_status(self):
        with self.assertRaises(RuntimeError): feeds.run_tribe(self.SRC, {'url': self.SRC['url']}, ctx(FakeHttp({self.BASE: RuntimeError('403')})))

class SquarespaceTests(unittest.TestCase):
    def test_items(self):
        ms = 1766116800000   # 2025-12-19T04:00:00Z? computed below instead
        from datetime import datetime, timezone
        ms = int(datetime(2026, 12, 19, 4, 0, tzinfo=timezone.utc).timestamp() * 1000)   # 8 PM Dec 18 LA
        body = json.dumps({'upcoming': [{'title': 'Poetry &amp; Jazz', 'startDate': ms, 'fullUrl': '/events/poetry', 'location': {'addressTitle': 'Cafe X', 'addressLine1': '9 Elm'}},
                                         {'title': 'No date'}]})
        r = feeds.run_squarespace({'id': 'sq', 'name': 'SQ'}, {'url': 'https://sq.example/events', 'category': 'Art, galleries, workshops & makerspaces'},
                                  ctx(FakeHttp({'https://sq.example/events?format=json': body})))
        self.assertTrue(r.events, r.detail)
        e = r.events[0]
        self.assertEqual((e['title'], e['date'], e['time'], e['venue'], e['url']), ('Poetry & Jazz', '2026-12-18', '8:00 PM', 'Cafe X', 'https://sq.example/events/poetry'))

class ConfigTests(unittest.TestCase):
    def test_categories_are_found_on_the_ctx_in_use(self):
        self.assertEqual(feeds._categories(ctx()), CATS)
    def test_shipped_feeds_json_is_valid(self):
        feeds.load_config()
    def test_bad_config_rejected(self):
        for bad in ({'a': {'adapter': 'nope', 'url': 'https://x'}}, {'a': {'adapter': 'ics', 'url': 'http://x'}}):
            with tempfile.TemporaryDirectory() as d:
                p = Path(d) / 'f.json'; p.write_text(json.dumps(bad))
                with self.assertRaises(ValueError): feeds.load_config(p)
    def test_helpers(self):
        self.assertEqual(feeds.price_of('free'), (0, 'free')); self.assertEqual(feeds.price_of('free w/rsvp / $15')[0], 15.0)
        self.assertEqual(feeds.price_of('')[0], None); self.assertEqual(feeds.clock(0, 5), '12:05 AM'); self.assertEqual(feeds.clock(12, 0), '12:00 PM')

if __name__ == '__main__':
    unittest.main()
