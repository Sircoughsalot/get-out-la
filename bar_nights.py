"""Public trivia/karaoke source adapters. Feed retains the legacy social-event category.
No proprietary APIs, login, or access-denial bypasses. Only explicit dates or
bounded, labelled, published weekly schedules. Candidate adapters need live verification.
"""
import re
from datetime import date, timedelta
from urllib.parse import urljoin, urlparse
from dataclasses import dataclass, field
from lib import Blocked, Result, make_event, parse_html, infer_date, month_num, norm

CATEGORY = "Markets, festivals, food & social events"
DAY = ("mon","tue","wed","thu","fri","sat","sun")
DAY_FULL = ("monday","tuesday","wednesday","thursday","friday","saturday","sunday")
DAYS = r"mon(?:day)?s?|tue(?:sday)?s?|wed(?:nesday)?s?|thu(?:rsday)?s?|fri(?:day)?s?|sat(?:urday)?s?|sun(?:day)?s?"
CLOCK = r"(?<!\d)(\d{1,2})(?::(\d{2}))?\s*([ap])(?:\.?m\.?)?(?![A-Za-z])"
CANCEL = re.compile(r"\bcancell?ed\b|\bpostponed\b|\bno event\b|\bvenue is now closed\b|\btemporarily closed\b", re.I)
DATE = re.compile(r"\b("+DAYS+r"),?\s+([A-Za-z]{3,9})\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(20\d{2}))?\b", re.I)
CITIES = ("Los Angeles","Central LA","Downtown Los Angeles","Mid-City","Hollywood Hills","Hollywood","West Hollywood","North Hollywood","East Hollywood","Silver Lake","Eagle Rock","Atwater Village","Los Feliz","Koreatown","Highland Park","Glassell Park","Burbank","Glendale","Tropico","Pasadena","South Pasadena","Santa Monica","Venice","Marina del Rey","Culver City","Westwood","West LA","Inglewood","Manhattan Beach","Hermosa Beach","Redondo Beach","Torrance","Carson","Long Beach","Valley Village","Valley Glen","Northridge","Van Nuys","Sherman Oaks","Studio City","Toluca Lake","Tarzana","Encino","Woodland Hills","Canoga Park","Reseda","Chatsworth","Santa Clarita","Valencia","Saugus","Newhall","Canyon Country","Claremont","Alhambra","El Segundo","Whittier","Arcadia","Monrovia","West Covina","Pomona","Agoura Hills","Westlake Village","Calabasas","Malibu","San Pedro","Lawndale","Gardena","Downey","Lakewood","Montebello","Commerce","Bellflower","Norwalk","Covina","Diamond Bar","La Mirada","La Verne","San Dimas","San Gabriel","Monterey Park")
CITY_RE = re.compile(r"(.+?)\s*("+"|".join(re.escape(c) for c in sorted(CITIES,key=len,reverse=True))+r"),?\s+CA\b",re.I)

# IDs additive: original repository directory does not need overwriting.
SOURCES = []
CFG = {}
def register(sid,name,url,adapter,**cfg):
    SOURCES.append(dict(id=sid,name=name,url=url,group="Trivia & karaoke"))
    CFG[sid]=dict(adapter=adapter,url=url,**cfg)

register("triviatycoon.com","Trivia Tycoon","https://triviatycoon.com/schedule","tycoon")
register("hihokaraoke.com","Hi Ho Karaoke","https://www.hihokaraoke.com/weekly/","hiho")
register("rhythmbleu.com","Rhythm & Bleu","https://www.rhythmbleu.com/events","rhythm",venue="Rhythm & Bleu",area="Sawtelle",address="2064 Sawtelle Blvd, Los Angeles, CA 90025")
register("karalocal.com","KaraLocal","https://www.karalocal.com/karaoke/california/los-angeles","karalocal")
register("findkaraokenight.com","Find Karaoke Night","https://findkaraokenight.com/ca/los-angeles/confirmed-karaoke/","confirmed")
register("headgamestrivia.com","Head Games Trivia","https://headgamestrivia.com/find-a-game%3A-california","headgames")
for slug,venue,area,address in (
 ("597626299","The Red Lion Tavern","Silver Lake","2366 Glendale Blvd, Los Angeles, CA 90039"),
 ("472261107","Verdugo Bar","Glassell Park","3408 Verdugo Rd, Los Angeles, CA 90065"),
 ("1223959857","Player One Arcade Bar","North Hollywood","5126 Lankershim Blvd, North Hollywood, CA 91601"),
 ("1988221784","Video Vortex @Alamo Drafthouse Los Angeles","Downtown LA","700 W 7th St #U240, Los Angeles, CA 90017"),
 ("598328977","The Bigfoot Lodge (East)","Atwater Village","3172 Los Feliz Blvd, Los Angeles, CA 90039"),
 ("844463662","Thirsty Merchant","North Hollywood","12430 Riverside Dr, North Hollywood, CA 91607"),
 ("844462918","El Tejano Tex Mex","North Hollywood","11122 Magnolia Blvd, North Hollywood, CA")):
    register("geekswhodrink-"+slug,"Geeks Who Drink",f"https://www.geekswhodrink.com/venues/{slug}/","geeks",venue=venue,area=area,address=address if slug!="844462918" else "")
