import sys, unittest
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import adapters, lib
from lib import Ctx

CATS = ["Electronic music, DJs & underground", "Concerts & live music", "Independent cinema & screenings",
        "Comedy, improv & magic", "Theater, musicals & independent performance", lib.ART_LEGACY,
        "Markets, festivals, food & social events", "Sports, outdoors & recreation", lib.ART_EXHIBIT, lib.WORKSHOP]
SRC = {"id": "gal.example", "name": "Gallery", "group": "Art & galleries", "url": "https://g.example"}


def ctx(start=date(2026, 12, 19), days=30):
    from datetime import timedelta
    return Ctx(None, start, start + timedelta(days=days - 1), start, CATS)


def ex(**kw):
    base = {"@type": "ExhibitionEvent", "name": "Light and Shadow", "startDate": "2026-10-01", "endDate": "2026-12-24",
            "location": {"name": "Gallery X", "address": {"streetAddress": "1 Main St", "addressLocality": "Los Angeles", "addressRegion": "CA"}}}
    base.update(kw); return base


class Exhibitions(unittest.TestCase):
    def test_one_listing_per_day_until_end(self):
        run, why = adapters._ld_run(ex(), SRC, "https://g.example", ctx())
        self.assertEqual(why, "")
        self.assertEqual([e["date"] for e in run][0], "2026-12-19")
        self.assertEqual(len(run), 6)                      # 19..24
        self.assertEqual(run[-1]["date"], "2026-12-24")
        self.assertTrue(all(e["category"] == lib.ART_EXHIBIT for e in run))
        self.assertEqual(len({e["id"] for e in run}), 6)
        self.assertEqual(run[0]["time"], "On view through Dec 24")

    def test_runs_past_window_are_capped_at_window_end(self):
        run, _ = adapters._ld_run(ex(endDate="2027-06-01"), SRC, "https://g.example", ctx())
        self.assertEqual(len(run), 30)

    def test_no_end_date_is_not_guessed(self):
        run, why = adapters._ld_run(ex(endDate=None), SRC, "https://g.example", ctx())
        self.assertEqual(run, []); self.assertTrue(why.startswith("run began before window"))
        run, why = adapters._ld_run({k: v for k, v in ex().items() if k != "endDate"}, SRC, "https://g.example", ctx())
        self.assertEqual(run, [])

    def test_theater_runs_stay_skipped(self):
        run, why = adapters._ld_run(ex(**{"@type": "TheaterEvent"}), SRC | {"group": "Theater & dance"}, "https://g.example", ctx())
        self.assertEqual(run, []); self.assertTrue(why.startswith("run began before window"))

    def test_needs_a_city_and_ended_runs_give_nothing(self):
        self.assertEqual(adapters._ld_run(ex(location={"name": "X"}), SRC, "https://g.example", ctx())[0], [])
        self.assertEqual(adapters._ld_run(ex(endDate="2026-12-01"), SRC, "https://g.example", ctx())[0], [])

    def test_jsonld_reader_uses_runs(self):
        html = '<script type="application/ld+json">%s</script>' % __import__("json").dumps(ex())
        class H:
            def get(self, url, **k): return html, url
        c = Ctx(H(), date(2026, 12, 19), date(2027, 1, 17), date(2026, 12, 19), CATS)
        r = adapters.jsonld(SRC, {"url": "https://g.example"}, c)
        self.assertEqual(len(r.events), 6)


class Reclassify(unittest.TestCase):
    def test_categories(self):
        R = lib.reclassify
        self.assertEqual(R(lib.ART_LEGACY, "Ceramics Workshop"), lib.WORKSHOP)
        self.assertEqual(R(lib.ART_LEGACY, "Opening reception"), lib.ART_EXHIBIT)
        self.assertEqual(R(lib.MARKET_CAT, "Holiday Pop-Up Market"), lib.WORKSHOP)
        self.assertEqual(R(lib.MARKET_CAT, "Farmers Market"), lib.MARKET_CAT)
        self.assertEqual(R("Concerts & live music", "Workshop Band"), "Concerts & live music")

    def test_theater_and_comedy_classes_go_to_workshops_but_shows_do_not(self):
        R, T, C = lib.reclassify, lib.THEATER_CAT, lib.COMEDY_CAT
        self.assertEqual(R(T, "Clown Level 1 Class"), lib.WORKSHOP)
        self.assertEqual(R(T, "Improv Intensive"), lib.WORKSHOP)
        self.assertEqual(R(C, "Stand-up Workshop"), lib.WORKSHOP)
        self.assertEqual(R(T, "Hamlet"), T)
        self.assertEqual(R(T, "A Christmas Carol: The Musical"), T)
        self.assertEqual(R(C, "Sketch Night"), C)
        self.assertEqual(R(T, "Class Act"), lib.WORKSHOP)   # known trade-off: a play literally titled 'Class' moves

    def test_clown_school_group_defaults_to_workshops(self):
        src = {"id": "theclownschool.com", "name": "The Clown School", "group": "Classes & workshops"}
        self.assertEqual(adapters._ld_category({"@type": "Event"}, src), lib.WORKSHOP)
        self.assertEqual(adapters._ld_category({"@type": "Event"}, SRC | {"group": "Theater & dance"}), adapters.THEATER)

    def test_make_event_applies_it_and_validates(self):
        e = lib.make_event({"id": "s", "name": "S"}, "Pop-up print show", date(2026, 12, 20), "", "V", "Los Angeles",
                           category=lib.MARKET_CAT)
        self.assertEqual(e["category"], lib.WORKSHOP); self.assertEqual(lib.validate_event(e, CATS), None)

if __name__ == "__main__":
    unittest.main()


class SharedCases(unittest.TestCase):
    def test_shared_classification_cases(self):
        import json
        cases = json.loads((Path(__file__).parent / "classify_cases.json").read_text())
        for title, frm, want in cases:
            self.assertEqual(lib.reclassify(frm, title), want, title)
