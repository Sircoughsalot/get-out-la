#!/usr/bin/env python3
"""Optional, conservative public calendar metadata collector. Python 3.11+, stdlib only.
Checks the exact roster URLs; only uses public JSON-LD event metadata. No bypasses.
Review outputs before publishing; source terms and permission still govern use.
"""
import argparse, json, re, sys
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from html.parser import HTMLParser
from html import unescape
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlparse, urljoin
from urllib.error import HTTPError, URLError
from urllib.robotparser import RobotFileParser
from concurrent.futures import ThreadPoolExecutor

ROOT=Path(__file__).resolve().parents[1]
TZ=ZoneInfo("America/Los_Angeles")
UA="LAToDoCalendarReader/1.0"
MAX=3_000_000
AREA_NAMES={"los angeles","hollywood","west hollywood","santa monica","pasadena","glendale","long beach","culver city","burbank","beverly hills","inglewood","north hollywood","westwood","silver lake","echo park","koreatown","downtown los angeles","el segundo","torrance","hermosa beach","redondo beach","manhattan beach","venice","sherman oaks","north hills","northridge","studio city","van nuys","malibu","woodland hills","downey","lynwood","santa ana","costa mesa","la mirada","fullerton","anaheim","buena park","santa clarita","san pedro","whittier","alhambra","san gabriel","monterey park","arcadia","south pasadena","altadena","lakewood","carson","compton","gardena","huntington beach","orange","irvine","agoura hills","claremont","pomona","west covina","santa fe springs","commerce","bellflower","cerritos","universal city"}
class Metadata(HTMLParser):
    def __init__(self):
        super().__init__(); self.active=False; self.buf=[]; self.documents=[]
    def handle_starttag(self, tag, attrs):
        if tag=="script" and dict(attrs).get("type","").lower()=="application/ld+json":
            self.active=True; self.buf=[]
    def handle_data(self, data):
        if self.active:self.buf.append(data)
    def handle_endtag(self,tag):
        if tag=="script" and self.active:
            self.active=False
            try:self.documents.append(json.loads("".join(self.buf)))
            except (ValueError,TypeError):pass
def walk(obj):
    if isinstance(obj,dict):
        types=obj.get("@type",[])
        if isinstance(types,str):types=[types]
        if any(str(t).split("/")[-1].endswith("Event") for t in types):yield obj
        for v in obj.values():
            if isinstance(v,(dict,list)):yield from walk(v)
    elif isinstance(obj,list):
        for x in obj:yield from walk(x)
def clean(x):
    return unescape(re.sub(r"<[^>]*>"," ",str(x or ""))).strip()
def get(url, timeout=12):
    with urlopen(Request(url,headers={"User-Agent":UA,"Accept":"text/html,application/json"}),timeout=timeout) as response:
        raw=response.read(MAX+1)
        if len(raw)>MAX:raise ValueError("Response exceeds size limit")
        return raw.decode(response.headers.get_content_charset() or "utf-8",errors="replace"),response.geturl()
def allowed(url):
    p=urlparse(url); robot=RobotFileParser(); robot_url=f"{p.scheme}://{p.netloc}/robots.txt"
    try:
        txt,_=get(robot_url,8); robot.parse(txt.splitlines()); return robot.can_fetch(UA,url)
    except HTTPError as e:
        if e.code==404:return True
        return False
    except Exception:return False
def category(event, src, cats):
    types=str(event.get("@type","")).lower(); group=src["group"]
    if "danceevent" in types or "theaterevent" in types:return cats[4]
    if "musicevent" in types:return cats[0] if group=="Electronic & underground" else cats[1]
    if "comedyevent" in types:return cats[3]
    if "screeningevent" in types:return cats[2]
    if "sportsevent" in types:return cats[7]
    if "exhibitionevent" in types or "visualartsevent" in types:return cats[5]
    return {"Cinema":cats[2],"Comedy":cats[3],"Live music":cats[1],"Electronic & underground":cats[0],"Art & galleries":cats[5],"Theater & dance":cats[4]}.get(group,cats[6])
