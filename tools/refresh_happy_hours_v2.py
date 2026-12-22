#!/usr/bin/env python3
"""GET OUT LA Happy Hours V3. Conservative, multi-source, recurring schedule ingester.

Requires Python 3.12; Poppler and Tesseract expand menu coverage. No paid
API is required. Optional web search only runs with explicit budget + key.
Do not publish submitted personal data, owner or mailing address information.
"""
from __future__ import annotations
import argparse
import concurrent.futures
import datetime as dt
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from collections import Counter, defaultdict, deque
from pathlib import Path
from urllib.parse import urlencode, urlsplit, urljoin
from urllib.request import Request
from urllib.error import HTTPError
from urllib.robotparser import RobotFileParser
import refresh_happy_hours as h
import happy_hour_discovery_v3 as d3
import happy_hour_discovery_v4 as d4

HERE=Path(__file__).resolve().parent
TODAY=h.TODAY
NORMAL=h.normalized
ALIAS=re.compile(r"\b(?:reverse happy hours?|late[- ]night happy hours?|happy hours?|golden hours?|social hours?|aperitivo hours?|aperitif hours?|oyster hours?|wine hours?|hoppy[\"”]? hours?|hora feliz|sunset hours?|power hours?|late[- ]night (?:hours?|specials)|samba hours?|bar specials|food and drink specials|late[- ]night specials)\b",re.I)
OFFER=re.compile(r"\b(?:specials?|discounts?|deals?|prices?|cocktails?|drinks?|wine|oysters?|beer|bites?|menu|appetizers?)\b|\$\s*\d",re.I)
STREET_MAP=dict(street="st",avenue="ave",boulevard="blvd",drive="dr",road="rd",place="pl",highway="hwy",parkway="pkwy",north="n",south="s",west="w",east="e",suite="ste",court="ct",lane="ln")
SKIP_DOMAINS={"facebook.com","instagram.com","yelp.com","tripadvisor.com","doordash.com","ubereats.com","grubhub.com","toasttab.com","opentable.com","maps.google.com","google.com","linktr.ee","tiktok.com","twitter.com","x.com","youtube.com","linkedin.com","pinterest.com","everyhappyhour.com","hourhound.app","goldenbuzz.social","eventbrite.com","resy.com","tock.com","visitlongbeach.com","downtownla.com","santamonica.com","downtownsm.com","netlify.com","apple.com","play.google.com","abc.ca.gov"}
SKIP_DOMAINS.update({"10spot.app","spotd.biz","hollywoodpartnership.com","visitpasadena.com","explorehollywood.com","discoverlosangeles.com","oldpasadena.org","visitburbank.com","downtownculvercity.com","visitwesthollywood.com"})
MEDIA_EXT=re.compile(r"\.(pdf|png|jpe?g|webp)(?:$|[?#])",re.I)
LIMITS={"pdf":12_000_000,"image":6_000_000}
MAX_QUEUE=65000

def clean(value,limit=180):
    return re.sub(r"\s+"," ",str(value or "")).strip()[:limit]

def website(u):
    u=h.canonical(clean(u,1500))
    if not u:return ""
    domain=urlsplit(u).hostname.removeprefix("www.")
    if any(domain==x or domain.endswith("."+x) for x in SKIP_DOMAINS):return ""
    if MEDIA_EXT.search(u):return ""
    return u

def city_of(v):
    if v.get("city"):return clean(v["city"])
    parts=[p.strip() for p in v.get("address","").split(",")]
    return parts[-2] if len(parts)>=3 and re.match(r"^(?:CA|California)\b",parts[-1],re.I) else clean(v.get("area",""))

def street_key(s):
    s=NORMAL(s.split(",")[0])
    return " ".join(STREET_MAP.get(x,x) for x in s.split())

def building_key(v):
    address=re.split(r"\s*#\s*\w+",v.get("address","").split(",")[0],1)[0]
    s=street_key(address)
    return re.split(r"\b(?:ste|suite|unit|apt|floor|fl)\b",s,1)[0].strip()

def zip_of(v):
    z=re.search(r"\b(9\d{4})(?:-\d{4})?\s*$",v.get("address",""))
    return z[1] if z else ""

def name_key(v):
    name=NORMAL(v.get("brandName") or v.get("name",""))
    # Seed lists append a neighborhood to common brand names.
    area=NORMAL(v.get("area",""))
    if area and name.endswith(" "+area):name=name[:-(len(area)+1)]
    return re.sub(r"\b(?:llc|inc|corp|corporation|ltd)\b","",name).strip()

MANUAL_ALIASES={NORMAL(alias):NORMAL(name) for names in [
    ("Club Tee Gee","Tee Gee"),("Backstage Bar & Grill","Backstage Bar","Backstage Bar and Grill","Backstage"),
    ("FIG Restaurant","FIG"),("The Brixton","Brixton"),("The Chestnut Club","Chestnut Club"),
    ("The Upper West","Upper West"),("Tiato Kitchen & Venue","Tiato","Tiato Kitchen and Venue")
] for name in names[:1] for alias in names}

def same_name(a,b):
    x,y=(MANUAL_ALIASES.get(k,k) for k in (name_key(a),name_key(b)))
    if not x or not y:return False
    if x==y or x.replace(" ","")==y.replace(" ",""):return True
    # Permit a short, unmistakable brand + venue descriptor; no fuzzy
    # geographic joins and no one-word generic brand matching.
    short,long=sorted([x,y],key=len)
    return len(short)>=6 and len(short.split())>=2 and long.startswith(short+" ") and len(long.split())-len(short.split())<=3

def same_place(a,b):
    if not building_key(a) or building_key(a)!=building_key(b) or not same_name(a,b):return False
    za,zb=zip_of(a),zip_of(b)
    if za and zb:return za==zb
    return NORMAL(city_of(a))==NORMAL(city_of(b))


def excluded_location(v, exclusions):
    """A verified closure is scoped to its business AND physical address.
    An old menu or a third-party listing cannot reopen that business."""
    for x in exclusions:
        if not building_key(v) or building_key(v)!=building_key(x):continue
        za,zb=zip_of(v),zip_of(x)
        if (za and zb and za!=zb) or (not (za and zb) and NORMAL(city_of(v))!=NORMAL(city_of(x))):continue
        a=urlsplit(v.get("url","")).hostname
        b=urlsplit(x.get("url","")).hostname
        exact_host=bool(a and b and a.removeprefix("www.")==b.removeprefix("www."))
        # Allow an added generic descriptor on the same named business.
        n,m=name_key(v),name_key(x)
        if same_name(v,x) or exact_host or (len(m.split())>=2 and n.startswith(m+" ")):return True
    return False

def candidate(name,street,city,zip="",url="",source="",area="",osm=None,priority=0):
    name,street,city=map(clean,(name,street,city))
    if not(name and city and re.match(r"^\d",street)):return None
    z=re.search(r"\b9\d{4}\b",str(zip))
    addr=f"{street}, {city}, CA"+(" "+z[0] if z else "")
    item={"name":name.title() if name.isupper() else name,"area":clean(area) or (city.title() if city.isupper() else city),"city":city.title() if city.isupper() else city,"address":addr,"url":website(url),"sources":[source] if source else [],"priority":priority}
    item["id"]="hh-v2-"+hashlib.sha256((NORMAL(name)+"|"+street_key(street)+"|"+NORMAL(city)).encode()).hexdigest()[:20]
    if osm:item["osm"]=osm
    return item

class Registry:
    def __init__(self,items=()):
        self.items={};self.by_street=defaultdict(list)
        for item in items:self.add(item)
    def find(self,v):
        return next((x for x in self.by_street.get(building_key(v),[]) if same_place(x,v)),None)
    def add(self,v):
        if not isinstance(v,dict) or not v.get("id") or not v.get("name") or not building_key(v):return
        v=dict(v);v["url"]=website(v.get("url",""));v["sources"]=list(dict.fromkeys(v.get("sources",[])))
        old=self.items.get(v["id"]) or self.find(v)
        if old:
            old["sources"]=sorted(set(old.get("sources",[])+v["sources"]))
            if not old.get("url") and v.get("url"):old["url"]=v["url"]
            if v.get("osm"):old["osm"]=v["osm"]
            if v.get("websiteHints"):old["websiteHints"]=list(dict.fromkeys(old.get("websiteHints",[])+v["websiteHints"]))[:5]
            if v.get("websiteAttempt") and not old.get("websiteAttempt"):old["websiteAttempt"]=v["websiteAttempt"]
            if v.get("brandName"):old["brandName"]=v["brandName"]
            old["priority"]=max(old.get("priority",0),v.get("priority",0))
            if v.get("area") and NORMAL(v["area"])!=NORMAL(city_of(v)):old["area"]=v["area"]
            return old
        if len(self.items)>=MAX_QUEUE:return
        self.items[v["id"]]=v;self.by_street[building_key(v)].append(v)
        return v

