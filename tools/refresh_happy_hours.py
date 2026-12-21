#!/usr/bin/env python3
"""Refresh verified recurring happy-hour schedules; discover public venue websites.
No paid API, no browser automation, no AI extraction, no login or paywall bypass.
OSM is discovery only; schedule facts must come from a venue website.
"""
import argparse
import concurrent.futures
import datetime as dt
import hashlib
import json
import re
import socket
import ipaddress
import threading
import time
import unicodedata
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError
from urllib.robotparser import RobotFileParser
from zoneinfo import ZoneInfo

AGENT = "GetOutLA-HappyHours/1.0 (+https://getoutla.com/)"
BOT = "GetOutLA-HappyHours"
TODAY = dt.datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()
HERE = Path(__file__).resolve().parent
DAYS = "sun mon tue wed thu fri sat".split()
DAY = r"(?:sun(?:day)?|mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|thu(?:rs?(?:day)?)?|fri(?:day)?|sat(?:urday)?)"
DAYSPEC = rf"(?:daily|every day|seven days a week|weekdays|weekends|{DAY}(?:\s*(?:-|to|through|thru|,|/|&|and)\s*{DAY})*)"
CLOCK = r"(?:\d{1,2}(?::[0-5]\d)?\s*(?:[ap]\.?\s*m\.?)?|noon|midnight)"
RANGE = re.compile(rf"(?<![\d$])({CLOCK})\s*(?:-|to|until)\s*({CLOCK})(?![\d$])",re.I)
DAYTIME = re.compile(rf"\b({DAYSPEC})\b[\s:|,;]*(?:from\s+)?",re.I)
HH = re.compile(r"\bhappy\s*hours?\b", re.I)
CLOSURE = re.compile(r"\b(?:no longer (?:offer|serv)|happy hour (?:is )?(?:temporarily )?(?:cancelled|canceled|discontinued|suspended)|not offering happy hour)\b",re.I)
LIMITED = re.compile(r"\b(?:all day|until close|to close|closing|game days?|holidays only|select dates|temporarily|limited time|special event|during games?)\b",re.I)
BLOCKS = {"p","div","section","article","li","tr","td","br","h1","h2","h3","h4","h5","h6","address","header","footer","main","ul","ol","table"}
SKIP = {"script","style","noscript","svg","template"}
OVERPASS = "https://overpass-api.de/api/interpreter"
OSM_QUERY = '''[out:json][timeout:90];
area["boundary"="administrative"]["admin_level"="6"]["name"="Los Angeles County"]->.a;
(
 nwr(area.a)["amenity"~"^(bar|pub|restaurant|biergarten|fast_food|cafe|food_court|ice_cream)$"]["name"]["website"];
 nwr(area.a)["amenity"~"^(bar|pub|restaurant|biergarten|fast_food|cafe|food_court|ice_cream)$"]["name"]["contact:website"];
 nwr(area.a)["shop"~"^(bakery|supermarket|deli|convenience)$"]["name"]["website"];
 nwr(area.a)["shop"~"^(bakery|supermarket|deli|convenience)$"]["name"]["contact:website"];
);
out tags;'''
# Source pages are cached per run so chains and shared directories are not
# repeatedly downloaded. Limit requests per host and honor robots and HTTP errors.
class PageError(Exception): pass

def normalized(value):
    s=unicodedata.normalize("NFKD",str(value)).lower()
    s="".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+"," ",s).strip()

def canonical(url):
    try:
        p=urlsplit(url.strip())
        if p.scheme not in ("http","https") or not p.hostname or p.username or p.password or p.port not in (None,80,443):return ""
        host=p.hostname.lower().rstrip(".")
        if not "." in host or host.endswith((".local",".internal",".test",".onion")):return ""
        try:ipaddress.ip_address(host);return ""
        except ValueError:pass
        return "https://"+host+(p.path or "/")+(("?"+p.query) if p.query else "")
    except (ValueError,AttributeError):return ""

