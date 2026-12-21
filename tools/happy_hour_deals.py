#!/usr/bin/env python3
"""Independent, bounded enrichment of location-specific happy-hour menus.

Only explicit menu prices/discounts in recurring happy-hour contexts are
published. No guessing from normal dinner menus, no paid API or directory
scraping. The schedule/discovery feed remains authoritative for hours.
"""
from __future__ import annotations
import argparse
import concurrent.futures
import json
import re
import tempfile
import time
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit
import refresh_happy_hours as h
import refresh_happy_hours_v2 as v2

TODAY=h.TODAY
NUMBER=r"\d{1,2}(?:\.\d{1,2})?"
MONEY=rf"\$\s*({NUMBER})(?![\d.])"
PCT=r"(\d{1,2})\s*%\s*off"
FOOD=r"\b(?:food|snacks?|bites?|appetizers?|tacos?|sliders?|burgers?|fries|wings|pizza|flatbreads?|nachos|oysters?|shrimp|fish|chicken|guacamole|quesadillas?|tapas|cheese|meatballs?|arancini|chips|bread|toast|burrata|sandwich(?:es)?|calamari|salads?|dumplings?|edamame|taquitos?|flautas|sushi|rolls?|pretzels?|skewers?|queso|poppers?|potstickers?)\b"
BEER=r"\b(?:beer|beers|drafts?|lager|ipa|ale|pilsner|bottled beer|cans)\b"
WINE=r"\b(?:wines?|sangria|prosecco|champagne|rosé|rose|chardonnay|cabernet)\b"
COCKTAIL=r"\b(?:cocktails?|margaritas?|martinis?|mules?|mojitos?|daiquiris?|spritz(?:es)?|mai tai|palomas?|old fashioned|negronis?|well drinks?|wells?|spirits?|liquors?|highballs?|tequila|vodka|rum|gin|whisk(?:ey|y)|sake|shots?|boilermakers?)\b"
DRINK=r"\b(?:drinks?|beverages?|mocktails?|sodas?|zero proof|flights?)\b"
# Refuse qualifiers that would require a separate schedule, price tier, or
# minimum purchase. Manually reviewed records can retain such qualifications.
QUALIFIER=re.compile(r"\b(?:only|except|excludes?|excluding|with purchase|when you|add(?:-on)?|upgrade|substitute|minimum|starting|from|up to|limited|special event|game day|holiday|per person|market price|regular price|after|before|select dates|mon(?:day)?s?|tue(?:sday)?s?|wed(?:nesday)?s?|thu(?:rsday)?s?|fri(?:day)?s?|sat(?:urday)?s?|sun(?:day)?s?)\b",re.I)
BAD_NAME=re.compile(r"\b(?:menu|hours?|tax|gratuity|service charge|reservations?|parking|delivery|gift cards?|order online|sign up|join|rewards?|allergies|allergens?|calories|copyright|address|contact|click|website|happy hour|special event|off|save|buy|each|per person|for two)\b",re.I)
END=re.compile(r"^(?:lunch|dinner|brunch|breakfast|desserts?|kids(?: menu)?|regular(?: menu)?|full menu|taco tuesday|late night|our menu|regular prices|restaurant hours|hours(?: of operation)?|where|when|locations?|contact(?: us)?|reservations?|order online|gift cards?|newsletter|our location|new items|holiday hours|footer)(?:\s+menu)?\s*[:.]?$",re.I)
HH_HEADING=re.compile(r"^(?:our\s+)?(?:happy\s*hour|golden hour|social hour|aperitivo hour|aperitif hour|reverse happy hour|late[- ]night happy hour|samba hour|hora feliz)(?:\s+(?:menu|specials|food|drinks|hours))?\s*[:.]?$",re.I)
KINDS=("food","beer","wine","cocktail","drink","other")
def cents(n):return int(Decimal(n)*100)
def kind(name,context=""):
    if re.search(FOOD,name,re.I):return "food"
    match=[k for k,p in (("beer",BEER),("wine",WINE),("cocktail",COCKTAIL)) if re.search(p,name,re.I)]
    if len(match)==1:return match[0]
    if len(match)>1 or re.search(DRINK,name,re.I):return "drink"
    return context or "other"

def item(name,category,**value):
    return {"name":name,"kind":category,**value}
