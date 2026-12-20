"""Public foraging calendars: three Tribe APIs and one organizer's dated registration links.
No Eventbrite API key, login, scraping of private listings, or fabricated recurring dates.
"""
import json, re
from datetime import date, datetime
from html import unescape
from urllib.parse import urlencode, urlparse
from lib import Result, make_event, parse_html, infer_date, month_num, SPORT_CAT, WORKSHOP

SOURCES = [
    dict(id="friendsofgriffithpark.org", name="Friends of Griffith Park", url="https://friendsofgriffithpark.org/calendar-of-events/", group="Outdoors"),
    dict(id="schoolofself-reliance.com", name="School of Self-Reliance", url="https://www.schoolofself-reliance.com/events/", group="Outdoors"),
    dict(id="lamushrooms.org", name="Los Angeles Mycological Society", url="https://lamushrooms.org/events/", group="Outdoors"),
    dict(id="urbanoutdoorskills.com", name="Urban Outdoor Skills", url="https://www.urbanoutdoorskills.com/classes", group="Outdoors"),
]
BY_ID = {s["id"]: s for s in SOURCES}
TOPIC = re.compile(r"\b(?:forag\w*|mushrooms?|fungi|mycolog\w*|ethno[- ]?botan\w*|wild (?:foods?|plants?)|edible plants?|plant identif\w*|wildcraft\w*)\b", re.I)
BAD = re.compile(r"\b(?:cancelled|canceled|postponed|members[- ]only|private event|online only|sold out)\b", re.I)
LOCAL = re.compile(r"\b(?:Los Angeles|Griffith Park|Glendale|Pasadena|Altadena|Sylmar|Arroyo Seco|Angeles National Forest|Hahamongna|San Gabriel|Burbank|Hollywood|Long Beach|Santa Monica|Claremont|Malibu|Torrance|Arcadia|La Ca[nñ]ada)\b", re.I)
def plain(value):
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", str(value or ""))).split())
def clock(d):
    return d.strftime("%I:%M %p").lstrip("0")
def span(start, end):
    return clock(start) + (" – " + clock(end) if end and end.date() == start.date() and end > start else "")
def price(cost):
    c=plain(cost)
    if c.lower()=="free": return 0, "Free"
    nums=re.findall(r"\$\s*(\d+(?:\.\d{1,2})?)",c)
    if not nums:return None,None
    n=min(map(float,nums))
    return n, ("From $" if len(nums)>1 else "$")+f"{n:g}"

def tribe_event(src, item, ctx):
    title=plain(item.get("title"))
    desc=plain(item.get("description"))
    sid=src["id"]
    # LAMS posts general meetings under a generic title; their program is in the description.
    if sid=="lamushrooms.org" and not TOPIC.search(title):
        m=re.search(r"(?:Program:\s*[\"“]?)([^\n\"”]+)", desc, re.I)
        # The event title stays stable; append the explicitly named program when present.
        if m and TOPIC.search(m.group(1)):
            title=title+" — "+m.group(1).strip()
        elif TOPIC.search(desc) and re.search(r"\bmeeting\b",title,re.I):
            # Some API descriptions contain the program as a standalone <strong>.
            program=re.search(r"<strong[^>]*>([^<]+)</strong>",item.get("description",""),re.I)
            if program and TOPIC.search(plain(program.group(1))):title=title+" — "+plain(program.group(1))
    if not title or not TOPIC.search(title) or BAD.search(title) or BAD.search(desc) or item.get("status") not in (None,"publish"):return None
    if item.get("all_day") is True or re.search(r"\b(?:zoom|webinar|virtual event)\b", title,re.I):return None
    if "cancel" in str(item.get("event_status","")).lower() or "postpon" in str(item.get("event_status","")).lower():return None
    try:
        start=datetime.fromisoformat(item["start_date"])
        end=datetime.fromisoformat(item["end_date"])
    except (KeyError,TypeError,ValueError):return None
    if not ctx.start<=start.date()<=ctx.end:return None
    url=item.get("url","")
    if urlparse(url).scheme!="https" or urlparse(url).netloc.removeprefix("www.")!=sid:return None
    v=item.get("venue")
    v=v if isinstance(v,dict) else {}
    area=plain(v.get("city")); region=plain(v.get("stateprovince") or v.get("state"))
    venue=plain(v.get("venue")); addr=""
    note="Check the organizer’s event page for registration and availability."
    if venue and area and LOCAL.search(area) and (not region or region.lower() in ("ca","california")):
        addr=", ".join(x for x in (plain(v.get("address")),area,"CA",plain(v.get("zip"))) if x)
    elif venue or area: return None
    elif sid=="friendsofgriffithpark.org" and re.search(r"\bGriffith Park\b",desc,re.I):
        venue,area,addr="Griffith Park (meeting point on RSVP)","Los Angeles","Griffith Park, Los Angeles, CA"
        note="RSVP for exact meeting location; map is approximate."
    elif sid=="schoolofself-reliance.com" and re.search(r"(?:location|directions|details) sent (?:with|upon) registration",desc,re.I):
        # These local provider classes with undisclosed meeting points are not assigned invented street addresses.
        place=next((p for p in ("Arroyo Seco","Angeles National Forest","Hahamongna") if re.search(r"\b"+p+r"\b",desc,re.I)),None)
        if not place:return None
        venue=place+" (meeting point on registration)";area="Los Angeles area";addr=place+", Los Angeles County, CA"
        note="Exact meeting location is sent upon registration; map shows the general area only."
    else:return None
    cost,label=price(item.get("cost"))
    if sid=="schoolofself-reliance.com" and cost is not None and re.search(r"senior|student",desc,re.I):
        note+=" Lowest listed rate may be limited to students or seniors."
    if sid=="lamushrooms.org" and re.search(r"\bmeeting\b",title,re.I):
        cat=WORKSHOP
    else:cat=WORKSHOP if re.search(r"ethno[- ]?botan|\bclass\b|workshop",title,re.I) else SPORT_CAT
    return make_event(src,title,start.date(),span(start,end),venue,area,addr,cat,cost,price_label=label,url=url,
                      description=("Guided wild plant or fungi education." if cat==SPORT_CAT else "Educational session about wild plants or fungi."),note=note)