def public_host(url):
    u=canonical(url)
    if not u:raise PageError("invalid website")
    host=urlsplit(u).hostname
    try:
        ips={a[4][0] for a in socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)}
        if not ips or any(not ipaddress.ip_address(i).is_global for i in ips):raise PageError("non-public website")
    except OSError as e:raise PageError("DNS unavailable") from e
    return u

class SafeRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old=urlsplit(req.full_url).hostname
        new=public_host(newurl)
        if urlsplit(new).hostname.removeprefix("www.")!=old.removeprefix("www."):
            raise PageError("cross-site redirect; review manually")
        if urlsplit(newurl).scheme!="https":raise PageError("non-HTTPS redirect")
        return super().redirect_request(req,fp,code,msg,headers,new)

OPENER=build_opener(SafeRedirect())
class Web:
    def __init__(self):
        self.lock=threading.Lock(); self.hostlocks={}; self.robots={}; self.pages={}; self.last={}
    def hostlock(self,host):
        with self.lock:return self.hostlocks.setdefault(host,threading.Lock())
    def raw(self,url,limit=1_800_000,timeout=15):
        url=public_host(url)
        host=urlsplit(url).hostname.removeprefix("www.")
        wait=1.1-(time.monotonic()-self.last.get(host,0))
        if wait>0:time.sleep(wait)
        self.last[host]=time.monotonic()
        req=Request(url,headers={"User-Agent":AGENT,"Accept":"text/html,application/json,text/plain;q=0.8,*/*;q=0.1"})
        try:
            with OPENER.open(req,timeout=timeout) as r:
                buf=r.read(limit+1)
                if len(buf)>limit:raise PageError("response too large")
                return buf.decode(r.headers.get_content_charset() or "utf-8",errors="replace"),r.geturl()
        except HTTPError as e:raise PageError("HTTP "+str(e.code)) from e
        except (OSError,ValueError) as e:raise PageError("request unavailable") from e
    def fetch(self,url):
        url=canonical(url)
        if not url:raise PageError("invalid website")
        h=urlsplit(url).hostname.removeprefix("www.")
        with self.hostlock(h):
            if url in self.pages:
                result=self.pages[url]
                if isinstance(result,Exception):raise result
                return result
            try:
                if h not in self.robots:
                    robots_url="https://"+urlsplit(url).hostname+"/robots.txt"
                    parser=RobotFileParser();parser.set_url(robots_url)
                    try:txt,_=self.raw(robots_url,350_000);parser.parse(txt.splitlines())
                    except PageError as e:
                        if str(e) in ("HTTP 404","HTTP 410"):parser.parse([])
                        else:raise PageError("robots unavailable or restricted") from e
                    self.robots[h]=parser
                robot=self.robots[h]
                if not robot.can_fetch(BOT,url):raise PageError("robots disallows")
                delay=robot.crawl_delay(BOT) or 0
                if delay>20:raise PageError("site crawl delay exceeds budget")
                if delay:time.sleep(max(0,delay-(time.monotonic()-self.last.get(h,0))))
                body,final=self.raw(url)
                if not robot.can_fetch(BOT,final):raise PageError("redirect restricted by robots")
                page=HTML(body,final)
                if len(page.text)<40:raise PageError("empty or unsupported page")
                self.pages[url]=page
                return page
            except PageError as e:
                self.pages[url]=e;raise

class HTML(HTMLParser):
    def __init__(self,raw,url):
        super().__init__(convert_charrefs=True)
        self.url=url;self.parts=[];self.links=[];self.skipped=0;self.cur=None
        self.feed(raw)
        self.text="\n".join(re.sub(r"\s+"," ",x).strip() for x in "".join(self.parts).splitlines() if x.strip())
    def handle_starttag(self,tag,attrs):
        if tag in SKIP:self.skipped+=1
        if self.skipped:return
        if tag in BLOCKS:self.parts.append("\n")
        if tag=="a":
            href=dict(attrs).get("href","")
            self.cur=[urljoin(self.url,href),""]
    def handle_endtag(self,tag):
        if tag in SKIP:
            if self.skipped:self.skipped-=1
            return
        if self.skipped:return
        if tag in BLOCKS:self.parts.append("\n")
        if tag=="a" and self.cur:self.links.append(tuple(self.cur));self.cur=None
    def handle_data(self,data):
        if not self.skipped:
            self.parts.append(data+" ")
            if self.cur:self.cur[1]+=data+" "