def display_name(s):
    return re.sub(r"\s+"," ",s).strip(" .:–—-·|*")
def valid_name(s):
    return bool(2<=len(s)<=85 and 1<=len(s.split())<=12 and re.search(r"[A-Za-z]",s) and not re.search(r"[$%\d@/,;]|https?://",s) and not BAD_NAME.search(s) and not QUALIFIER.search(s))
def parsed(line,context=""):
    line=display_name(line)
    if len(line)>115 or QUALIFIER.search(line):return None
    # Explicit dollar prices or discounts only. Bare menu numerals may
    # represent calories, sizes, quantities or OCR artifacts.
    patterns=[
        (rf"^{MONEY}\s*off\s+(.+)$","discountCents",1,2),
        (rf"^(.+?)\s+{MONEY}\s*off$","discountCents",2,1),
        (rf"^{PCT}\s+(.+)$","discountPercent",1,2),
        (rf"^(.+?)\s+{PCT}$","discountPercent",2,1),
        (rf"^{MONEY}\s+(.+)$","priceCents",1,2),
        (rf"^(.+?)[\s:·.]+{MONEY}$","priceCents",2,1),
    ]
    for pattern,key,vi,ni in patterns:
        m=re.fullmatch(pattern,line,re.I)
        if not m:continue
        name=display_name(m[ni])
        if not valid_name(name):continue
        k=kind(name,context)
        if k=="other":continue
        value=int(m[vi]) if key=="discountPercent" else cents(m[vi])
        if value<=0 or (key=="discountPercent" and value>95):continue
        return item(name,k,**{key:value})
    return None

def extract_deals(text):
    """Only explicit, scoped HH sections. Stop at unrelated menu headings.
    Match price+item on one line or adjacent lines; do not join across
    descriptions, regular-price sections or several competing HH sections."""
    if h.CLOSURE.search(text):return []
    lines=[display_name(l) for l in text.splitlines() if l.strip()]
    active=False;scope="";result=[];pending=None;condition=False;sections=0
    for i,line in enumerate(lines):
        next_line=lines[i+1] if i+1<len(lines) else ""
        # "Draft Beer" can be the actual item name, not a section title.
        followed_price=bool(re.fullmatch(MONEY,next_line))
        if HH_HEADING.fullmatch(line):
            if re.search(r"late|reverse",line,re.I):return []
            if not active or result:sections+=1
            if sections>1 and result:return []  # separate menus may have different prices
            active=True;scope="";pending=None;condition=False;continue
        if not active:continue
        if END.fullmatch(line) or re.match(r"^(?:late[- ]night|reverse)\s+happy hour",line,re.I):
            if v2.ALIAS.search(line):return []
            active=False;pending=None;continue
        if re.fullmatch(r"(?:food|bites|small plates|appetizers|snacks|eat)(?: specials| menu)?",line,re.I) and (not followed_price or re.search(r"specials|menu",line,re.I)):scope="food";pending=None;condition=False;continue
        if re.fullmatch(r"(?:draft beer|beer|beers|bottles and cans)(?: specials| menu)?",line,re.I) and (not followed_price or re.search(r"specials|menu",line,re.I)):scope="beer";pending=None;condition=False;continue
        if re.fullmatch(r"(?:wine|wines|red|white|sparkling)(?: specials| menu)?",line,re.I) and (not followed_price or re.search(r"specials|menu",line,re.I)):scope="wine";pending=None;condition=False;continue
        if re.fullmatch(r"(?:cocktails|craft cocktails|classic cocktails|spritz)(?: specials| menu)?",line,re.I) and (not followed_price or re.search(r"specials|menu",line,re.I)):scope="cocktail";pending=None;condition=False;continue
        if re.fullmatch(r"(?:drinks?|drink specials|house specials|zero proof|mocktails)(?: menu)?",line,re.I) and (not followed_price or re.search(r"specials|menu",line,re.I)):scope="drink";pending=None;condition=False;continue
        # Conditions can follow an item (e.g. "Mondays only"). Remove
        # that candidate rather than assign it to all happy-hour sessions.
        if h.DAYTIME.search(h.flatten(line)) and (h.RANGE.search(h.flatten(line)) or re.search(r"all night|until close|all day",line,re.I)) and not re.search(r"[$%]",line):
            pending=None;continue
        if re.fullmatch(r"(?:served |available )?(?:only )?(?:at |in )?(?:the )?bar(?: only| seating)?",line,re.I):
            pending=None;continue
        if QUALIFIER.search(line):
            if re.search(r"only|except|exclud|with purchase|minimum|limited|holiday|per person",line,re.I) and result and pending is None:
                result.pop()
            pending=None;condition=True;continue
        if condition:
            # A clearly labeled next section resets the condition; otherwise
            # don't treat a potentially conditional price as universal.
            continue
        got=parsed(line,scope)
        if got:result.append(got);pending=None;continue
        if pending and (re.fullmatch(MONEY,line) or re.fullmatch(MONEY,pending) or re.fullmatch(rf"{MONEY}\s*off",pending,re.I)):
            got=parsed(pending+" "+line,scope)
            if got:result.append(got);pending=None;continue
        pending=line if valid_name(line) or re.fullmatch(MONEY,line) or re.fullmatch(rf"{MONEY}\s*off",line,re.I) else None
        if len(result)>=40:break
    # Reject conflicting prices for the same named item rather than pick one.
    return unique(result)