class ExtendedHTML(h.HTML):
    def __init__(self,raw,url):
        self.raw_html=raw;self.images=[];super().__init__(raw,url)
    def handle_starttag(self,tag,attrs):
        if tag=="img":
            a=dict(attrs);src=a.get("data-src") or a.get("src");alt=a.get("alt") or ""
            # HTMLParser returns None for bare attributes (e.g. <img alt>).
            # Malformed URL attributes must not prevent parsing the page.
            if isinstance(src,str) and src.strip():
                try:self.images.append((urljoin(self.url,src),alt))
                except (TypeError,ValueError):pass
        elif tag=="a":
            # The inherited parser uses urljoin directly; normalize missing
            # or malformed hrefs to an inert self-link.
            href=dict(attrs).get("href")
            try:resolved=urljoin(self.url,href) if isinstance(href,str) else ""
            except (TypeError,ValueError):resolved=""
            attrs=[(k,v) for k,v in attrs if k!="href"]+[("href",resolved)]
        super().handle_starttag(tag,attrs)

def page_links(page,include_images=False):
    """Yield normalized, safe-to-inspect link pairs from HTML/image sources.
    An empty label is valid; the URL path may identify a happy-hour menu.
    This does not change the downstream domain/robots/identity checks."""
    entries=list(getattr(page,"links",None) or [])
    if include_images:entries.extend(getattr(page,"images",None) or [])
    for entry in entries:
        if not isinstance(entry,(tuple,list)) or len(entry)!=2:continue
        url,label=entry
        if not isinstance(url,str):continue
        u=h.canonical(url)
        if not u:continue
        yield u,label if isinstance(label,str) else ""

class Web(h.Web):
    def __init__(self):
        super().__init__();self.blocked={}
    def download(self,url,limit=1_800_000,timeout=18,robots=True,headers=None):
        u=h.public_host(url);host=urlsplit(u).hostname.removeprefix("www.")
        with self.hostlock(host):
            if host in self.blocked:raise h.PageError(self.blocked[host])
            if robots:
                if host not in self.robots:
                    robots_url="https://"+urlsplit(u).hostname+"/robots.txt"
                    p=RobotFileParser();p.set_url(robots_url)
                    try:raw,_=self.raw(robots_url,350_000);p.parse(raw.splitlines())
                    except h.PageError as e:
                        if str(e) in ("HTTP 404","HTTP 410"):p.parse([])
                        else:
                            self.blocked[host]="robots unavailable or restricted"
                            raise h.PageError(self.blocked[host]) from e
                    self.robots[host]=p
                p=self.robots[host]
                if not p.can_fetch(h.BOT,u):raise h.PageError("robots disallows")
                delay=max(1.2,p.crawl_delay(h.BOT) or 0)
                if delay>20:raise h.PageError("crawl delay exceeds budget")
            else:delay=1.2 # documented public data/API endpoints only
            time.sleep(max(0,delay-(time.monotonic()-self.last.get(host,0))))
            self.last[host]=time.monotonic()
            req=Request(u,headers={"User-Agent":h.AGENT,"Accept":"*/*",**(headers or {})})
            try:
                with h.OPENER.open(req,timeout=timeout) as r:
                    final=r.geturl()
                    if robots and not p.can_fetch(h.BOT,final):raise h.PageError("redirect restricted by robots")
                    n=r.headers.get("Content-Length")
                    if n and n.isdigit() and int(n)>limit:raise h.PageError("response too large")
                    buf=r.read(limit+1)
                    if len(buf)>limit:raise h.PageError("response too large")
                    return buf,final,r.headers.get_content_type()
            except HTTPError as e:
                if e.code in (401,403,429):self.blocked[host]="HTTP "+str(e.code)
                raise h.PageError("HTTP "+str(e.code)) from e
            except (OSError,ValueError) as e:raise h.PageError("request unavailable") from e
    def fetch(self,url):
        u=h.canonical(url)
        if not u:raise h.PageError("invalid website")
        with self.lock:
            cached=self.pages.get(u)
        if isinstance(cached,Exception):raise cached
        if cached:return cached
        try:
            buf,final,kind=self.download(u,limit=8_000_000,timeout=15)
            if kind not in ("text/html","application/xhtml+xml","text/plain"):raise h.PageError("not an HTML page")
            page=ExtendedHTML(buf.decode("utf-8",errors="replace"),final)
            # Public server-delivered JSON menu objects, not arbitrary script execution.
            fragments=d4.json_menu_fragments(page.raw_html)
            if len(fragments)==1:
                page.text+="\n"+fragments[0]
                page.structured_menu=True
            if len(page.text)<40 and not page.links:raise h.PageError("empty or unsupported page")
        except h.PageError as e:
            with self.lock:self.pages[u]=e
            raise
        with self.lock:self.pages[u]=page
        return page

def parse_abc(payload,types):
    """Published fixed-width 460-character records. Only DBA and premises
    fields are retained. Never ingest private ownership/mailing fields."""
    out=[];malformed=0;seen=0
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        files=[f for f in z.infolist() if not f.is_dir()]
        if not files or sum(f.file_size for f in files)>300_000_000:raise ValueError("ABC archive too large or empty")
        file=max(files,key=lambda f:f.file_size)
        with z.open(file) as stream:
            for line in stream:
                line=line.rstrip(b"\r\n")
                if not line:continue
                if len(line)%460:malformed+=1;continue
                for i in range(0,len(line),460):
                    r=line[i:i+460].decode("latin-1")
                    seen+=1
                    typ=r[:2];status=r[13:21].strip().upper();county=r[437:453].strip().upper()
                    if typ not in types or status!="ACTIVE" or county not in {"LOS ANGELES","LOS ANGELES CO","LOS ANGELES CNTY"}:continue
                    dba=r[250:300].strip();street=r[113:163].strip()
                    # Street address 2 often contains suite/Unit designation.
                    unit=r[163:213].strip()
                    if unit and re.match(r"^(?:STE|SUITE|UNIT|#|FL|FLOOR)\b|^#",unit,re.I):street+=" "+unit
                    v=candidate(dba,street,r[213:238].strip(),r[240:250].strip(),source="abc",priority=5 if typ in {"47","48"} else 3)
                    if v:out.append(v)
    if seen<1 or (malformed and not out):raise ValueError("ABC fixed-width layout not recognized")
    return out,{"records":seen,"malformedLines":malformed}

def abc_source(web,config):
    buf,_,_=web.download(config["url"],limit=100_000_000,timeout=90,robots=True)
    return parse_abc(buf,set(config["licenseTypes"]))

COUNTY_FIELDS="ObjectID,USER_FACILITY_NAME,USER_FACILITY_ADDRESS,USER_FACILITY_CITY,USER_FACILITY__STATE,USER_FACILITY_ZIP,URL,Nbrhd"
def county_row(a):
    if str(a.get("USER_FACILITY__STATE","CA")).upper() not in {"CA","CALIFORNIA",""}:return None
    z=a.get("USER_FACILITY_ZIP","")
    try:z=str(int(z))
    except (TypeError,ValueError):pass
    return candidate(a.get("USER_FACILITY_NAME"),a.get("USER_FACILITY_ADDRESS"),a.get("USER_FACILITY_CITY"),z,a.get("URL"),"county",a.get("Nbrhd"),priority=1)

