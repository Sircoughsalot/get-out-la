import unittest
from datetime import date
from lib import Ctx, validate_event
from adapters import EL
from nightlife import parse_19hz
class NightlifeTests(unittest.TestCase):
    def test_table(self):
        ctx=Ctx(None,date(2026,12,18),date(2027,1,16),date(2026,12,18),[EL])
        def row(area,price,day='Dec 18',iso='2026/12/18',title='Example'):
            return f'<tr><td>Fri: {day}<br>(9pm-2am)</td><td><a href="https://example.org/show">{title}</a> @ Venue ({area})</td><td>house</td><td>{price}</td><td>21+</td><td></td><td></td><td>{iso}</td></tr>'
        html='<table>'+row('DTLA/Los Angeles','$20')+row('San Diego','free')+row('Irvine','free w/rsvp / $15', 'Jan 2','2027/01/02')+row('Los Angeles','free','Feb 2','2027/02/02')+row('Los Angeles','free',title='Cancelled show')+'</table>'
        r=parse_19hz(html,{'id':'19hz.info','name':'19hz'},ctx,'https://19hz.info/')
        self.assertEqual(len(r.events),2); self.assertEqual(r.events[0]['time'],'9:00 PM'); self.assertEqual(r.events[1]['price'],15); self.assertEqual(r.events[1]['date'],'2027-01-02'); self.assertTrue(all(validate_event(e,[EL]) is None for e in r.events))

class NightlifeDiagnosticsTests(unittest.TestCase):
    def test_reports_why_rows_were_skipped(self):
        ctx=Ctx(None,date(2026,12,18),date(2027,1,16),date(2026,12,18),[EL])
        html=('<table><tr><td>Fri: Dec 18<br>(9pm-2am)</td><td>Show @ Venue (Atlantis)</td><td>x</td><td>$5</td><td>21+</td><td>2026/12/18</td></tr>'
              '<tr><td>Fri: Dec 18</td><td>No venue marker</td><td>x</td><td>$5</td><td>21+</td><td>2026/12/18</td></tr></table>')
        r=parse_19hz(html,{'id':'19hz.info','name':'19hz'},ctx,'https://19hz.info/')
        self.assertEqual(r.events,[])
        self.assertIn('area not in LA list',r.detail); self.assertIn('Atlantis (1)',r.detail); self.assertIn('Example rows not parsed',r.detail)

    def test_extra_column_before_title_is_tolerated(self):
        ctx=Ctx(None,date(2026,12,18),date(2027,1,16),date(2026,12,18),[EL])
        html='<table><tr><td>Fri: Dec 18<br>(9pm-2am)</td><td>Tag</td><td><a href="https://example.org/s">Night</a> @ Venue (Los Angeles)</td><td>house</td><td>$10</td><td>21+</td><td>2026/12/18</td></tr></table>'
        r=parse_19hz(html,{'id':'19hz.info','name':'19hz'},ctx,'https://19hz.info/')
        self.assertEqual(len(r.events),1); self.assertEqual(r.events[0]['title'],'Night'); self.assertEqual(r.events[0]['price'],10)

    def test_cells_without_closing_tags_are_kept(self):
        ctx=Ctx(None,date(2026,12,18),date(2027,1,16),date(2026,12,18),[EL])
        html='<table><tr><td>Fri: Dec 18<br>(9pm-2am)<td><a href="https://example.org/s">Night</a> @ Venue (Los Angeles)<td>house<td>$10<td>21+<td>x<td>2026/12/18</table>'
        r=parse_19hz(html,{'id':'19hz.info','name':'19hz'},ctx,'https://19hz.info/')
        self.assertEqual(len(r.events),1); self.assertEqual(r.events[0]['title'],'Night')

    def test_raw_html_of_unparsed_row_is_reported(self):
        ctx=Ctx(None,date(2026,12,18),date(2027,1,16),date(2026,12,18),[EL])
        html='<table>\n<tr><td>Fri: Dec 18</td><td>house</td><td>$5</td><td>21+</td><td>org</td><td>link</td><td>2026/12/18</td></tr>\n</table>'
        r=parse_19hz(html,{'id':'19hz.info','name':'19hz'},ctx,'https://19hz.info/')
        self.assertIn('RAW HTML of first such row: <tr><td>Fri: Dec 18</td><td>house</td>',r.detail)
