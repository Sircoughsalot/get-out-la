#!/usr/bin/env python3
"""Independent, bounded enrichment of location-specific happy-hour menus.

Only explicitly scoped happy-hour menu items are published. Unpriced items
are labeled separately. No normal-menu guesses or directory scraping;
optional search uses a separately capped, opt-in API budget. The schedule/discovery feed remains authoritative for hours.
"""
from __future__ import annotations
import argparse
import concurrent.futures
import json
import os
import re
import tempfile
import time
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit, urlencode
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
HH_HEADING=re.compile(r"^(?:our\s+)?(?:happy\s*hour|golden hour|social hour|aperitivo hour|aperitif hour|reverse happy hour|late[- ]night happy hour|samba hour|power hour|hora feliz|hoppy hour|sunset hour|oyster hour|bar specials|late[- ]night specials)(?:\s+(?:menu|specials|food|drinks|hours))?\s*[:.]?$",re.I)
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
        if END.fullmatch(line) or OTHER_MENU.fullmatch(line) or re.match(r"^(?:late[- ]night|reverse)\s+happy hour",line,re.I):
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


# Strong menu context is required for bare numbers and missing prices.
# No arbitrary prose, calories, regular menus, or isolated ambiguous numbers.
SECTION=re.compile(r"^(food|food specials|eats?|bites|small plates|appetizers|snacks|cocktails|classic cocktails|craft cocktails|specialty cocktails|beer|draft beer|wines?|drinks|drink specials|mocktails|beverages)(?: menu)?$",re.I)
OTHER_MENU=re.compile(r"^(?:lunch|dinner|brunch|breakfast|all day|regular|dessert|kids|entrees|entrées|catering)(?:\b.*)?$",re.I)
NOT_ITEM=re.compile(r"\b(?:cal|calories|kcal|oz|grams|servings?|ingredients|served|available|choose|choice|enjoy|featuring|features|join|please|visit|ask|check|vary|selection|select|substitute|toppings?|gluten|vegetarian|restrictions|subject to|while supplies|football season|all day|last call|location|bar seating)\b",re.I)
def labeled_kind(line):
    m=SECTION.fullmatch(line)
    if not m:return ""
    if re.match(r"food|eat|bite|small plate|appetizer|snack",m[1],re.I):return "food"
    return kind(m[1],"drink")

def extract_menu_details(text):
    """Extend the explicit-price parser, requiring a coherent scoped list.

    Bare numbers need two or more consistent item/number rows in the same
    section. Unpriced names need repeated recognizable items; never treat a
    regular-menu section or description as a verified happy-hour offer.
    """
    explicit=extract_deals(text)
    if h.CLOSURE.search(text):return []
    sections=[];scope="";active=False;block=[];count=0
    lines=[display_name(x) for x in text.splitlines() if x.strip()]
    def flush():
        if scope and block:sections.append((scope,list(block)))
        block.clear()
    for i,line in enumerate(lines):
        if HH_HEADING.fullmatch(line):
            if re.search(r"late|reverse",line,re.I):return []
            if active and (sections or block):return explicit
            if not active:count+=1
            if count>1:return explicit
            active=True;scope="";continue
        if not active:continue
        if END.fullmatch(line) or OTHER_MENU.fullmatch(line) or re.match(r"^(?:late[- ]night|reverse)\s+happy hour",line,re.I):
            if v2.ALIAS.search(line):return []
            flush();active=False;continue
        category=labeled_kind(line)
        if category and not (i+1<len(lines) and re.fullmatch(rf"(?:{NUMBER}|{MONEY})",lines[i+1])):
            flush();scope=category;continue
        if not scope:continue
        if h.DAYTIME.search(h.flatten(line)) and h.RANGE.search(h.flatten(line)) and not re.search(r"[$%]",line):continue
        # A conditional item or section is not a generally applicable deal.
        if QUALIFIER.search(line):
            block.clear();scope="";continue
        block.append(line)
    flush()
    extra=[]
    for category,rows in sections:
        bare=[];unpriced=[];i=0
        while i<len(rows):
            line=rows[i];nxt=rows[i+1] if i+1<len(rows) else ""
            if NOT_ITEM.search(line) or parsed(line,category):
                i+=1;continue
            # Restrict adjacent bare values to short menu rows with a known
            # category/item signal; calories and quantities never qualify.
            m=re.fullmatch(rf"(.+?)[\s.·]+({NUMBER})",line)
            name=display_name(m[1]) if m else line
            number=m[2] if m else nxt if re.fullmatch(NUMBER,nxt) else None
            category_match=lambda n:kind(n)==category or category=="drink" and kind(n) in ("beer","wine","cocktail","drink")
            if number and valid_name(name) and not NOT_ITEM.search(name) and category_match(name):
                val=cents(number)
                if 100<=val<=5000:
                    bare.append(item(name,kind(name),priceCents=val))
                    i+=1 if m else 2
                    continue
            if valid_name(line) and not NOT_ITEM.search(line) and category_match(line) and not re.search(r"[$%\d]",nxt):
                unpriced.append(item(line,kind(line),priceUnavailable=True))
            i+=1
        if len(bare)>=2 and not any(re.search(r"^\s*calories?\s*$",x,re.I) for x in rows):extra+=bare
        # Require multiple short, recognizable items. An explicit menu price
        # or item listed elsewhere is not downgraded to a price-less record.
        if len(unpriced)>=2:extra+=unpriced
    return combine_items([explicit,extra]) or []