def county_source(web,config):
    rows=[];last=-1
    # ObjectID cursor uses the documented stable field, rather than trusting
    # offset pagination to handle a changing inventory. Read only public business fields.
    for _ in range(40):
        params={"where":f"ObjectID > {last}","outFields":COUNTY_FIELDS,"orderByFields":"ObjectID ASC","returnGeometry":"false","resultRecordCount":2000,"f":"json"}
        blob,_,_=web.download(config["url"]+"?"+urlencode(params),limit=5_000_000,timeout=30,robots=False)
        page=json.loads(blob)
        if "error" in page or not isinstance(page.get("features"),list):raise ValueError("county query rejected")
        features=page["features"]
        if not features:break
        for feature in features:
            a=feature.get("attributes",{});new=county_row(a)
            if new:rows.append(new)
        end=features[-1]["attributes"]["ObjectID"]
        if not isinstance(end,int) or end<=last:raise ValueError("county pagination did not advance")
        last=end
        if not page.get("exceededTransferLimit") and len(features)<2000:break
    return rows,{"records":len(rows),"lastObjectId":last}
    
def osm_source(web,registry=None):
    # Include the standard OSM url tag as well as contact:website/website.
    query=h.OSM_QUERY.replace('["contact:website"];','["contact:website"];\n nwr(area.a)["amenity"~"^(bar|pub|restaurant|biergarten)$"]["name"]["url"];')
    raw,_=web.raw(h.OVERPASS+"?"+urlencode({"data":query}),limit=14_000_000,timeout=110)
    body=json.loads(raw);out=[]
    unresolved=0;addressless=0
    by_name=defaultdict(list)
    if registry:
        for v in registry.items.values():
            if not v.get("url"):by_name[name_key(v)].append(v)
    for item in body.get("elements",[]):
        t=item.get("tags",{})
        name=clean(t.get("name"));url=website(t.get("contact:website") or t.get("website") or t.get("url"))
        addr=clean(str(t.get("addr:housenumber",""))+" "+str(t.get("addr:street","")))
        city=clean(t.get("addr:city"));z=clean(t.get("addr:postcode"))
        if not (name and url):continue
        if not re.match(r"^\d",addr):
            # An addressless OSM entry is a website hypothesis only. Require
            # one exact name and local city/ZIP before attaching the hint;
            # the first-party resolver must then independently verify street.
            matches=[v for v in by_name.get(NORMAL(name),[]) if
                     (z and zip_of(v)==z[:5] or city and NORMAL(city_of(v))==NORMAL(city))]
            if len(matches)==1:
                v=matches[0];hints=v.setdefault("websiteHints",[])
                if url not in hints and len(hints)<5:
                    hints.append(url);v["priority"]=max(v.get("priority",0),5);v["osm"]=f'{item["type"]}/{item["id"]}';v["sources"]=sorted(set(v.get("sources",[])+["osm-website-hint"]));addressless+=1
            continue
        if not city and registry is not None and re.fullmatch(r"9\d{4}(?:-\d{4})?",z):
            # Do not guess a city. Corroborate the name, address and ZIP in
            # the existing official inventory, requiring exactly one match.
            probe={"name":name,"address":addr+", CA "+z}
            matches=[v for v in registry.by_street.get(building_key(probe),[]) if same_name(probe,v) and zip_of(v)==z[:5]]
            if len(matches)==1:city=city_of(matches[0])
        if not city:unresolved+=1;continue
        v=candidate(name,addr,city,z,url,"osm",t.get("addr:suburb"),osm=f'{item["type"]}/{item["id"]}',priority=4)
        if v:out.append(v)
    return out,{"records":len(body.get("elements",[])),"unresolvedCity":unresolved,"addresslessWebsiteHints":addressless}

def matches_page(v,p,require_city=True):
    # Page must name the venue at the street address; ZIP or city prevents
    # cross-city address collisions. No guessing based on a search snippet.
    b=NORMAL(v.get("brandName")) if v.get("brandName") else name_key(v)
    body=NORMAL(p.text)
    if d3.host(p.url if hasattr(p,"url") else "")=="granville.com":
        body=body.replace("11136 magnolia blv d","11136 magnolia blvd").replace("2 70 south lake","270 south lake")
    if not b or not re.search(r"\b"+re.escape(b)+r"\b",body):return False
    norm=" ".join(STREET_MAP.get(x,x) for x in body.split())
    street=building_key(v)
    if not street or not re.search(r"\b"+re.escape(street)+r"\b",norm):return False
    z=zip_of(v);city=NORMAL(city_of(v))
    return not require_city or bool((z and re.search(r"\b"+z+r"\b",body)) or (city and re.search(r"\b"+re.escape(city)+r"\b",body)))

def directory_urls(registry,web,config,cursor=0,deadline=None):
    """Bounded official district website crawl, not a third-party directory
    mirror. Match location identity before attaching outbound official URLs."""
    root=None
    for root_url in [config["url"]]+config.get("roots",[]):
        try:
            root=web.fetch(root_url);break
        except h.PageError as e:
            if any(x in str(e) for x in ("HTTP 403","HTTP 401","HTTP 429","robots","crawl delay")):raise
            failure=e
    if root is None:raise failure
    host=urlsplit(root.url).hostname.removeprefix("www.")
    links=[]
    for u,label in page_links(root):
        if not u or u==h.canonical(root.url):continue
        if urlsplit(u).hostname.removeprefix("www.")==host and any(urlsplit(u).path.startswith(x) and urlsplit(u).path!=x for x in config["paths"]):
            if u not in links:links.append(u)
    if config["name"]=="Dine LA":links.sort(key=lambda u:(not urlsplit(u).path.rstrip("/").endswith("/dinela"),u))
    start=cursor if cursor<len(links) else 0
    selected=links[start:][:config.get("batch",16)]
    attempted=0
    pages=[root]
    for u in selected:
        if deadline and time.monotonic()>deadline:break
        attempted+=1
        try:pages.append(web.fetch(u))
        except h.PageError:continue
    linked=0;hints=0
    numbers=defaultdict(list)
    for v in registry.items.values():
        number=building_key(v).split()[0] if building_key(v) else ""
        if number:numbers[number].append(v)
    for p in pages:
        if d3.host(p.url)!=host:continue
        _,found=d4.directory_associate(registry,p,__import__("sys").modules[__name__],config.get("area",""));hints+=found
        # External site labels and candidate names; do not collect social,
        # booking, advertising, affiliate links or event tickets.
        externals=[]
        for url,label in page_links(p):
            u=website(url)
            if u and urlsplit(u).hostname.removeprefix("www.")!=host and not re.search(r"\b(?:reserve|book|order|ticket|subscribe|facebook|instagram|twitter|directions)\b",label,re.I):
                externals.append((u,clean(label)))
        poss={v["id"]:v for number in set(re.findall(r"\b\d{1,6}\b",p.text)) for v in numbers.get(number,[]) if not v.get("url")}
        matched=[v for v in poss.values() if matches_page(v,p)]
        for v in matched:
            named=[u for u,l in externals if name_key(v) in NORMAL(l) or name_key(v).replace(" ","") in NORMAL(urlsplit(u).hostname).replace(" ","")]
            generic=[u for u,l in externals if re.fullmatch(r"(?:(?:go to|visit|view|restaurant)\s+)?(?:official\s+)?website[\s↗→]*",l,re.I)]
            choices=list(dict.fromkeys(named or (generic if len(matched)==1 and p is not root else [])))
            if len(choices)==1:
                urls=v.setdefault("websiteHints",[])
                if choices[0] not in urls and len(urls)<5:urls.append(choices[0]);hints+=1
                v["priority"]=max(v.get("priority",0),6)
            # Directory structured restaurant objects are leads only. The linked
        # website still has to verify name, address and recurring schedule.
        for c in d3.page_entities(p, __import__("sys").modules[__name__]):
            if not c.get("url") or d3.host(c["url"])==host:continue
            if not matches_page(c,p):continue
            c["sources"]=["district"];c["priority"]=5
            u=c["url"];c["url"]="";c["websiteHints"]=[u]
            if registry.add(c):hints+=1
    return {"pages":len(pages),"linked":hints,"websiteHints":hints,"cursor":start+attempted if start+attempted<len(links) else 0,"totalLinks":len(links),"more":start+attempted<len(links)}

def search_candidates(c,web,key):
    """Opt-in provider; URLs are leads only. No result descriptions stored."""
    q=f'{c["name"]} {c["address"]} happy hour official menu'
    url="https://api.search.brave.com/res/v1/web/search?"+urlencode({"q":q[:550],"count":5,"country":"US","search_lang":"en"})
    blob,_,_=web.download(url,limit=1_000_000,timeout=15,robots=False,headers={"X-Subscription-Token":key,"Accept":"application/json"})
    data=json.loads(blob)
    results=[]
    for r in data.get("web",{}).get("results",[]):
        u=website(r.get("url"))
        if u and u not in results:results.append(u)
    return results[:3]

