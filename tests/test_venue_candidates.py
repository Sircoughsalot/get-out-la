import json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import venue_candidates as vc
import duckdb

def make_parquet(path, cat_col):
    con = duckdb.connect()
    cat = "{'primary': 'music_venue'}" if cat_col == "categories" else "{'primary': 'music_venue', 'hierarchy': ['x']}"
    rows = [
        ("The Smell", ["https://thesmell.org/events"], "Los Angeles", "CA", -118.25, 34.04, cat, 0.95),
        ("Unmatched Bar", ["http://www.unmatchedbar.com/"], "Pasadena", "CA", -118.14, 34.15, cat, 0.9),
        ("Low Confidence Pub", ["https://lowconf.example.com"], "Pasadena", "CA", -118.14, 34.15, cat, 0.3),
        ("Facebook Only Club", ["https://www.facebook.com/club"], "Los Angeles", "CA", -118.2, 34.0, cat, 0.9),
        ("Smell Twin", ["https://other.example.com"], "Long Beach", "CA", -118.19, 33.77, cat, 0.9),
        ("Vegas Venue", ["https://vegas.example.com"], "Las Vegas", "NV", -115.1, 36.1, cat, 0.9),
        ("Cafe Seed", ["https://cafeseed.example.com"], "Santa Monica", "CA", -118.49, 34.01, "{'primary': 'cafe'}" if cat_col == "categories" else "{'primary': 'cafe', 'hierarchy': ['x']}", 0.9),
    ]
    vals = ",".join(f"('{n}', {ws!r}, [{{'freeform':'x','locality':'{c}','region':'{r}'}}], {{'xmin':{x},'xmax':{x},'ymin':{y},'ymax':{y}}}, {cat}, {conf})"
                    for n, ws, c, r, x, y, cat, conf in rows)
    col = "categories" if cat_col == "categories" else "taxonomy"
    con.execute(f"COPY (SELECT * FROM (VALUES {vals}) t(n, websites, addresses, bbox, {col}, confidence)) TO '{path}' (FORMAT parquet)")
    # names struct needs a 'primary' field
    con.execute(f"COPY (SELECT {{'primary': n}} AS names, websites, addresses, bbox, {col}, confidence FROM read_parquet('{path}')) TO '{path}.2' (FORMAT parquet)")
    Path(path + ".2").replace(path)

class Pure(unittest.TestCase):
    def test_usable_site(self):
        self.assertEqual(vc.usable_site("http://www.Example.com/events?x=1"), "https://example.com")
        for bad in ("https://www.facebook.com/x", "https://linktr.ee/x", "", None, "notaurl", "https://x.business.site/a"):
            self.assertEqual(vc.usable_site(bad), "")
    def test_category_filter_is_exact_not_word_fragments(self):
        for good in ("music_venue", "comedy_club", "cocktail_bar", "brewery", "Wine_Bar", "tiki_bar"):
            self.assertTrue(vc.is_thin_category(good), good)
        for bad in ("barber_shop", "public_service", "publisher", "bartending_service", "notary_public", "pub_crawl_tour", "cafe", "", None, "golf_club"):
            self.assertFalse(vc.is_thin_category(bad), bad)
    def test_match_requires_same_city_and_never_guesses(self):
        P = [{"name": "The Smell", "city": "Los Angeles", "site": "https://thesmell.org", "category": "", "confidence": 1,
              "name_n": vc.norm("The Smell"), "core_n": vc.core("The Smell"), "city_n": vc.norm("Los Angeles")}]
        p, how = vc.match({"name": "The Smell", "city": "Los Angeles"}, P); self.assertEqual(how, "exact name + city")
        self.assertIsNone(vc.match({"name": "The Smell", "city": "Pasadena"}, P)[0])
        self.assertIsNone(vc.match({"name": "Smell Gallery", "city": "Los Angeles"}, P)[0])
        p, how = vc.match({"name": "Smell, Inc.", "city": "Los Angeles"}, P); self.assertEqual(how, "close name + city")
        self.assertIsNone(vc.match({"name": "La", "city": "Los Angeles"}, P)[0])   # too short to trust

class WithParquet(unittest.TestCase):
    def run_schema(self, col):
        with tempfile.TemporaryDirectory() as d:
            pq = f"{d}/places.parquet"; make_parquet(pq, col)
            places = vc.load_places_duckdb(pq, vc.LA_BBOX)
            names = {p["name"] for p in places}
            self.assertEqual(names, {"The Smell", "Unmatched Bar", "Low Confidence Pub", "Smell Twin", "Cafe Seed"})  # no NV, no facebook-only
            seeds = [{"name": "The Smell", "city": "Los Angeles"}, {"name": "Nowhere Gallery", "city": "Azusa"}]
            rows, unmatched, fresh, extra = vc.build(seeds, places, roster_hosts={"unmatchedbar.com"})
            self.assertEqual([u["name"] for u in unmatched], ["Nowhere Gallery"])
            self.assertIn("https://thesmell.org", fresh)
            self.assertNotIn("https://unmatchedbar.com", fresh)            # already in the roster
            self.assertNotIn("https://lowconf.example.com", fresh)         # confidence under 0.7
            self.assertNotIn("https://cafeseed.example.com", fresh)        # not a thin category
            self.assertIn("https://other.example.com", fresh)              # music venue, found by category
            self.assertEqual(sum(1 for r in rows if r["origin"] == "seed"), 1)
    def test_old_schema_categories(self): self.run_schema("categories")
    def test_new_schema_taxonomy(self): self.run_schema("taxonomy")
    def test_cli_writes_files_and_contacts_no_venue_site(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d); make_parquet(str(d / "p.parquet"), "categories")
            (d / "seeds.json").write_text(json.dumps([{"name": "The Smell", "city": "Los Angeles"}]))
            (d / "dir.json").write_text(json.dumps({"sources": [], "attractions": []}))
            vc.main(["--seeds", str(d / "seeds.json"), "--directory", str(d / "dir.json"), "--places", str(d / "p.parquet"), "--out", str(d / "out")])
            self.assertTrue((d / "out" / "probe-urls.txt").read_text().startswith("https://"))
            self.assertIn("Overture Maps Foundation", (d / "out" / "report.md").read_text())
            self.assertIn("The Smell", (d / "out" / "venue-candidates.csv").read_text())
if __name__ == "__main__": unittest.main()
