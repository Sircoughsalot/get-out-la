"""Deterministic test of the new detail-link scanner, using the real adapter interface."""
import json, sys, unittest
from pathlib import Path
from datetime import date
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import performing_arts as pa
from lib import Result
from types import SimpleNamespace
class TestPerformingArts(unittest.TestCase):
    def test_links(self):
        base="https://example.org/events/"
        h='<a href="/events/romeo">Romeo</a><a href="/events/romeo?utm_source=x">Duplicate</a><a href="/events/hamlet">Hamlet</a><a href="https://elsewhere.org/events/test">Outside</a><a href="/events/list/">List</a><a href="/shows/poster.pdf">PDF</a><a href="/2026-2027-season/the-nutcracker">Nutcracker</a>'
        self.assertEqual(pa.find_links(h,base),["https://example.org/events/romeo","https://example.org/events/hamlet","https://example.org/2026-2027-season/the-nutcracker"])
    def test_bounded_performances(self):
        src=dict(id="example.org",url="https://example.org/events/",performingArts="dance")
        class Http:
            def get(self,u):return "".join(f'<a href="/events/show{i}">Show</a>' for i in range(12)),u
        calls=[]
        def adapter(src,cfg,ctx):
            calls.append(cfg["url"])
            if cfg["url"].endswith("show1"):raise RuntimeError("Unavailable")
            return Result([dict(title="Test Ballet",date="2026-12-22",time="8:00 PM",venue="Theatre"),dict(title="Test Ballet",date="2026-12-22",time="2:00 PM",venue="Theatre")],"partial","Fixture")
        with patch.dict(pa.ADAPTERS,{"jsonld":adapter}):
            r=pa.run(src,{},SimpleNamespace(http=Http()))
        self.assertEqual(len(calls),7);self.assertEqual(len(r.events),2);self.assertEqual(r.status,"partial")
        self.assertIn("1 failed",r.detail)
    def test_zero_not_complete(self):
        class Http:
            def get(self,u):return "<html></html>",u
        with patch.dict(pa.ADAPTERS,{"jsonld":lambda *a:Result([],"partial","No event metadata")}):
            r=pa.run(dict(url="https://example.org/"),{},SimpleNamespace(http=Http()))
        self.assertEqual(r.status,"partial");self.assertEqual(r.events,[])
        self.assertIn("zero is not evidence",r.detail)
if __name__=="__main__":unittest.main()