def tribe(src,ctx):
    origin="https://"+urlparse(src["url"]).netloc
    rows=[]; total=None
    for page in range(1,11):
        query=urlencode({"start_date":ctx.start.isoformat(),"end_date":ctx.end.isoformat(),"per_page":50,"page":page})
        raw,_=ctx.http.get(origin+"/wp-json/tribe/events/v1/events?"+query,"application/json")
        data=json.loads(raw)
        items=data.get("events")
        pages=data.get("total_pages")
        if not isinstance(items,list) or not isinstance(pages,int) or pages<0 or (page>1 and pages!=total):
            raise ValueError("Unexpected or changing calendar API response")
        total=pages
        rows.extend(e for obj in items if isinstance(obj,dict) if (e:=tribe_event(src,obj,ctx)))
        if page>=pages:return Result(rows,"checked",f"Public calendar REST API: {len(rows)} qualifying events; all {pages} page(s) read. Location or dates missing and private/online events excluded.")
        if not items:raise ValueError("Calendar API pagination empty before final page")
    return Result(rows,"partial","Calendar API reached 10-page safety limit.")

def urban(src,ctx):
    html,base=ctx.http.get(src["url"])
    tokens=parse_html(html).tokens
    texts=[t[2] if t[0]=="a" else t[1] for t in tokens]
    title="Eco-Friendly Foraging - Plants Walk / Wild Food Tasting & Drinks"
    # Require the exact current section, its documented time and location; no dates invented from recurrence.
    if title not in texts or not any(re.fullmatch(r"10 am\s*-\s*2 pm(?:\s*\(P[DS]T\))?",x,re.I) for x in texts) or "Sylmar area" not in texts:
        return Result([],"partial","Organizer page changed or class time/location missing; no guessed events.")
    weekdays=["monday","tuesday","wednesday","thursday","friday","saturday","sunday"]
    rows=[]
    for t in tokens:
        if t[0]!="a":continue
        u=urlparse(t[1]); txt=t[2].strip()
        if u.scheme!="https" or u.netloc not in ("www.eventbrite.com","eventbrite.com") or not re.fullmatch(r"/e/eco-friendly-foraging-plants-walk-wild-food-tasting-drinks-tickets-\d+/?",u.path):continue
        m=re.fullmatch(r"(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\s+([A-Za-z]+)\s+(\d{1,2})(?:,?\s+(20\d{2}))?",txt,re.I)
        if not m:continue
        mo=month_num(m[2]); 
        if not mo:continue
        try:d=date(int(m[4]),mo,int(m[3])) if m[4] else infer_date(mo,int(m[3]),ctx.today)
        except ValueError:continue
        if not d or not ctx.start<=d<=ctx.end or weekdays[d.weekday()]!=m[1].lower():continue
        rows.append(make_event(src,title,d,"10:00 AM – 2:00 PM","Sylmar area (see registration)","Sylmar","Sylmar, Los Angeles, CA",SPORT_CAT,None,url=t[1],
                               description="Guided edible plant walk with wild food tasting.",note="Exact meeting point, ticket price and availability are on the registration page; map is approximate."))
    return Result(rows,"partial",f"Organizer schedule: {len(rows)} explicit dated registration links; ticket details not automatically retrieved.")

def run(src,ctx):
    return urban(src,ctx) if src["id"]=="urbanoutdoorskills.com" else tribe(src,ctx)
