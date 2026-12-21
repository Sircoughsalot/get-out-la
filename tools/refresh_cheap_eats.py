#!/usr/bin/env python3
"""Independent recurring food-offer and regular-menu price ingester.
Lead discovery is not verification. No authenticated/private endpoints or social scraping.
The shared HTTP/OCR utilities are isolated copies; this never writes a happy-hours file.
"""
from __future__ import annotations
import argparse, concurrent.futures, datetime as dt, hashlib, json, os, re, sys, tempfile, time
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlsplit, urlencode
from zoneinfo import ZoneInfo
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE/"cheap_eats_lib"))
import refresh_happy_hours_v2 as hh
from lxml import html
h=hh.h
hh.SKIP_DOMAINS.update({"mealsteals.co","la.eater.com","eater.com","theinfatuation.com","downtownlongbeach.org"})
TODAY=dt.datetime.now(ZoneInfo("America/Los_Angeles")).date()
CONFIG=json.loads((HERE/"cheap_eats_sources.json").read_text())
SEED=json.loads((HERE/"cheap_eats_seed.json").read_text())
N=h.normalized
WEEK=list(range(7))
FOOD=re.compile(r"\b(?:tacos?|burritos?|burgers?|sandwich(?:es)?|wraps?|pizzas?|slices?|pasta|rice|bowls?|noodles?|ramen|pho|bento|sushi|dumplings?|pupusas?|falafel|k[ae]b[ao]bs?|kabab|curry|curries|chicken|beef|pork|fish|shrimp|wings?|sliders?|breakfast|omelet|pancakes?|waffles?|plates?|entrees?|meals?|buffet|quesadillas?|tortas?|banh mi|bánh mì|empanadas?|salad|soup|chivichanga|caramelo|hot dogs?|bagels?|sandwich|beans? & cheese|taquitos?|mulitas?|nachos|tamales?|enchiladas?|cheeseburgers?|cheesesteaks?|noodle|tempura|teriyaki|sashimi|onigiri|gyros?|pierogies|dumpling|loco moco|mac and cheese|spaghetti|lasagna|meatballs?|schnitzel|fries|pozole|menudo)\b",re.I)
PROMO=re.compile(r"\b(?:lunch specials?|breakfast specials?|daily specials?|weekly specials?|dinner specials?|taco tuesdays?|wing wednesdays?|burger mondays?|pizza specials?|early bird|late[- ]night specials?|kids eat free|student discount|prix fixe|buffet|food specials?|meal deals?|happy[- ]hour food|special offers?|limited[- ]time|half off|\d+\s*%\s*off)\b",re.I)
FOOD_CONTEXT=re.compile(r"\b(?:menu|food|lunch|dinner|breakfast|specials?|deals?|promotions?|buffet|daily|taco|happy.hour)\b",re.I)
BAD=re.compile(r"\b(?:gift cards?|catering|per person minimum|deposit|delivery fee|service fee|tax|gratuity|add[- ]?ons?|additional|extra|upgrade|substitut(?:e|ion)|sold out|out of stock|cocktails?|margaritas?|beer|wine|shots?|soda|coffee|tea|juice|smoothies?|drafts?|water|spirits?|pitchers?)\b",re.I)
CONDITIONAL=re.compile(r"\b(?:with purchase|minimum purchase|app only|app exclusive|members only|coupon|rewards|participating|while supplies last|select locations|excluding holidays|holiday|limited time|through \w+ \d|until \w+ \d|expires|seasonal|game day|after a win|when .* wins|dine.in only|pickup only|delivery only)\b",re.I)
CLOSED=re.compile(r"\b(?:permanently closed|no longer available|discontinued)\b",re.I)
PRICE=re.compile(r"\$\s*(\d{1,3}(?:\.\d{1,2})?)(?![\d.])")
DAY=re.compile(r"\b(mon(?:day)?s?|tue(?:sday|s)?s?|wed(?:nesday)?s?|thu(?:rsday|rs)?s?|fri(?:day)?s?|sat(?:urday)?s?|sun(?:day)?s?)\b",re.I)
CAT=[("Taco Tuesday",r"taco tuesday"),("Breakfast specials",r"breakfast"),("Buffets",r"buffet|all.you.can.eat"),("Pizza specials",r"pizza"),("Early bird",r"early bird"),("Late-night specials",r"late.night"),("Student discounts",r"student"),("Kids eat free",r"kids eat free"),("Limited-time promotions",r"limited.time|prix.fixe"),("Sports promotions",r"game day|sports"),("Lunch specials",r"lunch")]
def category(s,kind):
    if kind=="everyday":
        for label,pat in [("Tacos & burritos",r"taco|burrito|quesadilla|torta"),("Burgers & sandwiches",r"burger|sandwich|wrap|hot dog|banh mi"),("Pizza",r"pizza|slice"),("Breakfast & bakery",r"breakfast|bagel|omelet|pancake|waffle|empanada"),("Rice, noodles & plates",r"rice|noodle|bowl|plate|curry|pho|ramen|sushi|bento")]:
            if re.search(pat,s,re.I):return label
        return "Other affordable food"
    return next((name for name,p in CAT if re.search(p,s,re.I)),"Daily specials")