def unique(items):
    groups=defaultdict(dict)
    for x in items:
        groups[h.normalized(x["name"])][json.dumps({k:z for k,z in x.items() if k!="name"},sort_keys=True)]=x
    return [next(iter(g.values())) for g in groups.values() if len(g)==1][:40]

def record(items,src,method,checked=TODAY):
    return {"status":"verified","checked":checked,"sourceUrl":src,"method":method,"items":items}

def read_media(url,web):
    """PDF text or two OCR layouts agreeing on each item + price."""
    buf,final,_=web.download(url,limit=v2.LIMITS["pdf"],timeout=18)
    with tempfile.TemporaryDirectory(prefix="hh-deals-") as tmp:
        base=Path(tmp);images=[]
        if buf.startswith(b"%PDF"):
            p=base/"menu.pdf";p.write_bytes(buf)
            raw=v2.run_command(["pdftotext","-f","1","-l","8","-layout",str(p),"-"])
            deals=extract_deals(raw)
            if deals:return deals,raw,final,"PDF text"
            v2.run_command(["pdftoppm","-f","1","-l","2","-scale-to","1600","-png",str(p),str(base/"menu")],timeout=20)
            images=sorted(base.glob("menu-*.png"))[:2]
        elif len(buf)<=v2.LIMITS["image"] and (buf.startswith((b"\x89PNG\r\n\x1a\n",b"\xff\xd8\xff")) or (buf[:4]==b"RIFF" and buf[8:12]==b"WEBP")):
            p=base/"menu.image";p.write_bytes(buf);images=[p]
        result=[];proof=[]
        for p in images:
            texts=[v2.run_command(["tesseract",str(p),"stdout","--psm",str(n)]) for n in (6,11)]
            a,b=map(extract_deals,texts)
            other={json.dumps(x,sort_keys=True) for x in b}
            result+= [x for x in a if json.dumps(x,sort_keys=True) in other]
            proof+=texts
        return unique(result),"\n".join(proof),final,"OCR two-pass match"

def origin(url):
    return (urlsplit(url).hostname or "").removeprefix("www.")
def allowed_menu(url,host):
    u=h.canonical(url)
    return bool(u and origin(u)==host)
def linked_media(page):
    out=[]
    for url,label in list(page.links)+getattr(page,"images",[]):
        u=h.canonical(url)
        if not u or not v2.MEDIA_EXT.search(u):continue
        if any(x in origin(u) for x in ("goldenbuzz.social","yelp.com","instagram.com","facebook.com")):continue
        hint=label+" "+urlsplit(u).path.replace("-"," ").replace("_"," ")
        if v2.ALIAS.search(hint) or (v2.ALIAS.search(page.url.replace("-"," ")) and re.search(r"\b(?:specials?|menus?)\b",hint,re.I)):
            out.append(u)
    return list(dict.fromkeys(out))[:3]