def normalized_schedule_text(text):
    # Alias headings need a menu/offer clue (golden hour may describe sunset).
    text=re.sub(r"(?im)^\s*happy\s*\n\s*hour\b","Happy Hour",text)
    lines=text.splitlines();out=[]
    for i,line in enumerate(lines):
        if ALIAS.search(line):
            context=" ".join(lines[max(0,i-1):i+5])
            if re.search(r"\b(?:happy hours?|hora feliz)\b",line,re.I) or OFFER.search(context):
                line=ALIAS.sub("Happy Hour",line)
        line=re.sub(r"\bweekday\b","weekdays",line,flags=re.I)
        line=re.sub(r"\b7 days a week\b","Daily",line,flags=re.I)
        out.append(line)
    return "\n".join(out)

def extract_schedule(text):
    normalized=normalized_schedule_text(text)
    windows,why=h.extract(normalized)
    if why!="conflicting or multiple schedules":return windows,why
    lines=text.splitlines();groups={}
    # Only combine explicitly separate regular and late/reverse windows from
    # the same location document. Never combine repeated conflicting labels.
    for i,line in enumerate(lines):
        marker=ALIAS.search(line)
        if not marker or len(line)>200:continue
        label=marker[0].lower()
        kind="late" if ("reverse" in label or "late" in label) else "early" if "happy hour" in label else None
        if not kind:continue
        block=[line]
        for nxt in lines[i+1:i+8]:
            if ALIAS.search(nxt) or re.fullmatch(r"(?i)(?:business hours|hours|menus?|lunch|dinner|brunch|location|contact)",nxt.strip()):break
            block.append(nxt)
            if sum(map(len,block))>380:break
        w=h.parse_windows(" ".join(block))
        if w:groups.setdefault(kind,{})[tuple(sorted(h.signature(w)))]=w
    if set(groups)=={"early","late"} and all(len(x)==1 for x in groups.values()):
        early=next(iter(groups["early"].values()));late=next(iter(groups["late"].values()))
        # A conflicting daytime window cannot be disguised as late night.
        if all(int(w["start"][:2])>=19 for w in late) and all(int(w["start"][:2])<19 for w in early):
            return h.unique_windows(early+late),"parsed"
    return [],why

def menu_links(page):
    host=urlsplit(page.url).hostname.removeprefix("www.")
    options=[]
    for u,label in page_links(page,include_images=True):
        if not u or u==h.canonical(page.url) or urlsplit(u).hostname.removeprefix("www.")!=host:continue
        what=(label+" "+urlsplit(u).path.replace("-"," ").replace("_"," "))
        ismedia=bool(MEDIA_EXT.search(u))
        if ALIAS.search(what):rank=0
        elif re.search(r"\b(?:menus?|drinks?|food|specials)\b",what,re.I):rank=1
        else:continue
        # Generic menu images can contain decorative text; follow just a few.
        options.append((rank,0 if ismedia else 1,u))
    normal=list(dict.fromkeys(u for _,__,u in sorted(options)))
    media=d4.menu_media(page,__import__("sys").modules[__name__])
    return list(dict.fromkeys(normal+media))[:6]

def run_command(args,timeout=18):
    try:
        r=subprocess.run(args,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=timeout,check=True)
        return r.stdout.decode("utf-8",errors="replace")[:120_000]
    except (OSError,subprocess.SubprocessError):return ""

def ocr_image(path):
    if not shutil.which("tesseract"):return [],"OCR unavailable"
    texts=[run_command(["tesseract",str(path),"stdout","--psm",str(psm)],timeout=18) for psm in (6,11)]
    parsed=[extract_schedule(x)[0] for x in texts]
    if parsed[0] and parsed[1] and h.signature(parsed[0])==h.signature(parsed[1]):return parsed[0],"OCR two-pass match"
    return [],"OCR ambiguous; manual review"

def read_menu_media(url,web):
    """Use only publicly linked same-origin menus; do not execute page code.
    Limit PDF rasterization to two pages and bounded inputs/time."""
    buf,final,kind=web.download(url,limit=LIMITS["pdf"],timeout=18)
    with tempfile.TemporaryDirectory(prefix="hh-menu-") as tmp:
        folder=Path(tmp)
        if buf.startswith(b"%PDF"):
            path=folder/"menu.pdf";path.write_bytes(buf)
            text=run_command(["pdftotext","-f","1","-l","12","-layout",str(path),"-"])
            windows,why=extract_schedule(text)
            if windows:return windows,"PDF text",text,final
            if why not in ("conflicting or multiple schedules","discontinued"):
                alt=run_command(["pdftotext","-f","1","-l","12","-raw",str(path),"-"])
                alternate,reason=extract_schedule(alt)
                if alternate:return alternate,"PDF raw text",alt,final
                if reason in ("conflicting or multiple schedules","discontinued"):return [],reason,alt,final
            if why=="conflicting or multiple schedules" or why=="discontinued":return [],why,text,final
            # Image-only or scanned PDF: conservatively OCR the first two pages.
            if not shutil.which("pdftoppm"):return [],"PDF scan needs OCR",text,final
            run_command(["pdftoppm","-f","1","-l","4","-scale-to","2000","-png",str(path),str(folder/"page")],timeout=20)
            values={}
            for img in sorted(folder.glob("page-*.png"))[:4]:
                w,tag=ocr_image(img)
                if w:values[tuple(sorted(h.signature(w)))]=w
            if len(values)==1:return next(iter(values.values())),"PDF OCR two-pass match",text,final
            return [],"PDF schedule not unambiguously extracted",text,final
        image=buf.startswith((b"\x89PNG\r\n\x1a\n",b"\xff\xd8\xff")) or (buf[:4]==b"RIFF" and buf[8:12]==b"WEBP")
        if image and len(buf)<=LIMITS["image"]:
            path=folder/"menu.image";path.write_bytes(buf)
            w,why=ocr_image(path)
            return w,why,"",final
        return [],"unsupported menu media","",final

def verification(c,web,shared=False):
    """First validate a venue's official landing page, then inspect its
    linked menus. Conflicts or unclear recurrence go to review."""
    try:p=web.fetch(c["url"])
    except h.PageError as e:return None,str(e),{}
    if not matches_page(c,p):return None,"website/address not corroborated",{}
    if h.CLOSURE.search(p.text) or re.search(r"\b(?:reopening soon|permanently closed|restaurant is currently closed)\b",p.text,re.I):return None,"explicitly suspended",{"source":p.url}
    special=d3.chain_schedule(c,p,__import__("sys").modules[__name__])
    if special is not None:
        w,why=special
        return (w,"schedule confirmed",{"source":p.url,"method":"official branch-specific HTML"}) if w else (None,why,{"source":p.url})
    w,why=extract_schedule(p.text)
    if shared and getattr(p,"structured_menu",False) and len(d3.page_address(p.text,__import__("sys").modules[__name__],c["name"]))>1:
        return None,"ambiguous multi-location structured menu; review",{"source":p.url}
    evidence=[]
    menu_absent=bool(re.search(r"\bmenus?\b",urlsplit(p.url).path,re.I) and not ALIAS.search(p.text))
    if w:evidence.append((w,p.url,"official structured menu" if getattr(p,"structured_menu",False) else "official HTML"))
    if why=="conflicting or multiple schedules":return None,why,{"source":p.url}
    if why=="discontinued":return None,"explicitly suspended",{"source":p.url}
    # Do not mix different hours from several branches. On shared domains
    # a linked menu must itself corroborate the location.
    for u in menu_links(p):
        try:
            if MEDIA_EXT.search(u) or u in d4.menu_media(p,__import__("sys").modules[__name__]):
                # OCR is CPU-intensive; at most one linked media attempt per
                # venue if a clear official HTML schedule has already appeared.
                if evidence:continue
                wins,tag,raw,src=read_menu_media(u,web)
                if shared and not matches_page(c,type("Page",(),{"text":raw})()):continue
            else:
                linked=web.fetch(u);src=linked.url
                if d3.host(src)!=d3.host(p.url):continue
                if ALIAS.search(linked.text):menu_absent=False
                if shared and not matches_page(c,linked):continue
                wins,tag=extract_schedule(linked.text);tag=("official structured menu" if getattr(linked,"structured_menu",False) else "official HTML") if wins else tag
                if not wins and tag=="conflicting or multiple schedules":return None,tag,{"source":src}
                if tag=="discontinued":return None,"explicitly suspended",{"source":src}
                if not wins and not evidence:
                    # One level of menu page -> linked PDF/image, no broad crawl.
                    media=next((x for x in menu_links(linked) if MEDIA_EXT.search(x) or x in d4.menu_media(linked,__import__("sys").modules[__name__])),None)
                    if media:
                        wins,tag,raw,src=read_menu_media(media,web)
                        if shared and not matches_page(c,type("Page",(),{"text":raw})()):continue
            if wins:evidence.append((wins,src,tag))
            elif "OCR" in tag or "PDF" in tag:why=tag
        except h.PageError:menu_absent=False;continue
    if not evidence:return None,why,{"source":p.url,"menuAbsent":menu_absent}
    signatures={tuple(sorted(h.signature(x[0]))) for x in evidence}
    if len(signatures)!=1:return None,"conflicting linked schedules; review",{"source":p.url}
    w,src,method=evidence[0]
    return w,"schedule confirmed",{"source":src,"method":method}