def signature(row):
    return (N(row.get("brandName") or row["venue"]),hh.street_key(row["address"])+"|"+N(hh.city_of(row)),N(row["title"]),row.get("kind","special"))
def read(path,default):
    try:return json.loads(path.read_text())
    except (ValueError,OSError):return default
def write(path,data):
    temp=path.with_name(path.name+".tmp");temp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n");temp.replace(path)
def candidate_from(row):
    a=row.get("address","").split(",")
    if len(a)<3 or not hh.d3.county_city(a[-2].strip()) or not re.fullmatch(r"\s*(?:CA|California)(?:\s+9\d{4})?\s*",a[-1],re.I):return None
    return hh.candidate(row.get("brandName") or row.get("venue") or row.get("name"),a[0].strip(),a[-2].strip(),a[-1],row.get("url") or row.get("sourceUrl") or "",source="existing-directory",area=row.get("area"),priority=9)
def new_row(c,title,price,kind,windows,url,method,description=""):
    label=f"${price:.2f}"
    row={"venue":c.get("brandName") or c["name"],"brandName":c.get("brandName") or c["name"],"address":c["address"],"area":c["area"],"kind":kind,"title":title,"price":price,"priceLabel":label,"description":description or ("Regular menu item; price before taxes and fees." if kind=="everyday" else "Published food special; confirm current terms."),"sourceUrl":url,"checked":str(TODAY),"verification":method,"category":category(title,kind),"windows":windows}
    row["id"]="ce-auto-"+hashlib.sha256("|".join(signature(row)).encode()).hexdigest()[:20]
    return row
def explicit_windows(text):
    # No schedule fabricated from regular opening hours or the word lunch.
    w=h.parse_windows(text)
    if w:return w
    days=[]
    for m in DAY.finditer(text):days.append(["sun","mon","tue","wed","thu","fri","sat"].index(m.group()[:3].lower()))
    if re.search(r"\bweekdays\b",text,re.I):days+=list(range(1,6))
    if re.search(r"\bweekends\b",text,re.I):days += [0,6]
    if re.search(r"\b(?:daily|every day)\b",text,re.I):days+=WEEK
    return [{"days":sorted(set(days)),"start":None,"end":None}] if days else []