def combine_items(lists):
    """Merge non-overlapping food/drink evidence; reject price conflicts."""
    entries={}
    for items in lists:
        for row in items:
            key=h.normalized(row["name"]);prior=entries.get(key)
            if not prior:entries[key]=row;continue
            if row.get("priceUnavailable"):continue
            if prior.get("priceUnavailable"):entries[key]=row;continue
            fields=("priceCents","priceMaxCents","discountCents","discountPercent","offer","days")
            if any(row.get(k)!=prior.get(k) for k in fields):return None
    return list(entries.values())[:40]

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
            raw=v2.run_command(["pdftotext","-f","1","-l","12","-layout",str(p),"-"])
            deals=extract_menu_details(raw)
            if deals:return deals,raw,final,"PDF text"
            alternate=v2.run_command(["pdftotext","-f","1","-l","12","-raw",str(p),"-"])
            deals=extract_menu_details(alternate)
            if deals:return deals,alternate,final,"PDF raw text"
            v2.run_command(["pdftoppm","-f","1","-l","4","-scale-to","2000","-png",str(p),str(base/"menu")],timeout=20)
            images=sorted(base.glob("menu-*.png"))[:4]
        elif len(buf)<=v2.LIMITS["image"] and (buf.startswith((b"\x89PNG\r\n\x1a\n",b"\xff\xd8\xff")) or (buf[:4]==b"RIFF" and buf[8:12]==b"WEBP")):
            p=base/"menu.image";p.write_bytes(buf);images=[p]
        result=[];proof=[]
        for p in images:
            texts=[v2.run_command(["tesseract",str(p),"stdout","--psm",str(n)]) for n in (6,11)]
            a,b=map(extract_menu_details,texts)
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
    ranked=[]
    menu_page=bool(re.search(r"\b(?:menus?|happy hour|specials)\b",urlsplit(page.url).path.replace("-"," ").replace("_"," "),re.I))
    for u,label in v2.page_links(page,include_images=True):
        if not v2.MEDIA_EXT.search(u):continue
        if any(x in origin(u) for x in ("goldenbuzz.social","yelp.com","instagram.com","facebook.com")):continue
        hint=label+" "+urlsplit(u).path.replace("-"," ").replace("_"," ")
        if v2.ALIAS.search(hint):rank=0
        elif re.search(r"\b(?:specials?|menus?)\b",hint,re.I):rank=1
        elif menu_page and not re.search(r"logo|icon|hero|banner|social|sprite|thumbnail",hint,re.I):rank=2
        else:continue
        ranked.append((rank,u))
    return list(dict.fromkeys([u for _,u in sorted(ranked,key=lambda x:x[0])]+v2.d4.menu_media(page,v2)))[:8]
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

