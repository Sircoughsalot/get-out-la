"""V4 helpers: conservative, bounded first-party discovery and public menu data.
No search engine scraping. Domain probes are hypotheses, never verified listings.
All HTTP requests use the existing robots-aware client.
"""
from __future__ import annotations
import json
import re
from collections import Counter, defaultdict, deque
from urllib.parse import urlsplit, urljoin
from lxml import html, etree

GENERIC_LINK=re.compile(r"^(?:(?:go to|visit|official|view|restaurant)\s+)?(?:the\s+)?(?:official\s+)?website\b|^info$",re.I)
NO_VENUE=re.compile(r"\b(?:school|cafeteria|hospital|market|grocery|liquor store|convenience|commissary|day care|daycare|mobile food|food truck|warehouse| vending|retirement|donut|doughnut|bakery|coffee shop|ice cream)\b",re.I)
AREA_ALIASES={"downtown":"downtown la","downtown los angeles":"downtown la","silverlake":"silver lake","northhollywood":"north hollywood","noho":"north hollywood","west la":"west los angeles","shermans oaks":"sherman oaks","marina del rey":"marina del rey"}
MEDIA_HINT=re.compile(r"\b(?:happy hours?|social hours?|golden hours?|menus?|specials?|aperitivo|drinks?|cocktails?)\b",re.I)

def area_key(area, norm):
    key=norm(area)
    return AREA_ALIASES.get(key,key)

def coverage_key(v,norm):
    return area_key(v.get("area",""),norm)

def prioritized(items,coverage,last,limit,v2):
    """60% of each run directed to sparse, relevant areas; remaining 40%
    rotates countywide. No physical location is counted twice."""
    groups=defaultdict(list)
    for v in items:groups[coverage_key(v,v2.NORMAL)].append(v)
    counts=Counter()
    for area,n in coverage.items():counts[area_key(area,v2.NORMAL)]+=n
    for group in groups.values():
        group.sort(key=lambda v:(last.get(v["id"],{}).get("attempted",""),-v.get("priority",0),v["id"]))
    queues={a:deque(g) for a,g in groups.items()}
    out=[];rounds=Counter()
    limit=max(0,limit)
    while queues and len(out)<limit:
        focus=len(out)%5<3
        targets=[a for a in queues if v2.d3.priority_area(a,v2) and counts[a]<8]
        area=min(targets if focus and targets else queues,
                 key=lambda a:(rounds[a],counts[a],a))
        out.append(queues[area].popleft());rounds[area]+=1
        if not queues[area]:del queues[area]
    return out

def dom(raw):
    try:return html.fromstring(raw[:8_000_000])
    except (ValueError,TypeError,etree.ParserError):return None

def text_of(node):
    if node is None:return ""
    return " ".join(" ".join(node.itertext()).split())

def scope_links(page,v2):
    """Return official outbound URLs with local card text, NOT whole-directory
    association. Each candidate must match name and address in the same card,
    or be matched directly on the first-party website by the resolver."""
    root=dom(getattr(page,"raw_html",""))
    if root is None:return []
    out=[]
    for a in root.xpath("//a[@href]")[:5000]:
        try:u=v2.website(urljoin(page.url,a.get("href","")))
        except (ValueError,TypeError):continue
        if not u or v2.d3.host(u)==v2.d3.host(page.url):continue
        label=text_of(a)
        if re.search(r"\b(?:reserve|book|order|ticket|subscribe|directions|careers)\b",label,re.I):continue
        if not label and not a.get("aria-label"):continue
        scopes=[]
        for node in [a,*list(a.iterancestors())[:6]]:
            t=text_of(node)
            if len(t)>3000:break
            if len(t)>=25:scopes.append(t)
        if scopes:out.append((u,label or a.get("aria-label",""),scopes))
    return out