def extract_text(text,c,url,method="official menu",menu_scope=False):
    """Price and food name must be adjacent with one unambiguous price.
    Only locally scoped special headings establish a promotion. Date-specific,
    conditional, alcohol, add-on and expired offers go to manual review.
    """
    if CLOSED.search(text[:1200]):return []
    lines=[re.sub(r"\s+"," ",x).strip(" •·\t") for x in text.splitlines() if x.strip()]
    result={};head="";schedule="";promo_age=100
    for i,line in enumerate(lines[:2500]):
        if len(line)>240:continue
        if PROMO.search(line) and not PRICE.search(line):
            head=line[:100];promo_age=0;schedule=line
            continue
        if re.fullmatch(r"(?:available\s+)?(?:mon\w*|tue\w*|wed\w*|thu\w*|fri\w*|sat\w*|sun\w*|daily|weekdays|weekends)(?:[\s,:;|–—-].*)?",line,re.I) and len(line)<95 and not PRICE.search(line) and not FOOD.search(line):
            if promo_age<12:schedule+=" "+line
            continue
        # End section at a clear regular menu heading rather than spill special scope.
        if re.fullmatch(r"(?:drinks?|desserts?|cocktails?|beer|wine|appetizers?|sides?|dinner menu|regular menu|entrees|catering|lunch and dinner|beverages)",line,re.I):
            promo_age=100;head="";schedule=""
        promo_age+=1
        candidate=line
        if re.fullmatch(r"\$\s*\d{1,3}(?:\.\d{1,2})?",line) and i and len(lines[i-1])<100:
            candidate=lines[i-1]+" "+line
        elif not PRICE.search(line) and FOOD.search(line) and i+1<len(lines) and re.fullmatch(r"\$\s*\d{1,3}(?:\.\d{1,2})?",lines[i+1]):
            candidate=line+" "+lines[i+1]
        matches=list(PRICE.finditer(candidate))
        if len(matches)!=1 or re.search(r"\$\s*\d+(?:\.\d+)?\s*[-–—/]\s*\d",candidate) or not FOOD.search(candidate) or BAD.search(candidate) or CONDITIONAL.search(candidate):continue
        m=matches[0];price=float(m.group(1));title=(candidate[:m.start()]+candidate[m.end():]).strip(" -–—:|·")
        if len(title)<3 or len(title)>90 or not FOOD.search(title) or re.search(r"\b(?:from|starting at|up to|off|any purchase)\b",title,re.I):continue
        local=bool(PROMO.search(title));special=local or bool(head and promo_age<=10)
        kind="special" if special else "everyday"
        if special:
            scope=" ".join(x for x in (head if promo_age<=10 else "",schedule if promo_age<=10 else "",title) if x)
            if CONDITIONAL.search(scope) or re.search(r"\b(?:limited.time|holiday|prix.fixe|sports|game day)\b",scope,re.I):continue
            if not 0<price<=30:continue
            windows=explicit_windows(scope)
            row=new_row(c,title,price,kind,windows,url,method,"Published "+category(scope,kind).lower()+"; confirm terms." )
            row["category"]=category(scope,kind)
        else:
            if not menu_scope or not 0<price<=20:continue
            row=new_row(c,title,price,kind,[],url,method)
        result[signature(row)]=row
    return list(result.values())[:45]
def structured_fragments(page):
    # Only explicitly typed public MenuItem or a named item/price inside a menu object.
    root=hh.d4.dom(getattr(page,"raw_html",""))
    if root is None:return []
    out=[]
    def walk(obj,depth=0,scope=False,heading=""):
        if depth>14:return
        if isinstance(obj,list):
            for v in obj[:300]:walk(v,depth+1,scope,heading)
        if not isinstance(obj,dict):return
        typ=str(obj.get("@type","")).lower();scope=scope or typ in {"menu","menusection"}
        if typ in {"menu","menusection"} and isinstance(obj.get("name"),str):
            name=obj["name"][:120]
            heading=name if PROMO.search(name) else ("" if typ=="menusection" else heading)
            if heading and isinstance(obj.get("description"),str):heading+=" "+obj["description"][:160]
        if (typ=="menuitem" or scope) and isinstance(obj.get("name"),str):
            description=obj.get("description","")
            if isinstance(description,str) and (CONDITIONAL.search(description) or CLOSED.search(description)):return
            offers=obj.get("offers") if isinstance(obj.get("offers"),dict) else {}
            currency=obj.get("priceCurrency") or offers.get("priceCurrency")
            if currency and str(currency).upper()!="USD":return
            price=obj.get("price") if obj.get("price") is not None else offers.get("price")
            try:
                if 0<float(str(price).replace("$",""))<=30:out.append((heading+"\n" if heading else "")+obj["name"]+" $"+str(price).replace("$",""))
            except (ValueError,TypeError):pass
        for k,v in obj.items():
            if isinstance(v,(list,dict)):walk(v,depth+1,scope or k.lower() in {"menu","menuitems","hasmenuitem","menusections"},heading)
    for tag in root.xpath("//script[@type='application/ld+json' or @type='application/json' or @id='__NEXT_DATA__']")[:20]:
        try:
            if len(tag.text or "")<2_000_000:walk(json.loads(tag.text or ""))
        except (ValueError,TypeError,RecursionError):continue
    return list(dict.fromkeys(out))[:200]
def ranked_menu_links(page):
    """Prefer explicit food offers, not generic site navigation or unrelated links."""
    ranked={}
    host=hh.d3.host(page.url)
    for u,label in hh.page_links(page,True):
        if u==page.url or hh.d3.host(u)!=host:continue
        what=(label+" "+urlsplit(u).path.replace("-"," ").replace("_"," ")).lower()
        if not FOOD_CONTEXT.search(what) or re.search(r"\b(?:careers?|jobs?|catering|gift cards?|privacy|terms|reservations?|cocktails?|drinks?|wine|beer)\b",what):continue
        priority=0 if re.search(r"\b(?:lunch|specials?|deals?|weekly|taco tuesday|breakfast|happy hour)\b",what) else 1 if "menu" in what else 2
        ranked[u]=min(ranked.get(u,99),priority)
    return sorted(ranked,key=ranked.get)[:6]

