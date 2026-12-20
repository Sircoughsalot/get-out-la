import json, sys, unittest
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlparse
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import foraging as f
from lib import Ctx, SPORT_CAT, WORKSHOP, validate_event, Blocked

class Fake:
    def __init__(self, payloads):
        self.payloads=payloads
        self.calls=[]
    def get(self,url,*args):
        self.calls.append(url)
        return self.payloads.pop(0),url

class ForagingTests(unittest.TestCase):
    def setUp(self):
        self.ctx=Ctx(None,date(2026,12,19),date(2027,1,17),date(2026,12,19),[SPORT_CAT,WORKSHOP])
    def item(self, sid="friendsofgriffithpark.org", **kw):
        return dict(title="Mushroom Meander",description="Discover fungi in Griffith Park.",start_date="2027-01-02 10:00:00",end_date="2027-01-02 12:00:00",url="https://"+sid+"/event/test/",cost="Free",status="publish",venue=[],**kw)
    def test_tribe_location_and_free(self):
        r=f.tribe_event(f.BY_ID["friendsofgriffithpark.org"],self.item(),self.ctx)
        self.assertEqual(r["price"],0)
        self.assertEqual(r["time"],"10:00 AM – 12:00 PM")
        self.assertEqual(r["area"],"Los Angeles")
        self.assertIn("approximate",r["note"])
        self.assertIsNone(validate_event(r,self.ctx.categories))
    def test_reject_nonlocal_cancelled_and_missing(self):
        src=f.BY_ID["friendsofgriffithpark.org"]
        for patch in [dict(venue={"venue":"Other","city":"San Diego","state":"CA"}),dict(title="Cancelled Mushroom Meander"),dict(title="Yoga"),dict(description="Discover fungi."),dict(start_date="2027-03-01 10:00:00"),dict(all_day=True)]:
            self.assertIsNone(f.tribe_event(src,{**self.item(),**patch},self.ctx))
    def test_school_discount(self):
        src=f.BY_ID["schoolofself-reliance.com"]
        obj={**self.item(src["id"]), "title":"Foraging for wild foods", "description":"Arroyo Seco. Location sent upon registration. $45 for seniors and students.", "cost":"&#36;45.00 – &#36;65.00"}
        r=f.tribe_event(src,obj,self.ctx)
        self.assertEqual(r["price"],45)
        self.assertIn("students or seniors",r["note"])
        self.assertIn("Arroyo Seco",r["venue"])
    def test_lams_program(self):
        src=f.BY_ID["lamushrooms.org"]
        obj={**self.item(src["id"]),"title":"December 2026 Meeting","description":"<p><strong>Mushroom Foraging in Southern California</strong></p>","venue":{"venue":"Sparr Heights Community Center","city":"Glendale","state":"CA","address":"1613 Glencoe Way"}}
        r=f.tribe_event(src,obj,self.ctx)
        self.assertIn("Mushroom Foraging",r["title"])
        self.assertEqual(r["category"],WORKSHOP)
    def test_paginated_api(self):
        self.ctx.http=Fake([json.dumps({"events":[self.item()],"total_pages":2}),json.dumps({"events":[{**self.item(),"title":"Foraging walk"}],"total_pages":2})])
        r=f.tribe(f.BY_ID["friendsofgriffithpark.org"],self.ctx)
        self.assertEqual(len(r.events),2)
        self.assertEqual(r.status,"checked")
        self.assertEqual(parse_qs(urlparse(self.ctx.http.calls[1]).query)["page"],["2"])
    def test_urban_dated_links_and_rollover(self):
        link="https://www.eventbrite.com/e/eco-friendly-foraging-plants-walk-wild-food-tasting-drinks-tickets-"
        html='<p>10 am - 2 pm (PDT)</p><p>Sylmar area</p><p>Eco-Friendly Foraging - Plants Walk / Wild Food Tasting &amp; Drinks</p>'
        html+=f'<a href="{link}123">Saturday January 9</a><a href="{link}124">Sunday January 9</a><a href="{link}125">Saturday January 30</a><a href="{link}126">Click to register</a>'
        self.ctx.http=Fake([html])
        r=f.urban(f.BY_ID["urbanoutdoorskills.com"],self.ctx)
        self.assertEqual([x["date"] for x in r.events],["2027-01-09"])
        self.assertIsNone(r.events[0]["price"])
        self.assertEqual(r.events[0]["url"],link+"123")
        self.assertEqual(r.status,"partial")
    def test_urban_missing_section(self):
        self.ctx.http=Fake(["<p>Calendar changed</p>"])
        self.assertEqual(f.urban(f.BY_ID["urbanoutdoorskills.com"],self.ctx).events,[])

if __name__=="__main__": unittest.main()
