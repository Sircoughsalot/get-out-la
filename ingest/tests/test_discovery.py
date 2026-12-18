import unittest
from test_ingest import Fake, CTX, SRC, LD
from discovery import discover

class DiscoveryTests(unittest.TestCase):
    def test_follows_calendar_and_detail(self):
        pages = {'https://j': '<a href="/events">Events</a><a href="https://other.example/events">Events</a>', 'https://j/events': '<a href="/events/gig">Gig</a>', 'https://j/events/gig': LD}
        r = discover(SRC('j'), {}, CTX(Fake(pages)))
        self.assertEqual([e['title'] for e in r.events], ['Gig'])
        self.assertIn('3 pages read', r.detail)
    def test_budget(self):
        r = discover(SRC('j'), {}, CTX(Fake({'https://j':'<a href="/events">Events</a>'})), budget=1)
        self.assertIn('1 pages read', r.detail)
    def test_partial_failure_preserves_events(self):
        r = discover(SRC('j'), {}, CTX(Fake({'https://j':LD+'<a href="/events">Events</a>'})))
        self.assertEqual(len(r.events), 1)
        self.assertIn('1 page failures', r.detail)