# The chain's official regional page expressly lists these locations and
# their weekday happy hour. The separate menu lists items, not individual
# prices. Restrict extraction to known item headings on that menu.
ISLANDS_ITEMS={
    "food":("Chips & Salsa","Cheddar Fries","Onion Rings","Beachside Sliders","Street Tacos","Spinach Artichoke Dip","Boneless Wings & Fries","Quesadilla","Tempura Green Beans","Tiki Tenders & Fries","Islands Nachitos"),
    "cocktail":("Mai Tai","Deep Blue Sea","Big Island Iced Tea","Moscow Mule","Hugo Spritz","Mangorita"),
    "drink":("Mango Mock-Arita","Zero Proof Paloma"),
    "beer":("Domestic Bottled Beer","Islands House Beer"),
    "wine":("Copper Ridge Cabernet","Copper Ridge Chardonnay"),
}
def islands_menu(text):
    if not re.search(r"happy hour schedule",text,re.I) or not re.search(r"(?m)^Eats$",text,re.I) or not re.search(r"(?m)^Drinks$",text,re.I):return []
    # Menu prices may be changed in the future. Never derive item prices
    # from a general price range or a calorie count on a description.
    lines={h.normalized(x.replace("™","").replace("®","")) for x in text.splitlines()}
    return [item(name,k,priceUnavailable=True) for k,names in ISLANDS_ITEMS.items() for name in names if h.normalized(name) in lines]

def tam_menu(text):
    if not re.search(r"happy hour",text,re.I) or not re.search(r"Monday\s*-\s*Friday 2 pm",h.flatten(text),re.I):return []
    labels={"Classic Cocktails":"cocktail","Wines":"wine","House Draft Beers":"beer","Rotating Draft Beers":"beer"}
    out=[]
    for line in text.splitlines():
        for label,k in labels.items():
            m=re.fullmatch(re.escape(label)+r"\s*"+MONEY,line.strip(),re.I)
            if m:out.append(item(label,k,priceCents=cents(m[1])))
        m=re.fullmatch(r"16\s*oz Pabst Blue Ribbon\s*"+MONEY,line.strip(),re.I)
        if m:out.append(item("Pabst Blue Ribbon (16 oz)","beer",priceCents=cents(m[1])))
    return unique(out)

def tabula_menu(text):
    # Explicit daily happy-hour sentence followed by named priced items.
    marker=re.search(r"happy hour EVERYDAY from 4p-6p\s+Features ([^\n]+)",text,re.I)
    if not marker:return []
    out=[]
    for line in marker[1].split(","):
        d=parsed(line.strip())
        if d:out.append(d)
    return unique(out)

def lalas_menu(text):
    marker=re.search(r"3\s*pm\s*-\s*6\s*pm Monday through Friday",h.flatten(text),re.I)
    if not marker:return []
    body=h.flatten(text)[marker.end():]
    body=re.split(r"\b(?:beverages|soda|soft drinks)\b",body,maxsplit=1,flags=re.I)[0][:1500]
    out=[]
    for label,k in (("draft beers","beer"),("chorizo","food"),("empanada","food"),("provoleta","food"),("potato quiche","food"),("garlic fries","food"),("croquettes","food"),("sautéed mushrooms","food")):
        m=re.search(r"\b"+re.escape(label)+r"\s*"+MONEY,body,re.I)
        if m:out.append(item(label.title(),k,priceCents=cents(m[1])))
    m=re.search(r"wines & sangria\s*"+MONEY+r"\s*-\s*"+MONEY,body,re.I)
    if m:out.append(item("Wines & sangria","wine",priceCents=cents(m[1]),priceMaxCents=cents(m[2])))
    return out