def el_torito_tiers(text):
    """Official chain menu has explicit dollar tier headings and item lists.
    Read only between its food/drink heading and location-hour exceptions."""
    marker=re.search(r"food and drink specials\s*:",text,re.I)
    if not marker:return []
    body=re.split(r"\*?happy hour is from|available at participating|find your location",text[marker.end():],maxsplit=1,flags=re.I)[0]
    rows=body.splitlines();out=[];price=None
    for row in rows:
        line=row.strip()
        m=re.fullmatch(MONEY,line)
        if m:price=cents(m[1]);continue
        if price is None or not line:continue
        for name in line.split(","):
            name=display_name(name)
            # Tier list is a clearly labeled menu, not standalone prose.
            k=kind(name)
            if k!="other" and 2<=len(name)<=85 and not BAD_NAME.search(name) and not QUALIFIER.search(name):
                out.append(item(name,k,priceCents=price))
        price=None
    return unique(out)
def north_italia_menu(text):
    """Location page includes many regular-price menus in one HTML document.
    Read only its unmistakable weekday bar-hour block, scoped category
    headings, and adjacent explicit menu numerals. Stop after beer."""
    marker=re.search(r"Monday\s*[-–]\s*Friday\s+3\s*P\.?M\.?\s*[-–]\s*6\s*P\.?M\.?\s*\.?\s*Served in the Bar",text,re.I)
    if not marker:return []
    lines=[display_name(x) for x in text[marker.end():].splitlines() if x.strip()]
    cats={"eat":"food","white":"wine","red":"wine","craft cocktails":"cocktail","spritz":"cocktail","zero proof":"drink","beer":"beer"}
    scope="";result=[]
    for i,line in enumerate(lines[:350]):
        low=line.lower()
        if low in cats:scope=cats[low];continue
        if low in ("starter","starters","pizzas","pasta & entrees","breakfast","lunch","dinner","brunch","new items"):break
        if low in ("spritz & snacks","sangria social"):scope="";continue
        if not scope or i+1>=len(lines) or not re.fullmatch(NUMBER,lines[i+1]):continue
        if valid_name(line):
            result.append(item(line,scope,priceCents=cents(lines[i+1])))
            if scope=="beer":break
    # A partial or differently structured document must not bleed into
    # adjacent regular menus. Expect the recurring happy-hour food + beer sections.
    if not any(x["kind"]=="food" for x in result) or not any(x["kind"]=="beer" for x in result):return []
    return unique(result)

def enrich(v,web,shared=False):
    """Require official identity (address + venue) on a landing page. For a
    chain, additionally require branch-specific menu identity; never apply
    a central generic menu to all outposts by hostname."""
    home=v2.website(v.get("url",""))
    if not home:return None,"official website unavailable"
    host=origin(home)
    # Only reuse a published participating-location offer after the existing
    # branch-aware schedule checker confirms this particular restaurant.
    if host=="eltorito.com" and v.get("name","").startswith("El Torito ") and h.regional_recheck(v,web)=="schedule reconfirmed":
        try:
            p=web.fetch("https://www.eltorito.com/special/happy-hour/")
            items=el_torito_tiers(p.text)
            if items:return record(items,p.url,"official regional menu"),"confirmed"
        except h.PageError:pass
    links=[];official_media=set()
    for u in (v.get("specials",{}).get("sourceUrl"),v.get("menuUrl"),v.get("sourceUrl"),home):
        if u and allowed_menu(u,host) and u not in links:links.append(u)
    corroborated=False
    try:
        p=web.fetch(home)
        corroborated=v2.matches_page(v,p)
        for u in v2.menu_links(p):
            if allowed_menu(u,host) and u not in links:links.append(u)
        if corroborated:
            official_media.update(linked_media(p))
            links.extend(u for u in official_media if u not in links)
    except h.PageError:pass
    evidence=[];seen=set();pages=0;media=0
    while links and pages<5:
        u=links.pop(0)
        if u in seen:continue
        seen.add(u);pages+=1
        try:
            if v2.MEDIA_EXT.search(u):
                if media>=2 or not corroborated:continue
                media+=1;items,raw,final,method=read_media(u,web)
                if shared and not v2.matches_page(v,type("Page",(),{"text":raw})()):continue
            else:
                p=web.fetch(u);raw=p.text;final=p.url;method="official HTML"
                identified=v2.matches_page(v,p)
                if not identified and (shared or not corroborated):continue
                if identified:corroborated=True
                if h.CLOSURE.search(raw):return None,"conflicting or suspended menu; review"
                items=north_italia_menu(raw) if host=="northitalia.com" and identified else extract_deals(raw)
                for link in v2.menu_links(p):
                    if link not in seen and link not in links and allowed_menu(link,host):links.append(link)
                official_media.update(linked_media(p))
                links.extend(x for x in official_media if x not in seen and x not in links)
            if items and (allowed_menu(final,host) or u in official_media and origin(final)==origin(u)):
                evidence.append((items,final,method))
        except (h.PageError,ValueError,OSError):continue
    if not evidence:return None,"menu missing, ambiguous, or inaccessible"
    # A separate page may have a different offer/price: don't combine.
    # If one source contains exactly the same offers plus more, use it.
    best=max(evidence,key=lambda e:len(e[0]))
    keys=lambda es:{json.dumps(x,sort_keys=True) for x in es}
    if any(not keys(e[0]).issubset(keys(best[0])) for e in evidence):return None,"conflicting menus; review"
    return record(*best),"confirmed"