def directory_associate(registry,page,v2,area=""):
    """Match local directory cards to exact address/name. Ambiguous generic
    links are not attached. Name-only leads are kept separately for a later
    first-party identity check, not published or marked as websites."""
    numbers=defaultdict(list)
    for c in registry.items.values():
        if not c.get("url") and v2.building_key(c):
            numbers[v2.building_key(c).split()[0]].append(c)
    linked=0;hints=0
    for u,label,scopes in scope_links(page,v2):
        for s in scopes:
            poss={c["id"]:c for n in set(re.findall(r"\b\d{1,6}\b",s)) for c in numbers.get(n,[])}
            matches=[]
            for c in poss.values():
                # City/ZIP may be absent from a district card; require the
                # exact address and name, plus known district if so.
                probe=type("Page",(),{"text":s,"url":page.url})()
                if v2.matches_page(c,probe) or (area and area_key(c["area"],v2.NORMAL)==area_key(area,v2.NORMAL) and v2.matches_page(c,probe,False)):
                    matches.append(c)
            if len(matches)==1:
                c=matches[0]
                if not c.get("url") and (GENERIC_LINK.search(label) or v2.name_key(c) in v2.NORMAL(label) or v2.name_key(c).replace(" ","") in v2.NORMAL(urlsplit(u).hostname).replace(" ","")):
                    # Keep URL as a hint until first-party address corroboration.
                    urls=c.setdefault("websiteHints",[])
                    if u not in urls and len(urls)<5:urls.append(u);hints+=1
                    c["priority"]=max(c.get("priority",0),6)
                    break
    return linked,hints

def domain_hypotheses(c,v2):
    """Small direct-domain probe set for distinctive business names. Never
    treat DNS, a matching domain name, or a search snippet as identity."""
    name=v2.name_key(c);words=name.split()
    if NO_VENUE.search(name) or len(words)>5 or not 5<=len(name)<=45:return []
    s="".join(words)
    if len(s)<6 or len(s)>40 or s.isdigit():return []
    if s in {"restaurant","restaurants","restaurantbar","barandgrill","thebar","thegrill","sportsbar","kitchen","foodcourt"}:return []
    city=v2.NORMAL(v2.city_of(c)).replace(" ","")
    suffix="la" if city=="losangeles" else city
    return list(dict.fromkeys([f"https://{s}.com/",f"https://{s}{suffix}.com/"])) if not s.endswith(suffix) else [f"https://{s}.com/"]

def candidate_urls(c,known,v2):
    urls=[u for u in c.get("websiteHints",[]) if v2.website(u)]
    # Same distinctive brand + a previously corroborated domain can be a
    # lead, but the new branch still must corroborate its own address.
    urls+=known.get(v2.name_key(c),[])[:2]
    return list(dict.fromkeys(urls+domain_hypotheses(c,v2)))[:4]

def resolve_website(c,web,known,v2):
    """Exactly identify name + address + ZIP/city; probe up to four URLs
    and at most two explicit contact/location links. Never publish here."""
    for u in candidate_urls(c,known,v2):
        try:
            p=web.fetch(u)
            if not v2.website(p.url):continue
            if v2.matches_page(c,p):return p.url,"corroborated official website"
            if not re.search(r"\b"+re.escape(v2.name_key(c))+r"\b",v2.NORMAL(p.text)):continue
            links=[x for x,label in v2.page_links(p) if v2.d3.host(x)==v2.d3.host(p.url) and re.search(r"\b(?:contact|locations?|visit|about|find us)\b",label+" "+urlsplit(x).path.replace("-"," "),re.I)]
            for link in list(dict.fromkeys(links))[:2]:
                try:
                    q=web.fetch(link)
                    if v2.matches_page(c,q):return q.url,"corroborated official website"
                except v2.h.PageError:continue
        except v2.h.PageError:continue
    return "","no corroborated official website"