def parse_days(s):
    s=s.lower()
    if s in ("daily","every day","seven days a week"):return list(range(7))
    if s=="weekdays":return [1,2,3,4,5]
    if s=="weekends":return [0,6]
    found=list(re.finditer(DAY,s,re.I))
    if not found:return []
    result={DAYS.index(found[0].group()[:3])}
    for a,b in zip(found,found[1:]):
        x,y=DAYS.index(a.group()[:3]),DAYS.index(b.group()[:3])
        if re.search(r"-|\b(?:to|through|thru)\b",s[a.end():b.start()]):
            for j in range(1,8):
                result.add((x+j)%7)
                if (x+j)%7==y:break
        else:result.add(y)
    return sorted(result)

def clock(s,other=None):
    s=re.sub(r"[.\s]","",s.lower())
    if s=="noon":return 12*60
    if s=="midnight":return 0
    m=re.fullmatch(r"(\d{1,2})(?::([0-5]\d))?([ap]m)?",s)
    if not m:return None
    h=int(m[1]);minute=int(m[2] or 0);ampm=m[3]
    if not ampm and other:
        z=re.search(r"([ap])m$",re.sub(r"[.\s]","",other.lower()))
        ampm=z[1]+"m" if z else None
    if ampm:
        if not 1<=h<=12:return None
        h=h%12+(12 if ampm=="pm" else 0)
    elif not (13<=h<=23 or h==0):return None # ambiguous bare 1–12
    return h*60+minute if h<24 else None

def flatten(text):
    return text.lower().replace("–","-").replace("—","-").replace("−","-").replace(" "," ")

def parse_windows(text):
    """Explicit day/time ranges only. Reject ambiguity instead of assuming.
    One day or range may precede one or more ranges on a line.
    """
    text=flatten(text)
    if LIMITED.search(text) or CLOSURE.search(text):return []
    matches=list(DAYTIME.finditer(text));windows=[]
    for i,d in enumerate(matches):
        piece=text[d.end():matches[i+1].start() if i+1<len(matches) else len(text)]
        if len(piece)>160:piece=piece[:160]
        ranges=list(RANGE.finditer(piece))
        if not ranges:continue
        if len(piece[:ranges[0].start()].strip())>30:continue
        days=parse_days(d[1])
        for m in ranges:
            a,b=clock(m[1],m[2]),clock(m[2],m[1])
            if a is None or b is None or a==b:continue
            # A missing AM/PM may be inferred only when same-meridiem
            # produces a short forward interval (3–6 PM); not 11–6 PM.
            explicit=lambda s:bool(re.search(r"[ap]\.?\s*m\.?|noon|midnight",s))
            duration=(b-a)%1440
            if not(explicit(m[1]) and explicit(m[2])) and duration>8*60:continue
            if not 15<=duration<=16*60:continue
            windows.append({"days":days,"start":f"{a//60:02d}:{a%60:02d}","end":f"{b//60:02d}:{b%60:02d}"})
    if not windows:
        # Some official location pages put times first: "3pm–6pm | Tues-Fri".
        for m in RANGE.finditer(text):
            tail=text[m.end():m.end()+80]
            d=re.match(rf"\s*[|,;:]?\s*({DAYSPEC})\b",tail,re.I)
            if not d:continue
            a,b=clock(m[1],m[2]),clock(m[2],m[1])
            if a is None or b is None or a==b or not 15<=(b-a)%1440<=8*60:continue
            windows.append({"days":parse_days(d[1]),"start":f"{a//60:02d}:{a%60:02d}","end":f"{b//60:02d}:{b%60:02d}"})
    return unique_windows(windows)

