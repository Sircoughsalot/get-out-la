import sys, unittest
from pathlib import Path
from datetime import datetime, timezone
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from health import retain, health
class HealthTests(unittest.TestCase):
    def test_retention(self):
        now=datetime(2026,12,18,tzinfo=timezone.utc)
        e=dict(title='Show',venue='Venue',date='2026-12-19',time='7 PM',ingestSource='x',lastVerified=now.isoformat())
        args=({'events':[e]},[],[{'id':'x','status':'inaccessible'}],[],now,'2026-12-18','2027-01-01')
        self.assertTrue(retain(*args)[0]['retained'])
        self.assertEqual(retain(args[0],[e],*args[2:]),[])
        self.assertEqual(retain(args[0],[],[{'id':'x','status':'checked'}],*args[3:]),[])
        e['lastVerified']='2026-12-01T00:00:00+00:00'
        self.assertEqual(retain(*args),[])
    def test_warning(self):
        r=health([{'id':'x','status':'partial','events':0}],{'sources':[{'id':'x','events':10}]},[])[0]
        self.assertEqual(r['previousEvents'],10)
        self.assertTrue(r['warning'])