def html_menu_rows(page,c,menu_scope=False):
    """Read a single, explicitly priced HTML menu card even if the item,
    description and price are rendered on separate lines. Do not pair across
    cards or pick a price out of a multi-price/conditional description."""
    if not menu_scope:return []
    root=hh.d4.dom(getattr(page,"raw_html",""))
    if root is None:return []
    for node in root.xpath("//script|//style|//nav|//header|//footer"):
        if node.getparent() is not None:node.drop_tree()
    heads=root.xpath("//h2|//h3|//h4|//h5|//h6")[:300]
    current=""
    current_level=0
    schedule=""
    result={}
    for node in heads:
        title=hh.d4.text_of(node)
        level=int(node.tag[1])
        if level<=current_level:
            current="";current_level=0;schedule=""
        if PROMO.search(title) and not PRICE.search(title) and len(title)<90:
            current=title;current_level=level;schedule=""
            sib=node.getnext()
            if sib is not None and sib.tag in {"p","div","span"}:
                info=hh.d4.text_of(sib)
                if len(info)<=140 and not PRICE.search(info) and not sib.xpath(".//h2|.//h3|.//h4|.//h5|.//h6"):
                    schedule=info
            continue
        if not FOOD.search(title) or PRICE.search(title) or len(title)>90 or BAD.search(title) or CONDITIONAL.search(title):continue
        parent=node.getparent()
        for _ in range(2):
            if parent is None or parent.tag in {"body","html","main"}:break
            if len(parent.xpath(".//h2|.//h3|.//h4|.//h5|.//h6"))!=1:break
            body=hh.d4.text_of(parent)
            if len(body)>350:break
            if BAD.search(body) or CONDITIONAL.search(body):break
            prices=list(PRICE.finditer(body))
            if len(prices)>1 or re.search(r"\$\s*\d+(?:\.\d+)?\s*[-–—/]\s*\$?\d",body):break
            if len(prices)==1:
                context=" ".join(x for x in (current,schedule) if x)
                if CONDITIONAL.search(context):break
                for r in extract_text("\n".join(x for x in (current,schedule,title+" "+prices[0].group()) if x),c,page.url,"official HTML menu card",True):
                    result[signature(r)]=r
                break
            parent=parent.getparent()
    return list(result.values())[:45]

def page_menu_rows(page,c,scope):
    rows=extract_text(page.text,c,page.url,menu_scope=scope)
    rows+=html_menu_rows(page,c,scope)
    # Keep structured items independent, so a previous section heading cannot
    # accidentally make a later unrelated regular-menu item into a special.
    for fragment in structured_fragments(page):
        rows+=extract_text(fragment,c,page.url,"public structured menu",True)
    return rows

def county(web,reg,market=False,deadline=None,cursor=-1):
    last=cursor;n=0;more=False
    oid="OBJECTID" if market else "ObjectID";prefix="USER_" if market else ""
    fields=",".join([oid]+[prefix+x for x in ("FACILITY_NAME","FACILITY_ADDRESS","FACILITY_CITY","FACILITY__STATE","FACILITY_ZIP")])
    for _ in range(45):
        if deadline and time.monotonic()>deadline:more=True;break
        args={"where":f"{oid} > {last}","outFields":fields,"orderByFields":oid+" ASC","returnGeometry":"false","resultRecordCount":2000,"f":"json"}
        b,_,_=web.download(CONFIG["marketLayer" if market else "countyLayer"]+"?"+urlencode(args),limit=5_000_000,timeout=30,robots=False)
        rows=json.loads(b).get("features")
        if not isinstance(rows,list):raise ValueError("county query rejected")
        if not rows:break
        for r in rows:
            x={k.removeprefix(prefix) if prefix else k:v for k,v in r["attributes"].items()};z=x.get("FACILITY_ZIP","")
            try:z=str(int(z))
            except (ValueError,TypeError):pass
            if str(x.get("FACILITY__STATE","CA")).upper() not in {"CA","CALIFORNIA",""}:continue
            c=hh.candidate(x.get("FACILITY_NAME"),x.get("FACILITY_ADDRESS"),x.get("FACILITY_CITY"),z,source="county market inventory" if market else "county restaurant inventory",priority=1)
            if c:reg.add(c);n+=1
        end=rows[-1]["attributes"][oid]
        if end<=last:raise ValueError("county cursor did not advance")
        last=end
        if len(rows)<2000:break
    return {"records":n,"cursor":last if more else -1,"more":more}
