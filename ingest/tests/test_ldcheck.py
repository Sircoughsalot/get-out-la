import json, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_ingest import Fake, CTX, SRC
from adapters import _ld_check, jsonld, tally_text
from discovery import discover
from collections import Counter


def ld(**kw):
    ev = {"@type": "Event", "name": "Show", "startDate": "2026-12-19T20:00:00-08:00",
          "location": {"@type": "Place", "name": "The Hall",
                       "address": {"@type": "PostalAddress", "addressLocality": "Los Angeles", "addressRegion": "CA"}}}
    ev.update(kw)
    return ev


def page(*events):
    return "<html><script type='application/ld+json'>" + json.dumps(list(events)) + "</script></html>"


class LdCheckTests(unittest.TestCase):
    def chk(self, ev):
        return _ld_check(ev, SRC("x"), "https://x", CTX(Fake({})))

    def test_plain_event_is_accepted(self):
        e, why = self.chk(ld())
        self.assertEqual(why, "")
        self.assertEqual((e["title"], e["area"], e["venue"]), ("Show", "Los Angeles", "The Hall"))

    def test_text_address_is_read_when_it_ends_in_city_state(self):
        e, _ = self.chk(ld(location={"name": "The Hall", "address": "123 Main St, Pasadena, CA 91101"}))
        self.assertEqual((e["area"], e["address"]), ("Pasadena", "123 Main St, Pasadena, CA, 91101"))

    def test_text_address_without_city_state_is_not_guessed(self):
        e, why = self.chk(ld(location={"name": "The Hall", "address": "Main Street"}))
        self.assertIsNone(e)
        self.assertEqual(why, "no city in location")

    def test_location_given_as_plain_name_only_is_rejected_not_invented(self):
        e, why = self.chk(ld(location="The Hall"))
        self.assertIsNone(e)
        self.assertEqual(why, "no city in location")

    def test_other_state_and_online_are_rejected(self):
        loc = {"name": "H", "address": {"addressLocality": "Los Angeles", "addressRegion": "NY"}}
        self.assertEqual(self.chk(ld(location=loc))[1], "outside LA area or not California")
        self.assertEqual(self.chk(ld(location={"@type": "VirtualLocation"}))[1], "online event")

    def test_run_that_began_before_window_is_named_not_invented(self):
        e, why = self.chk(ld(startDate="2026-11-01T20:00:00-08:00", endDate="2027-01-10"))
        self.assertIsNone(e)
        self.assertIn("run began before window", why)

    def test_past_and_far_future_are_just_outside_window(self):
        self.assertEqual(self.chk(ld(startDate="2026-10-01"))[1], "outside date window")
        self.assertEqual(self.chk(ld(startDate="2027-06-01"))[1], "outside date window")

    def test_configured_area_fills_only_a_missing_city(self):
        ev = ld(location={"name": "The Hall"})
        e, _ = _ld_check(ev, SRC("x"), "https://x", CTX(Fake({})), {"area": "Glendale"})
        self.assertEqual(e["area"], "Glendale")
        other = ld(location={"name": "The Hall", "address": {"addressLocality": "Boston", "addressRegion": "MA"}})
        self.assertIsNone(_ld_check(other, SRC("x"), "https://x", CTX(Fake({})), {"area": "Glendale"})[0])


class ReportTests(unittest.TestCase):
    def test_jsonld_reports_why_records_were_not_used(self):
        html = page(ld(), ld(name="Old", startDate="2026-01-01"), ld(name="NY", location={"name": "H", "address": {"addressLocality": "Albany", "addressRegion": "NY"}}))
        r = jsonld(SRC("x"), {"url": "https://x"}, CTX(Fake({"https://x": html})))
        self.assertEqual(len(r.events), 1)
        self.assertIn("3 event records", r.detail)
        self.assertIn("1 outside date window", r.detail)
        self.assertIn("1 outside LA area", r.detail)

    def test_discovery_reports_rejections_and_honours_budget_config(self):
        pages = {"https://x": page(ld(startDate="2026-01-01")) + '<a href="/events">Events</a>',
                 "https://x/events": page(ld())}
        r = discover(SRC("x"), {"budget": 3}, CTX(Fake(pages)))
        self.assertEqual(len(r.events), 1)
        self.assertIn("1 outside date window", r.detail)

    def test_tally_text(self):
        self.assertEqual(tally_text(Counter({"a": 3, "b": 1})), "3 a, 1 b")


if __name__ == "__main__":
    unittest.main()


class SampleTests(unittest.TestCase):
    def test_no_city_shows_example_location(self):
        html = page(ld(location={"name": "Somewhere", "address": {"streetAddress": "1 A St"}}))
        r = jsonld(SRC("x"), {"url": "https://x"}, CTX(Fake({"https://x": html})))
        self.assertIn("1 no city in location", r.detail)
        self.assertIn("Example location with no city", r.detail)
        self.assertIn("Somewhere", r.detail)

    def test_discovery_names_the_host_of_an_off_site_redirect(self):
        class Redir:
            def get(self, url, accept=""):
                return "<html></html>", "https://elsewhere.example/"
        class First(Fake):
            def get(self, url, accept=""):
                if url == "https://x": return '<a href="/events">Events</a>', url
                return "<html></html>", "https://elsewhere.example/events"
        r = discover(SRC("x"), {}, CTX(First({})))
        self.assertIn("off-site redirect to elsewhere.example", r.detail)