def json_menu_fragments(raw):
    """Read only structured, publicly delivered HTML/JSON hydration data.
    Do not execute JS, query private APIs, or treat arbitrary prices as deals.
    A single explicitly labeled happy-hour object may supply HTML/menu text.
    Reject ambiguous multi-location objects and unscoped numeric prices.
    """
    if not re.search(r"application/(?:ld\+)?json|__NEXT_DATA__|__NUXT_DATA__",raw,re.I):return []
    root=dom(raw)
    if root is None:return []
    fragments=[]
    def flatten(value,depth=0):
        if depth>8:return ""
        if isinstance(value,str):
            if "<" in value and ">" in value:
                p=dom(value)
                if p is not None:
                    for element in p.xpath("//script|//style"):element.drop_tree()
                    return "\n".join(t.strip() for t in p.itertext() if t.strip())
            return value[:20000]
        if isinstance(value,list):return "\n".join(flatten(x,depth+1) for x in value[:100])
        if isinstance(value,dict):
            # Item fields are kept on one line for the menu parser.
            n=value.get("name") or value.get("title")
            price=value.get("price") or value.get("priceText")
            if isinstance(n,str) and isinstance(price,str) and re.search(r"\$\s*\d",price):
                return n+" "+price
            return "\n".join(flatten(x,depth+1) for k,x in value.items() if k.lower() in {"title","name","heading","label","description","content","text","html","body","items","sections","children","menu","hours","schedule","days","time","price","pricetext"})
        return ""
    def walk(obj,depth=0):
        if depth>16:return
        if isinstance(obj,list):
            for x in obj[:500]:walk(x,depth+1)
        elif isinstance(obj,dict):
            label=" ".join(str(obj.get(k,"")) for k in ("title","name","heading","label"))
            if re.search(r"\b(?:happy hours?|social hours?|golden hours?|aperitivo hours?)\b",label,re.I) and not any(k in obj for k in ("locations","branches","restaurants")):
                f=flatten(obj)
                if 20<=len(f)<=30000:fragments.append(f)
                return
            for x in obj.values():
                if isinstance(x,(dict,list)):walk(x,depth+1)
    for tag in root.xpath("//script[@type='application/json' or @type='application/ld+json' or @id='__NEXT_DATA__' or @id='__NUXT_DATA__']")[:30]:
        s=tag.text or ""
        if len(s)>2_000_000:continue
        try:walk(json.loads(s))
        except (ValueError,TypeError,RecursionError):continue
    # Do not combine distinct menu objects that may describe different branches.
    return list(dict.fromkeys(fragments))[:8]

def menu_media(page,v2):
    """Recognize linked PDFs, embedded PDF viewers, lazy-load images and
    explicit menu files hosted on CDNs. Links must originate on an already
    corroborated venue page; arbitrary unrelated third-party HTML is excluded."""
    root=dom(getattr(page,"raw_html",""))
    out=[]
    if root is None:return out
    for node in root.xpath("//a[@href]|//img|//iframe|//embed|//object|//source")[:2500]:
        attrib=node.attrib
        label=" ".join((text_of(node),attrib.get("alt",""),attrib.get("title",""),attrib.get("aria-label","")))
        for key in ("href","src","data","data-src","data-original","data-lazy-src"):
            raw=attrib.get(key)
            if not raw:continue
            try:u=v2.h.canonical(urljoin(page.url,raw))
            except (ValueError,TypeError):continue
            if not u or any(v2.d3.host(u)==x or v2.d3.host(u).endswith("."+x) for x in v2.SKIP_DOMAINS):continue
            path=urlsplit(u).path.replace("-"," ").replace("_"," ")
            is_media=bool(v2.MEDIA_EXT.search(u) or attrib.get("type","").lower()=="application/pdf")
            if is_media and (MEDIA_HINT.search(label+" "+path) or MEDIA_HINT.search(urlsplit(page.url).path.replace("-"," "))):
                if not re.search(r"\b(?:logo|icon|banner|hero|sprite|social)\b",path,re.I):out.append(u)
    return list(dict.fromkeys(out))[:8]
