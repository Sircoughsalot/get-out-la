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
# Separate heading, description and price in a menu card.
page=SimpleNamespace(url="https://example.com/menu",raw_html="""<main><h2>Lunch specials</h2><p>Monday-Friday 11 AM - 3 PM</p>
<div><h3>Chicken bowl</h3><p>Served with rice</p><span>$11.50</span></div>
<div><h3>Fish taco</h3><p>With purchase of drink</p><span>$2</span></div>
<div><h3>Burger</h3><span>$8-$12</span></div>
<h2>Regular menu</h2><div><h3>Bean burrito</h3><p>Beans and cheese</p><span>$7</span></div></main>""")
cards=ce.html_menu_rows(page,c,True)
assert len(cards)==2,cards
assert cards[0]["kind"]=="special" and cards[0]["windows"]==[{"days":[1,2,3,4,5],"start":"11:00","end":"15:00"}],cards
assert cards[1]["kind"]=="everyday",cards
# Structured menu sections do not leak specials to regular prices.
page=SimpleNamespace(raw_html='<script type="application/ld+json">{"@type":"Menu","hasMenuSection":[{"@type":"MenuSection","name":"Lunch specials","description":"Weekdays 11 AM - 3 PM","hasMenuItem":[{"@type":"MenuItem","name":"Chicken bowl","offers":{"price":"9.50","priceCurrency":"USD"}}]},{"@type":"MenuSection","name":"Dinner","hasMenuItem":[{"@type":"MenuItem","name":"Burrito","offers":{"price":"12","priceCurrency":"USD"}}]}]}</script>')
frags=ce.structured_fragments(page)
structured=[r for f in frags for r in extract(f)]
assert len(structured)==2 and structured[0]["kind"]=="special" and structured[1]["kind"]=="everyday",structured
page=SimpleNamespace(url="https://example.com/",links=[("https://example.com/menu","Menu"),("https://example.com/catering-menu","Catering"),("https://unrelated.example.com/lunch","Lunch"),("https://example.com/lunch-specials",None)])
assert ce.ranked_menu_links(page)==["https://example.com/lunch-specials","https://example.com/menu"]
# New URLs revive a recently attempted venue immediately; 80% website-ready mix.
assert ce.due_candidate(c,{c["id"]:{"attempted":str(ce.TODAY),"status":"website not confirmed","evidence":[]}})
assert not ce.due_candidate(c,{c["id"]:{"attempted":str(ce.TODAY),"status":"website not confirmed","evidence":ce.evidence(c)}})
candidates=[ce.hh.candidate("Fixture "+str(i),str(i+1)+" Main St","Los Angeles","90012","https://example.com/" if i<10 else "",area="Downtown LA") for i in range(20)]
selected=ce.choose_candidates(candidates,{}, {},10,{})
assert len(selected)==10 and sum(ce.website_ready(v,{}) for v in selected)==8
assert ce.candidate_from({"venue":"Outside CA","address":"5 Main St, Pasadena, TX 77501"}) is None
assert all(ce.candidate_from(r) for r in ce.SEED["deals"]+ce.SEED["everyday"] if r.get("seedBatch"))
assert len({ce.signature(x) for x in ce.SEED["deals"]+ce.SEED["everyday"]})==205
with tempfile.TemporaryDirectory() as d:
    path=Path(d)/"cheap-eats.json"
    subprocess.run([sys.executable,str(ce.HERE/"refresh_cheap_eats.py"),"--offline","--output",str(path)],check=True,stdout=subprocess.DEVNULL)
    feed=json.loads(path.read_text());assert len(feed["deals"])==133 and len(feed["everyday"])==72
    a=json.loads(path.with_name("cheap-eats-audit.json").read_text())
    assert a["candidateChecks"]==0 and a["searchRequests"]==0 and a["trackedLocations"]==76
print("Cheap Eats ingestion: schedule, unknown hours, price ambiguity, conditional offers, separate branches, structured menus and offline feed passed.")
