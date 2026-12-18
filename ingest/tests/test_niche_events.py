import sys, unittest, json, tempfile
from pathlib import Path
from datetime import date
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import niche_events as n
from lib import Ctx

class Fake:
    def __init__(self,docs):self.docs=docs
    def get(self,url,*args):return self.docs[url],url
class Tests(unittest.TestCase):
    def setUp(self):
        self.ctx=Ctx(None,date(2026,12,18),date(2027,1,16),date(2026,12,18),n.CAT)
        self.src=lambda kind:dict(id=kind,kind=kind,name=kind,url='https://example.com/')
    def test_span(self):
        self.assertEqual(n.span('6 – 9pm'),'6:00 PM – 9:00 PM')
        self.assertEqual(n.span('4:00 pm – 6:00 pm'),'4:00 PM – 6:00 PM')
    def test_date_rollover(self):
        self.assertEqual(n.dt('Jan. 6',self.ctx),date(2027,1,6))
    def test_gallery(self):
        h='<h2>12.18.26</h2><a href="/galleries/example/events/opening">New Art Opening</a><p>Friday</p><p>Dec. 18</p><p>6 – 9pm</p><p>Example Gallery</p><p>Opening</p><p>East</p>'
        es=n.gallery(self.src('gallery'),self.ctx,h,'https://example.com/')
        self.assertEqual(len(es),1);self.assertEqual(es[0]['price'],None);self.assertEqual(es[0]['venue'],'Example Gallery')
    def test_date_only_market(self):
        h='<h2>DECEMBER 2026</h2><p>19-20th</p><a href="https://example.com/market">EAGLE ROCK NIGHT MRKT</a><p>No Dec</p><a href="#">TORRANCE ANTIQUE FAIRE</a>'
        es=n.flea(self.src('flea'),self.ctx,h)
        self.assertEqual([e['date'] for e in es],['2026-12-19','2026-12-20'])
    def test_no_recurring_without_proof(self):
        s=self.src('market_schedule');s['schedule']=dict(proof=['every Saturday'],days=[5],venue='Market',area='LA',address='LA',time='9 AM')
        self.assertEqual(n.market_schedule(s,self.ctx,'<p>Closed</p>'),[])
        self.assertEqual(len(n.market_schedule(s,self.ctx,'<p>every Saturday</p>')),2)
    def test_la_astronomy_excludes_browser_sources(self):
        events=[dict(public=1,event_id=1,date='12-23-2026',event_type='community',state='CA',city='Monterey Park',address1='781 S Orange Ave',title='Garvey Observatory',start_time_display='7:30 PM',end_time_display='10:00 PM',member_site_url='https://example.com/e'),
                dict(public=1,event_id=2,date='12-23-2026',event_type='community',state='CA',city='Los Angeles',title='Star Party Silver Lake',start_time_display='8 PM')]
        class H:
            def get(self,*args):return json.dumps(dict(events=events,has_more=False)),'https://example.com'
        self.ctx.http=H();es=n.laas(self.src('laas'),self.ctx)
        self.assertEqual(len(es),1);self.assertEqual(es[0]['venue'],'Garvey Ranch Observatory')
    def test_advance_reject_contest(self):
        h='<h5>December 19th (Saturday)</h5><a href="/screening/test">Contest</a>'
        self.assertEqual(n.advance(self.src('advance'),self.ctx,h,'https://example.com/'),[])
    def test_advance_actual_rsvp(self):
        listing='<h5>December 19th (Saturday)</h5><a href="/screening/test#abc">RSVP</a>'
        inner='<h1>Film in Los Angeles</h1><h4>RSVP from Organizer</h4><p>December 19th (Saturday)</p><p>7:00 pm</p><a href="http://maps.google.com/?q=a">Cinema</a><p>- 123 Main, Los Angeles, CA</p><a href="/go/abc">RSVP Form</a>'
        self.ctx.http=Fake({'https://example.com/screening/test':inner})
        es=n.advance(self.src('advance'),self.ctx,listing,'https://example.com/')
        self.assertEqual(len(es),1);self.assertIsNone(es[0]['price'])
    def test_reject_cancelled(self):
        self.assertIsNone(n.emit(self.src('test'),self.ctx,'Cancelled event',date(2026,12,19),'7 PM','X','LA'))
    def test_site_key(self):
        a=dict(title='Wönzimer',date='2026-12-19',venue='X',time='7:00 PM')
        b=dict(a,title='Wo nzimer')
        self.assertEqual(n.site_key(a),n.site_key(b))
if __name__=='__main__':unittest.main()
