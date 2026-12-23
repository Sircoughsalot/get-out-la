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
# Keep the historical dataset floor as a truncation guard, not a fixed size.
# New offers must not require editing this test.
seed_rows = ce.SEED["deals"] + ce.SEED["everyday"]
assert len(seed_rows) >= 205, "Cheap Eats seed fell below its historical 205-offer baseline"
assert len({ce.signature(x) for x in seed_rows}) == len(seed_rows), "Duplicate seed offer signatures"
assert len({x["id"] for x in seed_rows}) == len(seed_rows), "Duplicate seed offer IDs"
assert all(x.get("kind") == "special" for x in ce.SEED["deals"])
assert all(x.get("kind") == "everyday" for x in ce.SEED["everyday"])

# The offline feed must preserve every eligible seed and approved offer.
# Account for deliberate removals, expiry and approved replacements.
approvals = json.loads((ce.HERE / "cheap_eats_approved.json").read_text())
expected = {ce.signature(x): x for x in seed_rows}
for row in approvals.get("listings", []):
    if (all(isinstance(row.get(k), str) and row[k] for k in
            ("id", "venue", "title", "address", "area", "checked", "sourceUrl"))
            and row["sourceUrl"].startswith(("https://", "http://"))
            and isinstance(row.get("windows"), list)
            and row.get("kind") in {"special", "everyday"}):
        expected[ce.signature(row)] = row
excluded = set(approvals.get("removeIds", []))
expected = {key: row for key, row in expected.items()
            if row["id"] not in excluded and row.get("status") != "removed"
            and (not row.get("validThrough") or row["validThrough"] >= str(ce.TODAY))}
with tempfile.TemporaryDirectory() as d:
    path=Path(d)/"cheap-eats.json"
    subprocess.run([sys.executable,str(ce.HERE/"refresh_cheap_eats.py"),"--offline","--output",str(path)],check=True,stdout=subprocess.DEVNULL)
    feed=json.loads(path.read_text())
    published = feed["deals"] + feed["everyday"]
    assert len({ce.signature(x) for x in published}) == len(published), "Duplicate published offers"
    assert len({x["id"] for x in published}) == len(published), "Duplicate published offer IDs"
    for section, kind in (("deals", "special"), ("everyday", "everyday")):
        actual_keys = {ce.signature(x): x["id"] for x in feed[section]}
        expected_keys = {key: row["id"] for key, row in expected.items() if row["kind"] == kind}
        assert actual_keys == expected_keys, f"Offline {section} differs from eligible seed/approved offers"
    a=json.loads(path.with_name("cheap-eats-audit.json").read_text())
    assert a["candidateChecks"] == 0 and a["searchRequests"] == 0
    assert a["specials"] == len(feed["deals"]) and a["everydayItems"] == len(feed["everyday"])
    assert a["trackedLocations"] == len({(row["venue"], row["address"]) for row in expected.values()})
    print(f"Offline feed verified: {len(feed['deals'])} specials, {len(feed['everyday'])} everyday offers, {a['trackedLocations']} locations.")
print("Cheap Eats ingestion: schedule, unknown hours, price ambiguity, conditional offers, separate branches, structured menus and offline feed passed.")
