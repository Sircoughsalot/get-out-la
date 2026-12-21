import json, sys, tempfile, threading, unittest
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import listing_audit as A

LD_GOOD = json.dumps({"@context": "https://schema.org", "@type": "Museum", "name": "Sample History Museum",
    "address": {"@type": "PostalAddress", "streetAddress": "1 Main St", "addressLocality": "Pasadena", "addressRegion": "CA", "postalCode": "91101"},
    "openingHoursSpecification": [{"dayOfWeek": ["Monday", "Tuesday"], "opens": "09:00", "closes": "17:30"}], "telephone": "626-555-0100"})
LD_OTHER_STATE = json.dumps({"@type": "Museum", "name": "Far Away Museum", "address": {"streetAddress": "5 Elm", "addressLocality": "Reno", "addressRegion": "NV"}})
LD_WRONG_NAME = json.dumps({"@type": "Museum", "name": "Totally Different Place", "address": {"streetAddress": "9 Oak", "addressLocality": "Pasadena", "addressRegion": "CA"}})
PAGES = {
 "/good": "<html><script type='application/ld+json'>%s</script></html>" % LD_GOOD,
 "/closed": "<html>Thank you. We have permanently closed.</html>",
 "/nv": "<html><script type='application/ld+json'>%s</script></html>" % LD_OTHER_STATE,
 "/wrong": "<html><script type='application/ld+json'>%s</script></html>" % LD_WRONG_NAME,
 "/queue": "<html>You are in line. Waiting room</html>",
}
HITS = []

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        HITS.append(self.path)
        if self.path == "/robots.txt":
            self.send_response(200); self.end_headers(); self.wfile.write(b"User-agent: *\nDisallow: /private\n"); return
        if self.path == "/gone": self.send_response(404); self.end_headers(); return
        if self.path == "/forbidden": self.send_response(403); self.end_headers(); return
        if self.path in PAGES:
            self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers(); self.wfile.write(PAGES[self.path].encode()); return
        self.send_response(404); self.end_headers()

class AuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), H); cls.base = "http://127.0.0.1:%d" % cls.srv.server_port
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
    @classmethod
    def tearDownClass(cls): cls.srv.shutdown()

    def http(self):
        return A.Http(contact="test", sleep=lambda s: None, per_host=0, global_delay=0)

    def make_assets(self, attractions, events=None):
        d = Path(tempfile.mkdtemp()); (d / "directory.json").write_text(json.dumps({"attractions": attractions}))
        (d / "launch-data.js").write_text("window.LA_DIRECTORY=" + json.dumps({"attractions": attractions}, separators=(",", ":")) + ";\n")
        (d / "events.json").write_text(json.dumps({"events": events or []}))
        return d

    def test_scoring(self):
        self.assertEqual(A.score({"website": True, "address": True, "description": True}), 100)
        self.assertEqual(A.score({"website": False, "address": False, "description": True}), 20)
        f = A.attraction_fields({"url": "x", "address": "y", "description": "z", "museumInfo": {}, "group": "g"})
        self.assertIn("description", f); self.assertNotIn("hours", f)  # empty museumInfo and non-food group: hours not expected
        f = A.attraction_fields({"group": "Restaurants, cafés & food", "description": "d"})
        self.assertFalse(f["hours"])

    def test_extract_only_matching_california_place(self):
        got = A.extract_from_html(PAGES["/good"], "Sample History Museum")
        self.assertEqual(got["address"], "1 Main St, Pasadena, CA 91101")
        self.assertEqual(got["hours"], "Mon/Tue 9:00 AM–5:30 PM")
        self.assertEqual(got["phone"], "626-555-0100")
        self.assertIsNone(A.extract_from_html(PAGES["/wrong"], "Sample History Museum"))
        nv = A.extract_from_html(PAGES["/nv"], "Far Away Museum")
        self.assertIsNone(nv)  # out-of-state address rejected, nothing else to offer
        self.assertIsNone(A.fmt_address("123 Free Text St, LA"))

    def test_full_audit_and_no_overwrite(self):
        b = self.base
        att = [
            {"id": "a1", "name": "Sample History Museum", "group": "Museums, art & unusual attractions", "url": b + "/good", "description": "d", "address": "", "museumInfo": {"hours": ""}},
            {"id": "a2", "name": "Closed Place", "group": "g", "url": b + "/closed", "description": "d", "address": "Existing Address"},
            {"id": "a3", "name": "Dead Place", "group": "g", "url": b + "/gone", "description": "d"},
            {"id": "a4", "name": "Blocked Place", "group": "g", "url": b + "/forbidden", "description": "d"},
            {"id": "a5", "name": "Robots Place", "group": "g", "url": b + "/private/x", "description": "d"},
            {"id": "a6", "name": "Queue Place", "group": "g", "url": b + "/queue", "description": "d"},
            {"id": "a7", "name": "Has Everything Museum", "group": "Museums, art & unusual attractions", "url": b + "/good", "description": "d", "address": "Kept St", "hours": "Kept hours", "phone": "keep"},
        ]
        assets = self.make_assets(att)
        HITS.clear()
        rep, state = A.audit(assets, self.http(), today=date(2026, 12, 20), state={})
        self.assertEqual([p["id"] for p in rep["proposals"]], ["a1"])
        self.assertEqual(rep["proposals"][0]["fill"]["address"], "1 Main St, Pasadena, CA 91101")
        self.assertEqual([x["id"] for x in rep["closure_flags"]], ["a2"])
        self.assertEqual([x["id"] for x in rep["link_problems"]], ["a3"])
        self.assertEqual([x["id"] for x in rep["blocked"]], sorted(x["id"] for x in rep["blocked"]))
        self.assertEqual({x["id"] for x in rep["blocked"]}, {"a4", "a6"})
        self.assertEqual([x["id"] for x in rep["robots"]], ["a5"])
        self.assertNotIn("/private/x", HITS)   # robots.txt honoured: never requested
        self.assertEqual(HITS.count("/forbidden"), 1)   # no retry after 403
        self.assertEqual(state["a1"]["verified"], "2026-12-20")
        self.assertNotIn("verified", state["a3"])
        self.assertEqual(len(rep["stale"]), 7 - 3)  # a1, a2 and a7 loaded fine; the rest stay stale
        # audit alone changed nothing
        self.assertEqual(json.loads((assets / "directory.json").read_text())["attractions"][0]["address"], "")
        md = A.markdown(rep); self.assertIn("Possible permanent closures", md)

    def test_apply_fills_blanks_only_and_mirrors(self):
        att = [{"id": "a1", "name": "N", "group": "g", "description": "d", "address": "", "museumInfo": {"hours": ""}},
               {"id": "a2", "name": "M", "group": "g", "description": "d", "address": "Keep Me"}]
        assets = self.make_assets(att)
        n = A.apply_proposals(assets, [{"id": "a1", "fill": {"address": "1 A St, LA, CA", "hours": "Mon 9:00 AM–5:00 PM", "phone": "1"}},
                                       {"id": "a2", "fill": {"address": "Overwrite!", "phone": "2"}}])
        d = json.loads((assets / "directory.json").read_text())["attractions"]
        self.assertEqual(d[0]["address"], "1 A St, LA, CA"); self.assertEqual(d[0]["museumInfo"]["hours"], "Mon 9:00 AM–5:00 PM")
        self.assertEqual(d[1]["address"], "Keep Me"); self.assertEqual(d[1]["phone"], "2")
        self.assertEqual(n, 4)
        s = (assets / "launch-data.js").read_text(); self.assertTrue(s.startswith("window.LA_DIRECTORY=")); self.assertIn("Keep Me", s)
        self.assertNotIn("Overwrite!", s)

    def test_batch_rotates_oldest_first_and_events(self):
        b = self.base
        att = [{"id": f"p{i}", "name": f"P{i}", "group": "g", "url": b + "/good", "description": "d"} for i in range(4)]
        ev = [{"id": "e1", "title": "T", "date": "2026-12-25", "price": None, "priceLabel": "Price unknown", "url": "", "address": "", "lastVerified": "2026-01-01"},
              {"id": "e2", "title": "Past", "date": "2026-01-02", "price": None}]
        assets = self.make_assets(att, ev)
        state = {"p0": {"checked": "2026-12-19"}, "p1": {"checked": "2026-12-01"}}
        rep, st = A.audit(assets, self.http(), today=date(2026, 12, 20), state=state, batch=2)
        self.assertEqual(sorted(rep["checked"]), ["p2", "p3"])      # never-checked go first
        self.assertEqual(rep["events"]["upcoming"], 1)
        self.assertEqual(len(rep["events"]["missing"]["price"]), 1)
        self.assertEqual(len(rep["events"]["stale"]), 1)

    def test_pacing(self):
        slept = []; t = [0.0]
        h = A.Http(contact="x", sleep=lambda s: (slept.append(s), t.__setitem__(0, t[0] + s)), clock=lambda: t[0], per_host=3.0, global_delay=0.5)
        h._wait("h"); h._wait("h")
        self.assertGreaterEqual(slept[-1], 3.0)

if __name__ == "__main__":
    unittest.main()