def to_row(c,w,e):
    v={k:c[k] for k in ("id","name","area","address","url")}
    v.update(windows=w,menuUrl=e["source"],sourceUrl=e["source"],sourceType="official-v4",checked=TODAY,closedDates=[],deal="Happy-hour specials.",note="Confirm holiday and location-specific changes with the venue.",verificationMethod=e["method"])
    if c.get("osm"):v["osm"]=c["osm"]
    if c.get("brandName"):v["brandName"]=c["brandName"]
    if c.get("city"):v["city"]=c["city"]
    return v

def recheck(v,web,shared=False,lead=None):
    v=dict(v)
    regional=h.regional_recheck(v,web)
    if regional is not None:
        if regional=="schedule reconfirmed":v["checked"]=TODAY;v.pop("activeEligible",None)
        elif regional=="possible schedule change; review required" or h.stale(v):v["activeEligible"]=False
        return v,regional,{"source":v.get("sourceUrl")}
    c={**v,"city":city_of(v),"url":website(v.get("url"))}
    reviewed=website(v.get("scheduleReview",{}).get("sourceUrl",""))
    if reviewed and c["url"] and urlsplit(reviewed).hostname==urlsplit(c["url"]).hostname:c["url"]=reviewed
    if not c["url"] and lead and lead.get("url"):c["url"]=lead["url"]
    if not c["url"]:return v,"official website missing; review",{}
    # Independently confirmed recent source wins; secondary source never
    # gets refreshed just because a directory page was accessible.
    w,why,e=verification(c,web,shared)
    if w:
        sig,old=h.signature(w),h.signature(v["windows"])
        if sig==old:
            v["checked"]=TODAY;v.pop("activeEligible",None);v["url"]=c["url"];v["menuUrl"]=e["source"];v["sourceUrl"]=e["source"];v["verificationMethod"]=e["method"];v["sourceType"]="official-v4"
            return v,"schedule reconfirmed",e
        if not sig.issubset(old):
            v["activeEligible"]=False;return v,"possible schedule change; review",e
        why="partial schedule match; review"
    elif why in {"explicitly suspended","conflicting linked schedules; review","conflicting or multiple schedules"}:v["activeEligible"]=False
    if h.stale(v):v["activeEligible"]=False
    return v,why,e

def safe_check_new(c,web,shared=False):
    try:
        w,status,e=verification(c,web,shared)
        return c,(to_row(c,w,e) if w else None),status,e
    except Exception as exc:
        # One broken third-party page must not abort the entire parallel
        # refresh. No new listing is approved without schedule evidence.
        return c,None,"venue check failed: "+type(exc).__name__,{}

def schedule_review(v,status,e):
    """Record explicit independent review evidence, not a failed fetch.
    Two separate successful checks of an official menu with no HH mention
    trigger reconfirmation. Never claim that the offer was discontinued."""
    if status=="schedule reconfirmed":
        v.pop("scheduleReview",None);v.pop("scheduleMisses",None)
    elif status=="no explicit recurring happy-hour schedule" and e.get("menuAbsent") and e.get("source"):
        misses=v.get("scheduleMisses",{})
        count=misses.get("count",0)+(misses.get("checked")!=TODAY)
        v["scheduleMisses"]={"checked":TODAY,"count":count}
        if count>=2:
            v["activeEligible"]=False
            v["scheduleReview"]={"checked":TODAY,"reason":"The current official menu no longer confirms happy-hour hours; check with the venue.","sourceUrl":e["source"]}
    elif v.get("activeEligible") is False and e.get("source") and status in {"explicitly suspended","conflicting linked schedules; review","conflicting or multiple schedules","possible schedule change; review","possible schedule change; review required"}:
        v["scheduleReview"]={"checked":TODAY,"reason":"The published happy-hour schedule needs reconfirmation.","sourceUrl":e["source"]}
    return v,status,e

def merge_schedule_review(chosen,other):
    # A same-day stale copy cannot reactivate a reviewed schedule.
    review=other.get("scheduleReview")
    current=chosen.get("scheduleReview")
    if isinstance(review,dict) and review.get("checked","")>=chosen.get("checked","") and (not current or review.get("checked","")>=current.get("checked","")):
        chosen["scheduleReview"]=review;chosen["activeEligible"]=False
    if chosen.get("scheduleReview") and chosen["scheduleReview"].get("checked","")<chosen.get("checked",""):
        chosen.pop("scheduleReview",None)
    for key,date_key in (("scheduleMisses","checked"),("menuCheck","attempted")):
        old=other.get(key,{})
        if isinstance(old,dict) and old.get(date_key,"")>chosen.get(key,{}).get(date_key,""):
            if key!="scheduleMisses" or old.get(date_key,"")>=chosen.get("checked",""):chosen[key]=old
    return chosen

def safe_check_existing(v,web,shared=False,lead=None):
    try:return schedule_review(*recheck(v,web,shared,lead))
    except Exception as exc:
        # Retain the prior record, last verified date and special prices;
        # the existing stale-date policy still applies at publication.
        return dict(v),"venue check failed: "+type(exc).__name__,{}

def age(value):
    try:return (dt.date.fromisoformat(TODAY)-dt.date.fromisoformat(value)).days
    except (TypeError,ValueError):return 99999

def balanced(items,coverage,last,limit):
    return d4.prioritized(items,coverage,last,limit,__import__("sys").modules[__name__])

