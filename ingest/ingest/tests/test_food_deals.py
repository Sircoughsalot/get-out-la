import sys, tempfile, unittest
from pathlib import Path
from datetime import date
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from food_deals import assess, load_entries, build, ROOT, page, norm, valid, read

TODAY=date(2026,12,18)
class TestFood(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.entries=load_entries(ROOT/"food")
    def test_registry(self):
        self.assertEqual(len(self.entries),30)
        self.assertEqual(len({e["listing"]["id"] for e in self.entries}),30)
        self.assertTrue(all(valid(e) for e in self.entries))
    def test_snapshot_and_expiration(self):
        with tempfile.TemporaryDirectory() as d:
            food=build(ROOT/"food",d,TODAY,snapshot=True)
            self.assertEqual((len(food["cheapEats"]),len(food["happyHours"])),(26,4))
            self.assertEqual(food["schemaVersion"],1)
            report=read(Path(d)/"food-ingest-report.json")
            self.assertTrue(all(x["status"]=="manual-only" for x in report["discoverySources"]))
            food=build(ROOT/"food",d,date(2026,12,19),snapshot=True)
            self.assertNotIn("food-krispy-burbank-sweater-2026",[v["id"] for v in food["cheapEats"]])
            food=build(ROOT/"food",d,date(2026,12,26),snapshot=True)
            self.assertFalse(food["cheapEats"])
            self.assertFalse(food["happyHours"])
    def test_evidence_fails_closed(self):
        e=next(e for e in self.entries if e["listing"]["id"]=="food-pab-burbank-taco-tuesday")
        u=e["checks"][0]["url"]
        # Text fragments shaped like the public source; not a live request.
        good=norm("Every Tuesday. $1.50 street tacos. Burbank Tuesdays 11am – 9pm.")
        status,v,_=assess(e,{u:("ok",good,"")},TODAY)
        self.assertEqual(status,"matched");self.assertEqual(v["checked"],"2026-12-18")
        self.assertEqual(assess(e,{u:("ok",good.replace("$1.50","$2.50"),"")},TODAY)[0],"review-needed")
        self.assertEqual(assess(e,{u:("unavailable",None,"robots blocked")},TODAY)[0],"manual-fallback")
        self.assertEqual(assess(e,{u:("unavailable",None,"robots blocked")},date(2026,12,26))[0],"stale")
    def test_visible_text_not_script(self):
        p=page("<script>fake $0 price</script><p>Real price $5</p><a href='/deals/x'>Deal</a>")
        self.assertNotIn("fake"," ".join(p.parts))
        self.assertEqual(p.links,["/deals/x"])
if __name__=="__main__":unittest.main()
