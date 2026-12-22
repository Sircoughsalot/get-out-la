"""Synthetic fixtures based on observed public page shapes, no live HTTP."""
import sys,unittest,json
from pathlib import Path
from datetime import date,datetime,timedelta
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import theatre_sources as s
from lib import Ctx,Blocked,validate_event,TZ
from adapters import CAT,THEATER
class Fake:
    def __init__(self,pages):self.pages=pages;self.calls=[]
    def get(self,url):
        self.calls.append(url)
        if url not in self.pages:raise Blocked('fixture unavailable')
        return self.pages[url],url
def ctx(pages=None):return Ctx(Fake(pages or {}),date(2026,12,22),date(2027,1,20),date(2026,12,22),CAT)
def src(sid):return dict(id=sid,name=sid,url=s.SOURCES[sid]['urls'][0],group='Theater & dance')
class TheatreSources(unittest.TestCase):
    def test_registry(self):
        self.assertEqual(len(s.SOURCES),10)
        self.assertEqual(len([x for x in s.SOURCES.values() if x['access']=='permission-required']),3)
    def test_theatreinla_dated(self):
        html='<h1>Fixture Show at Example Theatre</h1><p>123 Main Street Hollywood</p><p>Tue, Dec 22: 7:30pm</p><p>Wed, Dec 23: 1:00pm &amp; 7:30pm</p><p>Sat, Jan 2: 1:00pm</p><p>Sun, Dec 27: 1pm Cancelled</p><p>Thru Feb 13 2027</p><a href="https://example.com/tickets">Buy Tickets</a>'
        rows=s.theatreinla(src('theatreinla.com'),ctx(),s.Page(html),'https://www.theatreinla.com/fixture/1/')
        self.assertEqual([(r['date'],r['time']) for r in rows],[('2026-12-22','7:30 PM'),('2026-12-23','1:00 PM'),('2026-12-23','7:30 PM'),('2027-01-02','1:00 PM')])
        self.assertTrue(all(validate_event(r,CAT) is None for r in rows))
        self.assertTrue(all(r['url']=='https://example.com/tickets' and r['price'] is None for r in rows))
    def test_bww_single_day_and_not_run_range(self):
        html='<h1>Fixture Ballet at Terrace Theater</h1><p>Dates: 1/2/2027</p><p>300 Example Blvd</p><p>Long Beach, CA 90802</p><p>Tickets: $66.70–$196.40</p><a href="https://example.com/tickets">Buy Tickets</a>'
        e=s.bww(src('broadwayworld.com'),ctx(),s.Page(html),'https://www.broadwayworld.com/los-angeles/regional/test')[0]
        self.assertEqual((e['date'],e['time'],e['price'],e['area']),('2027-01-02','Time not confirmed',66.70,'Long Beach'))
        self.assertEqual(s.bww(src('broadwayworld.com'),ctx(),s.Page(html.replace('1/2/2027','1/2/2027 – 1/8/2027')),'https://www.broadwayworld.com/'),[])
    def test_teentix_price_not_general(self):
        html='<h1>Fixture Ballet</h1><h3>Venue</h3><p>Electric Lodge</p><p>1416 Electric Avenue, Venice, Los Angeles</p><h3>Upcoming Dates</h3><p>Sat, Dec 26, 2026 3:30pm</p><p>Sat, Jan 2, 2027 7:00pm</p><p>Tickets $5 for teens</p>'
        rows=s.teentix(src('la.teentix.org'),ctx(),s.Page(html),'https://www.teentix.org/la/calendar/event/fixture/')
        self.assertEqual(len(rows),2);self.assertTrue(all(r['price'] is None for r in rows))
    def test_noho_explicit_recurrence(self):
        html='<h1>Fixture Play Review</h1><h2>Where:</h2><p>Example Theatre</p><p>123 Main St, North Hollywood, CA</p><h2>When:</h2><p>December 4, 2026 – January 10, 2027</p><p>Fridays and Saturdays at 8pm, Sundays at 2pm</p>'
        rows=s.noho(src('nohoartsdistrict.com'),ctx(),s.Page(html),'https://nohoartsdistrict.com/fixture-review/')
        self.assertEqual(len(rows),9)
        self.assertEqual(rows[-1]['date'],'2027-01-10')
        self.assertEqual(s.noho(src('nohoartsdistrict.com'),ctx(),s.Page(html+'<p>Dark Christmas Day</p>'),'https://nohoartsdistrict.com/fixture-review/'),[])
    def test_stageraw_weekly_bound(self):
        html='<h3>STAGE LISTINGS FOR SOUTHERN CALIFORNIA, Dec 17 – Dec 23, 2026</h3><p>FIXTURE PLAY A sample description. Example Theatre, 123 Main St, Hollywood. Tue.-Wed., 7 pm; thru Jan. 10.</p>'
        rows=s.stageraw(src('stageraw.com'),ctx(),s.Page(html),'https://stageraw.com/stage-listings/')
        self.assertEqual([(e['date'],e['time']) for e in rows],[('2026-12-22','7:00 PM'),('2026-12-23','7:00 PM')])
    def test_city_dca_explicit_date(self):
        h='<h1>Fixture Dance</h1><p>Dance Performing Arts</p><h2>Date</h2><p>December 26</p><h2>Time</h2><p>3:30 pm – 5:00 pm</p><h2>Location</h2><h3>Example Theatre</h3><p>123 Main St</p><p>Los Angeles, CA 90012</p>'
        rows=s.dca(src('culture.lacity.gov'),ctx(),s.Page(h),'https://culture.lacity.gov/event/fixture')
        self.assertEqual([(e['date'],e['time']) for e in rows],[('2026-12-26','3:30 PM')])
        self.assertEqual(s.dca(src('culture.lacity.gov'),ctx(),s.Page(h.replace('December 26','December 26 – January 5')),'https://culture.lacity.gov/event/fixture'),[])
    def test_directory_names_without_websites(self):
        page=s.Page('<ul><li>Fixture Theatre</li><li>123 Main St, Hollywood 90028</li></ul>')
        rows=s.candidates(page,'https://curatingla.com/cla/theater/','curatingla.com')
        self.assertEqual(rows[0]['label'],'Fixture Theatre')
        self.assertEqual(rows[0]['status'],'official-website-lookup-required')
    def test_permission_and_season_no_requests(self):
        for sid in ('stageraw.com','nohoartsdistrict.com','la.teentix.org','hollywoodfringe.org'):
            c=ctx();r=s.run(src(sid),c)
            self.assertEqual(r.status,'not-checked');self.assertEqual(c.http.calls,[])
    def test_link_scope_and_candidate(self):
        base='https://theatre-map.com/venues'
        page=s.Page('<a href="/venue/anw">Venue</a><a href="/venue/anw?ref=foo">Same</a><a href="https://outside.example/show/x">Outside</a><a href="https://official.example/">Official Website</a>')
        self.assertEqual(list(s.links(page,base,'theatre-map.com')),['https://theatre-map.com/venue/anw'])
        self.assertEqual(s.candidates(page,base,'theatre-map.com')[0]['url'],'https://official.example/')
    def test_run_bounded_and_discovery(self):
        base='https://theatre-map.com/venues';venue='https://theatre-map.com/venue/fixture'
        c=ctx({base:'<a href="/venue/fixture">Fixture</a>',venue:'<a href="https://fixture.example">Website</a>'})
        r=s.run(src('theatre-map.com'),c)
        self.assertEqual(r.status,'partial');self.assertEqual(r.events,[])
        self.assertEqual(r.venue_candidates[0]['url'],'https://fixture.example')
    def test_cross_source_merge(self):
        a=dict(title='Fixture',date='2026-12-22',time='7:30 PM',venue='Example',category=THEATER,price=None,source='official')
        b=dict(a,source='second',price=20,priceLabel='$20',address='123 Main Hollywood',url='https://example.com/',linkType='event')
        s.merge_event(a,b)
        self.assertEqual(a['price'],20);self.assertEqual(a['address'],b['address'])
        self.assertEqual(a['theaterVerification'][0]['source'],'second')
        s.merge_event(a,dict(b,price=50));self.assertEqual(a['price'],20)
        z=dict(b,price=None,time='2:00 PM');s.merge_event(z,b);self.assertIsNone(z['price'])
        z=dict(b,price=None,source='official');s.merge_event(z,dict(b,source='TeenTix'));self.assertIsNone(z['price'])
    def test_schedule(self):
        now=datetime(2026,12,22,10,tzinfo=TZ);prior={'theaterLastAttempt':(now-timedelta(hours=3)).isoformat()}
        self.assertTrue(s.due('broadwayworld.com',prior,now))
        self.assertFalse(s.due('theatre-map.com',prior,now))
        self.assertFalse(s.due('artsforla.org',prior,now))
    def test_candidates_filter_existing(self):
        rows=s.review_candidates([dict(url='https://www.fixture.example',label='Fixture')],[dict(url='https://fixture.example/calendar')])
        self.assertFalse(any('fixture.example' in r['url'] for r in rows))
        self.assertGreaterEqual(len(rows),15)
if __name__=='__main__':unittest.main()