def approved_data(path,registry,venues):
    """Only explicitly reviewed public facts from main. No contact details
    or arbitrary submissions are copied into the public branch."""
    obj=h.read(path,{})
    accepted=0
    for raw in obj.get("leads",[]):
        if not isinstance(raw,dict):continue
        c=candidate(raw.get("name"),raw.get("street"),raw.get("city"),raw.get("zip"),raw.get("url"),"moderated-lead",raw.get("area"),priority=9)
        if c and c["url"] and registry.add(c):accepted+=1
    updates=0
    for override in obj.get("overrides",[]):
        if not isinstance(override,dict):continue
        vid=override.get("id")
        old=venues.get(vid)
        if not old:continue
        date=override.get("checked")
        if not isinstance(date,str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}",date) or not 0<=age(date)<99999 or date<old.get("checked",""):continue
        v=dict(old)
        for k in ("windows","deal","note","closedDates","sourceUrl","menuUrl","activeEligible","checked"):
            if k in override:v[k]=override[k]
        if not h.canonical(v.get("sourceUrl","")) or not h.valid(v) or not isinstance(v.get("deal",""),str) or not isinstance(v.get("note",""),str):continue
        v["sourceType"]="moderated";v["verificationMethod"]="manual review"
        if override.get("activeEligible") is not False:v.pop("activeEligible",None)
        venues[vid]=v;updates+=1
    return accepted,updates

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output",type=Path,required=False,default=Path("happy-hours.json"))
    ap.add_argument("--seed",type=Path,default=HERE/"happy_hours_seed.json")
    ap.add_argument("--config",type=Path,default=HERE/"happy_hours_sources_v2.json")
    ap.add_argument("--approved",type=Path,default=HERE/"happy_hours_approved.json")
    ap.add_argument("--max-leads",type=int,default=500)
    ap.add_argument("--website-checks",type=int,default=180)
    ap.add_argument("--max-rechecks",type=int,default=250)
    ap.add_argument("--search-budget",type=int,default=0)
    ap.add_argument("--force-discovery",action="store_true")
    ap.add_argument("--offline",action="store_true")
    ap.add_argument("--self-test",action="store_true")
    ap.add_argument("--minutes",type=int,default=50)
    a=ap.parse_args()
    if a.self_test:return self_test()
    start=time.monotonic();deadline=start+max(1,a.minutes)*60
    seed=h.read(a.seed,{});config=h.read(a.config,{})
    if not seed.get("venues") or not all(h.valid(v) for v in seed["venues"]):raise SystemExit("Invalid seed")
    if config.get("schema")!=2:raise SystemExit("Invalid source configuration")
    folder=a.output.parent;queue_file=folder/"happy-hours-candidates.json";audit_file=folder/"happy-hours-audit.json"
    old=h.read(a.output,{})
    exclusions=seed.get("excludedLocations",[])
    if not isinstance(exclusions,list) or not all(isinstance(x,dict) and x.get("name") and x.get("address") and h.canonical(x.get("sourceUrl","")) for x in exclusions):raise SystemExit("Invalid closure exclusions")
    venues={v["id"]:v for v in seed["venues"] if not excluded_location(v,exclusions)}
    for v in old.get("venues",[]):
        if not h.valid(v) or excluded_location(v,exclusions):continue
        prior=venues.get(v["id"]) or next((x for x in venues.values() if same_place(x,v)),None)
        if prior is None:venues[v["id"]]=v
        else:
            prior_rank=(prior.get("checked",""),prior.get("manualRevision",""))
            incoming_rank=(v.get("checked",""),v.get("manualRevision",""))
            chosen={**v,"id":prior["id"]} if incoming_rank>=prior_rank else dict(prior)
            manual_wins=prior_rank>incoming_rank and prior.get("checked","")==v.get("checked","") and bool(prior.get("manualRevision"))
            # Deal verification dates are independent from schedule dates.
            options=[x.get("specials") for x in (v,prior) if isinstance(x.get("specials"),dict)]
            if options and (not manual_wins or (not prior.get("specials") and prior.get("activeEligible") is not False) or any(x.get("checked","")>prior.get("checked","") for x in options)):
                chosen["specials"]=max(options,key=lambda x:(x.get("checked",""),x.get("status")=="review"))
            if prior.get("brandName") and not chosen.get("brandName"):chosen["brandName"]=prior["brandName"]
            chosen=merge_schedule_review(chosen,prior)
            if not manual_wins or v.get("scheduleReview",{}).get("checked","")>prior.get("checked",""):
                chosen=merge_schedule_review(chosen,v)
            venues[prior["id"]]=chosen
    previous=h.read(audit_file,{})
    last={r["id"]:r for r in previous.get("checks",[]) if isinstance(r,dict) and "id" in r}
    state=h.read(queue_file,{"sources":{},"candidates":[]})
    registry=Registry(state.get("candidates",[]))
    # Migrate old V1 OSM lead queue once, preserving stable IDs.
    if not state.get("candidates"):
        legacy=h.read(folder/"happy-hours-osm-leads.json",{})
        for c in legacy.get("leads",[]):registry.add({**c,"sources":["osm"],"city":city_of(c),"priority":4})
    sources=state.get("sources",{})
    web=Web();run_sources={}
    # Curated leads are independently checked by the same verifier. The
    # seed contains only schedules actually verified on official sites.
    import sys
    for raw in config.get("curatedLeads",[]):
        c=candidate(raw["name"],raw["street"],raw["city"],raw.get("zip",""),raw["url"],"official-chain",raw.get("area",""),priority=9)
        if c:
            c["brandName"]=raw.get("brandName",raw["name"]);registry.add(c)
    if not a.offline:
        # Reserve most of the runtime for venue checks; rotate discoveries
        # by last attempt so a slow government source cannot starve all others.
        discovery_deadline=start+min(10*60,max(1,a.minutes)*60*.25)
        jobs=[]
        for key,fn in (("abc",lambda:abc_source(web,config["abc"])),("county",lambda:county_source(web,config["county"])),("osm",lambda:osm_source(web,registry))):
            jobs.append((key,config[key]["days"],"inventory",fn))
        for d in config.get("directories",[]):
            jobs.append((d["name"],d["days"],"directory",lambda cursor,d=d:directory_urls(registry,web,d,cursor,discovery_deadline)))
        for d in config.get("chains",[]):
            jobs.append(("Chain: "+d["name"],d["days"],"chain",lambda cursor,d=d:d3.chain_source(registry,web,d,sys.modules[__name__],cursor,discovery_deadline)))
        jobs.sort(key=lambda x:sources.get(x[0],{}).get("lastAttempt",sources.get(x[0],{}).get("updated","")))
        for key,days,kind,fn in jobs:
            oldsource=sources.get(key,{})
            if oldsource.get("version") == 4 and not a.force_discovery and not oldsource.get("more") and age(oldsource.get("updated"))<days:
                run_sources[key]={**oldsource,"status":"cached"};continue
            if oldsource.get("version")==4 and not a.force_discovery and oldsource.get("lastFailure")==TODAY:
                run_sources[key]={**oldsource,"status":"retry tomorrow"};continue
            if time.monotonic()>discovery_deadline:
                run_sources[key]={**oldsource,"status":"deferred (next run)"};continue
            stamp=dt.datetime.now(dt.timezone.utc).isoformat()
            try:
                if kind=="inventory":
                    candidates,stats=fn()
                    if not candidates:raise ValueError("empty discovery result; existing queue retained")
                    for c in candidates:registry.add(c)
                    stats["leads"]=len(candidates)
                else:
                    stats=fn(oldsource.get("cursor",0))
                    if not stats.get("pages"):raise ValueError("no readable locator/directory pages")
                sources[key]={"updated":TODAY,"lastAttempt":stamp,"version":4,**stats}
                run_sources[key]={**sources[key],"status":"partial; more next run" if stats.get("more") else ("no corroborated links" if kind!="inventory" and not (stats.get("linked") or stats.get("websiteHints")) else "refreshed")}
            except Exception as e:
                sources[key]={**oldsource,"lastAttempt":stamp,"lastFailure":TODAY,"version":4,"detail":(type(e).__name__+": "+str(e))[:200]}
                run_sources[key]={**sources[key],"status":"unavailable","detail":(type(e).__name__+": "+str(e))[:200]}
            h.write(queue_file,{"schema":2,"sources":sources,"candidates":list(registry.items.values()),"attribution":"© OpenStreetMap contributors (ODbL); California ABC public license export; County of Los Angeles restaurant inventory."})
    for c in registry.items.values():
        c["area"]=d3.geographic_area(c,sys.modules[__name__])
    accepted,overrides=approved_data(a.approved,registry,venues)
    coverage=Counter(v["area"] for v in venues.values() if v.get("activeEligible") is not False)
    existing=Registry([dict(v) for v in venues.values()])
    domain_places=defaultdict(set)
    def count_domain(v):
        host=urlsplit(v.get("url","")).hostname
        if host:domain_places[host.removeprefix("www.")].add((building_key(v),NORMAL(city_of(v))))
    for v in list(venues.values())+list(registry.items.values()):count_domain(v)
    known=sorted([v for v in venues.values() if age(last.get(v["id"],{}).get("attempted"))>=7 and age(v.get("checked"))>=7],key=lambda v:(last.get(v["id"],{}).get("attempted",""),v["id"]))[:max(0,a.max_rechecks)]
    def eligible(v):
        return not excluded_location(v,exclusions) and not existing.find(v) and v["id"] not in venues and d3.due_candidate(v,last,age)
    # Dedicated free website-resolution queue. Separate retry state from
    # happy-hour checks; hints can immediately requalify a previous miss.
    website_checked=website_found=0
    website_deadline=min(deadline-60,time.monotonic()+max(0,min(7*60,a.minutes*60*.18)))
    if not a.offline and a.website_checks>0:
        known_sites=defaultdict(list)
        for v in venues.values():
            u=website(v.get("url",""))
            if u and u not in known_sites[name_key(v)]:known_sites[name_key(v)].append(u)
        waiting=[v for v in registry.items.values() if not v.get("url") and not excluded_location(v,exclusions) and not existing.find(v) and v["id"] not in venues
                 and (age(v.get("websiteAttempt",{}).get("attempted"))>=21
                      or v.get("websiteHints",[])!=v.get("websiteAttempt",{}).get("hints",[]))
                 and (v.get("websiteHints") or d4.domain_hypotheses(v,sys.modules[__name__]))]
        wlast={v["id"]:v.get("websiteAttempt",{}) for v in waiting}
        # Prioritize real directory links before probing guessed domains.
        hints=[v for v in waiting if v.get("websiteHints")]
        remaining=[v for v in waiting if not v.get("websiteHints")]
        stronger=[v for v in remaining if "abc" in v.get("sources",[]) or v.get("priority",0)>=4]
        weaker=[v for v in remaining if "abc" not in v.get("sources",[]) and v.get("priority",0)<4]
        pending=balanced(hints,coverage,wlast,max(0,a.website_checks))
        pending+=balanced(stronger,coverage,wlast,max(0,a.website_checks-len(pending)))
        pending+=balanced(weaker,coverage,wlast,max(0,a.website_checks-len(pending)))
        def resolve(c):
            try:return d4.resolve_website(c,web,known_sites,sys.modules[__name__])
            except Exception as e:return "","website check failed: "+type(e).__name__
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            for offset in range(0,len(pending),8):
                if time.monotonic()>website_deadline:break
                batch=pending[offset:offset+8]
                for c,(url,status) in zip(batch,pool.map(resolve,batch)):
                    website_checked+=1
                    c["websiteAttempt"]={"attempted":TODAY,"status":status,"hints":c.get("websiteHints",[])[:]}
                    if url:
                        c["url"]=url;c["sources"]=sorted(set(c["sources"]+["official-website-v4"]))
                        c["priority"]=max(c.get("priority",0),7);count_domain(c);website_found+=1
                        # New website means an old no-website failure cannot defer it.
                        last.pop(c["id"],None)
    available=[v for v in registry.items.values() if v.get("url") and eligible(v)]
    missing=[v for v in registry.items.values() if not v.get("url") and eligible(v)]
    search_key=os.getenv("BRAVE_SEARCH_API_KEY","");search_count=0
    reserve=min(50,max(0,a.search_budget),max(0,a.max_leads),len(missing)) if search_key and not a.offline else 0
    selected=balanced(available,coverage,last,max(0,a.max_leads-reserve))
    # A budget of zero is the default even if a key happens to exist.
    if not a.offline and search_key and a.search_budget>0:
        for v in balanced(missing,coverage,last,reserve):
            if time.monotonic()>deadline:break
            search_count+=1
            try:
                for u in search_candidates(v,web,search_key):
                    try:
                        if matches_page(v,web.fetch(u)):
                            v["url"]=u;v["sources"]=sorted(set(v["sources"]+["official-search"]));selected.append(v);count_domain(v);break
                    except h.PageError:continue
                else:last[v["id"]]={"id":v["id"],"name":v["name"],"area":v["area"],"attempted":TODAY,"status":"search returned no corroborated website","candidate":True}
            except (h.PageError,ValueError):
                # Stop on API errors instead of repeatedly spending requests.
                break
    selected_ids={v["id"] for v in selected}
    selected+=balanced([v for v in available if v["id"] not in selected_ids],coverage,last,max(0,a.max_leads-len(selected)))
    results=Counter();known_count=0;candidate_count=0;added=0;targeted_count=0
    def record(v,status,e,lead=False):
        results[status]+=1
        last[v["id"]]={"id":v["id"],"name":v["name"],"area":v["area"],"url":v.get("url",""),"attempted":TODAY,"status":status,"candidate":lead,"retryDays":d3.retry_days(status) if lead else 7,**{k:e[k] for k in ("source","method") if k in e}}
    def shared(v):
        host=urlsplit(v.get("url","")).hostname
        return bool(host and len(domain_places[host.removeprefix("www.")])>=2)
    def check_new(c):
        return safe_check_new(c,web,shared(c))
    def check_existing(v):
        return safe_check_existing(v,web,shared(v),registry.find(v))
    if not a.offline:
        # Separate rotating batches; protect the runner budget and preserve
        # checked data if a source is unavailable. Deadline checked between batches.
        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
            # Interleave new and existing batches so a long queue cannot
            # monopolize the run. Never report an unattempted venue as checked.
            for offset in range(0,max(len(known),len(selected)),10):
                if time.monotonic()>deadline:break
                for v,status,e in pool.map(check_existing,known[offset:offset+10]):
                    venues[v["id"]]=v;record(v,status,e);known_count+=1
                if time.monotonic()>deadline:break
                for c,v,status,e in pool.map(check_new,selected[offset:offset+10]):
                    record(c,status,e,True);candidate_count+=1;targeted_count+=int(d3.priority_area(c["area"],sys.modules[__name__]))
                    if v and h.valid(v) and not existing.find(v) and v["id"] not in venues:
                        venues[v["id"]]=v;existing.add(v);added+=1
    for v in venues.values():
        if h.stale(v):v["activeEligible"]=False
    data={"timezone":"America/Los_Angeles","verified":max(v.get("checked","") for v in venues.values()),"generatedAt":TODAY,"venues":list(venues.values()),"excludedLocations":exclusions,"discoveryAttribution":"Venue leads from © OpenStreetMap contributors (ODbL), California ABC and County of Los Angeles; schedules from linked sources."}
    h.write(a.output,data)
    h.write(queue_file,{"schema":2,"sources":sources,"candidates":list(registry.items.values()),"attribution":"© OpenStreetMap contributors (ODbL); California ABC public license export; County of Los Angeles restaurant inventory."})
    neighborhood={}
    for c in registry.items.values():
        r=neighborhood.setdefault(c["area"],{"candidates":0,"hasWebsite":0,"tracked":0,"eligible":0,"awaitingWebsite":0,"candidateChecked":0,"review":0})
        r["candidates"]+=1;r["hasWebsite"]+=bool(c.get("url"));r["awaitingWebsite"]+=not bool(c.get("url"))
        prior=last.get(c["id"])
        if prior and prior.get("candidate"):r["candidateChecked"]+=1
    for v in venues.values():
        r=neighborhood.setdefault(v["area"],{"candidates":0,"hasWebsite":0,"tracked":0,"eligible":0,"awaitingWebsite":0,"candidateChecked":0,"review":0})
        r["tracked"]+=1;r["eligible"]+=v.get("activeEligible") is not False;r["review"]+=v.get("activeEligible") is False
    audit={"schema":2,"ingesterVersion":4,"websiteResolutionChecks":website_checked,"websitesResolved":website_found,"websiteResolutionTotal":sum(bool(c.get("websiteAttempt")) for c in registry.items.values()),"targetedCandidateChecks":targeted_count,"generatedAt":TODAY,"trackedLocations":len(venues),"eligibleLocations":sum(v.get("activeEligible") is not False for v in venues.values()),"newLocations":added,"rechecked":known_count,"candidateChecks":candidate_count,"candidatePool":len(registry.items),"withoutWebsite":sum(not c.get("url") for c in registry.items.values()),"withWebsite":sum(bool(c.get("url")) for c in registry.items.values()),"searchRequests":search_count,"moderatedLeads":accepted,"moderatedOverrides":overrides,"knownClosedLocations":len(exclusions),"results":dict(results),"sourceRuns":run_sources,"neighborhoods":dict(sorted(neighborhood.items())),"checks":list(last.values()),"candidateCheckTotal":sum(bool(v.get("candidate")) for v in last.values()),"osmAttribution":"© OpenStreetMap contributors; https://www.openstreetmap.org/copyright"}
    h.write(audit_file,audit)
    h.write(folder/"happy-hours-osm-derived.json",{"license":"ODbL 1.0 https://opendatacommons.org/licenses/odbl/1-0/","attribution":"© OpenStreetMap contributors https://www.openstreetmap.org/copyright","venues":[v for v in venues.values() if v.get("osm")],"leads":[c for c in registry.items.values() if c.get("osm")]})
    print(json.dumps({k:v for k,v in audit.items() if k not in ("checks","neighborhoods")},indent=2))
    return 0