def unique_windows(windows):
    grouped={}
    for w in windows:grouped.setdefault((w["start"],w["end"]),set()).update(w["days"])
    return [{"days":sorted(d),"start":a,"end":b} for (a,b),d in sorted(grouped.items())]

def signature(windows):
    return {(d,w["start"],w["end"]) for w in windows for d in w["days"]}

def sections(text):
    # Prefer small, genuinely happy-hour text sections; stop before other
    # menus/opening-hours headings so business hours cannot become deal hours.
    lines=text.splitlines()
    for i,line in enumerate(lines):
        if not HH.search(line) or len(line)>220:continue
        # Ignore navigation labels that contain many unrelated menu items.
        if re.search(r"\b(?:breakfast|brunch|dinner|lunch)\b",line,re.I) and not RANGE.search(flatten(line)):continue
        chunk=[line]
        for nxt in lines[i+1:i+9]:
            if re.match(r"^(?:regular (?:menu|hours)|operation hours|hours of operation|business hours|opening hours|hours|menus?|lunch(?: menu)?|dinner(?: menu)?|brunch(?: menu)?|takeout|reservations?|contact|location(?: info)?|address|directions|daily specials)(?:\s*[:.-]?\s*)$",nxt,re.I):break
            if HH.search(nxt):break
            if len(" ".join(chunk))+len(nxt)>420:break
            chunk.append(nxt)
        yield " ".join(chunk)

def extract(text):
    if CLOSURE.search(text):return [],"discontinued"
    values={}
    for block in sections(text):
        ws=parse_windows(block)
        if ws:values[tuple(sorted(signature(ws)))]=ws
    if not values:return [],"no explicit recurring happy-hour schedule"
    if len(values)!=1:return [],"conflicting or multiple schedules"
    return next(iter(values.values())),"parsed"

def identity(candidate,page):
    # Candidate data identifies a lead, not proof. The official page must
    # corroborate name and street address before schedules may auto-publish.
    addr=normalized(candidate.get("address","")).split()
    name=normalized(candidate.get("name",""))
    full=normalized(page.text)
    if not addr or not re.match(r"^\d",addr[0]) or len(addr)<4 or not name:return False
    # Normalize common street abbreviations before comparison.
    def street(s):
        return re.sub(r"\b(street|avenue|boulevard|drive|road|place|highway|parkway|suite|north|south|west|east)\b",lambda m:dict(street="st",avenue="ave",boulevard="blvd",drive="dr",road="rd",place="pl",highway="hwy",parkway="pkwy",suite="ste",north="n",south="s",west="w",east="e")[m[0]],s)
    # Full street segment (up to comma); business names must match in text.
    street_part=street(normalized(candidate["address"].split(",")[0]))
    return bool(street_part and re.search(r"\b"+re.escape(street_part)+r"\b",street(full)) and re.search(r"\b"+re.escape(name)+r"\b",full))

def relevant_links(page):
    host=urlsplit(page.url).hostname.removeprefix("www.")
    found=[]
    for href,label in page.links:
        u=canonical(href)
        if not u or u==canonical(page.url) or urlsplit(u).hostname.removeprefix("www.")!=host:continue
        if urlsplit(u).path.lower().endswith((".pdf",".jpg",".png",".zip")):continue
        if HH.search(label+" "+urlsplit(u).path.replace("-"," ")) and u not in found:found.append(u)
    return found[:2]

def read(path,default):
    try:return json.loads(Path(path).read_text())
    except (FileNotFoundError,ValueError):return default

def write(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+".tmp");tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2)+"\n");tmp.replace(path)

def valid(v):
    return isinstance(v,dict) and all(v.get(k) for k in ("id","name","area","address","url","windows")) and all(w.get("days") and all(type(d)==int and 0<=d<=6 for d in w["days"]) and re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d",w.get("start","")) and re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d",w.get("end","")) and w["start"]!=w["end"] for w in v["windows"])