def official_urls(c,web,known,search=None):
    urls=[c.get("url")]+list(c.get("websiteHints",[]))+(search or [])+hh.d4.candidate_urls(c,known,hh)
    # A verified menu URL may not print the street address: corroborate on its homepage.
    urls += [urlsplit(u)._replace(path="/",query="",fragment="").geturl() for u in urls[:3] if hh.website(u)]
    for u in list(dict.fromkeys(x for x in urls if hh.website(x)))[:7]:
        try:
            page=web.fetch(u)
            if hh.website(page.url) and hh.matches_page(c,page):return page
            # Try linked contact or location pages, not third-party content.
            if hh.name_key(c) not in N(page.text):continue
            root=urlsplit(page.url)._replace(path="/",query="",fragment="").geturl()
            if root!=page.url:
                try:
                    home=web.fetch(root)
                    if hh.matches_page(c,home):return home
                except h.PageError:pass
            for link,label in [(u,l) for u,l in hh.page_links(page) if hh.d3.host(u)==hh.d3.host(page.url) and re.search(r"\b(?:contact|locations?|visit|about|find us)\b",l+" "+urlsplit(u).path.replace("-"," "),re.I)][:2]:
                try:
                    p=web.fetch(link)
                    if hh.matches_page(c,p):return p
                except h.PageError:pass
        except h.PageError:pass
    return None
def media_rows(url,web,c):
    # Bounded PDF text extraction; on image-only inputs use two independent OCR layouts.
    blob,final,kind=web.download(url,limit=12_000_000,timeout=18)
    with tempfile.TemporaryDirectory(prefix="ce-menu-") as folder:
        path=Path(folder)
        if blob.startswith(b"%PDF"):
            src=path/"menu.pdf";src.write_bytes(blob)
            text=hh.run_command(["pdftotext","-f","1","-l","10","-layout",str(src),"-"])
            rows=extract_text(text,c,final,"official PDF menu",True)
            if rows:return rows
            hh.run_command(["pdftoppm","-f","1","-l","2","-r","145","-png",str(src),str(path/"page")],timeout=30)
            imgs=sorted(path.glob("page-*.png"))
        elif kind.startswith("image/") and len(blob)<=6_000_000:
            src=path/"menu.img";src.write_bytes(blob);imgs=[src]
        else:return []
        out=[]
        for img in imgs:
            a,b=(extract_text(hh.run_command(["tesseract",str(img),"stdout","--psm",str(psm)],timeout=18),c,final,"two-pass OCR",True) for psm in (6,11))
            same={(signature(x),x["price"],json.dumps(x["windows"],sort_keys=True)) for x in b}
            out.extend(x for x in a if (signature(x),x["price"],json.dumps(x["windows"],sort_keys=True)) in same)
        return out
def check(c,web,known,host_counts,search=None,name_counts=None):
    p=official_urls(c,web,known,search)
    if p is None:return c,[],"website not confirmed"
    if c.get("url") and c["url"]!=p.url:
        c["websiteHints"]=list(dict.fromkeys([c["url"]]+c.get("websiteHints",[])))[:5]
    c["url"]=p.url
    host=hh.d3.host(p.url)
    # Shared domains require a branch-specific page; don't infer chainwide participation.
    shared=host_counts[host]>1 or (name_counts or {}).get(hh.name_key(c),0)>1 or bool(re.search(r"\b(?:locations across|participating locations|prices vary by location)\b",p.text,re.I))
    if shared:
        # A chain location path must itself corroborate that branch. Never
        # infer the price/participation of every branch from a common menu.
        branch_path=urlsplit(p.url).path.rstrip("/").lower()
        branch_words=N(branch_path.replace("/"," "))
        area=N(c.get("area") or hh.city_of(c))
        explicit_path=bool(re.search(r"/(?:locations?|restaurants?|stores?)/[^/]+",branch_path))
        if not explicit_path and not (area and area!="los angeles" and re.search(r"\b"+re.escape(area)+r"\b",branch_words)):return c,[],"shared brand menu requires branch review"
        if len(hh.d3.page_address(p.text,hh,c.get("brandName") or c["name"]))>1 or re.search(r"\b(?:participating locations|prices vary by location)\b",p.text,re.I):return c,[],"shared brand menu requires branch review"
    if CLOSED.search(p.text[:1200]):return c,[],"possible permanent closure — review"
    links=ranked_menu_links(p)
    # Retain a direct menu hint on the now-corroborated official domain.
    direct=[u for u in (c.get("websiteHints",[])+(search or [])) if hh.website(u) and hh.d3.host(u)==host and FOOD_CONTEXT.search(urlsplit(u).path)]
    links=list(dict.fromkeys(direct+links))[:6]
    scope=FOOD_CONTEXT.search(urlsplit(p.url).path) is not None or bool(re.search(r"(?im)^\s*(?:our |food |lunch |dinner |breakfast )?menu\s*$",p.text))
    result=page_menu_rows(p,c,scope)
    for u in links:
        try:
            if hh.MEDIA_EXT.search(u):
                if not shared:result+=media_rows(u,web,c)
                continue
            if hh.d3.host(u)!=host or not hh.website(u):continue
            q=web.fetch(u)
            if hh.d3.host(q.url)!=host or (shared and not hh.matches_page(c,q)):continue
            if shared and len(hh.d3.page_address(q.text,hh,c.get("brandName") or c["name"]))>1:continue
            if re.search(r"\b(?:participating locations|prices vary by location)\b",q.text,re.I):continue
            result+=page_menu_rows(q,c,True)
            if not shared:
                for media in hh.d4.menu_media(q,hh)[:1]:result+=media_rows(media,web,c)
        except (h.PageError,OSError,ValueError,TimeoutError):pass
    return c,list({signature(x):x for x in result}.values())[:60],"verified menu items" if result else "no unambiguous food prices"
