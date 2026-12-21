"""V4 regression coverage; no live site requests."""
import json
import unittest
from unittest.mock import patch
import happy_hour_discovery_v4 as d
import refresh_happy_hours_v2 as v
import happy_hour_deals as deals

class Tests(unittest.TestCase):
    def test_directory_cards_keep_links_scoped(self):
        a=v.candidate("Cobalt Bar","123 Main St","Hollywood","90028",source="abc")
        b=v.candidate("Juniper Bar","456 Main St","Hollywood","90028",source="abc")
        r=v.Registry([a,b])
        p=v.ExtendedHTML('<article><h2>Cobalt Bar</h2><p>123 Main St, Hollywood, CA 90028</p><a href="https://cobaltbar.example">Visit website</a></article><article><h2>Juniper Bar</h2><p>456 Main St, Hollywood, CA 90028</p><a href="https://juniperbar.example">Visit website</a></article>',"https://hollywoodpartnership.com/go/test")
        _,count=d.directory_associate(r,p,v,"Hollywood")
        self.assertEqual(count,2)
        self.assertEqual(r.find(a)["websiteHints"],["https://cobaltbar.example/"])
        self.assertEqual(r.find(b)["websiteHints"],["https://juniperbar.example/"])
        self.assertFalse(r.find(a)["url"])
    def test_resolution_requires_branch(self):
        c=v.candidate("Cobalt Bar","123 Main St","Hollywood","90028",source="abc")
        c["websiteHints"]=["https://cobaltbar.example/"]
        good=v.ExtendedHTML("<h1>Cobalt Bar</h1><p>123 Main Street, Hollywood, CA 90028</p>","https://cobaltbar.example/")
        wrong=v.ExtendedHTML("<h1>Cobalt Bar</h1><p>123 Main Street, Pasadena, CA 91101</p>","https://cobaltbar.example/")
        class Web:
            def __init__(self,page):self.page=page
            def fetch(self,url):return self.page
        self.assertEqual(d.resolve_website(c,Web(good),{},v)[0],good.url)
        self.assertEqual(d.resolve_website(c,Web(wrong),{},v)[0],"")
        self.assertFalse(d.domain_hypotheses(v.candidate("Hospital cafeteria","123 Main St","Hollywood","90028"),v))
    def test_hydration_menu(self):
        obj={"props":{"menu":{"title":"Happy Hour","schedule":"Mon-Fri 3 PM-6 PM","items":[{"name":"Tacos","price":"$5"},{"name":"Margarita","price":"$7"}]}}}
        raw='<h1>Cobalt Bar</h1><p>123 Main Street, Hollywood CA 90028</p><script id="__NEXT_DATA__" type="application/json">'+json.dumps(obj)+'</script>'
        with patch.object(v.Web,"download",return_value=(raw.encode(),"https://cobaltbar.example/","text/html")):
            p=v.Web().fetch("https://cobaltbar.example/")
        self.assertTrue(getattr(p,"structured_menu",False))
        self.assertTrue(v.extract_schedule(p.text)[0])
        self.assertEqual(len(deals.extract_menu_details(p.text)),2)
        self.assertFalse(d.json_menu_fragments('<script type="application/json">{"title":"Dinner","items":[{"name":"Tacos","price":"$5"}]}</script>'))
    def test_multi_menu_data_not_merged(self):
        obj=[{"title":"Happy Hour","schedule":"Mon-Fri 3 PM-6 PM"},{"title":"Happy Hour","schedule":"Mon-Fri 4 PM-7 PM"}]
        raw='<p>Actual restaurant name and address with street and city here</p><script type="application/json">'+json.dumps(obj)+'</script>'
        with patch.object(v.Web,"download",return_value=(raw.encode(),"https://cobaltbar.example/","text/html")):
            p=v.Web().fetch("https://cobaltbar.example/")
        self.assertFalse(getattr(p,"structured_menu",False))
        self.assertFalse(v.extract_schedule(p.text)[0])
    def test_embedded_media(self):
        p=v.ExtendedHTML('<h1>Happy Hour Menu</h1><object data="https://cdn.example.com/happy-hour.pdf" type="application/pdf"/><img data-original="https://cdn.example.com/happy-hour.jpg" alt="Happy Hour Menu"><img src="https://cdn.example.com/hero.png"><a href="https://goldenbuzz.social/happy-hour.pdf">Menu</a>',"https://cobaltbar.example/menu")
        urls=d.menu_media(p,v)
        self.assertEqual(urls,["https://cdn.example.com/happy-hour.pdf","https://cdn.example.com/happy-hour.jpg"])
        self.assertIn(urls[0],v.menu_links(p))
        self.assertIn(urls[1],deals.linked_media(p))
    def test_focus_and_count(self):
        areas=["Hollywood","Koreatown","Pasadena","Santa Monica","Los Feliz","Hollywood"]
        rows=[{"id":str(i),"area":areas[i%6],"priority":1} for i in range(600)]
        result=d.prioritized(rows,{"Hollywood":1,"Koreatown":1,"Los Feliz":1,"Pasadena":18,"Santa Monica":13},{},500,v)
        self.assertEqual(len(result),500)
        self.assertEqual(len({x["id"] for x in result}),500)
        self.assertGreaterEqual(sum(x["area"] in {"Hollywood","Koreatown","Los Feliz"} for x in result[:50]),30)
        self.assertIn("Hollywood",[x["area"] for x in result[:5]])
    def test_workflow_inputs(self):
        from pathlib import Path
        wf=(v.HERE.parent/".github/workflows/happy-hours.yml").read_text()
        self.assertIn("--max-leads 500",wf)
        self.assertIn("--website-checks 180",wf)
        self.assertIn("tools/test_happy_hour_discovery_v4.py",wf)
        self.assertEqual(wf.count("default: 0"),2)
if __name__=="__main__":unittest.main(verbosity=2)
