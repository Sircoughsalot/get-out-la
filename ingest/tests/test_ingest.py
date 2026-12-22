import json, sys, tempfile, unittest
from datetime import date, datetime
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import run
from adapters import CAT, newbev, vista, largo, jsonld, ics
from lib import Blocked, Ctx, Result, infer_date, parse_time, validate_event

TODAY = date(2026, 12, 17)
CTX = lambda http, end=date(2026, 12, 20): Ctx(http, TODAY, end, TODAY, CAT)


class Fake:
    def __init__(self, pages): self.pages = pages
    def get(self, url, accept=""):
        if url in self.pages:
            v = self.pages[url]
            if isinstance(v, Exception): raise v
            return v, url
        raise Blocked("fixture: not available")


NB = """<html><body><h2>December 2026</h2>
<a href="https://thenewbev.com/program/december-17-cliff/">Thu, December 17 7:30 pm The Further Mis-Adventures of Cliff Booth More Info / Buy Tickets</a>
<a href="/program/december-19-muppets/">Sat, December 19 2:00 pm The Muppet Christmas Carol Sold Out Online / Some Tix At Door</a>
<a href="/program/december-25-duck/">Fri, December 25 2:00 pm / 3:40 pm Duck Soup / The Cocoanuts More Info / Buy Tickets</a>
<a href="/about/">About</a></body></html>"""

VISTA = """<body><h2>Now Playing</h2><p>December</p><p>17th</p><p>Thursday</p>
<a href="https://ticketing.uswest.veezi.com/purchase/4435?x=1">3:00 pm</a><a href="https://ticketing.uswest.veezi.com/purchase/4442?x=1">7:30 pm</a>
<p>18th</p><a href="https://ticketing.uswest.veezi.com/purchase/4443?x=1">3:00 pm</a>
<h3>THE FURTHER MIS-ADVENTURES OF CLIFF BOOTH</h3><p>2026 | 35mm</p>
<p>December</p><p>18th</p><a href="https://ticketing.uswest.veezi.com/purchase/4391?x=1">11:59 pm</a>
<h3>New Year's Evil</h3></body>"""

LARGO = """<body>
<a href="https://wl.seetickets.us/event/watkins/1"><img src="x"></a><p>$40.00</p>
<h2><a href="https://wl.seetickets.us/event/watkins/1">Watkins Family Hour Holiday Show</a></h2>
<p>Thu Dec 17</p><p>Will Call: 6:00 PM / Doors: 7:00 PM / Show: 8:00 PM</p><a href="https://wl.seetickets.us/event/watkins/1">Buy Tickets</a>
<a href="https://wl.seetickets.us/event/silverman/2"><img></a><p>$40.00</p>
<h2><a href="https://wl.seetickets.us/event/silverman/2">Sarah Silverman and Friends</a></h2>
<p>Mon Dec 21</p><p>Will Call: 6:00 PM / Doors: 7:00 PM / Show: 8:00 PM</p><a href="https://wl.seetickets.us/event/silverman/2">Buy Tickets</a>
<a href="https://wl.seetickets.us/event/later/3"><img></a>
<h2><a href="https://wl.seetickets.us/event/later/3">No Price Show</a></h2>
<p>Tue Jan 05</p><p>Show: 7:30 PM</p>
<h6><a href="https://wl.seetickets.us/event/later/3">Later Show - Tue Jan 05</a></h6></body>"""

LD = """<html><script type="application/ld+json">{"@type":"MusicEvent","name":"Gig","startDate":"2026-12-18T20:00:00-08:00",
"location":{"name":"The Venue","address":{"addressLocality":"Los Angeles","addressRegion":"CA","streetAddress":"1 Main St"}},
"offers":{"price":"25","priceCurrency":"USD","url":"https://t.example/1"}}</script>
<script type="application/ld+json">[{"@type":"MusicEvent","name":"Faraway","startDate":"2026-12-18T20:00:00-08:00",
"location":{"name":"X","address":{"addressLocality":"New York","addressRegion":"NY"}}},
{"@type":"Event","name":"Cancelled","eventStatus":"EventCancelled","startDate":"2026-12-18T20:00:00-08:00"}]</script></html>"""

