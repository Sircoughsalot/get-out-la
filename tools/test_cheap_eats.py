"""No-network tests for offer extraction, distinct branches, and feed safety."""
import json, tempfile, subprocess, sys
from pathlib import Path
import refresh_cheap_eats as ce
c=ce.hh.candidate("Fixture Restaurant","123 Main St","Los Angeles","90012","https://example.com/menu",area="Downtown LA")
assert c
def extract(t,menu=True):
    return ce.extract_text(t,c,"https://example.com/menu",menu_scope=menu)
rows=extract("Lunch specials\nMonday-Friday 11 AM - 3 PM\nChicken plate $12.95\nRegular menu\nBean burrito $5.50\nMargarita $4\nGift card $10\nExtra sauce $1\nPizza $10-$15\nBurger $9.99")
assert len(rows)==3,rows
special=next(x for x in rows if x["kind"]=="special")
assert special["price"]==12.95 and special["windows"]==[{"days":[1,2,3,4,5],"start":"11:00","end":"15:00"}],special
assert len([r for r in rows if r["kind"]=="everyday"])==2
assert extract("Taco Tuesday\nTaco $3")[0]["windows"]==[{"days":[2],"start":None,"end":None}]
assert not extract("Lunch specials\nBurger $8 with purchase of drink")
assert not extract("Lunch specials\nChicken sandwich $9.99 - $12.99")
assert not extract("Limited-time special\nBurger $5")
assert not extract("Permanently closed\nBurger $8")
assert not extract("Burger $8",False)
assert ce.signature(dict(rows[0],address="123 Main St, Los Angeles, CA"))!=ce.signature(dict(rows[0],address="123 Main St, Pasadena, CA"))
assert ce.category("Taco Tuesday","special")=="Taco Tuesday"
assert ce.category("bean burrito","everyday")=="Tacos & burritos"
from types import SimpleNamespace
p=SimpleNamespace(raw_html='<script type="application/ld+json">{"@type":"Menu","hasMenuItem":[{"@type":"MenuItem","name":"Chicken bowl","offers":{"price":"9.50","priceCurrency":"USD"}}]}</script>')
assert ce.structured_fragments(p)==["Chicken bowl $9.50"]
with tempfile.TemporaryDirectory() as d:
    path=Path(d)/"cheap-eats.json"
    subprocess.run([sys.executable,str(ce.HERE/"refresh_cheap_eats.py"),"--offline","--output",str(path)],check=True,stdout=subprocess.DEVNULL)
    feed=json.loads(path.read_text());assert len(feed["deals"])>=45 and len(feed["everyday"])>=23
    a=json.loads(path.with_name("cheap-eats-audit.json").read_text())
    assert a["candidateChecks"]==0 and a["searchRequests"]==0 and a["trackedLocations"]>=35
print("Cheap Eats ingestion: schedule, unknown hours, price ambiguity, conditional offers, separate branches, structured menus and offline feed passed.")