def stale(v,days=75):
    try:return (dt.date.fromisoformat(TODAY)-dt.date.fromisoformat(v["checked"])).days>=days
    except (ValueError,KeyError):return True

def regional_recheck(v,web):
    """Only recognize precise, previously researched shared official claims.
    Branch address must still appear on the brand's own site.
    """
    source=v.get("sourceUrl","")
    if not (source in ("https://www.islandsrestaurants.com/los-angeles/","https://www.eltorito.com/special/happy-hour/","https://lalasgrill.com/")):return None
    try:
        page=web.fetch(source)
        body=flatten(page.text)
        base=re.sub(r"\s+"+re.escape(v["area"])+r"$","",v["name"],flags=re.I)
        if "eltorito.com" in source:
            location=web.fetch(v["url"])
            # Exact regular offer and known published exception list.
            if not identity({**v,"name":base},location):return "location address needs review"
            regular=re.search(r"monday\s*-\s*friday\s+from\s+3\s*pm\s*-\s*7\s*pm",body)
            exception=re.search(r"happy hour is from 3\s*-\s*9\s*pm at the following locations:\s*([^\n]+)",body)
            if not (regular and exception):return "shared schedule wording changed; review"
            long=bool(re.search(r"\b"+re.escape(v["area"].lower())+r"\b",exception[1]))
            expected=[{"days":[1,2,3,4,5],"start":"15:00","end":"21:00" if long else "19:00"}]
        else:
            if not identity({**v,"name":base},page):return "regional address needs review"
            if "islandsrestaurants.com" in source:
                if not re.search(r"happy hour specials weekdays from 3\s*pm\s*(?:-|to)\s*6:30\s*pm",body):return "shared schedule wording changed; review"
                expected=[{"days":[1,2,3,4,5],"start":"15:00","end":"18:30"}]
            else:
                if not re.search(r"happy hour:\s*monday\s*-\s*friday,?\s*3:00\s*pm\s*-\s*6:00\s*pm,?\s*at all locations",body):return "shared schedule wording changed; review"
                expected=[{"days":[1,2,3,4,5],"start":"15:00","end":"18:00"}]
        return "schedule reconfirmed" if signature(expected)==signature(v["windows"]) else "possible schedule change; review required"
    except PageError as e:return str(e)

def recheck(v,web):
    v=dict(v);source=v.get("sourceUrl") or v.get("menuUrl") or v["url"]
    base=re.sub(r"\s+"+re.escape(v["area"])+r"$","",v["name"],flags=re.I)
    result="no location-specific schedule confirmed"
    regional=regional_recheck(v,web)
    if regional is not None:
        if regional=="schedule reconfirmed":v["checked"]=TODAY;v.pop("activeEligible",None)
        elif regional=="possible schedule change; review required" or stale(v):v["activeEligible"]=False
        return v,regional
    # Start on the venue website. Shared tourism/regional sites may be
    # reachable but cannot validate every location from an unrelated section.
    urls=list(dict.fromkeys([v["url"],source]))
    for url in urls:
        try:
            p=web.fetch(url)
            identified=identity({**v,"name":base},p)
            # Directory links deliberately stay review-only unless we find
            # the official venue website separately.
            directory= v.get("sourceType")=="local-directory" and url==source
            if directory or not identified:
                result="source reachable; location-specific recheck needs review";continue
            if CLOSURE.search(p.text):
                v["activeEligible"]=False;return v,"explicitly suspended"
            body=p.text
            if v["name"] in ("Lunetta","Sirena at The Georgian"):
                body=re.sub(r"\b(?:golden|aperitivo) hour\b","Happy Hour",body,flags=re.I)
            windows,reason=extract(body)
            # For official site links, the same address-confirmed page may
            # point to a dedicated happy-hour page on the same domain.
            if not windows:
                for linked in relevant_links(p):
                    try:
                        wins,why=extract(web.fetch(linked).text)
                        if wins:windows=wins;break
                    except PageError:pass
            if windows and signature(windows)==signature(v["windows"]):
                v["checked"]=TODAY;v.pop("activeEligible",None);return v,"schedule reconfirmed"
            if windows and not signature(windows).issubset(signature(v["windows"])):
                v["activeEligible"]=False;return v,"possible schedule change; review required"
            if windows:result="partial schedule match; review remaining windows"
            else:result=reason
        except PageError as e:result=str(e)
    if stale(v):v["activeEligible"]=False
    return v,result