ICS = "BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:Open Mic\\, weekly\nDTSTART;TZID=America/Los_Angeles:20261218T190000\nURL:https://x.example/e/1\nEND:VEVENT\nBEGIN:VEVENT\nSUMMARY:Out of range\nDTSTART:20270301T190000Z\nEND:VEVENT\nBEGIN:VEVENT\nSUMMARY:Recurs\nDTSTART:20261219T033000Z\nRRULE:FREQ=WEEKLY\nEND:VEVENT\nEND:VCALENDAR"
SRC = lambda i, **k: dict(id=i, name=i, url="https://" + i, group="Cinema", **k)


class Adapters(unittest.TestCase):
    def test_newbev(self):
        r = newbev(SRC("nb"), {"url": "https://nb/s", "venue": "New Bev", "area": "LA"}, CTX(Fake({"https://nb/s": NB}), date(2026, 12, 20)))
        self.assertEqual([e["date"] for e in r.events], ["2026-12-17", "2026-12-19"])
        self.assertEqual(r.events[0]["time"], "7:30 PM")
        self.assertIn("Sold out", r.events[1]["statusLabel"])
        self.assertEqual(r.status, "checked")  # listing runs to Dec 25, past the Dec 20 window end
    def test_newbev_partial_when_listing_ends_early(self):
        r = newbev(SRC("nb"), {"url": "https://nb/s", "venue": "V", "area": "LA"}, CTX(Fake({"https://nb/s": NB}), date(2027, 1, 31)))
        self.assertEqual(r.status, "partial")
    def test_newbev_checked_and_double(self):
        r = newbev(SRC("nb"), {"url": "https://nb/s", "venue": "V", "area": "LA"}, CTX(Fake({"https://nb/s": NB}), date(2026, 12, 25)))
        self.assertEqual(r.status, "checked")
        duck = [e for e in r.events if "Duck" in e["title"]][0]
        self.assertEqual(duck["time"], "2:00 PM"); self.assertIn("3:40 PM", duck["note"])
    def test_layout_change_is_not_a_clean_zero(self):
        r = newbev(SRC("nb"), {"url": "https://nb/s", "venue": "V", "area": "LA"}, CTX(Fake({"https://nb/s": "<html>new layout</html>"})))
        self.assertEqual((r.events, r.status), ([], "partial"))
    def test_vista(self):
        r = vista(SRC("v"), {"url": "https://v/", "venue": "Vista", "area": "Los Feliz", "address": "4473 Sunset"}, CTX(Fake({"https://v/": VISTA})))
        got = [(e["title"], e["date"], e["time"]) for e in r.events]
        self.assertIn(("THE FURTHER MIS-ADVENTURES OF CLIFF BOOTH", "2026-12-17", "3:00 PM"), got)
        self.assertIn(("New Year's Evil", "2026-12-18", "11:59 PM"), got)
        self.assertEqual(len(got), 4)
    def test_largo(self):
        r = largo(SRC("l"), {"url": "https://l/", "venue": "Largo", "area": "LA", "address": "366 N La Cienega"}, CTX(Fake({"https://l/": LARGO}), date(2026, 12, 31)))
        by = {e["title"]: e for e in r.events}
        self.assertEqual(by["Watkins Family Hour Holiday Show"]["price"], 40)
        self.assertEqual(by["Watkins Family Hour Holiday Show"]["time"], "8:00 PM")
        self.assertEqual(by["Sarah Silverman and Friends"]["category"], "Comedy, improv & magic")
        self.assertNotIn("No Price Show", by)  # Jan 5 outside window
        self.assertEqual(r.status, "checked")
    def test_largo_no_price_not_borrowed(self):
        r = largo(SRC("l"), {"url": "https://l/", "venue": "Largo", "area": "LA", "address": "a"}, CTX(Fake({"https://l/": LARGO}), date(2027, 1, 31)))
        self.assertIsNone([e for e in r.events if e["title"] == "No Price Show"][0]["price"])
    def test_jsonld_filters_scope_and_cancelled(self):
        r = jsonld(SRC("j"), {"url": "https://j/"}, CTX(Fake({"https://j/": LD})))
        self.assertEqual([e["title"] for e in r.events], ["Gig"])
        e = r.events[0]; self.assertEqual((e["price"], e["time"], e["linkType"]), (25, "8:00 PM", "event"))
        self.assertEqual(r.status, "partial")
    def test_jsonld_none_found_is_not_zero_proof(self):
        r = jsonld(SRC("j"), {"url": "https://j/"}, CTX(Fake({"https://j/": "<html></html>"})))
        self.assertIn("not evidence", r.detail)
    def test_ics(self):
        cfg = {"url": "https://c/x.ics", "venue": "Room", "area": "LA", "category": CAT[3]}
        r = ics(SRC("c"), cfg, CTX(Fake({"https://c/x.ics": ICS})))
        self.assertEqual([(e["title"], e["date"], e["time"]) for e in r.events],
                         [("Open Mic, weekly", "2026-12-18", "7:00 PM"), ("Recurs", "2026-12-18", "7:30 PM")])
        self.assertIn("1 recurring", r.detail)


