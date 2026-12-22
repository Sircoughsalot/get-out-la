import json, sys, unittest
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import feeds
from lib import Ctx

CATS = ['Markets, festivals, food & social events', 'Concerts & live music']
LO, HI = date(2026, 12, 22), date(2027, 1, 20)
ROWS = {"total": 4, "events": [
    {"title": "Private Event", "start_date": "2026-12-23 10:00:00", "venue": {"venue": "Coliseum", "city": "Los Angeles", "state": "CA"}, "url": "https://x/e1"},
    {"title": "Coliseum NDA Event", "start_date": "2026-12-24 10:00:00", "venue": {"venue": "Coliseum"}, "url": "https://x/e2"},
    {"title": "Standard Family Day", "start_date": "2026-12-26 11:00:00", "venue": {"venue": "California Science Center", "city": "Los Angeles", "state": "CA"}, "url": "https://x/e3"},
    {"title": "King Day Celebration", "start_date": "2027-01-10 09:00:00", "venue": {"venue": "CAAM", "city": "Los Angeles", "state": "CA"}, "url": "https://x/e4"}]}

class Http:
    def get(self, url): return json.dumps(ROWS), url

class SkipTitles(unittest.TestCase):
    def run_cfg(self, extra):
        cfg = {"adapter": "tribe", "url": "https://expo.example/", "venue_from": "event", "area": "Los Angeles", **extra}
        return feeds.run_tribe({"id": "expo.example", "name": "Expo", "url": "https://expo.example/"}, cfg, Ctx(Http(), LO, HI, LO, CATS))
    def test_filter_is_off_unless_configured(self):
        self.assertEqual(len(self.run_cfg({}).events), 4)
    def test_listed_titles_are_never_published_and_are_reported(self):
        r = self.run_cfg({"skip_titles": ["private event", "nda event"]})
        self.assertEqual(sorted(e["title"] for e in r.events), ["King Day Celebration", "Standard Family Day"])
        self.assertIn("2 non-public entries filtered by config", r.detail)
    def test_fragment_must_be_deliberate_not_a_hidden_substring(self):
        # "nda" alone would wrongly drop "Standard Family Day"; the shipped config uses "nda event"
        shipped = json.loads((Path(__file__).resolve().parents[1] / "feeds.json").read_text(encoding="utf-8"))
        self.assertNotIn("nda", shipped["expositionpark.ca.gov"]["skip_titles"])
        r = self.run_cfg({"skip_titles": shipped["expositionpark.ca.gov"]["skip_titles"]})
        self.assertIn("Standard Family Day", [e["title"] for e in r.events])
if __name__ == "__main__": unittest.main()
