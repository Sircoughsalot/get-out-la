import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import expand_sources as x

D = {"categories":["Music"],"sources":[{"id":"old.org","name":"The Old Inc.","url":"https://www.old.org/events","group":"Original"}]}
REV = [{"name":"New Venue","url":"https://new.org/events","access":"approved","accessNote":"Reviewed terms and robots","localEvidence":"Los Angeles venue official calendar"}]
CTX = SimpleNamespace(start=date(2026,12,22),end=date(2027,2,20),categories=["Music"])
EVENT = {"title":"Concert","date":"2027-01-02","time":"7 PM","venue":"New Venue","category":"Music","url":"https://new.org/events/concert","linkType":"event"}

def result(events,status="partial"):
    return SimpleNamespace(events=events,status=status,detail="Fixture")

class SourceExpansionTests(unittest.TestCase):
    def test_inventory_name_and_host_matches(self):
        inv = x.inventory(D,[{"name":"Old"},{"name":"Alias","calendar":"https://old.org/other"},
                             {"name":"New","evidence":"directory"},{"name":"New Inc.","calendar":"https://new.org/events"}])
        self.assertEqual(inv["uniqueCandidateNames"],3)
        self.assertEqual(inv["possibleNewNames"],1)
        self.assertEqual(inv["knownCalendarCandidates"],1)
    def test_requires_review(self):
        with self.assertRaises(ValueError):
            x.reviewed_sources(D,[{"name":"New","url":"https://new.org/events"}])
    def test_no_duplicate_host(self):
        with self.assertRaises(ValueError):
            x.reviewed_sources(D,[dict(REV[0],url="https://www.old.org/calendar")])
    def test_no_duplicate_name(self):
        with self.assertRaises(ValueError):
            x.reviewed_sources(D,[dict(REV[0],name="Old")])
    def test_reject_bad_urls(self):
        for url in ("http://new.org","https://user@new.org","https://new.org:8080","https://127.0.0.1"):
            with self.assertRaises(ValueError):
                x.reviewed_sources(D,[dict(REV[0],url=url)])
    def test_probe_valid_and_promote(self):
        r=x.probe(D,REV,lambda *_:result([EVENT,EVENT]),CTX,lambda *_:None)
        self.assertEqual(r["results"][0]["validEventCount"],1)
        out=x.promote(D,REV,r)
        self.assertEqual(len(out["sources"]),2)
        self.assertEqual(len(D["sources"]),1)
    def test_zero_blocked_wrong_date_and_calendar_do_not_promote(self):
        for res in (result([]),result([EVENT],"inaccessible"),result([dict(EVENT,date="2025-01-01")]),
                    result([dict(EVENT,linkType="calendar")])):
            r=x.probe(D,REV,lambda *_:res,CTX,lambda *_:None)
            self.assertEqual(x.promote(D,REV,r),D)
    def test_changed_registry_refused(self):
        r=x.probe(D,REV,lambda *_:result([EVENT]),CTX,lambda *_:None)
        with self.assertRaises(ValueError):
            x.promote(dict(D,categories=["Different"]),REV,r)
    def test_csv_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"data.csv"
            p.write_text("Organization,City,Website\nNew,Pasadena,https://new.org\n")
            data=list(x.read_csv(p,"https://county.example/data","Organization","City","Website"))
            self.assertEqual(data[0]["website"],"https://new.org")

if __name__=="__main__":
    unittest.main()