def enrich(v,web,shared=False,extra_urls=()):
    """Require official identity (address + venue) on a landing page. For a
    chain, additionally require branch-specific menu identity; never apply
    a central generic menu to all outposts by hostname."""
    home=v2.website(v.get("url","")) or next((v2.website(u) for u in extra_urls if v2.website(u)),"")
    if not home:return None,"official website unavailable"
    host=origin(home)
    # Only reuse a published participating-location offer after the existing
    # branch-aware schedule checker confirms this particular restaurant.
    if host=="eltorito.com" and v.get("name","").startswith("El Torito ") and h.regional_recheck(v,web)=="schedule reconfirmed":
        try:
            p=web.fetch("https://www.eltorito.com/special/happy-hour/")
            items=el_torito_tiers(p.text)
            if items and allowed_menu(p.url,host):return record(items,p.url,"official regional menu"),"confirmed"
        except h.PageError:pass
    if host=="islandsrestaurants.com" and h.regional_recheck(v,web)=="schedule reconfirmed":
        try:
            p=web.fetch("https://www.islandsrestaurants.com/menu/happy-hour/")
            items=islands_menu(p.text)
            if items and allowed_menu(p.url,host):return record(items,p.url,"official regional menu"),"confirmed"
        except h.PageError:pass
    if host=="lalasgrill.com" and h.regional_recheck(v,web)=="schedule reconfirmed":
        try:
            p=web.fetch("https://lalasgrill.com/menu.html")
            items=lalas_menu(p.text)
            if items and allowed_menu(p.url,host):return record(items,p.url,"official regional menu"),"confirmed"
        except h.PageError:pass
    links=[];official_media=set()
    for u in (v.get("specials",{}).get("sourceUrl"),v.get("menuUrl"),*extra_urls,v.get("sourceUrl"),home):
        if u and allowed_menu(u,host) and u not in links:links.append(u)
    if host=="tabularasabar.com":links.append("https://www.tabularasabar.com/welcome")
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
    while links and pages<10:
        u=links.pop(0)
        if u in seen:continue
        seen.add(u);pages+=1
        try:
            if v2.MEDIA_EXT.search(u) or u in official_media:
                if media>=4 or not corroborated:continue
                media+=1;items,raw,final,method=read_media(u,web)
                if shared and not v2.matches_page(v,type("Page",(),{"text":raw})()):continue
            else:
                p=web.fetch(u);raw=p.text;final=p.url;method="official structured menu" if getattr(p,"structured_menu",False) else "official HTML"
                if not allowed_menu(p.url,host):continue
                identified=v2.matches_page(v,p)
                if not identified and (shared or not corroborated):continue
                if identified:corroborated=True
                if h.CLOSURE.search(raw):return None,"conflicting or suspended menu; review"
                items=north_italia_menu(raw) if host=="northitalia.com" and identified else extract_menu_details(raw)
                if host=="lawrysonline.com" and "tam-o-shanter" in p.url and identified:
                    items=combine_items([items,tam_menu(raw)]) or []
                if host=="tabularasabar.com" and identified:
                    items=combine_items([items,tabula_menu(raw)]) or []
                for link in v2.menu_links(p):
                    if link not in seen and link not in links and allowed_menu(link,host):links.append(link)
                official_media.update(linked_media(p))
                links.extend(x for x in official_media if x not in seen and x not in links)
            if items and (allowed_menu(final,host) or u in official_media and origin(final)==origin(u)):
                # An explicitly different published schedule could describe a
                # different menu/session. Do not assign its prices universally.
                wins,why=v2.extract_schedule(raw)
                if wins and v.get("windows") and h.signature(wins)!=h.signature(v["windows"]):continue
                if why=="conflicting or multiple schedules":continue
                evidence.append((items,final,method))
        except (h.PageError,ValueError,OSError):continue
    if not evidence:return None,"menu missing, ambiguous, or inaccessible"
    # Separate food and drink menus can complement each other. Any conflicting
    # price on an identically named item blocks automatic publication.
    best=max(evidence,key=lambda e:len(e[0]))
    items=combine_items([best[0]]+[e[0] for e in evidence if e is not best])
    if items is None:return None,"conflicting menus; review"
    return record(items,best[1],best[2] if len(evidence)==1 else "combined official menus"),"confirmed"

def age(s):return v2.age(s)
def merge_specials(new,old):
    a,b=new.get("specials"),old.get("specials")
    if isinstance(b,dict) and (not isinstance(a,dict) or (b.get("checked","")>a.get("checked","") or b.get("checked")==a.get("checked") and b.get("status")=="review")):
        new["specials"]=b
    return new

def fresh(v):
    s=v.get("specials",{})
    return isinstance(s,dict) and s.get("status")=="verified" and 0<=age(s.get("checked"))<=45 and bool(s.get("items"))

def has_price(item):
    return any(item.get(k) for k in ("priceCents","discountCents","discountPercent","offer"))

def priced(v):
    return fresh(v) and any(has_price(x) for x in v["specials"]["items"])