for slug,venue,area,address in (
 ("relentless-brewing-and-spirits","Relentless Brewing and Spirits","Eagle Rock","2133 Colorado Blvd, Los Angeles, CA 90041"),
 ("obs-pub-grill-manhattan-beach","OB's Pub & Grill","Manhattan Beach","")):
    register("kingtrivia-"+slug,"King Trivia",f"https://kingtrivia.com/venues/{slug}/","king",venue=venue,area=area,address=address)
register("obrienspubquiz.com","O'Brien's Pub Quiz","https://obrienspubquiz.com/","single_weekly",venue="O'Brien's Irish Pub",area="Santa Monica",address="2226 Wilshire Blvd, Santa Monica, CA",kind="trivia",price=0)
register("20questionstrivia.com","20 Questions Trivia","https://www.20questionstrivia.com/","twenty")
register("thecircuitlist.com","The Circuit List","https://thecircuitlist.com/guide/karaoke-los-angeles-ca","jsonld")
register("casualencounterskaraoke.com","Casual Encounters live-band karaoke","https://casualencounterskaraoke.com/shows","jsonld")
register("set7trivia.com","Set 7 Trivia","https://www.set7trivia.com/","jsonld")
register("isithappening-bar-games","Is It Happening?","https://www.isithappening.com/bar-games?city=Los+Angeles%2C+CA%2CUS","jsonld")
register("suumer-trivia","Suumer","https://suumer.com/things-to-do/los-angeles-ca/trivia","jsonld")
register("suumer-karaoke","Suumer","https://suumer.com/things-to-do/los-angeles-ca/karaoke","jsonld")
register("dosidequests-trivia","Sidequests","https://dosidequests.com/us/ca/los-angeles/trivia","jsonld")
register("dosidequests-karaoke","Sidequests","https://dosidequests.com/us/ca/los-angeles/karaoke","jsonld")
register("venunite-trivia-games","VenuNite","https://venunite.com/things-to-do/ca/los-angeles-ca/trivia-games","jsonld")
# The JavaScript venue finders are discovery references, not claimed usable APIs.
DISCOVERY = ["https://kingtrivia.com/where-to-play/","https://www.geekswhodrink.com/"]

@dataclass
class BarResult(Result):
    cancellations: list = field(default_factory=list)

def tm(s):
    m = re.search(CLOCK, s or "", re.I)
    if not m: return ""
    h, mi = int(m[1]), int(m[2] or 0)
    return f"{h}:{mi:02d} {m[3].upper()}M" if 1<=h<=12 and 0<=mi<60 else ""
def daynum(s):
    return DAY.index(s[:3].lower()) if s[:3].lower() in DAY else None
def date_match(m,ctx):
    try:
        d = date(int(m[4]),month_num(m[2]),int(m[3])) if m[4] else infer_date(month_num(m[2]),int(m[3]),ctx.today,back=2,ahead=60)
        return d if d and d.weekday()==daynum(m[1]) else None
    except (ValueError,TypeError): return None
def tokens(html):
    return parse_html(html).tokens
def ttext(t): return t[2] if t[0]=="a" else t[1]
def flat(ts): return " ".join(ttext(t) for t in ts)
def inside(d,ctx): return d is not None and ctx.start<=d<=ctx.end
def barred_holiday(d):
    return (d.month,d.day) in {(12,24),(12,25),(12,31),(1,1),(7,4)} or (d.month==11 and d.weekday()==3 and 22<=d.day<=28)
