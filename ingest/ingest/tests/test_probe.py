import json, sys, unittest, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import probe

class Http:
    def __init__(self, pages): self.pages = pages
    def get(self, url):
        v = self.pages.get(url)
        if v is None: raise RuntimeError('404')
        if isinstance(v, Exception): raise v
        return v, url

ICS = 'BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:A\nDTSTART:20261220T200000\nEND:VEVENT\nBEGIN:VEVENT\nSUMMARY:B\nDTSTART:20261221T200000\nEND:VEVENT\nEND:VCALENDAR'
def page(body, scripts=0): return '<html><body>' + body + '<p>' + 'word ' * 400 + '</p>' + '<script>x</script>' * scripts + '</body></html>'

class FollowTests(unittest.TestCase):
    def test_follows_events_link_and_finds_feed(self):
        http = Http({'https://v.example/': page('<a href="/about">About</a><a href="/events/">Events</a><a href="https://other.example/events">x</a>'),
                     'https://v.example/events/': page('<a href="/x.ics">ics</a>'), 'https://v.example/x.ics': ICS})
        r = probe.probe('https://v.example/', http)
        self.assertEqual(r['recommend'][0]['adapter'], 'ics'); self.assertIn('found on https://v.example/events/', r['recommend'][0]['note'])
    def test_off_site_and_non_event_links_ignored_and_cap_respected(self):
        html = '<a href="https://other.example/events">e</a><a href="/about">About</a>' + ''.join(f'<a href="/events/{i}">Event {i}</a>' for i in range(5))
        self.assertEqual(len(probe.event_links(html, 'https://v.example/', 2)), 2)
        self.assertEqual(probe.event_links('<a href="https://other.example/events">e</a>', 'https://v.example/'), [])
    def test_path_match_outranks_label_match(self):
        links = probe.event_links('<a href="/home">Our Events</a><a href="/calendar">Go</a>', 'https://v.example/', 2)
        self.assertEqual(links, ['https://v.example/calendar', 'https://v.example/home'])
    def test_followed_pages_with_nothing_are_reported_and_errors_tolerated(self):
        http = Http({'https://v.example/': page('<a href="/events">Events</a><a href="/shows">Shows</a>'), 'https://v.example/events': page('nothing here')})
        r = probe.probe('https://v.example/', http)
        self.assertTrue(any('also looked at' in s and '/shows (could not be fetched)' in s for s in r['signals'])); self.assertEqual(r['recommend'], [])
    def test_follow_zero_disables(self):
        http = Http({'https://v.example/': page('<a href="/events">Events</a>')})
        r = probe.probe('https://v.example/', http, follow=0)
        self.assertEqual(r['signals'], ['no structured event data found in the page HTML'])
    def test_tribe_with_zero_upcoming_is_not_recommended(self):
        api = 'https://wp.example/wp-json/tribe/events/v1/events?per_page=1'
        r = probe.probe('https://wp.example/', Http({'https://wp.example/': page('<div class="tribe-events"></div>'), api: json.dumps({'events': [], 'total': 0})}))
        self.assertIsNone(r['recommend'][0]['adapter']); self.assertTrue(any('0 upcoming' in s for s in r['signals']))
    def test_empty_ics_is_not_recommended(self):
        r = probe.probe('https://a.example/', Http({'https://a.example/': page('<a href="/e.ics">c</a>'), 'https://a.example/e.ics': 'BEGIN:VCALENDAR\nEND:VCALENDAR'}))
        self.assertIsNone(r['recommend'][0]['adapter'])
    def test_report_written_after_each_source(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d); seen = []
            class Spy(Http):
                def get(self, url):
                    if (d / 'out.md').exists(): seen.append(url)
                    return super().get(url)
            http = Spy({'https://a.example/': page('x'), 'https://b.example/': page('y')})
            probe.main(['--allow-scan', '--pause', '0', '--follow', '0', '--out', str(d / 'out.md'), 'https://a.example/', 'https://b.example/'], http=http)
        self.assertEqual(seen, ['https://b.example/'])   # the file already existed when the second source was fetched