def self_test():
    import unittest
    class Tests(unittest.TestCase):
        def test_abc(self):
            r=[" "]*460
            for pos,value in [(0,"47"),(13,"ACTIVE"),(113,"123 MAIN STREET"),(213,"LOS ANGELES"),(240,"90012"),(250,"TEST BAR"),(437,"LOS ANGELES"),(63,"DO NOT STORE OWNER"),(300,"DO NOT STORE MAILING ADDRESS")]:r[pos:pos+len(value)]=value
            buf=io.BytesIO()
            with zipfile.ZipFile(buf,"w") as z:z.writestr("m_tape460.dat","".join(r)+"\n")
            v,stats=parse_abc(buf.getvalue(),{"47"})
            self.assertEqual(len(v),1);self.assertEqual(v[0]["name"],"Test Bar");self.assertNotIn("DO NOT STORE",str(v))
        def test_county(self):
            v=county_row({"USER_FACILITY_NAME":"Test Bar","USER_FACILITY_ADDRESS":"123 MAIN ST","USER_FACILITY_CITY":"LOS ANGELES","USER_FACILITY_ZIP":90012,"URL":"https://test-bar.example.com/","USER_OWNER_NAME":"DO NOT STORE"})
            self.assertEqual(v["url"],"https://test-bar.example.com/");self.assertNotIn("OWNER",str(v))
        def test_dedup(self):
            a=candidate("Test Bar","123 Main Street","Los Angeles","90012","","abc")
            b=candidate("Test Bar","123 Main St","Los Angeles","90012","https://example.com/","osm",osm="node/1")
            c=candidate("Other Bar","123 Main St","Los Angeles","90012","","county")
            d=candidate("Test Bar","123 Main St","Pasadena","91101","","abc")
            q=Registry([a,b,c,d]);self.assertEqual(len(q.items),3)
            self.assertEqual(q.find(a)["sources"],["abc","osm"]);self.assertEqual(q.find(a)["url"],"https://example.com/")
        def test_alias(self):
            self.assertTrue(extract_schedule("Golden Hour\nSelect drinks and appetizers\nMonday-Friday 3 PM-6 PM")[0])
            self.assertTrue(extract_schedule("Reverse Happy Hour\nFri-Sat 9 PM-1 AM")[0])
            self.assertFalse(extract_schedule("Golden Hour\nMonday-Friday 3 PM-6 PM\nPhotography sessions")[0])
            self.assertFalse(extract_schedule("Happy Hour\nMonday-Friday 3-6")[0])
        def test_distinct_late_windows(self):
            w,_=extract_schedule("Happy Hour\nMon-Fri 3 PM-6 PM\nLate-Night Happy Hour\nFri-Sat 9 PM-1 AM")
            self.assertEqual(len(w),2)
            self.assertFalse(extract_schedule("Happy Hour\nMon-Fri 3 PM-6 PM\nHappy Hour\nMon-Fri 4 PM-7 PM")[0])
        def test_source_identity(self):
            c=candidate("Test Bar","123 Main St","Los Angeles","90012","https://example.com/","abc")
            good=ExtendedHTML("<h1>Test Bar</h1><p>123 Main Street, Los Angeles CA 90012</p><h2>Happy Hour</h2><p>Mon-Fri 3 PM-6 PM</p>","https://example.com/")
            bad=ExtendedHTML("<h1>Test Bar</h1><p>123 Main Street, Pasadena CA 91101</p>","https://example.com/")
            self.assertTrue(matches_page(c,good));self.assertFalse(matches_page(c,bad))
            class Fake:
                def fetch(self,u):return good
            w,s,e=verification(c,Fake());self.assertEqual(s,"schedule confirmed");self.assertTrue(h.valid(to_row(c,w,e)))
        def test_unlabeled_and_bad_menu_links(self):
            c=candidate("Test Bar","123 Main St","Los Angeles","90012","https://example.com/","abc")
            page=ExtendedHTML('<h1>Test Bar</h1><p>123 Main Street, Los Angeles CA 90012</p><h2>Happy Hour</h2><p>Mon-Fri 3 PM-6 PM</p><img src="/happy-hour.jpg" alt><img src="/dinner.jpg" alt><img src="https://[broken" alt><a href="https://[broken">Bad</a><a href>Missing</a>',c["url"])
            page.images.extend([("https://example.com/happy-hour.pdf",None),(None,"menu"),("https://example.com/other-menu.png",False),("incomplete",),None])
            found=menu_links(page)
            self.assertIn("https://example.com/happy-hour.jpg",found)
            self.assertIn("https://example.com/happy-hour.pdf",found)
            self.assertNotIn("https://example.com/dinner.jpg",found)
            class Fake:
                def fetch(self,u):return page
            w,status,e=verification(c,Fake())
            self.assertEqual(status,"schedule confirmed");self.assertTrue(w)
        def test_worker_failure_isolation(self):
            from unittest.mock import patch
            c=candidate("Test Bar","123 Main St","Los Angeles","90012","https://example.com/","abc")
            current={**c,"checked":"2026-12-01","specials":{"items":[{"name":"Tacos","priceCents":500}]}}
            with patch(__name__+".verification",side_effect=TypeError("bad page")):
                _,record,status,_=safe_check_new(c,None)
                self.assertIsNone(record);self.assertEqual(status,"venue check failed: TypeError")
            with patch(__name__+".recheck",side_effect=ValueError("bad page")):
                saved,status,_=safe_check_existing(current,None)
                self.assertEqual(saved,current);self.assertEqual(status,"venue check failed: ValueError")
        def test_balanced(self):
            a={"id":"a","area":"A","priority":1};b={"id":"b","area":"B","priority":1};c={"id":"c","area":"A","priority":5}
            self.assertEqual([x["id"] for x in balanced([a,b,c],{"A":10,"B":0},{},2)],["b","c"])
        def test_exclusions(self):
            data=h.read(HERE/"happy_hours_seed.json",{})
            excluded=data["excludedLocations"]
            a=candidate("Employees Only Cocktail Bar and Restaurant","7953 Santa Monica Boulevard","West Hollywood","90046","https://employeesonlyla.com/menu/","abc")
            b=candidate("Different Bar","7953 Santa Monica Boulevard","West Hollywood","90046","https://example.com/","abc")
            c=candidate("Employees Only","7955 Santa Monica Boulevard","West Hollywood","90046","https://employeesonlyla.com/","abc")
            self.assertTrue(excluded_location(a,excluded))
            self.assertFalse(excluded_location(b,excluded))
            self.assertFalse(excluded_location(c,excluded))
        def test_unsafe(self):
            for u in ("http://localhost","https://127.0.0.1","https://facebook.com/foo","https://hourhound.app/foo","https://losangeles.goldenbuzz.social/happy-hour/","https://abc.com:99"):self.assertFalse(website(u))
        def test_pdf(self):
            # Generate a minimal valid one-page PDF in memory without extra
            # dependencies; exercise actual pdftotext if installed.
            if not shutil.which("pdftotext"):self.skipTest("Poppler not installed")
            content=b"BT /F1 18 Tf 50 750 Td (Happy Hour) Tj 0 -30 Td (Monday-Friday 3 PM-6 PM) Tj ET"
            objects=[b"<< /Type /Catalog /Pages 2 0 R >>",b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",b"<< /Length "+str(len(content)).encode()+b" >>\nstream\n"+content+b"\nendstream"]
            pdf=bytearray(b"%PDF-1.4\n");offsets=[0]
            for i,obj in enumerate(objects,1):
                offsets.append(len(pdf));pdf.extend(f"{i} 0 obj\n".encode()+obj+b"\nendobj\n")
            x=len(pdf);pdf.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
            for off in offsets[1:]:pdf.extend(f"{off:010d} 00000 n \n".encode())
            pdf.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n".encode())
            class Fake:
                def download(self,*a,**k):return bytes(pdf),"https://example.com/happy-hour.pdf","application/pdf"
            w,tag,_,_=read_menu_media("https://example.com/happy-hour.pdf",Fake())
            self.assertEqual(tag,"PDF text");self.assertTrue(w)
        def test_seed(self):
            data=h.read(HERE/"happy_hours_seed.json",{})
            self.assertGreaterEqual(len(data["venues"]),134);self.assertTrue(all(h.valid(v) for v in data["venues"]))
    result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Tests))
    if not result.wasSuccessful():raise SystemExit(1)

if __name__=="__main__":main()