def osm_leads(web):
    # One modest county-level query, only every 30 days. OSM data is
    # licensed ODbL. The lead queue is a separate attributed dataset.
    url=OVERPASS+"?"+urlencode({"data":OSM_QUERY})
    text,_=web.raw(url,limit=14_000_000,timeout=110)
    raw=json.loads(text);out={}
    for e in raw.get("elements",[]):
        t=e.get("tags",{});name=t.get("name","").strip();website=canonical(t.get("contact:website") or t.get("website") or "")
        street=t.get("addr:street","");number=t.get("addr:housenumber","");city=t.get("addr:city","")
        if not(name and website and street and number and city):continue
        if urlsplit(website).hostname.removeprefix("www.") in {"facebook.com","instagram.com","yelp.com","tripadvisor.com","doordash.com","ubereats.com","grubhub.com","toasttab.com","opentable.com","maps.google.com","google.com","linktr.ee"}:continue
        address=f"{number} {street}, {city}, CA"+(" "+t["addr:postcode"] if t.get("addr:postcode") else "")
        key=normalized(name)+"|"+normalized(address)
        out[key]={"id":"hh-discovered-"+hashlib.sha256(key.encode()).hexdigest()[:18],"name":name,"area":t.get("addr:suburb") or city,"address":address,"url":website,"osm":f'{e["type"]}/{e["id"]}'}
    return list(out.values()),len(raw.get("elements",[]))