def search(web,c,key,topic):
    url="https://api.search.brave.com/res/v1/web/search?"+urlencode({"q":f'{c["name"]} {c["address"]} {topic} official menu',"count":5,"country":"US"})
    b,_,_=web.download(url,limit=1_000_000,timeout=15,robots=False,headers={"X-Subscription-Token":key,"Accept":"application/json"})
    return [u for r in json.loads(b).get("web",{}).get("results",[]) if (u:=hh.website(r.get("url")))]
def age(value):
    try:return (TODAY-dt.date.fromisoformat(value)).days
    except (ValueError,TypeError):return 10000
def fresh(row):
    return age(row.get("checked"))<=60 and row.get("status","")!="reconfirmation"
def website_ready(c,known):
    return bool(hh.website(c.get("url")) or any(hh.website(u) for u in c.get("websiteHints",[])) or known.get(hh.name_key(c)))

def evidence(c):
    return sorted(set(u for u in [c.get("url")]+c.get("websiteHints",[]) if hh.website(u)))

def due_candidate(c,last):
    prev=last.get(c["id"],{})
    if set(evidence(c))-set(prev.get("evidence",[])):return True
    wait={"verified menu items":21,"no unambiguous food prices":14,"website not confirmed":7,"shared brand menu requires branch review":21}.get(prev.get("status"),3)
    return age(prev.get("attempted"))>=wait

def choose_candidates(items,coverage,last,limit,known):
    ready=[c for c in items if website_ready(c,known)]
    other=[c for c in items if not website_ready(c,known)]
    a=hh.d4.prioritized(ready,coverage,last,limit,hh)
    b=hh.d4.prioritized(other,coverage,last,limit,hh)
    out=[];i=j=0
    while len(out)<limit and (i<len(a) or j<len(b)):
        if i<len(a) and (len(out)%5!=4 or j>=len(b)):
            out.append(a[i]);i+=1
        else:
            out.append(b[j]);j+=1
    return out

