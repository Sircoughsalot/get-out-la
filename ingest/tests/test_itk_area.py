import sys, unittest
from datetime import date
from pathlib import Path
sys.path.append(str(Path(__file__).resolve().parents[1]))
from adapters import _ld_check
from lib import Ctx
import sources

CATS = ["Comedy, improv & magic", "Theater, musicals & independent performance", "Markets, festivals, food & social events"]
EV = {"@type": "Event", "name": "Free Donut New Material Tuesdays", "startDate": "2026-12-22T20:00:00-08:00",
      "location": {"@type": "Place", "name": "The Outside In Theatre"}}

class ItkTests(unittest.TestCase):
    def setUp(self):
        self.ctx = Ctx(None, date(2026, 12, 22), date(2027, 1, 20), date(2026, 12, 22), CATS)
        self.src = {"id": "itk.la", "name": "ITK", "url": "https://itk.la"}
    def test_configured_area_fills_only_a_missing_city(self):
        e, why = _ld_check(EV, self.src, "https://itk.la", self.ctx, sources.SPECIFIC["itk.la"])
        self.assertIsNotNone(e, why); self.assertEqual((e["venue"], e["area"]), ("The Outside In Theatre", "Los Angeles"))
        e2, why2 = _ld_check(EV, self.src, "https://itk.la", self.ctx, {})
        self.assertIsNone(e2); self.assertEqual(why2, "no city in location")
        ev3 = dict(EV, location={"@type": "Place", "name": "V", "address": {"addressLocality": "Pasadena", "addressRegion": "CA"}})
        e3, _ = _ld_check(ev3, self.src, "https://itk.la", self.ctx, sources.SPECIFIC["itk.la"])
        self.assertEqual(e3["area"], "Pasadena")
if __name__ == "__main__":
    unittest.main()
