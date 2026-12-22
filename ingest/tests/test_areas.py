import sys, unittest
from datetime import date
from pathlib import Path
sys.path.append(str(Path(__file__).resolve().parents[1]))
import adapters, sources
from lib import Ctx

CATS = ["Concerts & live music", "Markets, festivals, food & social events"]

def ev(city, region="CA"):
    return {"@type": "Event", "name": "Show", "startDate": "2026-12-26T20:00:00-08:00",
            "location": {"@type": "Place", "name": "Venue", "address": {"addressLocality": city, "addressRegion": region}}}

class AreaTests(unittest.TestCase):
    def check(self, city, region="CA"):
        ctx = Ctx(None, date(2026, 12, 22), date(2027, 1, 20), date(2026, 12, 22), CATS)
        return adapters._ld_check(ev(city, region), {"id": "x", "name": "X", "url": "https://x"}, "https://x", ctx)
    def test_la_county_places_are_accepted(self):
        for city in ("Lomita", "Highland Park", "Eagle Rock", "Sylmar", "Pico Rivera", "Lancaster", "Monrovia", "Wilmington"):
            e, why = self.check(city); self.assertIsNotNone(e, f"{city}: {why}")
    def test_far_away_or_non_california_still_rejected(self):
        for city, region in (("San Diego", "CA"), ("Las Vegas", "NV"), ("Highland Park", "IL"), ("Sacramento", "CA"), ("Lomita", "TX")):
            e, why = self.check(city, region); self.assertIsNone(e, city); self.assertEqual(why, "outside LA area or not California")
    def test_blocked_site_is_skipped_not_retried(self):
        self.assertIn("expositionpark.ca.gov", sources.SKIP)
        self.assertIn("403", sources.SKIP["expositionpark.ca.gov"])
if __name__ == "__main__": unittest.main()
