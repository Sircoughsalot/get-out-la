"""Offline regression tests: no production sources are called."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import happy_hour_deals as m
import refresh_happy_hours_v2 as v2
import refresh_happy_hours as h

class DealsTests(unittest.TestCase):
    def test_prices_scope_and_categories(self):
        text="Dinner\n$20 Burger\nHappy Hour\nMon-Fri 3 PM-6 PM\nFood Specials\nTacos $5\nDrink Specials\n$4 Draft Beer\n50% off wines\n$2 off cocktails\nDinner\n$19 Pizza"
        items=m.extract_deals(text)
        self.assertEqual([(x["kind"],m.cents(str(x.get("priceCents",0)/100))) for x in items],[("food",500),("beer",400),("wine",0),("cocktail",0)])
        self.assertEqual(items[2]["discountPercent"],50)
        self.assertEqual(items[3]["discountCents"],200)
    def test_price_order(self):
        items=m.extract_deals("Happy Hour\nDrink Specials\nDraft Beer\n$4\nRed Wine\n$6\nFood Specials\n$5\nSliders")
        self.assertEqual([(x["name"],x["priceCents"]) for x in items],[("Draft Beer",400),("Red Wine",600),("Sliders",500)])
    def test_no_guesses(self):
        for txt in ["Dinner\nBurger $5","Happy Hour\nDrinks from $4","Happy Hour\n$5-$8 beers","Happy Hour\nBeer\n120 CAL","Happy Hour\n$4 Beer\nMondays Only","Happy Hour\n$4 Beer\nLate Night Happy Hour\n$6 Beer","Happy Hour\n$4 Beer\n$6 Beer","Happy Hour discontinued\n$4 Beer","Happy Hour\n$4 Beer with purchase of entree"]:
            self.assertFalse(m.extract_deals(txt),txt)
    def test_north_italia_mixed_menu(self):
        rows=m.north_italia_menu("Lunch\nTacos\n22\nMonday - Friday 3 P.M. - 6 P.M. Served in the Bar\nEat\nZucca Chips\n10\nCraft Cocktails\nEspresso Martini\n12\nBeer\nAll Beers\n5.5\nBreakfast\nAvocado Toast\n18")
        self.assertEqual([(x["name"],x["priceCents"]) for x in rows],[("Zucca Chips",1000),("Espresso Martini",1200),("All Beers",550)])
    def test_tier_prices(self):
        rows=m.el_torito_tiers("Food and Drink Specials:\n$4\nStreet Tacos, Queso Dip, Signature Margarita\n$6\nDraft Beer, House Wine\n*Happy Hour is from 3-9pm")
        self.assertEqual(len(rows),5)
        self.assertEqual(rows[-1]["priceCents"],600)
    def test_branch_identity_and_network_failure(self):
        v={"id":"a","name":"Test Bar","area":"Pasadena","address":"123 Main St, Pasadena, CA 91101","url":"https://example.com/","menuUrl":"https://example.com/happy-hour"}
        home=v2.ExtendedHTML('<h1>Test Bar</h1><p>123 Main Street, Pasadena CA 91101</p><a href="/happy-hour">Happy Hour Menu</a>','https://example.com/')
        menu=v2.ExtendedHTML('<h1>Happy Hour</h1><h2>Drinks</h2><p>$5 Margarita</p>','https://example.com/happy-hour')
        class Web:
            def fetch(self,u):return home if u==v["url"] else menu
        self.assertTrue(m.enrich(v,Web(),False)[0])
        self.assertIsNone(m.enrich(v,Web(),True)[0],"generic shared menu cannot be assigned to a branch")
        class Failed:
            def fetch(self,u):raise h.PageError("HTTP 403")
        self.assertIsNone(m.enrich(v,Failed())[0])
    def test_ocr_agreement(self):
        class Web:
            def download(self,*a,**kw):return b"\x89PNG\r\n\x1a\n"+"sample".encode(),"https://example.com/menu.png","image/png"
        with patch.object(v2,"run_command",side_effect=["Happy Hour\n$4 Beer\n$6 Tacos","Happy Hour\n$4 Beer\n$8 Tacos"]):
            rows,_,_,method=m.read_media("https://example.com/menu.png",Web())
            self.assertEqual(rows,[{"name":"Beer","kind":"beer","priceCents":400}])
            self.assertIn("two-pass",method)
    def test_pdf_text(self):
        class Web:
            def download(self,*a,**kw):return b"%PDF sample","https://example.com/menu.pdf","application/pdf"
        with patch.object(v2,"run_command",return_value="Happy Hour\nFood Specials\n$5 tacos"):
            rows,_,_,method=m.read_media("https://example.com/menu.pdf",Web())
            self.assertEqual(rows[0]["priceCents"],500);self.assertEqual(method,"PDF text")
    def test_deal_dates_independent(self):
        a={"checked":"2026-12-20","specials":{"checked":"2026-12-18","status":"verified","items":[1]}}
        newer={"checked":"2026-12-19","specials":{"checked":"2026-12-20","status":"review","items":[]}}
        self.assertEqual(m.merge_specials(a,newer)["specials"]["status"],"review")
    def test_cdn_link(self):
        p=v2.ExtendedHTML('<h1>Happy Hour</h1><a href="https://cdn.example.com/x.pdf">Happy Hour food menu</a><a href="https://goldenbuzz.social/happy-hour.pdf">Happy Hour menu</a>','https://example.com/happy-hour')
        self.assertEqual(m.linked_media(p),["https://cdn.example.com/x.pdf"])

    def test_bare_prices_and_unpriced(self):
        rows=m.extract_menu_details("Happy Hour\nFood\nStreet Tacos 8\nSliders\n9\nDrinks\nMargarita 7\nMartini 9\nDinner Menu Starts Here\nFood\nPizza $20")
        self.assertEqual([(x["name"],x["priceCents"]) for x in rows],[("Street Tacos",800),("Sliders",900),("Margarita",700),("Martini",900)])
        rows=m.extract_menu_details("Happy Hour\nFood\nTacos\nSliders\nDrinks\nMargarita\nMartini\nDinner\nPizza\nFries")
        self.assertEqual(len(rows),4)
        self.assertTrue(all(x["priceUnavailable"] for x in rows))
        self.assertFalse(m.extract_menu_details("Happy Hour\nFood\nTacos 8\nMondays only"))
        self.assertFalse(m.extract_menu_details("Happy Hour\nFood\nTacos 8\nSliders 9\nMondays only"))
        self.assertFalse(m.extract_menu_details("Lunch\nFood\nTacos 8\nSliders 9"))
        self.assertFalse(m.extract_menu_details("Happy Hour\nFood\nTacos\n120 CAL\nFries\n220 CAL"))
    def test_generic_image_and_regular_menu_safety(self):
        p=v2.ExtendedHTML('<h1>Menus</h1><img src="https://cdn.example.com/unnamed-01.jpg" alt><img src="https://cdn.example.com/hero.png">','https://example.com/menu')
        self.assertEqual(m.linked_media(p),["https://cdn.example.com/unnamed-01.jpg"])
        p=v2.ExtendedHTML('<h1>Welcome</h1><img src="https://cdn.example.com/unnamed-01.jpg" alt>','https://example.com/')
        self.assertEqual(m.linked_media(p),[])
        self.assertFalse(m.extract_menu_details("Lunch\nFood\nTacos 8\nSliders 9"))
    def test_complementary_menus_and_conflicts(self):
        a=[m.item("Tacos","food",priceCents=500)]
        b=[m.item("Margarita","cocktail",priceCents=700)]
        self.assertEqual(m.combine_items([a,b]),a+b)
        self.assertEqual(m.combine_items([a,[m.item("Tacos","food",priceUnavailable=True)]]),a)
        self.assertIsNone(m.combine_items([a,[m.item("Tacos","food",priceCents=600)]]))
    def test_regional_menu_unpriced(self):
        text="Happy Hour Schedule\nEats\nStreet Tacos\n460 CAL\nCheddar Fries\n1160 CAL\nDrinks\nMai Tai"
        self.assertEqual(len(m.islands_menu(text)),3)
        self.assertTrue(all(x["priceUnavailable"] for x in m.islands_menu(text)))
        self.assertFalse(m.islands_menu("Lunch\nStreet Tacos"))
    def test_schedule_review_independent(self):
        v={"checked":"2026-12-17"}
        e={"source":"https://example.com/menu","menuAbsent":True}
        with patch.object(v2,"TODAY","2026-12-20"):
            v2.schedule_review(v,"no explicit recurring happy-hour schedule",e)
            v2.schedule_review(v,"no explicit recurring happy-hour schedule",e)
            self.assertEqual(v["scheduleMisses"]["count"],1)
            self.assertNotIn("activeEligible",v)
        with patch.object(v2,"TODAY","2026-12-21"):
            v2.schedule_review(v,"HTTP 403",{})
            self.assertNotIn("activeEligible",v)
            v2.schedule_review(v,"no explicit recurring happy-hour schedule",e)
            self.assertFalse(v["activeEligible"])
        chosen=v2.merge_schedule_review({"checked":"2026-12-21"},v)
        self.assertFalse(chosen["activeEligible"])
        chosen=v2.merge_schedule_review({"checked":"2026-12-22"},v)
        self.assertNotIn("scheduleReview",chosen)
        v2.schedule_review(v,"schedule reconfirmed",e)
        self.assertNotIn("scheduleReview",v)

if __name__=="__main__":unittest.main(verbosity=2)