def search_menu(v,web,key,host):
    query=f'{v["name"]} {v["address"]} happy hour menu site:{host}'
    url="https://api.search.brave.com/res/v1/web/search?"+urlencode({"q":query[:550],"count":5,"country":"US","search_lang":"en"})
    raw,_,_=web.download(url,limit=1_000_000,timeout=15,robots=False,headers={"X-Subscription-Token":key,"Accept":"application/json"})
    return [u for r in json.loads(raw).get("web",{}).get("results",[]) if (u:=h.canonical(r.get("url",""))) and allowed_menu(u,host)][:5]

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output",required=True,type=Path)
    p.add_argument("--seed",type=Path,default=v2.HERE/"happy_hours_seed.json")
    p.add_argument("--max-checks",type=int,default=160)
    p.add_argument("--minutes",type=int,default=12)
    p.add_argument("--offline",action="store_true")
    p.add_argument("--search-budget",type=int,default=0,choices=range(21),metavar="0–20")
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
    pending=[v for v in venues if v.get("activeEligible") is not False and age(checks.get(v["id"],{}).get("attempted")) >= (21 if priced(v) else 3)]
    pending.sort(key=lambda v:(checks.get(v["id"],{}).get("attempted",""),v["id"]))
    # Reserve one slot per five for existing priced menus, so retries of
    # missing prices don't starve previously verified menus.
    missing=[v for v in pending if not priced(v)]
    existing=[v for v in pending if priced(v)]
    pending=[]
    while missing or existing:
        pending.extend(missing[:4]);del missing[:4]
        pending.extend(existing[:1]);del existing[:1]
    web=v2.Web();start=time.monotonic();deadline=start+max(1,a.minutes)*60
    outcome=Counter()
    search_key=os.environ.get("BRAVE_SEARCH_API_KEY","")
    search_count=0;search_leads=[]
    registry=v2.Registry(h.read(a.output.parent/"happy-hours-candidates.json",{}).get("candidates",[]))
    def task(v):
        try:
            lead=registry.find(v)
            return enrich(v,web,domains[origin(v.get("url",""))]>1,[lead["url"]] if lead and lead.get("url") else [])
        except Exception as e:
            # Fail one menu, not the existing working directory.
            return None,"menu check failed: "+type(e).__name__
    if not a.offline:
        pending=pending[:max(0,a.max_checks)]
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            for offset in range(0,len(pending),6):
                if time.monotonic()>deadline-(min(120,max(1,a.minutes)*15) if search_key and a.search_budget else 0):break
                batch=pending[offset:offset+6]
                for v,(specials,status) in zip(batch,pool.map(task,batch)):
                    checks[v["id"]]={"attempted":TODAY,"status":status}
                    outcome[status]+=1
                    if specials:v["specials"]=specials
                    elif status.startswith("conflicting"):
                        v["specials"]={"status":"review","checked":TODAY,"items":[]}
                    if not priced(v) and not status.startswith("conflicting"):search_leads.append(v)
                    v["menuCheck"]={"attempted":TODAY,"status":status}
                # Checkpoint completed batches; never lose existing schedules.
                h.write(a.output,data);h.write(state_path,checks)
        # Optional search results are URL leads only. Restrict to existing
        # corroborated official domains; never copy third-party menu text.
        for v in search_leads:
            if not search_key or search_count>=a.search_budget or time.monotonic()>deadline:break
            try:
                lead=registry.find(v)
                official_home=v2.website(v.get("url","")) or (lead or {}).get("url","")
                if not official_home:continue
                search_count+=1
                official=search_menu(v,web,search_key,origin(official_home))
                if lead and lead.get("url"):official.append(lead["url"])
                if not official:continue
                special,status=enrich(v,web,domains[origin(v.get("url",""))]>1,official)
                if special and (not fresh(v) or any(has_price(x) for x in special["items"])):v["specials"]=special
                elif status.startswith("conflicting"):v["specials"]={"status":"review","checked":TODAY,"items":[]}
                v["menuCheck"]={"attempted":TODAY,"status":status}
                checks[v["id"]]=v["menuCheck"]
                outcome["search: "+status]+=1
                h.write(a.output,data);h.write(state_path,checks)
            except Exception:outcome["search failed"]+=1
    audit.update({"menuSearchRequests":search_count,"locationsWithPrices":sum(priced(v) for v in venues),"locationsWithUnpricedItemsOnly":sum(fresh(v) and not priced(v) for v in venues),"verifiedPricedItems":sum(sum(has_price(x) for x in v["specials"]["items"]) for v in venues if fresh(v)),"menuChecks":sum(outcome.values()),"menuChecksTotal":len(checks),"locationsWithDeals":sum(fresh(v) for v in venues),"verifiedDealItems":sum(len(v["specials"]["items"]) for v in venues if fresh(v)),"menuResults":dict(outcome)})
    h.write(a.output,data);h.write(state_path,checks);h.write(audit_path,audit)
    print(json.dumps({k:audit[k] for k in ("menuChecks","menuChecksTotal","locationsWithDeals","locationsWithPrices","locationsWithUnpricedItemsOnly","verifiedPricedItems","verifiedDealItems","menuSearchRequests","menuResults")},indent=2))
if __name__=="__main__":main()