def recurring_dates(ctx,weekdays,ordinals=None):
    # Limit extrapolation to 14 days from every fresh successful fetch.
    d=max(ctx.today,ctx.start);end=min(ctx.end,ctx.today+timedelta(days=13))
    while d<=end:
        if d.weekday() in weekdays and not barred_holiday(d) and (not ordinals or (d.day-1)//7+1 in ordinals):
            yield d
        d+=timedelta(days=1)
def add(src,ctx,kind,d,time,venue,area,address,url,price=None,recurring=False,title=None,description="",status=""):
    e=make_event(src,title or ("Trivia Night" if kind=="trivia" else "Karaoke Night"),d,time,venue,area,address,CATEGORY,price,url=url,link_type="calendar",description=description or f"{kind.title()} at {venue}.",
      note="Published weekly schedule; confirm the specific date with the host, especially around holidays." if recurring else "Listed by the host for this date. Confirm availability before visiting.",
      status=status or ("Recurring schedule — verify date" if recurring else ""))
    e["barKind"]=kind
    e["barSchedule"]="recurring" if recurring else "dated"
    return e
def result(es,label,extra="",cancels=None):
    return BarResult(es,"partial",f"{label}: {len(es)} valid in-window listings. {extra} Coverage is not guaranteed exhaustive.",cancels or [])
def kind(e):
    k=e.get("barKind")
    if k in ("trivia","karaoke"): return k
    title=e.get("title","").lower()
    if e.get("category") == "Independent cinema & screenings": return ""
    if re.search(r"\bkaraoke\b",title):return "karaoke"
    if re.search(r"\btrivia\b|\bpub quiz\b|\bbar quiz\b|\bjeopardy!? bar league\b",title):return "trivia"
    return ""
def venue_key(v):
    s=norm(v)
    aliases={"the fable eagle rock":"the fable","fable":"the fable","the offbeat bar":"the offbeat","offbeat bar":"the offbeat","rhythm bleu formerly karaoke bleu":"rhythm bleu","karaoke bleu":"rhythm bleu","red lion tavern":"the red lion tavern","bigfoot lodge east":"bigfoot lodge","the bigfoot lodge east":"bigfoot lodge","the bigfoot lodge":"bigfoot lodge","ciderworks story tavern":"the ciderworks story tavern","story tavern":"the ciderworks story tavern"}
    return aliases.get(s,s)
def bar_key(e):
    k=kind(e);t=tm(str(e.get("time","")))
    return "|".join((k,str(e.get("date","")),t,venue_key(e.get("venue","")))) if k and t else ""
def bar_day_key(e):
    k=kind(e)
    return "|".join((k,str(e.get("date","")),venue_key(e.get("venue","")))) if k else ""
def precedence(e):
    # Dated beats a projected occurrence; known primary host beats discovery aggregator.
    sid=str(e.get("id","")).split(":")[0]
    primary=sid in {"triviatycoon.com","hihokaraoke.com","rhythmbleu.com","headgamestrivia.com","obrienspubquiz.com","20questionstrivia.com"} or sid.startswith(("geekswhodrink-","kingtrivia-"))
    return (2 if e.get("barSchedule")=="dated" and primary else 1 if primary else 0,1 if e.get("address") else 0)

def tycoon(src,cfg,ctx):
    html,final=ctx.http.get(cfg["url"]);cur=None;es=[];cancel=[];headings=0
    for t in tokens(html):
        if t[0]=="h":
            m=DATE.search(t[1])
            if m:cur=date_match(m,ctx);headings+=bool(cur)
            elif t[1].startswith("Browse Trivia"):cur=None
            continue
        if not cur or not inside(cur,ctx) or t[0]!="a" or "/venues/" not in t[1]:continue
        m=CITY_RE.match(t[2]);time=tm(t[2])
        if not m or not time:continue
        # Exclude non-California and non-LA cities via CITY_RE. The name is before the city.
        venue,area=m[1].strip(),m[2].strip()
        e=add(src,ctx,"trivia",cur,time,venue,area,"",urljoin(final,t[1]),0,title="Trivia Night",description="Trivia Tycoon’s dated schedule.")
        if CANCEL.search(t[2]):cancel.append(e)
        else:es.append(e)
    return result(es,"Trivia Tycoon dated calendar",f"{headings} dated headings; {len(cancel)} canceled entries excluded.",cancel)

HIHO={
 "the fable":("Eagle Rock","1630 Colorado Blvd, Los Angeles, CA 90041"),
 "bigfoot lodge":("Atwater Village","3172 Los Feliz Blvd, Los Angeles, CA 90039"),
 "ye rustic inn":("Los Feliz","1831 Hillhurst Ave, Los Angeles, CA 90039"),
 "33 taps":("Silver Lake","3725 Sunset Blvd, Los Angeles, CA 90026"),
 "the gold rail":("Glendale","1114 N Pacific Ave, Glendale, CA 91202"),
 "ye olde king s head":("Santa Monica","116 Santa Monica Blvd, Santa Monica, CA 90401")
}
def hiho(src,cfg,ctx):
    html,final=ctx.http.get(cfg["url"]);ts=tokens(html);es=[];wd=None
    for i,t in enumerate(ts):
        if t[0]=="h" and re.fullmatch(DAYS,t[1],re.I):wd=daynum(t[1]);continue
        if wd is None or t[0]!="a" or norm(t[2]) not in HIHO:continue
        key=norm(t[2]);area,address=HIHO[key]
        stop=next((j for j in range(i+1,len(ts)) if (ts[j][0]=="h" and re.fullmatch(DAYS,ts[j][1],re.I)) or (ts[j][0]=="a" and norm(ts[j][2]) in HIHO)),len(ts))
        body=flat(ts[i+1:stop]);time=tm(body)
        if not time or CANCEL.search(body):continue
        ords={2,4} if re.search(r"2nd\s*(?:and|&)\s*4th",body,re.I) and key!="the fable" else {1,2,3,4} if key=="the fable" and wd==0 and "3rd week" in body.lower() else None
        for d in recurring_dates(ctx,{wd},ords):
            title="Karaoke Night"
            if key=="the fable" and wd==0 and ords:
                title={1:"Blue Mondays Karaoke",2:"Hi Ho Karaoke",3:"Live-band karaoke",4:"Hi Ho Karaoke"}[(d.day-1)//7+1]
            es.append(add(src,ctx,"karaoke",d,time,t[2],area,address,final,recurring=True,title=title))
    return result(es,"Hi Ho public weekly schedule","Recognized named venues only; no unconfirmed holiday projections.")

def karalocal(src,cfg,ctx):
    html,final=ctx.http.get(cfg["url"]);ts=tokens(html);es=[];wd=None;tonight=False
    for i,t in enumerate(ts):
        if t[0]!="h":continue
        if t[2]==2:
            m=re.match(r"("+DAYS+r")\s+karaoke\b",t[1],re.I)
            tonight=bool(re.match(r"karaoke tonight\b",t[1],re.I))
            wd=daynum(m[1]) if m else ctx.today.weekday() if tonight else None
            continue
        if t[2]!=3 or wd is None:continue
        stop=next((j for j in range(i+1,len(ts)) if ts[j][0]=="h" and ts[j][2] in (1,2,3)),len(ts))
        body=ts[i+1:stop];txt=flat(body)
        time=tm(txt)
        address=next((ttext(x) for x in body if x[0]=="t" and re.match(r"^\d{1,5}\s+\D",ttext(x)) and not tm(ttext(x))),"")
        href=next((x[1] for x in body if x[0]=="a" and "show details" in x[2].lower()),final)
        if not time or not address or CANCEL.search(txt) or norm(t[1]) in {"rhythm bleu","karaoke bleu","the fable eagle rock","the fable"}:continue
        dates=[ctx.today] if tonight and inside(ctx.today,ctx) and not barred_holiday(ctx.today) else [] if tonight else recurring_dates(ctx,{wd})
        for d in dates:
            es.append(add(src,ctx,"karaoke",d,time,t[1],"Los Angeles",address+", Los Angeles, CA",urljoin(final,href),recurring=True))
    return result(es,"KaraLocal public schedule","Weekly listings are not date-specific confirmations.")

def confirmed(src,cfg,ctx):
    html,final=ctx.http.get(cfg["url"]);ts=tokens(html);es=[]
    for i,t in enumerate(ts):
        if t[0]!="h" or t[2]!=2:continue
        stop=next((j for j in range(i+1,len(ts)) if ts[j][0]=="h" and ts[j][2]<=2),len(ts))
        txt=flat(ts[i+1:stop])
        if not re.search(r"Bar with a (?:public )?karaoke night",txt,re.I) or CANCEL.search(txt):continue
        check=re.search(r"checked\s+(20\d\d-\d\d-\d\d)",txt,re.I)
        if not check or not 0<=(ctx.today-date.fromisoformat(check[1])).days<=120:continue
        m=re.search(r"Karaoke:\s*(.+?)\.\s*(?:Host named|Address:)",txt,re.I)
        addr=re.search(r"Address:\s*(.+?)(?:\.\s*Confirmed by|$)",txt,re.I)
        if not m or not addr:continue
        for part in re.split(r"\s*[·•]\s*",m[1]):
            time=tm(part)
            if not time:continue
            before=re.split(CLOCK,part,1,flags=re.I)[0]
            wds=set(range(7)) if re.search(r"\bdaily\b",before,re.I) else {daynum(x) for x in re.findall(r"\b(?:"+DAYS+r")\b",before,re.I)}
            for d in recurring_dates(ctx,wds):
                es.append(add(src,ctx,"karaoke",d,time,t[1],"Los Angeles area",addr[1].strip(),final,recurring=True,description=f"Public karaoke listing at {t[1]}; source records a check on {check[1]}."))
    return result(es,"Find Karaoke Night","Public bar nights only; private-room-only and stale checks skipped.")

def geeks(src,cfg,ctx):
    html,final=ctx.http.get(cfg["url"]);ts=tokens(html)
    start=next((i for i,t in enumerate(ts) if t[0]=="h" and "next up"==t[1].lower()),None)
    es=[];cancel=[]
    if start is not None:
        stop=next((i for i in range(start+1,len(ts)) if ts[i][0]=="h" and ("past quizzes" in ts[i][1].lower() or "results" in ts[i][1].lower())),len(ts))
        txt=flat(ts[start+1:stop]);matches=list(DATE.finditer(txt))
        for i,m in enumerate(matches):
            d=date_match(m,ctx)
            if not inside(d,ctx):continue
            prev=txt[max(0,m.start()-18):m.start()];tail=txt[m.end():min(m.end()+50,matches[i+1].start() if i+1<len(matches) else len(txt))]
            time=tm(tail)
            if time:
                e=add(src,ctx,"trivia",d,time,cfg["venue"],cfg["area"],cfg["address"],final,0)
                if CANCEL.search(prev) or CANCEL.search(tail[:12]):cancel.append(e)
                else:es.append(e)
    return result(es,"Geeks Who Drink venue next-up","Only explicit upcoming dates; interactive/missing times not guessed.",cancel)

def king(src,cfg,ctx):
    html,final=ctx.http.get(cfg["url"]);txt=flat(tokens(html));header=re.split(r"QUIZ RECAP",txt,flags=re.I)[0];es=[]
    if not CANCEL.search(header):
        for m in re.finditer(r"PUB QUIZ\s*[-–—]?\s*("+DAYS+r")\s*@\s*("+CLOCK+r")",header,re.I):
            time=tm(m[2]);wd=daynum(m[1])
            for d in recurring_dates(ctx,{wd}):
                es.append(add(src,ctx,"trivia",d,time,cfg["venue"],cfg["area"],cfg["address"],final,recurring=True))
    return result(es,"King Trivia venue schedule","Known public venue only; no finder/API bypass.")

def rhythm(src,cfg,ctx):
    html,final=ctx.http.get(cfg["url"]);txt=flat(tokens(html));es=[]
    start=re.search(r"\bNext Up\b",txt,re.I)
    if start:
        section=re.split(r"Find Us|\bHours\b",txt[start.end():],flags=re.I)[0]
        ms=list(DATE.finditer(section))
        for i,m in enumerate(ms):
            d=date_match(m,ctx);body=section[m.end():ms[i+1].start() if i+1<len(ms) else len(section)]
            if inside(d,ctx) and re.search(r"trivia night",body,re.I) and not CANCEL.search(body) and (time:=tm(body)):
                es.append(add(src,ctx,"trivia",d,time,cfg["venue"],cfg["area"],cfg["address"],final,title="Trivia Night with Matty D"))
    # Match the current venue's actual hours, rather than assume a fixed start.
    if re.search(r"karaoke every night.{0,35}open",txt,re.I):
        for pat,days in [(r"Sun\s*[-–—]\s*Tue\s*&\s*Thu\s*[·:]\s*("+CLOCK+r")",{6,0,1,3}),(r"Fri\s*&\s*Sat\s*[·:]\s*("+CLOCK+r")",{4,5})]:
            m=re.search(pat,txt,re.I)
            if m:
                for d in recurring_dates(ctx,days):
                    es.append(add(src,ctx,"karaoke",d,tm(m[1]),cfg["venue"],cfg["area"],cfg["address"],final,recurring=True))
    return result(es,"Rhythm & Bleu official calendar","Dated trivia and ordinary opening-night karaoke.")

HEAD={"shakey s pizza":"Culver City","socal vibes co surf club":"Santa Monica","socal vibes co brewery tasting room kitchen":"Carson","wall st pizza":"Los Angeles","zero lounge":"Hollywood","figueroa mountain brewing co":"Westlake Village"}
def headgames(src,cfg,ctx):
    html,final=ctx.http.get(cfg["url"]);ts=tokens(html);es=[]
    for i,t in enumerate(ts):
        if t[0]!="h" or norm(t[1]) not in HEAD:continue
        stop=next((j for j in range(i+1,len(ts)) if ts[j][0]=="h"),len(ts))
        txt=flat(ts[i+1:stop]);m=re.search(r"\b("+DAYS+r")\s*@\s*("+CLOCK+r")",txt,re.I)
        if not m or CANCEL.search(txt):continue
        for d in recurring_dates(ctx,{daynum(m[1])}):
            es.append(add(src,ctx,"trivia",d,tm(m[2]),t[1],HEAD[norm(t[1])],"",final,recurring=True))
    return result(es,"Head Games California schedule","Known LA-area venues; explicitly closed venues excluded.")
def single_weekly(src,cfg,ctx):
    html,final=ctx.http.get(cfg["url"]);txt=flat(tokens(html));es=[]
    m=re.search(r"quiz each\s+("+DAYS+r")\s+at\s+("+CLOCK+r")",txt,re.I)
    if m and not CANCEL.search(m[0]):
        for d in recurring_dates(ctx,{daynum(m[1])}):
            es.append(add(src,ctx,cfg["kind"],d,tm(m[2]),cfg["venue"],cfg["area"],cfg["address"],final,cfg.get("price"),recurring=True))
    return result(es,"Independent pub quiz","Current public weekly schedule.")
def twenty(src,cfg,ctx):
    html,final=ctx.http.get(cfg["url"]);txt=flat(tokens(html));es=[]
    for m in re.finditer(r"\b("+DAYS+r")\s+at\s+("+CLOCK+r")\s+at\s+([^:•]{3,100}):\s*((?:(?!\b(?:"+DAYS+r")\s+at\b)[^•]){3,160})",txt,re.I):
        venue=m[6].strip();address=m[7].split("ANYTIME")[0].strip()
        # This provider's known LA venues: confirm by source text, do not infer new geography.
        local=next(((v,a,ad) for v,a,ad in [("O’Brien’s Irish Pub & Restaurant","Santa Monica","2226 Wilshire Blvd, Santa Monica, CA"),("Hacienda Del Rey","Westchester","8347 Lincoln Blvd, Los Angeles, CA"),("TRiP Santa Monica","Santa Monica","2101 Lincoln Blvd, Santa Monica, CA")] if norm(venue)==norm(v)),None)
        if not local or CANCEL.search(address):continue
        for d in recurring_dates(ctx,{daynum(m[1])}):
            es.append(add(src,ctx,"trivia",d,tm(m[2]),*local,final,recurring=True))
    return result(es,"20 Questions Trivia","Confirmed named LA weekly venues.")

PARSERS={k:v for k,v in globals().copy().items() if k in ("tycoon","hiho","karalocal","confirmed","geeks","king","rhythm","headgames","single_weekly","twenty")}
def run(src,ctx):
    cfg=CFG[src["id"]]
    if cfg["adapter"]=="jsonld":
        from adapters import jsonld
        r=jsonld(src,cfg,ctx)
        es=[]
        for e in r.events:
            if k:=kind(e):
                e.update(category=CATEGORY,barKind=k,barSchedule="dated")
                es.append(e)
        return BarResult(es, r.status if r.status == "inaccessible" else "partial", "Structured event metadata candidate: only explicit dated LA trivia/karaoke metadata retained. " + r.detail)
    return PARSERS[cfg["adapter"]](src,cfg,ctx)
