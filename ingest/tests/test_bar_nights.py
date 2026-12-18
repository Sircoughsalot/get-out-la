"""Representative public-page HTML fixtures, without any network access."""
import json, tempfile, unittest
from datetime import date, datetime
from pathlib import Path
from test_ingest import Fake, CTX
import bar_nights as bars
import run

def check(sid,html,end=date(2026,12,30)):
    src=next(x for x in bars.SOURCES if x["id"]==sid)
    return bars.run(src,CTX(Fake({src["url"]:html}),end))

TYCOON="""<h2>Thursday, December 17</h2>
<a href="/venues/one"><div>Where the Creatures Sleep</div><span>North Hollywood, CA</span> 7:00 PM</a>
<a href="/venues/lawless">Lawless Brewing Co.North Hollywood, CA 7:00 PM</a>
<a href="/venues/far">Out of area Cottleville, MO 7:00 PM</a>
<a href="/venues/no-time">Unscheduled Bar Burbank, CA</a>
<h2>Thursday, December 24</h2><a href="/venues/one">Where the Creatures Sleep North Hollywood, CA Canceled 7:00 PM</a>
<h2>Sunday, December 27</h2><a href="/venues/one">Where the Creatures Sleep North Hollywood, CA 7:00 PM Trivia Lite</a>"""

class BarNights(unittest.TestCase):
    def test_tycoon_dated(self):
        r=check("triviatycoon.com",TYCOON)
        self.assertEqual(len(r.events),3)
        self.assertEqual([x["date"] for x in r.events],["2026-12-17","2026-12-17","2026-12-27"])
        self.assertEqual(len(r.cancellations),1)
        self.assertEqual(r.events[1]["area"],"North Hollywood")
        self.assertTrue(all(e["barSchedule"]=="dated" and e["price"]==0 for e in r.events))
    def test_hiho(self):
        r=check("hihokaraoke.com",'''<h2>MONDAYS</h2><a>The Fable</a><p>8:30p-12:30a</p>
<h2>1st week: Blue Mondays</h2><p>2nd &amp; 4th week: Classic</p><p>3rd week: live band</p>
<a>Bigfoot Lodge</a><p>9pm–1am</p><h2>THURSDAYS</h2><a>The Fable</a><p>8pm–1:45am</p>
<a>The Gold Rail</a><p>(2nd and 4th Thursdays) 9pm–1am</p>''')
        self.assertEqual(len(r.events),5)
        self.assertTrue(all(x["date"]!="2026-12-24" for x in r.events))
        self.assertTrue(all(x["barSchedule"]=="recurring" and x["price"] is None for x in r.events))
        self.assertIn("Live-band karaoke",[x["title"] for x in r.events])
    def test_karalocal(self):
        r=check("karalocal.com",'''<h2>Karaoke tonight in Los Angeles</h2><h3><a>HMS Bounty</a></h3>
<p>3357 Wilshire Blvd</p><p>4:00 PM - 7:00 PM</p><a href="/show">Show details</a>
<h2>Friday karaoke in Los Angeles</h2><h3>Cafe Brass Monkey</h3><p>3440 Wilshire Blvd</p><p>5:00 PM - Close</p>''')
        self.assertEqual([(x["date"],x["time"]) for x in r.events],[("2026-12-17","4:00 PM"),("2026-12-18","5:00 PM")])
    def test_confirmed(self):
        r=check("findkaraokenight.com",'''<h2>Sample Tavern</h2><p>Bar with a public karaoke night</p><p>Karaoke: Wed 7:00 PM – 11:00 PM. Host named by our sources: Sam. Address: 1 Example St. Confirmed by host, checked 2026-10-19.</p>
<h2>Private Lounge</h2><p>Private rooms only</p><p>Karaoke: Wed 7:00 PM. Address: 2 Example St. Confirmed by host, checked 2026-10-19.</p>''')
        self.assertEqual(len(r.events),2)
        self.assertTrue(all(e["venue"]=="Sample Tavern" for e in r.events))
    def test_geeks(self):
        r=check("geekswhodrink-597626299",'<h2>Next Up</h2><p>Mon Dec 21</p><p>8:00 PM</p><h2>Past quizzes</h2><p>Mon Dec 14 8 PM</p>')
        self.assertEqual([(e["date"],e["time"]) for e in r.events],[("2026-12-21","8:00 PM")])
    def test_king(self):
        r=check("kingtrivia-relentless-brewing-and-spirits",'<h1>Relentless Brewing and Spirits</h1><p>PUB QUIZ—WEDNESDAYS @ 7PM</p><h2>QUIZ RECAP</h2>')
        self.assertEqual(len(r.events),2)
    def test_rhythm(self):
        r=check("rhythmbleu.com",'''<h1>What's On</h1><p>Karaoke every night we're open</p><h2>Next Up</h2>
<p>Sun Dec 20 Trivia Night w/ Matty D 8 PM – 10 PM</p><p>Tue Dec 22 Open Mic Comedy 7 PM</p>
<p>Sun Dec 27 Trivia Night w/ Matty D 8 PM</p><h3>Find Us</h3><h3>Hours</h3>
<p>Sun – Tue &amp; Thu · 7 PM – 12 AM</p><p>Fri &amp; Sat · 7 PM – 2 AM</p>''')
        self.assertEqual(len([e for e in r.events if e["barKind"]=="trivia"]),2)
        self.assertEqual(len([e for e in r.events if e["barKind"]=="karaoke"]),10)
    def test_missing_layout_not_checked(self):
        self.assertEqual(check("triviatycoon.com","<h1>Changed</h1>").status,"partial")
    def test_keys(self):
        a={"title":"Karaoke Night","venue":"The Fable", "date":"2026-12-17","time":"8:00 PM"}
        b={**a,"title":"Hi Ho Karaoke","venue":"The Fable - Eagle Rock","time":"8pm"}
        self.assertEqual(bars.bar_key(a),bars.bar_key(b))
    def test_builder_cancellations(self):
        with tempfile.TemporaryDirectory() as td:
            base=Path(td)/"base.json"
            row=check("triviatycoon.com",TYCOON).cancellations[0]
            base.write_text(json.dumps({"events":[row]}))
            src=next(x for x in bars.SOURCES if x["id"]=="triviatycoon.com")
            run.main(["--allow-scan","--only",src["id"],"--base",str(base),"--manual",td+"/none","--out",td],
                     http=Fake({src["url"]:TYCOON}),now=datetime(2026,12,17,12,0,tzinfo=run.TZ))
            feed=json.loads((Path(td)/"events.json").read_text())
            self.assertEqual(len(feed["events"]),3)
            self.assertEqual(feed["barCancellations"][0]["date"],"2026-12-24")