def discover(candidate,web):
    try:
        p=web.fetch(candidate["url"])
        if not identity(candidate,p):return None,"official website/address not corroborated"
        windows,reason=extract(p.text)
        source=p.url
        if not windows and reason!="discontinued":
            for u in relevant_links(p):
                try:
                    linked=web.fetch(u);wins,why=extract(linked.text)
                    if wins:windows,source=wins,linked.url;break
                    reason=why
                except PageError:continue
        if not windows:return None,reason
        # Reject apparently chain-wide menus if another location is explicitly
        # named on the page. Leads already require an exact address on the
        # venue's page; a linked same-domain happy-hour menu is accepted.
        result={k:candidate[k] for k in ("id","name","area","address","url")}
        result.update(windows=windows,menuUrl=source,sourceUrl=source,sourceType="official-osm-discovery",checked=TODAY,closedDates=[],deal="Happy-hour specials.",note="Confirm location-specific specials and holiday changes with venue.",osm=candidate.get("osm"))
        return result,"new schedule confirmed"
    except PageError as e:return None,str(e)

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output",type=Path,default=Path("happy-hours.json"))
    ap.add_argument("--seed",type=Path,default=HERE/"happy_hours_seed.json")
    ap.add_argument("--max-leads",type=int,default=100)
    ap.add_argument("--max-rechecks",type=int,default=250)
    ap.add_argument("--no-discovery",action="store_true")
    ap.add_argument("--self-test",action="store_true")
    a=ap.parse_args()
    if a.self_test:return self_test()
    seed=read(a.seed,{})
    if not seed.get("venues") or not all(valid(v) for v in seed["venues"]):raise SystemExit("Invalid seed")
    old=read(a.output,{})
    venues={v["id"]:v for v in seed["venues"]}
    for v in old.get("venues",[]):
        if valid(v) and (v["id"] not in venues or v.get("checked","")>=venues[v["id"]].get("checked","")):venues[v["id"]]=v
    folder=a.output.parent; queuefile=folder/"happy-hours-osm-leads.json"; auditfile=folder/"happy-hours-audit.json"
    queue=read(queuefile,{"leads":[],"updated":"","rawMatches":0})
    previous=read(auditfile,{})
    last={r["id"]:r for r in previous.get("checks",[]) if "id" in r}
    web=Web(); discovery_note="not requested"
    if not a.no_discovery:
        try:due=(dt.date.fromisoformat(TODAY)-dt.date.fromisoformat(queue["updated"])).days>=30
        except (ValueError,KeyError):due=True
        if due:
            try:
                leads,raw=osm_leads(web)
                queue={"updated":TODAY,"rawMatches":raw,"leads":leads,"attribution":"© OpenStreetMap contributors","license":"https://www.openstreetmap.org/copyright"}
                write(queuefile,queue);discovery_note="OSM leads refreshed"
            except (PageError,ValueError,KeyError) as e:discovery_note="OSM refresh unavailable; retained queue: "+str(e)
        else:discovery_note="using cached monthly OSM lead queue"
    def due(id,days):
        try:return (dt.date.fromisoformat(TODAY)-dt.date.fromisoformat(last[id]["attempted"])).days>=days
        except (ValueError,KeyError):return True
    known=sorted((v for v in venues.values() if due(v["id"],7)),key=lambda v:(last.get(v["id"],{}).get("attempted",""),v["id"]))[:max(0,a.max_rechecks)]
    identities={(normalized(v["name"]),normalized(v["address"])) for v in venues.values()}
    # Prevent name variants of existing chains/venues being added twice.
    def physical_key(v):
        street=normalized(v["address"].split(",")[0])
        street=re.sub(r"\b(street|avenue|boulevard|drive|road|place|highway|parkway|north|south|west|east)\b",lambda m:dict(street="st",avenue="ave",boulevard="blvd",drive="dr",road="rd",place="pl",highway="hwy",parkway="pkwy",north="n",south="s",west="w",east="e")[m[0]],street)
        return street
    addresses={physical_key(v) for v in venues.values()}
    url_counts=Counter(c["url"] for c in queue.get("leads",[]))
    pending=[c for c in queue.get("leads",[]) if due(c["id"],45) and c["id"] not in venues and (normalized(c["name"]),normalized(c["address"])) not in identities and physical_key(c) not in addresses and url_counts[c["url"]]==1]
    pending.sort(key=lambda c:(last.get(c["id"],{}).get("attempted",""),c["id"]))
    pending=pending[:max(0,a.max_leads)] if not a.no_discovery else []
    counts=Counter()
    def record(v,status,lead=False):
        counts[status]+=1
        last[v["id"]]={"id":v["id"],"name":v["name"],"area":v["area"],"url":v.get("sourceUrl") or v["url"],"attempted":TODAY,"status":status,"candidate":lead}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for v,status in pool.map(lambda v:recheck(v,web),known):
            venues[v["id"]]=v;record(v,status)
        for c,(v,status) in zip(pending,pool.map(lambda c:discover(c,web),pending)):
            record(c,status,True)
            if v and valid(v):
                key=physical_key(v)
                if key not in addresses:
                    venues[v["id"]]=v;addresses.add(key)
    for v in venues.values():
        if stale(v):v["activeEligible"]=False
    data={"timezone":"America/Los_Angeles","verified":max(v.get("checked","") for v in venues.values()),"generatedAt":TODAY,"venues":list(venues.values()),"discoveryAttribution":"Venue leads from © OpenStreetMap contributors (ODbL); schedules from linked sources."}
    write(a.output,data)
    audit={"generatedAt":TODAY,"trackedLocations":len(venues),"eligibleLocations":sum(v.get("activeEligible",True) for v in venues.values()),"rechecked":len(known),"candidateChecks":len(pending),"results":dict(counts),"discovery":discovery_note,"osmRawMatches":queue.get("rawMatches",0),"osmAddressedLeads":len(queue.get("leads",[])),"checks":list(last.values()),"osmAttribution":"© OpenStreetMap contributors; https://www.openstreetmap.org/copyright"}
    write(auditfile,audit)
    write(folder/"happy-hours-osm-derived.json",{"license":"ODbL 1.0 https://opendatacommons.org/licenses/odbl/1-0/","attribution":"© OpenStreetMap contributors https://www.openstreetmap.org/copyright","venues":[v for v in venues.values() if v.get("osm")]})
    print(json.dumps({k:v for k,v in audit.items() if k!="checks"},indent=2))

