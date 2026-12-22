import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import refresh_happy_hours_v2 as v
import happy_hour_discovery_v3 as d
h=v.h

def page(url,body):
    return v.ExtendedHTML(body,url)

class DiscoveryTests(unittest.TestCase):
    def test_chain_links(self):
        config={"name":"Wood Ranch","url":"https://www.woodranch.com/restaurants/","paths":["/restaurants/"]}
        root=page(config["url"],'<a href="/restaurants/burbank/">Burbank</a><a href="/restaurants/moorpark/">Moorpark</a><a href="https://evil.example/restaurants/venice/">Venice</a>')
        self.assertEqual(d.local_chain_links(root,config,v),["https://www.woodranch.com/restaurants/burbank/"])
    def test_structured_chain_branch(self):
        u="https://example.com/locations/venice"
        obj={"@type":"Restaurant","name":"Example Bar","address":{"streetAddress":"123 Pacific Ave","addressLocality":"Venice","addressRegion":"CA","postalCode":"90291"}}
        p=page(u,'<script type="application/ld+json">'+json.dumps(obj)+'</script><h1>Example Bar</h1><p>123 Pacific Ave, Venice CA 90291</p><h2>Happy Hour</h2><p>Mon-Fri 3 PM-6 PM</p>')
        cfg={"name":"Example Bar","url":"https://example.com/locations/","paths":["/locations/"]}
        r=v.Registry()
        self.assertEqual(d.attach_chain_page(r,p,cfg,v),1)
        c=next(iter(r.items.values()));self.assertEqual(c["brandName"],"Example Bar")
        self.assertEqual(c["url"],u)
        self.assertEqual(len(r.items),1)
        self.assertTrue(v.verification(c,type("Web",(),{"fetch":lambda _,u:p})())[0])
        multi=page(u,p.raw_html+'<p>Example Bar, 456 Main Street, Santa Monica CA 90401</p>')
        self.assertEqual(d.attach_chain_page(v.Registry(),multi,cfg,v),0)
    def test_barney_no_cross_branch(self):
        u="https://barneysbeanery.com/locations/"
        p=page(u,"<h1>Barney’s Beanery</h1><h2>Pasadena</h2><p>Happy Hour: Monday – Friday 4pm – 7pm</p><p>99 E Colorado Blvd, Pasadena, CA 91105</p><h2>Burbank</h2><p>250 N 1st St, Burbank, CA 91502</p>")
        a=v.candidate("Barney’s Beanery","99 E Colorado Blvd","Pasadena","91105",u)
        b=v.candidate("Barney’s Beanery","250 N 1st St","Burbank","91502",u)
        self.assertEqual(h.signature(d.chain_schedule(a,p,v)[0]),{(i,"16:00","19:00") for i in range(1,6)})
        self.assertFalse(d.chain_schedule(b,p,v)[0])
    def test_eureka_day_close(self):
        u="https://eurekarestaurantgroup.com/locations/hawthorne-tasting-kitchen"
        p=page(u,'<h1>Eureka! Hawthorne</h1><p>Monday 11:00am - 10:00pm</p><p>"Hoppy Hour"3:00pm - 6:00pm &amp; 9:00pm - close</p><p>Saturday 11:00am - 12:00am</p><p>"Hoppy Hour"3pm - 6pm, 9pm - Close</p><p>12101 South Crenshaw Boulevard Hawthorne, CA 90250</p>')
        c=v.candidate("Eureka!","12101 S Crenshaw Blvd","Hawthorne","90250",u)
        self.assertEqual(h.signature(d.chain_schedule(c,p,v)[0]),{(1,"15:00","18:00"),(1,"21:00","22:00"),(6,"15:00","18:00"),(6,"21:00","00:00")})
    def test_fogo_all_day(self):
        p=page("https://fogodechao.com/location/los-angeles/","<h2>All Day Happy Hour</h2><p>Join us for All Day Happy Hour Mon-Thurs at Bar Fogo.</p><h2>Dinner</h2><p>Mon - Thu 3:00 PM - 10:00 PM</p><p>Fri 3:00 PM - 10:30 PM</p><h2>Lunch</h2><p>MON - FRI 11:30 AM - 3:00 PM</p>")
        self.assertEqual(h.signature(d.chain_schedule({},p,v)[0]),{(i,"11:30","22:00") for i in range(1,5)})
    def test_retry_and_geography(self):
        self.assertEqual(d.retry_days("HTTP 503"),3)
        self.assertEqual(d.retry_days("robots disallows"),30)
        self.assertEqual(d.retry_days("no explicit recurring happy-hour schedule"),45)
        self.assertTrue(d.due_candidate({"id":"x","url":"https://example.com"},{"x":{"attempted":"today","status":"search returned no corroborated website"}},lambda _:0))
        a=v.candidate("Test Bar","123 Main St","Los Angeles","90042")
        self.assertEqual(d.geographic_area(a,v),"Highland Park")
        self.assertTrue(d.priority_area("Highland Park",v))
    def test_alias_and_config(self):
        self.assertTrue(v.extract_schedule("Hoppy Hour\nCocktails and bites\nMon-Fri 3pm-6pm")[0])
        self.assertTrue(v.extract_schedule("Hora Feliz\nMon-Fri 3pm-6pm")[0])
        self.assertFalse(v.extract_schedule("Sunset Hour\nPhoto sessions\nMon-Fri 3pm-6pm")[0])
        config=json.loads((v.HERE/"happy_hours_sources_v2.json").read_text())
        self.assertEqual(len(config["chains"]),14)
        self.assertGreaterEqual(len(config["directories"]),11)
        self.assertTrue(any(x["url"]=="https://www.santamonica.com/restaurants/happy-hour/" for x in config["directories"]))
        self.assertNotIn("google",json.dumps(config).lower())
    def test_seed(self):
        data=json.loads((v.HERE/"happy_hours_seed.json").read_text())
        self.assertGreaterEqual(len(data["venues"]),219)
        self.assertTrue(all(h.valid(x) for x in data["venues"]))
        self.assertEqual(len({x["id"] for x in data["venues"]}),len(data["venues"]))
if __name__=="__main__":unittest.main()