def main():
    p=argparse.ArgumentParser();p.add_argument("--output",type=Path,required=True);p.add_argument("--max-candidates",type=int,default=500);p.add_argument("--search-budget",type=int,default=0);p.add_argument("--minutes",type=int,default=48);p.add_argument("--force-discovery",action="store_true");p.add_argument("--offline",action="store_true");a=p.parse_args()
    out=a.output;out.parent.mkdir(parents=True,exist_ok=True);statepath=out.with_name("cheap-eats-state.json");prior=read(out,SEED);state=read(statepath,{});reg=hh.Registry(state.get("candidates",[]));last=state.get("checks",{});runs=state.get("sources",{});web=hh.Web();deadline=time.monotonic()+max(1,a.minutes)*60; discovery_deadline=min(deadline,time.monotonic()+min(12,max(1,a.minutes/3))*60)
    rows={signature(x):dict(x) for x in SEED["deals"]+SEED["everyday"]+prior.get("deals",[])+prior.get("everyday",[])}
    prior_places={(N(r.get("brandName") or r["venue"]),hh.street_key(r["address"])+"|"+N(hh.city_of(r))) for r in prior.get("deals",[])+prior.get("everyday",[])}
    # Approved public facts, not raw individual submissions; manually reviewed entries can override a seed.
    approvals=read(HERE/"cheap_eats_approved.json",{"listings":[]})
    excluded=set(approvals.get("removeIds",[]))
    for row in approvals.get("listings",[]):
        if all(isinstance(row.get(k),str) and row[k] for k in ("id","venue","title","address","area","checked","sourceUrl")) and row["sourceUrl"].startswith(("https://","http://")) and isinstance(row.get("windows"),list) and row.get("kind") in {"special","everyday"}:rows[signature(row)]=row
    for row in rows.values():
        c=candidate_from(row)
        if c:
            c["websiteHints"]=[u for u in [row.get("sourceUrl"),row.get("addressSourceUrl")] if hh.website(u)]
            reg.add(c)
    # Seed website leads are available even when all discovery services are down.
    for row in read(HERE/"cheap_eats_priority_leads.json",{"venues":[]})["venues"]+read(HERE/"cheap_eats_happy_leads.json",{"venues":[]})["venues"]:
        c=candidate_from(row)
        if c:reg.add(c)
    def source(name,fn,days=7):
        if time.monotonic()>discovery_deadline or (not a.force_discovery and runs.get(name,{}).get("status")=="ok" and not runs[name].get("more") and age(runs[name].get("checked"))<days):return
        print("Discovery:",name,flush=True)
        try:
            r=fn();runs[name]={"status":"ok","checked":str(TODAY),**(r or {})}
        except Exception as e:runs[name]={**runs.get(name,{}),"status":"error","checked":str(TODAY),"detail":str(e)[:180]}
        print("Discovery result:",name,runs[name]["status"],flush=True)
    def happy():
        data=read(HERE/"cheap_eats_happy_leads.json",{"venues":[]})
        remote="ok"
        try:
            b,_,_=web.download(CONFIG["happyFeed"],limit=10_000_000,robots=False);data={"venues":data["venues"]+json.loads(b).get("venues",[])}
        except (h.PageError,ValueError):remote="unavailable; bundled leads used"
        n=0
        for v in data["venues"]:
            c=candidate_from(v)
            if c:reg.add(c);n+=1
        return {"records":n,"remoteStatus":remote}
    if not a.offline:
        source("Happy Hours reuse",happy,3)
        def osm():
            res=hh.osm_source(web,reg)
            leads=res[0] if isinstance(res,tuple) else res
            for c in leads:reg.add(c)
            return {"records":len(leads)}
        jobs=[("OpenStreetMap website leads",osm,30)]
        for d in CONFIG["directories"]:
            jobs.append((d["name"],lambda d=d:hh.directory_urls(reg,web,d,runs.get(d["name"],{}).get("cursor",0),discovery_deadline),7))
        # Chain homepage / location links are only leads; attach to known identical physical addresses.
        for chain in CONFIG["chainSources"]:
            def chain_src(chain=chain):
                cfg={**chain,"name":chain["brand"],"paths":["/locations/","/location/","/restaurants/","/stores/"]}
                result=hh.d3.chain_source(reg,web,cfg,hh,runs.get("Chain: "+chain["brand"],{}).get("cursor",0),discovery_deadline)
                return result
            jobs.append(("Chain: "+chain["brand"],chain_src,14))
        jobs.extend([("County restaurant permits",lambda:county(web,reg,False,min(discovery_deadline,time.monotonic()+90),runs.get("County restaurant permits",{}).get("cursor",-1)),30),("County food market permits",lambda:county(web,reg,True,min(discovery_deadline,time.monotonic()+90),runs.get("County food market permits",{}).get("cursor",-1)),30)])
        # Rotate overdue sources; a slow bulk permit feed cannot starve the menu-ready sources.
        for name,fn,days in sorted(jobs,key=lambda j:runs.get(j[0],{}).get("checked","")):
            source(name,fn,days)
    known=defaultdict(list);host_counts=Counter();name_counts=Counter(hh.name_key(c) for c in reg.items.values())
    for c in reg.items.values():
        if c.get("url"):
            known[hh.name_key(c)].append(c["url"]);host_counts[hh.d3.host(c["url"])]+=1
    coverage=Counter()
    for r in { (r["address"],r["area"]) for r in rows.values() if fresh(r)}:coverage[r[1]]+=1
    candidates=list(reg.items.values())
    for c in candidates:c["area"]=hh.d3.geographic_area(c,hh)
    due=[c for c in candidates if due_candidate(c,last)]
    selected=choose_candidates(due,coverage,last,min(500,max(0,a.max_candidates)),known)
    keys=os.getenv("BRAVE_SEARCH_API_KEY","");budget=min(50,max(0,a.search_budget)) if keys else 0;spent=0;done=0;ready_done=0;results=Counter()
    if not a.offline:
        print(f"Selected {len(selected)} of {len(due)} due venues ({sum(website_ready(c,known) for c in selected)} with website leads)",flush=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            for i in range(0,len(selected),5):
                if time.monotonic()>deadline:break
                batch=[]
                for c in selected[i:i+5]:
                    hints=[]
                    if spent<budget and not c.get("url"):
                        try:hints=search(web,c,keys,CONFIG["searchTopics"][(TODAY.toordinal()+spent)%len(CONFIG["searchTopics"])])
                        except Exception:pass
                        spent+=1
                    if website_ready(c,known):ready_done+=1
                    batch.append((c,hints))
                def worker(pair):
                    try:return check(pair[0],web,known,host_counts,pair[1],name_counts)
                    except Exception as e:return pair[0],[],"check error: "+str(e)[:100]
                for c,new,status in pool.map(worker,batch):
                    done+=1;results[status]+=1;last[c["id"]]={"attempted":str(TODAY),"status":status,"evidence":evidence(c)}
                    for r in new:
                        key=signature(r);old=rows.get(key)
                        if old:
                            if old.get("seedBatch") and old.get("checked","")>=r.get("checked",""):continue
                            r["id"]=old["id"]
                            if old.get("price") is not None and old["price"]!=r["price"]:r["previousPrice"]=old["price"]
                        rows[key]=r
                    if status.startswith("possible permanent closure"):
                        for row in rows.values():
                            if hh.same_place(c,{"name":row["venue"],"address":row["address"],"area":row["area"]}):row["status"]="reconfirmation"
                    # A failed page never removes previously verified facts; stale rows are visibly flagged.
                    if done%25==0:print(f"Checked {done}/{len(selected)} venues; {results['verified menu items']} produced priced menu items",flush=True)
    review=[{"name":c["name"],"address":c["address"],"url":c.get("url",""),"reason":last[c["id"]]["status"]} for c in reg.items.values() if c["id"] in last and last[c["id"]]["status"] in {"no unambiguous food prices","shared brand menu requires branch review","possible permanent closure — review"}][:2000]
    allrows=[]
    for row in rows.values():
        if row.get("validThrough") and row["validThrough"]<str(TODAY):continue
        if row.get("status")=="removed" or row["id"] in excluded:continue
        row["needsReconfirmation"]=not fresh(row)
        allrows.append(row)
    deals=[r for r in allrows if r.get("kind")!="everyday"];everyday=[r for r in allrows if r.get("kind")=="everyday"]
    feed={"schema":2,"seedRevision":SEED.get("seedRevision"),"removedIds":sorted(excluded),"timezone":"America/Los_Angeles","verified":str(TODAY),"generatedAt":dt.datetime.now(dt.timezone.utc).isoformat(),"deals":deals,"everyday":everyday}
    audit={"trackedLocations":len({(r["venue"],r["address"]) for r in allrows}),"specials":len(deals),"everydayItems":len(everyday),"verifiedLocations":len({(r["venue"],r["address"]) for r in allrows if not r["needsReconfirmation"]}),"needsReconfirmation":sum(r["needsReconfirmation"] for r in allrows),"candidatePool":len(reg.items),"candidateChecks":done,"websiteReadyCandidates":sum(website_ready(c,known) for c in candidates),"websiteReadyChecks":ready_done,"newLocations":len({(N(r.get("brandName") or r["venue"]),hh.street_key(r["address"])+"|"+N(hh.city_of(r))) for r in allrows}-prior_places),"searchRequests":spent,"coverage":dict(Counter(area for _,area in {(r["address"],r["area"]) for r in allrows if not r["needsReconfirmation"]})),"sourceRuns":runs,"checkResults":dict(results),"reviewQueue":review,"reviewCount":len(review)}
    if not a.offline:write(statepath,{"candidates":list(reg.items.values()),"checks":last,"sources":runs})
    write(out,feed);write(out.with_name("cheap-eats-audit.json"),audit);print(json.dumps(audit,indent=2))
if __name__=="__main__":main()