def self_test():
    import unittest
    class Tests(unittest.TestCase):
        def test_weekday(self):
            self.assertEqual(signature(extract("Happy Hour\nMonday–Friday\n3 PM–7 PM\nLunch\nDaily 11 AM–2 PM")[0]),{(d,"15:00","19:00") for d in range(1,6)})
        def test_weekend(self):
            self.assertEqual(extract("Happy hour\nSaturday and Sunday: 3-5pm")[0],[{"days":[0,6],"start":"15:00","end":"17:00"}])
        def test_time_first(self):
            self.assertEqual(extract("Happy Hour\n3pm–6pm | Tues-Fri")[0],[{"days":[2,3,4,5],"start":"15:00","end":"18:00"}])
        def test_overnight(self):
            self.assertEqual(extract("Happy hour\nFri–Sat 9 PM to 1 AM")[0],[{"days":[5,6],"start":"21:00","end":"01:00"}])
        def test_no_guesses(self):
            for t in ("Happy Hour\nMon-Fri 4-6", "Happy hour\nSunday all day", "Happy hour\nTue-Sun 4 PM - close", "Lunch\nMonday-Friday 11am-2pm", "Happy Hour\nMon 4–6 PM\nLimited time"):
                self.assertFalse(extract(t)[0],t)
        def test_discontinued(self):self.assertEqual(extract("Happy hour is discontinued")[1],"discontinued")
        def test_conflict(self):
            self.assertFalse(extract("Happy Hour\nMon-Fri 3-5 PM\nHappy Hour\nMon-Fri 4-6 PM")[0])
        def test_identity(self):
            v={"name":"Foo Bar","address":"123 Main Street, Los Angeles, CA"}
            self.assertTrue(identity(v,HTML("<h1>Foo Bar</h1><p>123 Main St</p>","https://example.com/")))
            self.assertFalse(identity(v,HTML("<h1>Foo Bar</h1><p>124 Main St</p>","https://example.com/")))
        def test_unsafe_url(self):
            for u in ("file:///etc/passwd","https://127.0.0.1/","http://localhost/a","https://a.com:123/a","https://abc@a.com/"):self.assertFalse(canonical(u))
        def test_discovery_and_recheck(self):
            c={"id":"new","name":"Foo Bar","area":"Los Angeles","address":"123 Main St, Los Angeles, CA","url":"https://example.com/","osm":"node/1"}
            class FakeWeb:
                def __init__(self,hours):self.hours=hours
                def fetch(self,url):return HTML("<h1>Foo Bar</h1><p>123 Main Street, Los Angeles, CA</p><h2>Happy Hour</h2><p>Mon-Fri "+self.hours+"</p>",url)
            v,status=discover(c,FakeWeb("3 PM–6 PM"))
            self.assertEqual(status,"new schedule confirmed")
            self.assertTrue(valid(v))
            self.assertEqual(recheck(v,FakeWeb("3 PM–6 PM"))[1],"schedule reconfirmed")
            self.assertFalse(recheck(v,FakeWeb("4 PM–6 PM"))[0]["activeEligible"])
        def test_seed(self):
            rows=read(HERE/"happy_hours_seed.json",{})["venues"];self.assertGreater(len(rows),100);self.assertTrue(all(valid(v) for v in rows));self.assertEqual(len(set(v["id"] for v in rows)),len(rows))
    r=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Tests))
    if not r.wasSuccessful():raise SystemExit(1)
if __name__=="__main__":main()