class ProbeTests(unittest.TestCase):
    def test_jsonld_graph_and_type_list(self):
        ld = json.dumps({'@graph': [{'@type': ['Thing', 'MusicEvent'], 'name': 'x'}, {'@type': 'Organization'}, {'@type': 'ComedyEvent'}]})
        r = probe.probe('https://a.example/', Http({'https://a.example/': page(f'<script type="application/ld+json">{ld}</script>')}))
        self.assertEqual(r['recommend'][0]['adapter'], 'jsonld'); self.assertIn('2 schema.org', r['signals'][0])
    def test_ics_link_confirmed(self):
        r = probe.probe('https://a.example/', Http({'https://a.example/': page('<a href="/cal/export.ics">Subscribe</a>'), 'https://a.example/cal/export.ics': ICS}))
        self.assertEqual(r['recommend'][0], {'adapter': 'ics', 'url': 'https://a.example/cal/export.ics', 'note': '2 events in the feed.'})
    def test_webcal_and_google_embed(self):
        r = probe.probe('https://a.example/', Http({'https://a.example/': page('<a href="webcal://a.example/x.ics">c</a><iframe src="https://calendar.google.com/calendar/embed?src=abc%40group.calendar.google.com&ctz=x"></iframe>'),
                                                    'https://a.example/x.ics': '<html>login</html>',
                                                    'https://calendar.google.com/calendar/ical/abc%40group.calendar.google.com/public/basic.ics': ICS}))
        self.assertEqual(r['recommend'][0]['adapter'], 'ics'); self.assertIn('calendar.google.com', r['recommend'][0]['url'])
        self.assertTrue(any('did not return an iCalendar' in s for s in r['signals']))
    def test_tribe_confirmed_and_unconfirmed(self):
        api = 'https://wp.example/wp-json/tribe/events/v1/events?per_page=1'
        ok = probe.probe('https://wp.example/events/', Http({'https://wp.example/events/': page('<div class="tribe-events-list"></div>'), api: json.dumps({'events': [], 'total': 12})}))
        self.assertEqual(ok['recommend'][0]['adapter'], 'tribe')
        bad = probe.probe('https://wp.example/events/', Http({'https://wp.example/events/': page('<div class="tribe-events-list"></div>')}))
        self.assertEqual(bad['recommend'], []); self.assertTrue(any('did not answer' in s for s in bad['signals']))
    def test_squarespace(self):
        r = probe.probe('https://sq.example/events', Http({'https://sq.example/events': page('<meta content="Squarespace">'), 'https://sq.example/events?format=json': json.dumps({'upcoming': [{'startDate': 1}]})}))
        self.assertEqual(r['recommend'][0]['adapter'], 'squarespace')
    def test_js_rendered_and_nothing(self):
        r = probe.probe('https://js.example/', Http({'https://js.example/': '<html>' + '<script src=a.js></script>' * 9 + '<div id=root></div></html>'}))
        self.assertTrue(any('JavaScript-rendered' in s for s in r['signals'])); self.assertIsNone(r['recommend'][0]['adapter'])
        r = probe.probe('https://plain.example/', Http({'https://plain.example/': page('hello')}))
        self.assertEqual(r['signals'], ['no structured event data found in the page HTML'])
    def test_fetch_error_reported_not_raised(self):
        r = probe.probe('https://x.example/', Http({'https://x.example/': RuntimeError('Blocked by robots')}))
        self.assertIn('Blocked by robots', r['error'])
    def test_ticketing_noted(self):
        r = probe.probe('https://a.example/', Http({'https://a.example/': page('<a href="https://dice.fm/event/1">t</a>')}))
        self.assertTrue(any('dice.fm' in s for s in r['signals']))
    def test_cli_report_selects_zero_event_sources_and_renders_snippet(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / 'rep.json').write_text(json.dumps({'sources': [{'id': 'zero.com', 'events': 0, 'status': 'partial'}, {'id': 'ok.com', 'events': 5, 'status': 'checked'}, {'id': 'unknown.com', 'events': 0}]}))
            (d / 'dir.json').write_text(json.dumps({'sources': [{'id': 'zero.com', 'name': 'Zero Club', 'url': 'https://zero.example/'}, {'id': 'ok.com', 'name': 'Ok', 'url': 'https://ok.example/'}]}))
            http = Http({'https://zero.example/': page('<a href="/a.ics">ics</a>'), 'https://zero.example/a.ics': ICS})
            self.assertEqual(probe.main(['--allow-scan', '--report', str(d / 'rep.json'), '--directory', str(d / 'dir.json'), '--out', str(d / 'out.md'), '--pause', '0'], http=http), 0)
            md = (d / 'out.md').read_text()
        self.assertIn('1 source(s) checked', md); self.assertIn('"zero.com": {"adapter": "ics"', md); self.assertNotIn('ok.com', md)
    def test_requires_allow_scan(self):
        with self.assertRaises(SystemExit): probe.main(['https://a.example/'])

if __name__ == '__main__':
    unittest.main()