def age(s):return v2.age(s)
def merge_specials(new,old):
    a,b=new.get("specials"),old.get("specials")
    if isinstance(b,dict) and (not isinstance(a,dict) or b.get("checked","")>a.get("checked","")):
        new["specials"]=b
    return new

def fresh(v):
    s=v.get("specials",{})
    return isinstance(s,dict) and s.get("status")=="verified" and 0<=age(s.get("checked"))<=45 and bool(s.get("items"))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output",required=True,type=Path)
    p.add_argument("--seed",type=Path,default=v2.HERE/"happy_hours_seed.json")
    p.add_argument("--max-checks",type=int,default=120)
    p.add_argument("--minutes",type=int,default=8)
    p.add_argument("--offline",action="store_true")
    a=p.parse_args();data=h.read(a.output,{})
    if not data.get("venues"):raise SystemExit("Missing happy-hour feed")
    venues=data["venues"];seed=h.read(a.seed,{}).get("venues",[])
    by_id={v["id"]:v for v in seed}
    for v in venues:
        old=by_id.get(v["id"]) or next((x for x in seed if v2.same_place(x,v)),{})
        merge_specials(v,old)
    audit_path=a.output.parent/"happy-hours-audit.json"
    audit=h.read(audit_path,{})
    state_path=a.output.parent/"happy-hours-menu-checks.json"
    checks=h.read(state_path,{})
    if not isinstance(checks,dict):checks={}
    current_ids={v["id"] for v in venues};checks={k:x for k,x in checks.items() if k in current_ids and isinstance(x,dict)}
    domains=Counter(origin(v.get("url","")) for v in venues)
    # Missing prices first, oldest attempt next, with retry cooldown.
    pending=[v for v in venues if v.get("activeEligible") is not False and age(checks.get(v["id"],{}).get("attempted")) >= (21 if fresh(v) else 5)]
    pending.sort(key=lambda v:(checks.get(v["id"],{}).get("attempted",""),fresh(v),v["id"]))
    web=v2.Web();start=time.monotonic();deadline=start+max(1,a.minutes)*60
    outcome=Counter()
    def task(v):
        try:return enrich(v,web,domains[origin(v.get("url",""))]>1)
        except Exception as e:
            # Fail one menu, not the existing working directory.
            return None,"menu check failed: "+type(e).__name__
    if not a.offline:
        pending=pending[:max(0,a.max_checks)]
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            for offset in range(0,len(pending),5):
                if time.monotonic()>deadline:break
                batch=pending[offset:offset+5]
                for v,(specials,status) in zip(batch,pool.map(task,batch)):
                    checks[v["id"]]={"attempted":TODAY,"status":status}
                    outcome[status]+=1
                    if specials:v["specials"]=specials
                    elif status.startswith("conflicting"):
                        v["specials"]={"status":"review","checked":TODAY,"items":[]}
                # Checkpoint completed batches; never lose existing schedules.
                h.write(a.output,data);h.write(state_path,checks)
    audit.update({"menuChecks":sum(outcome.values()),"menuChecksTotal":len(checks),"locationsWithDeals":sum(fresh(v) for v in venues),"verifiedDealItems":sum(len(v["specials"]["items"]) for v in venues if fresh(v)),"menuResults":dict(outcome)})
    h.write(a.output,data);h.write(state_path,checks);h.write(audit_path,audit)
    print(json.dumps({k:audit[k] for k in ("menuChecks","menuChecksTotal","locationsWithDeals","verifiedDealItems","menuResults")},indent=2))
if __name__=="__main__":main()