class Helpers(unittest.TestCase):
    def test_time_date(self):
        self.assertEqual(parse_time("at 7 pm"), "7:00 PM"); self.assertEqual(parse_time("11:59pm"), "11:59 PM")
        self.assertEqual(infer_date(1, 5, TODAY), date(2027, 1, 5)); self.assertEqual(infer_date(12, 17, TODAY), TODAY)
    def test_validate(self):
        ok = dict(title="t", venue="v", date="2026-12-18", category=CAT[0], price=None, url="javascript:x")
        self.assertIsNone(validate_event(ok, CAT)); self.assertEqual(ok["url"], "")
        for bad in (dict(ok, category="Nope"), dict(ok, date="12/18/2026"), dict(ok, price=-1), dict(ok, title="")):
            self.assertIsNotNone(validate_event(bad, CAT))


class EndToEnd(unittest.TestCase):
    def test_full_run_with_fake_network(self):
        pages = {"https://thenewbev.com/schedule/": NB, "https://www.vistatheaterhollywood.com/": VISTA,
                 "https://largo-la.com/": LARGO}
        with tempfile.TemporaryDirectory() as td:
            code = run.main(["--allow-scan", "--days", "4", "--out", td, "--workers", "1"], http=Fake(pages),
                            now=datetime(2026, 12, 17, 12, 0, tzinfo=run.TZ))
            feed = json.loads((Path(td) / "events.json").read_text())
            ids = [a["id"] for a in feed["audit"]]
            self.assertEqual(code, 0)
            expected = {s["id"] for s in run.load(run.ROOT / "assets" / "directory.json")["sources"]} | {s["id"] for s in run.bar_nights.SOURCES} | {s["id"] for s in run.foraging.SOURCES}
            self.assertEqual(set(ids), expected); self.assertEqual(len(ids), len(expected))
            self.assertEqual(len(feed["venueAudit"]), len(run.load(run.ROOT / "assets" / "directory.json")["mandatory"]))
            st = {a["id"]: a["status"] for a in feed["audit"]}
            self.assertEqual(st["largo-la.com"], "checked")  # fixture listing reaches Jan 5, past window end
            self.assertEqual(st["eventsynoptic.com"], "partial")  # carried, skipped by ingest
            self.assertEqual(st["ra.co"], "inaccessible")  # fake network refuses everything else
            keys = [(e["title"], e["date"], e["time"], e["venue"].lower()) for e in feed["events"]]
            self.assertEqual(len(keys), len(set(keys)))
            self.assertTrue(all(e["date"] <= "2026-12-20" for e in feed["events"]))
            all_cats = run.load(run.ROOT / "assets" / "directory.json")["categories"]
            self.assertTrue(all(e["category"] in all_cats for e in feed["events"]))
            self.assertIn("categories", json.loads((Path(td) / "ingest-report.json").read_text()))
            # live (Vista adapter) and manual duplicates collapse to one Dec 17 7:30 PM Cliff Booth at Vista
            vista_730 = [e for e in feed["events"] if e["venue"] == "Vista Theatre" and e["date"] == "2026-12-17" and e["time"] == "7:30 PM"]
            self.assertEqual(len(vista_730), 1)

if __name__ == "__main__":
    unittest.main()