def encode_event(ev, src, base, cats, start, end):
    if any(x in str(ev.get("eventStatus","")).lower() for x in ("cancelled","canceled","postponed","rescheduled")):return None
    when=ev.get("startDate")
    if not isinstance(when,str):return None
    try:
        d=datetime.fromisoformat(when.replace("Z","+00:00"))
        d=d.replace(tzinfo=TZ) if d.tzinfo is None else d.astimezone(TZ)
    except ValueError:return None
    if not start<=d.date()<=end:return None
    loc=ev.get("location",{})
    if isinstance(loc,list):loc=next((x for x in loc if isinstance(x,dict)),{})
    if not isinstance(loc,dict):return None
    addr=loc.get("address",{})
    if not isinstance(addr,dict):return None
    city=clean(addr.get("addressLocality")); region=clean(addr.get("addressRegion"))
    if city.lower() not in AREA_NAMES or region.lower() not in {"ca","california"}:return None
    title=clean(ev.get("name")); venue=clean(loc.get("name")) or clean(addr.get("streetAddress"))
    if not title or not venue:return None
    address=", ".join(filter(None,[clean(addr.get("streetAddress")),city,region,clean(addr.get("postalCode")),"USA"]))
    offers=ev.get("offers",[]); offers=[offers] if isinstance(offers,dict) else offers
    prices=[]; ticket=""
    if isinstance(offers,list):
        for o in offers:
            if not isinstance(o,dict):continue
            if not ticket and isinstance(o.get("url"),str):ticket=o["url"]
            if str(o.get("priceCurrency","")).upper()!="USD":continue
            try:
                n=float(o.get("lowPrice",o.get("price")))
                if 0<=n<100000:prices.append(n)
            except (ValueError,TypeError):pass
    price=min(prices) if prices else None
    if ev.get("isAccessibleForFree") is True:price=0
    url=ev.get("url") or ticket; linktype="event" if isinstance(url,str) and url else "calendar"
    url=urljoin(base,url) if isinstance(url,str) and url else base
    if urlparse(url).scheme not in {"https","http"}:url=base;linktype="calendar"
    return dict(id=str(ev.get("@id") or f"{src['id']}-{title}-{when}"),title=title,date=d.date().isoformat(),time=d.strftime("%I:%M %p").lstrip("0") if "T" in when else "Time unknown",venue=venue,area=city,address=address,category=category(ev,src,cats),price=price,priceLabel="Price unknown" if price is None else "Free" if price==0 else f"From ${price:.2f}",url=url,linkType=linktype,source=src["name"],description=clean(ev.get("description"))[:500],note="Public structured metadata; verify dates, price and availability on the event page.")
def collect(src,cats,start,end):
    try:
        url=src["url"]
        if not allowed(url):return [],dict(id=src["id"],status="inaccessible",detail="Robots permissions could not be confirmed or disallow this URL; skipped.")
        html,final=get(url)
        if urlparse(final).netloc != urlparse(url).netloc and not allowed(final):return [],dict(id=src["id"],status="inaccessible",detail="Redirect target robots permissions could not be confirmed; skipped.")
        parser=Metadata();parser.feed(html)
        events=[]
        for doc in parser.documents:
            for event in walk(doc):
                e=encode_event(event,src,final,cats,start,end)
                if e:events.append(e)
        return events,dict(id=src["id"],status="partial",detail=f"Fetched roster page; {len(events)} date-matching LA/OC structured events. Linked pages, interactive content and non-structured calendars not audited.")
    except Exception as e:
        return [],dict(id=src["id"],status="inaccessible",detail=f"Attempt failed: {type(e).__name__}: {str(e)[:150]}")
def key(e):
    return tuple(re.sub(r"[^a-z0-9]+"," ",str(e.get(k,"")).lower()).strip() for k in ("title","date","time","venue"))
def main():
    p=argparse.ArgumentParser(description=__doc__);today=datetime.now(TZ).date()
    p.add_argument("--start",type=date.fromisoformat,default=today)
    p.add_argument("--end",type=date.fromisoformat,default=today+timedelta(days=14))
    p.add_argument("--output",type=Path,default=ROOT/"assets"/"events-new.json")
    p.add_argument("--source",action="append",help="Only scan specific source ID(s); default: all sources")
    p.add_argument("--allow-scan",action="store_true",help="Confirm you have checked permission/terms for scanning selected URLs")
    args=p.parse_args()
    if not args.allow_scan:p.error("Review source terms first; then run with --allow-scan. Use --source to limit the scan.")
    if args.end<args.start:p.error("End must not precede start")
    data=json.loads((ROOT/"assets"/"directory.json").read_text(encoding="utf-8"))
    selected=[s for s in data["sources"] if not args.source or s["id"] in args.source]
    if not selected:p.error("No matching source IDs")
    events=[];audit=[]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for ev,au in pool.map(lambda s:collect(s,data["categories"],args.start,args.end),selected):
            events.extend(ev);audit.append(au);print(au["id"],au["status"],len(ev),flush=True)
    dedup={key(e):e for e in events}
    results={"updated":datetime.now(TZ).isoformat(timespec="minutes"),"coverageStart":args.start.isoformat(),"coverageEnd":args.end.isoformat(),"scope":"Automated public-metadata scan — partial coverage, verify manually","events":sorted(dedup.values(),key=lambda e:(e["date"],e["time"],e["title"])),"audit":audit,"venueAudit":[]}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding="utf-8")
    print(f"Wrote {len(dedup)} distinct performances to {args.output}. Review before publishing; no results does not mean no events.")
if __name__=="__main__":main()
