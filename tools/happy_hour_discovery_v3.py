"""Bounded public first-party venue discovery for the V3 happy-hour feed.

This module collects leads, never approves a happy hour from a locator or a
tourism site. The schedule verifier must corroborate identity and hours.
No Google services, scraping of competing happy-hour directories, or private
data collection. All network reads use the existing robots-aware Web client.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from html.parser import HTMLParser
from urllib.parse import urlsplit

# LA County cities and common municipalities/neighborhood addresses. Addresses
# outside this set must independently match the existing county/ABC/OSM registry.
COUNTY_CITIES = set("""agoura hills|alhambra|arcadia|artesia|avalon|azusa|baldwin park|bell|bell gardens|bellflower|beverly hills|bradbury|burbank|calabasas|carson|cerritos|claremont|commerce|compton|covina|cudahy|culver city|diamond bar|downey|duarte|el monte|el segundo|gardena|glendale|glendora|hawaiian gardens|hawthorne|hermosa beach|hidden hills|huntington park|industry|inglewood|irwindale|la canada flintridge|la cañada flintridge|la habra heights|lakewood|la mirada|lancaster|la puente|la verne|lawndale|lomita|long beach|los angeles|lynwood|malibu|manhattan beach|maywood|monrovia|montebello|monterey park|norwalk|palmdale|palos verdes estates|paramount|pasadena|pico rivera|pomona|rancho palos verdes|redondo beach|rolling hills|rolling hills estates|rosemead|san dimas|san fernando|san gabriel|san marino|santa clarita|santa fe springs|santa monica|sierra madre|signal hill|south el monte|south gate|south pasadena|temple city|torrance|vernon|walnut|west covina|west hollywood|westlake village|whittier|altadena|atwater village|canoga park|chatsworth|echo park|encino|eagle rock|granada hills|hacienda heights|highland park|hollywood|koreatown|los feliz|marina del rey|mission hills|north hills|north hollywood|northridge|pacific palisades|panorama city|playa del rey|playa vista|porter ranch|reseda|rowland heights|san pedro|sherman oaks|silver lake|silverlake|studio city|sun valley|sylmar|tarzana|toluca lake|tujunga|valencia|valley village|van nuys|venice|west adams|west hills|west los angeles|westchester|westwood|wilmington|winnetka|woodland hills|stevenson ranch|canyon country|newhall|saugus|santa catalina island""".split("|"))
# ZIPs where several priority neighborhoods are identifiable without guessing
# the neighborhood from a generic Los Angeles address. Overlapping ZIPs are
# intentionally left as city unless a verified neighborhood is already known.
ZIP_AREAS={"90020":"Koreatown","90005":"Koreatown","90010":"Koreatown","90028":"Hollywood","90027":"Los Feliz","90042":"Highland Park","90026":"Echo Park / Silver Lake","90007":"University Park / West Adams","90016":"West Adams","90291":"Venice","90024":"Westwood","91601":"North Hollywood","91606":"North Hollywood","90045":"Westchester","90049":"Brentwood","90039":"Atwater Village","90012":"Downtown LA / Chinatown","90013":"Downtown LA","90014":"Downtown LA","90015":"Downtown LA","90017":"Downtown LA","91030":"South Pasadena","90292":"Marina del Rey","91367":"Woodland Hills","91604":"Studio City","91403":"Sherman Oaks"}
TARGETS=set("""koreatown|hollywood|venice|culver city|los feliz|echo park|highland park|north hollywood|west adams|chinatown|san gabriel valley|san fernando valley|south bay|alhambra|san gabriel|monterey park|arcadia|rosemead|temple city|el monte|west covina|pomona|claremont|torrance|hawthorne|gardena|carson|el segundo|manhattan beach|hermosa beach|redondo beach|san pedro|woodland hills|van nuys|sherman oaks|studio city|northridge|canoga park|burbank|glendale|encino|reseda|tarzana|chatsworth|porter ranch|valley village|playa del rey|playa vista|university park / west adams|echo park / silver lake|downtown la / chinatown""".split("|"))

def county_city(city):
    return re.sub(r"\s+"," ",str(city or "").lower()).strip() in COUNTY_CITIES

def geographic_area(venue, v2):
    city=v2.city_of(venue)
    area=venue.get("area") or city
    if v2.NORMAL(area)==v2.NORMAL(city) and v2.NORMAL(city)=="los angeles":
        return ZIP_AREAS.get(v2.zip_of(venue),area)
    return area

def priority_area(area,v2):
    return v2.NORMAL(area) in _normalized_targets(v2.NORMAL)

@lru_cache(maxsize=4)
def _normalized_targets(normalize):
    return frozenset(normalize(x) for x in TARGETS)

def retry_days(status):
    t=str(status or "").lower()
    if not t:return 0
    if any(x in t for x in ("http 429","http 500","http 502","http 503","http 504","request unavailable","timed out","venue check failed")):return 3
    if any(x in t for x in ("robots","http 401","http 403","crawl delay")):return 30
    if any(x in t for x in ("conflict","ambiguous","partial","ocr","pdf","review")):return 14
    if "no explicit recurring" in t:return 45
    if any(x in t for x in ("website","http 404","http 410","empty or unsupported")):return 14
    return 45

def due_candidate(v,last,age):
    row=last.get(v["id"],{})
    # A newly discovered official website should be checked immediately even
    # if the earlier missing-website search failed.
    if v.get("url") and row.get("status")=="search returned no corroborated website":return True
    if v.get("url") and row.get("url") and v["url"]!=row["url"]:return True
    return age(row.get("attempted"))>=retry_days(row.get("status"))

class JSONLD(HTMLParser):
    def __init__(self,raw):
        super().__init__(convert_charrefs=True)
        self.active=False;self.buff=[];self.values=[]
        self.feed(raw[:2_000_000])
    def handle_starttag(self,tag,attrs):
        if tag=="script" and (dict(attrs).get("type") or "").lower()=="application/ld+json":
            self.active=True;self.buff=[]
    def handle_data(self,data):
        if self.active:self.buff.append(data)
    def handle_endtag(self,tag):
        if self.active and tag=="script":
            self.active=False
            try:self.values.append(json.loads("".join(self.buff)))
            except (ValueError,TypeError):pass

def restaurants(obj,depth=0):
    if depth>14:return
    if isinstance(obj,list):
        for x in obj:yield from restaurants(x,depth+1)
    elif isinstance(obj,dict):
        typ=obj.get("@type",[])
        if isinstance(typ,str):typ=[typ]
        if isinstance(typ,list) and any(str(t).split("/")[-1] in ("Restaurant","BarOrPub","FoodEstablishment","Brewery","NightClub") for t in typ):
            yield obj
        for val in obj.values():
            if isinstance(val,(dict,list)):yield from restaurants(val,depth+1)

def page_entities(page,v2):
    for tree in JSONLD(getattr(page,"raw_html","")).values:
        for r in restaurants(tree):
            a=r.get("address")
            if not isinstance(a,dict):continue
            if str(a.get("addressRegion","")).upper() not in ("CA","CALIFORNIA"):continue
            if not county_city(a.get("addressLocality")):continue
            entry=v2.candidate(r.get("name"),a.get("streetAddress"),a.get("addressLocality"),a.get("postalCode"),r.get("url") or page.url,"official-structured",priority=5)
            if entry:yield entry

def host(u):
    return (urlsplit(u).hostname or "").removeprefix("www.")

def area_hint(url,label):
    # Use tokens only for selecting likely local links, never for publishing
    # guessed addresses or schedules.
    s=re.sub(r"[^a-z0-9]+"," ",(urlsplit(url).path+" "+label).lower())
    # Exclude state directories outside California, even if they share names.
    if re.search(r"/(?:ny|tx|fl|az|nv|il|ma|wa|or|nj|co|ut|ga|pa|oh|mi|va|nc|sc|md|tn|wi|mn|in|mo|dc|ct|ri|la|ok|al|ar|ia|id|ks|ky|me|ms|mt|ne|nh|nm|nd|sd|vt|wv|wy|ak|hi|de)/",urlsplit(url).path.lower()) and not re.search(r"/ca/",urlsplit(url).path.lower()):
        return False
    return any(re.search(r"(?<![a-z0-9])"+re.escape(x)+r"(?![a-z0-9])",s) for x in COUNTY_CITIES)

def brand_match(v,brand,v2):
    key=v2.NORMAL(brand)
    n=v2.name_key(v)
    n=re.sub(r"\b(?:restaurant|steakhouse|bar|grill|bbq|cafe|kitchen)\b","",n).strip()
    return bool(key and (n==key or n.startswith(key+" ") or v2.name_key(v)==key or v2.name_key(v).startswith(key+" ")))

def page_address(text,v2,brand):
    # Visible US postal address in a first-party branch page. Only accept a
    # complete street + city + CA ZIP, and never select one of several
    # plausible addresses on a locator (e.g. corporate office + restaurant).
    out={}
    street=r"\d{1,6}\s+[\w.\-'’]+(?:\s+[\w.\-'’]+){0,9}\s+(?:street|st\.?|avenue|ave\.?|boulevard|blvd\.?|road|rd\.?|drive|dr\.?|way|lane|ln\.?|place|pl\.?|court|ct\.?|highway|hwy\.?|parkway|pkwy\.?|promenade|circle|cir\.?)"
    pattern=re.compile(r"(?<!\w)("+street+r"(?:\s*,?\s*(?:suite|ste|unit|#)\s*[\w-]+)?)\s*[,\n ]+([A-Za-z][A-Za-z .'-]{1,36})\s*,?\s+(?:CA|California)\s+(9\d{4})(?!\d)",re.I)
    # Join only adjacent lines (not unrelated content).
    for m in pattern.finditer(text):
        if not county_city(m[2]):continue
        c=v2.candidate(brand,m[1],m[2],m[3],source="official-locator",priority=7)
        if c:out[(v2.building_key(c),v2.zip_of(c))]=c
    return list(out.values())

def local_chain_links(page,config,v2):
    hosts=set(config.get("hosts") or [host(config["url"])])
    prefixes=config.get("paths",["/locations/","/location/"])
    out=[]
    for u,label in v2.page_links(page):
        path=urlsplit(u).path
        if host(u) not in hosts or not any(path.startswith(x) and path!=x for x in prefixes):continue
        if re.search(r"/(?:menu|menus|order|reservations|careers|gift-cards|catering|events)(?:/|$)",path,re.I):continue
        if area_hint(u,label) and u not in out:out.append(u)
    return out

def attach_chain_page(registry,page,config,v2):
    """Associate exact first-party branch page with known or structured address.
    A multi-branch /locator page cannot be treated as a single branch."""
    brand=config["name"];hosts=set(config.get("hosts") or [host(config["url"])])
    if host(page.url) not in hosts or not v2.NORMAL(brand) in v2.NORMAL(page.text):return 0
    if re.search(r"\b(?:reopening soon|currently closed|permanently closed)\b",page.text,re.I):return 0
    # Match registry only for addresses present in the branch page.
    matches={}
    numbers=set(re.findall(r"\b\d{1,6}\b",page.text))
    # Using candidates by visible street number avoids scanning many unrelated records.
    for v in registry.items.values():
        if not brand_match(v,brand,v2) or not v2.building_key(v).split() or v2.building_key(v).split()[0] not in numbers:continue
        probe={**v,"name":brand}
        if v2.matches_page(probe,page):matches[(v2.building_key(v),v2.zip_of(v) or v2.NORMAL(v2.city_of(v)))]=v
    for v in list(page_entities(page,v2))+page_address(page.text,v2,brand):
        if not brand_match(v,brand,v2):continue
        v={**v,"name":brand,"url":page.url,"area":geographic_area(v,v2),"sources":["official-chain"],"priority":8,"brandName":brand}
        if not v2.matches_page(v,page):continue
        key=(v2.building_key(v),v2.zip_of(v) or v2.NORMAL(v2.city_of(v)))
        matches.setdefault(key,v)
    if len(matches)!=1:return 0
    # A root with multiple visible physical addresses is not a branch.
    addresses=page_address(page.text,v2,brand)
    if len(addresses)>1:return 0
    v=next(iter(matches.values()))
    v={**v,"url":page.url,"name":brand,"brandName":brand,"area":geographic_area(v,v2),"sources":sorted(set(v.get("sources",[])+["official-chain"])),"priority":8}
    old=registry.find(v)
    added=registry.add(v)
    if added:
        # Replace a generic directory/chain root with a corroborated location URL.
        if not old or not old.get("url") or host(old["url"]) in hosts:
            added["url"]=page.url;added["brandName"]=brand
        return 1
    return 0

def chain_source(registry,web,config,v2,cursor=0,deadline=None):
    import time
    roots=list(dict.fromkeys([config["url"]]+config.get("roots",[])))
    hosts=set(config.get("hosts") or [host(config["url"])])
    links=list(dict.fromkeys(config.get("branchPages",[])))
    pages=linked=failed=0
    for u in roots:
        if deadline and time.monotonic()>deadline:break
        try:
            p=web.fetch(u)
            if host(p.url) not in hosts:continue
            pages+=1
            links+= [x for x in local_chain_links(p,config,v2) if x not in links]
        except v2.h.PageError as e:
            failed+=1
            if any(x in str(e) for x in ("HTTP 403","HTTP 401","HTTP 429","robots","crawl delay")):break
    if not pages and not links:raise v2.h.PageError("official locator unavailable")
    links=list(dict.fromkeys(links))
    links=[u for u in links if u not in roots or u in config.get("branchPages",[])]
    # Each run advances the cursor; a complete sweep is rechecked next week.
    selected=links[cursor if cursor<len(links) else 0:][:8]
    start=cursor if cursor<len(links) else 0
    attempted=0
    for u in selected:
        if deadline and time.monotonic()>deadline:break
        if host(u) not in hosts:continue
        attempted+=1
        try:
            p=web.fetch(u);pages+=1
            linked+=attach_chain_page(registry,p,config,v2)
            # City index -> branch (two levels total, max two local children).
            children=[x for x in local_chain_links(p,config,v2) if x!=u and x not in roots]
            for child in children[:2]:
                if deadline and time.monotonic()>deadline:break
                try:linked+=attach_chain_page(registry,web.fetch(child),config,v2);pages+=1
                except v2.h.PageError:failed+=1
        except v2.h.PageError:failed+=1
    return {"pages":pages,"linked":linked,"totalLinks":len(links),"cursor":start+attempted if start+attempted<len(links) else 0,"more":start+attempted<len(links),"failed":failed}

def chain_schedule(c,p,v2):
    """Recognize special official formats without using another branch's hours.
    Return None for ordinary pages; an empty result for a recognized format
    with missing evidence, so generic parsers cannot treat operating hours as HH.
    """
    h=v2.h
    domain=host(p.url)
    text=h.flatten(p.text)
    lines=text.splitlines()
    def missing():return [],"branch-specific schedule not explicitly confirmed; review"
    def window(days,a,b):
        return {"days":days,"start":f"{a//60:02d}:{a%60:02d}","end":f"{b//60:02d}:{b%60:02d}"}
    if domain=="granville.com":
        if not re.search(r"weekday\s+happy hour\s+3\s*-\s*6\s*pm",text):return missing()
        if c.get("area","").lower()=="north hollywood" or "11136 magnolia" in c.get("address","").lower():
            if not re.search(r"noho:\s*mon\s*-\s*wed\s+happy hour available all day",text):return missing()
            block=re.search(r"(?:^|\n)north\s+hollywood\s*\n(.{0,1000}?)(?=\n(?:studio\s+city|pasadena)\s*\n|$)",text,re.S)
            if not block:return missing()
            regular=h.parse_windows(block[1])
            if not any(set(w["days"])>={1,2,3} and w["start"]=="12:00" and w["end"]=="21:00" for w in regular):return missing()
            return [window([1,2,3],720,1260),window([4,5],900,1080)],"parsed"
        return [window([1,2,3,4,5],900,1080)],"parsed"
    if domain=="barneysbeanery.com" and "/locations" in urlsplit(p.url).path:
        # Scope to visible named location section, not the footer address list.
        areas={"west hollywood","pasadena","burbank","santa monica","westwood"}
        area=c.get("area","").lower()
        if area not in areas:
            area={"1037 broxton":"westwood","1351 3rd":"santa monica","99 e colorado":"pasadena","250 n 1st":"burbank","8447 santa monica":"west hollywood"}.get(" ".join(c.get("address","").lower().split()[:3]),area)
        matches=[i for i,l in enumerate(lines) if l.strip() in areas]
        for j,i in enumerate(matches):
            if lines[i].strip()!=area:continue
            block="\n".join(lines[i+1:matches[j+1] if j+1<len(matches) else len(lines)])
            if not v2.building_key(c) or not re.search(r"\b"+re.escape(v2.building_key(c))+r"\b"," ".join(v2.STREET_MAP.get(x,x) for x in v2.NORMAL(block).split())):continue
            w,_=v2.extract_schedule(block)
            if w:return w,"parsed"
        return missing()
    if domain=="eurekarestaurantgroup.com" and re.search(r'hoppy["”]?\s+hour|hoppy hour["”]?',text):
        out=[]
        for i,line in enumerate(lines):
            day=re.match(r"^(sunday|monday|tuesday|wednesday|thursday|friday|saturday)\s+",line)
            if not day:continue
            regular=h.RANGE.search(line)
            if not regular:continue
            end=h.clock(regular[2],regular[1])
            if end is None:continue
            segment=line[regular.end():]+" "+(lines[i+1] if i+1<len(lines) else "")
            hh=re.search(r'hoppy["”]?\s+hour["”]?\s*(.+)',segment)
            if not hh:continue
            for part in re.split(r"\s*(?:&|,)\s*",hh[1]):
                m=h.RANGE.search(part)
                if m:
                    a,b=h.clock(m[1],m[2]),h.clock(m[2],m[1])
                else:
                    m=re.match(r"\s*(\d{1,2}(?::\d{2})?\s*[ap]m)\s*-\s*close\b",part)
                    if not m:continue
                    a,b=h.clock(m[1]),end
                if a is not None and b is not None and 15<=(b-a)%1440<=12*60:
                    out.append(window(h.parse_days(day[1]),a,b))
        return (h.unique_windows(out),"parsed") if out else missing()
    if domain=="mortons.com":
        for line in lines:
            if re.match(r"^power hour\s*:",line):
                w=h.parse_windows(line)
                if w:return w,"parsed"
        return missing()
    if domain=="fogodechao.com" and "all day happy hour" in text:
        if not re.search(r"all day happy hour\s+mon(?:day)?\s*-\s*thu(?:rs(?:day)?)?",text.replace("join us for ","")):return missing()
        # Only derive opening/closing from the location's explicit lunch
        # and dinner hours, not delivery, holiday or reservation hours.
        dinner=lunch=None
        for i,line in enumerate(lines):
            label=line.strip().removesuffix(" dine-in")
            if label not in ("lunch","dinner"):continue
            raw=" ".join(lines[i+1:i+3])
            w=h.parse_windows(raw)
            scoped=next((x for x in w if set(x["days"])>={1,2,3,4}),None)
            if not scoped:continue
            if label=="lunch":lunch=scoped
            else:dinner=scoped
            if lunch and dinner:break
        if not (lunch and dinner and lunch["end"]==dinner["start"]):return missing()
        return [{"days":[1,2,3,4],"start":lunch["start"],"end":dinner["end"]}],"parsed"
    return None
