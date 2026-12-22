"""Specialized performing-arts sources. Fetch only public, reviewed, same-host pages.
No copied marketing prose, no inferred daily performances from production ranges.
Directory findings are review candidates, never auto-enrolled or crawled off-site.
"""
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urlunsplit
import json, re, calendar
from pathlib import Path
from lib import Result, Blocked, make_event, parse_html, parse_time, norm, map_url
from adapters import THEATER, _walk, _ld_event

HERE = Path(__file__).resolve().parent
CONFIG = json.loads((HERE/'theatre_sources.json').read_text())
SOURCES = {s['id']: s for s in CONFIG['sources']}
MONTH = {m.lower(): i for i in range(1,13) for m in (calendar.month_name[i],calendar.month_abbr[i])}
MON = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
TIME = re.compile(r"\b\d{1,2}(?::\d{2})?\s*[ap]\.?m\b", re.I)
DATE_LINE = re.compile(r"^(?:(Mon|Tue|Wed|Thu|Fri|Sat|Sun)(?:day|sday|nesday|rsday|urday)?[,]?\s+)?("+MON+r")\.?\s+(\d{1,2})(?:,?\s+(20\d{2}))?\s*:?\s*(.*)$",re.I)
CITIES = ("Los Angeles","Hollywood","North Hollywood","West Hollywood","Sherman Oaks","Studio City","Burbank","Glendale","Pasadena","South Pasadena","Santa Monica","Venice","Long Beach","Culver City","Beverly Hills","Atwater Village","Boyle Heights","Downtown LA","Downtown Los Angeles","West LA","West Los Angeles","Silver Lake","Echo Park","Koreatown","Los Feliz","Malibu","Glendora","Whittier","La Mirada","Torrance","Redondo Beach","Manhattan Beach","El Segundo","San Pedro","Sierra Madre","Alhambra","Northridge","Woodland Hills","Van Nuys","Canoga Park","Reseda","Santa Clarita","Claremont","Pomona","Lancaster","Palmdale","West Covina","Rancho Palos Verdes","Cerritos","Gardena","Inglewood","Monrovia","Arcadia","North Hills","Winnetka","Tarzana","Encino","Chatsworth","Altadena","Lakewood","Lomita","Carson","Bellflower","Hawthorne","Los Angeles County")
HOST_EXCLUDE = {"google.com","maps.google.com","instagram.com","facebook.com","youtube.com","tiktok.com","x.com","twitter.com","eventbrite.com","ticketmaster.com","todaytix.com","linkedin.com","youtu.be","wp.com","wordpress.com","mailchimp.com","teentix.org","broadwayworld.com","theatre-map.com","theatreinla.com","stageraw.com","nohoartsdistrict.com","hollywoodfringe.org","artsforla.org","curatingla.com","lacity.gov"}
def host(u):
    return (urlsplit(u).hostname or '').lower().removeprefix('www.')
def safe_url(base, href):
    try:
        p=urlsplit(urljoin(base,href))
        if p.scheme!='https' or not p.hostname or p.username or p.password or p.port not in (None,443): return ''
        return urlunsplit((p.scheme,p.netloc,p.path,p.query,''))
    except ValueError:return ''
class Page(HTMLParser):
    """Coalesce headings, paragraphs, list items, table cells, and links."""
    BLOCK={'h1','h2','h3','h4','h5','h6','p','li','div','br','tr','td','section','article','address','main','header','footer'}
    def __init__(self,html):
        super().__init__(convert_charrefs=True);self.lines=[];self.links=[];self.headings=[];self.buf=[];self.anchor=None;self.heading=None;self.skip=0
        self.feed(html);self.flush()
    def flush(self):
        t=' '.join(' '.join(self.buf).split())
        if t:self.lines.append(t)
        self.buf=[]
    def handle_starttag(self,tag,attrs):
        if tag in ('script','style','noscript'):self.skip+=1
        if self.skip:return
        if tag in self.BLOCK:self.flush()
        if tag=='a': self.anchor=[dict(attrs).get('href',''),[]]
        if tag in ('h1','h2','h3'):self.heading=[tag,[]]
    def handle_data(self,t):
        if self.skip:return
        if t.strip():self.buf.append(t.strip())
        if self.anchor:self.anchor[1].append(t)
        if self.heading:self.heading[1].append(t)
    def handle_endtag(self,tag):
        if tag in ('script','style','noscript'):self.skip=max(0,self.skip-1);return
        if self.skip:return
        if tag=='a' and self.anchor:
            self.links.append((self.anchor[0],' '.join(' '.join(self.anchor[1]).split())));self.anchor=None
        if self.heading and tag==self.heading[0]:
            self.headings.append((tag,' '.join(' '.join(self.heading[1]).split())));self.heading=None
        if tag in self.BLOCK:self.flush()

def area_in(text):
    for city in sorted(CITIES,key=len,reverse=True):
        if re.search(r'(?<!\w)'+re.escape(city)+r'(?!\w)',text,re.I):return city
    return ''
def date_from(m,day,year,ctx,weekday=''):
    month=MONTH.get(m.lower().strip('.')[:3])
    if not month:return None
    for y in ([int(year)] if year else range(ctx.start.year,ctx.end.year+1)):
        try:d=date(y,month,int(day))
        except ValueError:continue
        if ctx.start<=d<=ctx.end and (not weekday or d.strftime('%a').lower()==weekday[:3].lower()):return d
    return None
def ticket(page,base):
    for href,label in page.links:
        if re.fullmatch(r'(?:buy |get |book )?tickets(?: & (?:info|reservations))?',label.strip(),re.I):
            u=safe_url(base,href)
            if u:return u
    return base
def create(src,ctx,title,day,time,venue,area,address,link,price=None):
    if not all((title,day,venue,area,link)) or not (ctx.start<=day<=ctx.end):return None
    return make_event(src,title,day,time,venue,area,address,THEATER,price,url=link,link_type='event',description='',note='Verify availability at the performance link.')
def dated_rows(lines,ctx):
    for line in lines:
        m=DATE_LINE.fullmatch(line)
        if not m or re.search(r'cancel|postpon|reschedul|dark|no performance',line,re.I):continue
        day=date_from(m[2],m[3],m[4],ctx,m[1])
        if day:
            for t in TIME.findall(m[5]):
                yield day,parse_time(t)
def heading(page):
    return next((t for tag,t in page.headings if tag=='h1'),'')
def theatreinla(src,ctx,page,base):
    h=heading(page);m=re.fullmatch(r'(.+?) at (.+)',h)
    if not m:return []
    title,venue=m.groups()
    # The site includes candlelight concerts; do not reclassify those as theatre.
    if re.search(r'^candlelight\b',title,re.I):return []
    address=next((l for l in page.lines if re.match(r'^\d{2,6}\s+\S',l) and area_in(l)),'')
    area=area_in(address)
    return [e for d,t in dated_rows(page.lines,ctx) if (e:=create(src,ctx,title,d,t,venue,area,address,ticket(page,base)))]
def bww(src,ctx,page,base):
    h=heading(page);m=re.fullmatch(r'(.+?) at (.+)',h)
    if not m:return []
    title,venue=m.groups()
    dline=next((l for l in page.lines if re.fullmatch(r'Dates?:\s*\d{1,2}/\d{1,2}/20\d{2}',l,re.I)),'')
    # Do not expand BroadwayWorld production runs; exact single day can have unconfirmed time.
    if not dline:return []
    try:d=datetime.strptime(dline.split(':',1)[1].strip(),'%m/%d/%Y').date()
    except ValueError:return []
    city=next((l for l in page.lines if re.search(r',\s*CA\s+9\d{4}\b',l,re.I) and area_in(l)), '')
    area=area_in(city)
    street=next((l for l in page.lines if re.match(r'^\d{2,6}\s+\S',l) and not area_in(l)), '')
    price_line=next((l for l in page.lines if re.fullmatch(r'Tickets:\s*\$[\d,.]+(?:\s*[-–—]\s*\$[\d,.]+)?',l,re.I)),'')
    price=float(re.search(r'\$([\d,.]+)',price_line)[1].replace(',','')) if price_line else None
    times=[t for day,t in dated_rows(page.lines,ctx) if day==d]
    return [e for t in times or [''] if (e:=create(src,ctx,title,d,t,venue,area,', '.join(filter(None,[street,city])),ticket(page,base),price))]
def teentix(src,ctx,page,base):
    # Membership-discount amounts must never become general admission prices.
    title=heading(page);venue='';address=''
    for i,l in enumerate(page.lines[:-1]):
        if l.lower()=='venue':
            venue=page.lines[i+1];address=page.lines[i+2] if i+2<len(page.lines) else ''
    if not venue:return []
    return [e for d,t in dated_rows(page.lines,ctx) if (e:=create(src,ctx,title,d,t,venue,area_in(address),address,base))]
WEEKDAY = r"(?:Mon(?:day)?|Tue(?:sday)?|Wed(?:nesday)?|Thu(?:rsday)?|Fri(?:day)?|Sat(?:urday)?|Sun(?:day)?)s?\.?"
def recurring(text,lo,hi):
    """Only explicit weekday/time rules; reject ambiguous holiday exceptions."""
    if re.search(r"\b(?:dark|except|cancel|postpon|reschedul|special|holiday|see website|check website)\b",text,re.I):return []
    if not lo or not hi or lo>hi or (hi-lo).days>100:return []
    rules=[]
    pat=re.compile(r"("+WEEKDAY+r"(?:\s*(?:[-–]|and|&)\s*"+WEEKDAY+r")*)\s*[, :]?\s*(?:at\s*)?("+TIME.pattern+r")",re.I)
    for m in pat.finditer(text):
        days=[x[:3].lower() for x in re.findall(WEEKDAY,m[1],re.I)]
        ix=[['mon','tue','wed','thu','fri','sat','sun'].index(x) for x in days]
        if '-' in m[1] or '–' in m[1]:
            if len(ix)!=2 or ix[1]<ix[0]:continue
            ix=list(range(ix[0],ix[1]+1))
        rules.append((set(ix),parse_time(m[2])))
    out=[]
    for i in range((hi-lo).days+1):
        d=lo+timedelta(days=i)
        for days,t in rules:
            if d.weekday() in days:out.append((d,t))
    return list(dict.fromkeys(out))
def explicit_date(m,day,year_hint):
    try:return date(year_hint,MONTH[m[:3].lower()],int(day))
    except (ValueError,KeyError):return None
def noho(src,ctx,page,base):
    title=heading(page)
    if not title:return []
    title=re.sub(r'\s*[-–:]?\s*Review(?:\s*\d{4})?$', '', title,flags=re.I)
    # Editorial listings use Where / When sections. Require both before recurrence.
    markers={l.lower().strip(':'):i for i,l in enumerate(page.lines) if l.lower().strip(':') in ('where','when')}
    if 'where' not in markers or 'when' not in markers:return []
    w=markers['where'];k=markers['when']
    if not w<k or k-w<3:return []
    venue=page.lines[w+1];address=' '.join(page.lines[w+2:k]);area=area_in(address)
    if not area:return []
    sched=' '.join(page.lines[k+1:k+6])
    match=re.search(r'('+MON+r')\s+(\d{1,2}),?\s+(20\d{2})\s*[-–—]\s*('+MON+r')\s+(\d{1,2}),?\s+(20\d{2})',sched,re.I)
    if not match:return []
    lo=explicit_date(match[1],match[2],int(match[3]));hi=explicit_date(match[4],match[5],int(match[6]))
    if not lo or not hi:return []
    # Do not process beyond explicit range. If exceptions appear, abstain.
    return [e for d,t in recurring(sched[match.end():],max(lo,ctx.start),min(hi,ctx.end)) if (e:=create(src,ctx,title,d,t,venue,area,address,ticket(page,base)))]
def stageraw(src,ctx,page,base):
    # Weekly pages often contain multiple inline editorial listings; rely on
    # paragraph boundaries and uppercase title as a conservative signal.
    h=next((x for x in page.lines if re.search(r'STAGE LISTINGS FOR SOUTHERN CALIFORNIA',x,re.I)),'')
    m=re.search(r'('+MON+r')\s+(\d{1,2})\s*[-–—]\s*('+MON+r')\s+(\d{1,2}),?\s+(20\d{2})',h,re.I)
    if not m:return []
    y=int(m[5]);lo=explicit_date(m[1],m[2],y);hi=explicit_date(m[3],m[4],y)
    if not lo or not hi or lo>hi:return []
    lo=max(lo,ctx.start);hi=min(hi,ctx.end)
    out=[]
    for line in page.lines:
        # Uppercase headline followed by a sentence, then venue/address and weekly rules.
        title_match=re.match(r'^([A-Z][A-Z0-9 &!?:,.’\-]{3,}?)\s+(?=[A-Z][a-z]|[AI]\s+[a-z])',line)
        loc=re.search(r'(?:[.!?]\s+)([^.;,]{3,90}),\s*(\d{2,6}\s+[^;]{3,120}?),\s*([^.;,]+)\.\s*(.+)',line)
        if not title_match or not loc:continue
        title=title_match[1].strip();venue,address,place,sched=loc.groups();area=area_in(place)
        if not area:continue
        if re.search(r'\b(?:opens|opening)\b',sched,re.I):continue
        end=re.search(r'\b(?:thru|through)\s+('+MON+r')\.?\s+(\d{1,2})',sched,re.I)
        if not end:continue
        end_date=explicit_date(end[1],end[2],y)
        if end_date and end_date<lo and MONTH[end[1][:3].lower()]<lo.month:end_date=explicit_date(end[1],end[2],y+1)
        if not end_date:continue
        for d,t in recurring(sched,lo,min(hi,end_date)):
            e=create(src,ctx,title,d,t,venue,area,address+', '+place,base)
            if e:
                e['linkType']='calendar';out.append(e)
    return out
def dca(src,ctx,page,base):
    title=heading(page)
    # DCA event details label Date, Time, and Location. Require a single
    # displayed date, not an exhibition/series date range.
    idx={l.lower().strip(':'):i for i,l in enumerate(page.lines) if l.lower().strip(':') in ('date','time','location')}
    if not title or not all(k in idx for k in ('date','time','location')):return []
    dline=page.lines[idx['date']+1] if idx['date']+1<len(page.lines) else ''
    m=DATE_LINE.fullmatch(dline)
    if not m or m[5].strip():return []
    day=date_from(m[2],m[3],m[4],ctx,m[1])
    time_line=page.lines[idx['time']+1] if idx['time']+1<len(page.lines) else ''
    time=parse_time(time_line)
    i=idx['location']+1
    venue=page.lines[i] if i<len(page.lines) else ''
    address=' '.join(page.lines[i+1:i+4])
    # Explicit theater or dance category; never classify an exhibition just
    # because its descriptive text happens to mention dance.
    category_text=' '.join(page.lines[:idx['date']])
    if not re.search(r'\b(theat(?:er|re)|dance|ballet|opera|performing arts)\b',category_text,re.I):return []
    if re.search(r'\b(exhibition|workshop)\b',category_text,re.I):return []
    e=create(src,ctx,title,day,time,venue,area_in(address),address,base)
    return [e] if e else []
def structured(src,ctx,html,base):
    rows=[]
    for doc in parse_html(html).jsonld:
        for event in _walk(doc):
            # Production series / broad date ranges cannot establish a dated performance.
            when=event.get('startDate');end=event.get('endDate')
            if not isinstance(when,str) or ('T' not in when and end and str(end)[:10]!=when[:10]):continue
            if isinstance(end,str) and end[:10]!=when[:10] and 'T' not in when:continue
            e=_ld_event(event,src,base,ctx)
            if e and e.get('category')==THEATER and area_in(e.get('address','')+' '+e.get('area','')):
                # Suppress multi-day metadata, copied editorial content, and youth discounts.
                if isinstance(end,str) and end[:10]!=when[:10]:
                    try:
                        if abs((date.fromisoformat(end[:10])-date.fromisoformat(when[:10])).days)>1:continue
                    except ValueError:continue
                e['description']=''
                if src['id']=='la.teentix.org':e.update(price=None,priceLabel='Price not confirmed')
                rows.append(e)
    return rows
PARSERS={'theatreinla.com':theatreinla,'broadwayworld.com':bww,'la.teentix.org':teentix,'nohoartsdistrict.com':noho,'stageraw.com':stageraw,'culture.lacity.gov':dca}
PATTERNS={
 'theatreinla.com':r'^/[^/]+/\d+/?$',
 'broadwayworld.com':r'^/los-angeles/regional/[^/]+',
 'theatre-map.com':r'^/(?:venue|show)/[^/]+',
 'hollywoodfringe.org':r'^/projects/\d+/?$',
 'la.teentix.org':r'^/la/calendar/event/[^/]+',
 'nohoartsdistrict.com':r'^/(?:noho-theatres/[^/]+|[^/]+-review(?:-2026)?)/?$',
 'culture.lacity.gov':r'^/event/[^/]+',
 'artsforla.org':r'^/locations/[^/]+/?$'
}
def links(page,base,sid):
    seen=set()
    for href,_ in page.links:
        u=safe_url(base,href)
        if not u or host(u)!=host(base):continue
        p=urlsplit(u);key=p.path.rstrip('/')
        if not re.search(PATTERNS.get(sid,r'(?!)'),p.path,re.I) or key in seen:continue
        seen.add(key)
        yield urlunsplit((p.scheme,p.netloc,p.path,'',''))
def candidates(page,base,sid):
    out=[]
    if sid=='artsforla.org' and '/locations/' in base:
        discipline=' '.join(page.lines)
        if not re.search(r'Arts Disciplines:\s*[^|]{0,120}\b(?:dance|theat(?:er|re)|performance art|circus)\b',discipline,re.I) and not re.search(r'\b(?:theat(?:er|re)|dance|ballet|performance)\b',heading(page),re.I):
            return []
    if sid=='curatingla.com':
        for i,line in enumerate(page.lines):
            m=re.match(r'^(.+?)\s+(\d{2,6}\s+.+(?:9\d{4}|'+ '|'.join(re.escape(c) for c in CITIES) +r').*)$',line,re.I)
            if m:label,address=m.groups()
            elif i and re.match(r'^\d{2,6}\s+',line) and (area_in(line) or re.search(r'9\d{4}',line)):
                label,address=page.lines[i-1],line
            else:continue
            if 3<=len(label)<=120 and area_in(address):
                out.append(dict(url='',label=label,address=address,foundAt=base,source=sid,status='official-website-lookup-required'))

    for href,label in page.links:
        u=safe_url(base,href)
        if not u or not label:continue
        h=host(u)
        if h==host(base) or any(h==x or h.endswith('.'+x) for x in HOST_EXCLUDE):continue
        if re.search(r'website|official|^www\.|^https?://',label,re.I) or any(w in label.lower() for w in ('theatre','theater','ballet','dance','performing arts','playhouse')):
            out.append({'url':u,'label':(heading(page) if sid=='artsforla.org' and '/locations/' in base else label)[:120],'foundAt':base,'source':sid,'status':'review-required'})
    return out
def merge_event(winner,other):
    """Matching exact title/date/time/venue only; do not overwrite confirmed fields."""
    if not (winner.get('category')==THEATER or other.get('category')==THEATER):return
    if any(not norm(winner.get(k)) or norm(winner.get(k))!=norm(other.get(k)) for k in ('title','date','time','venue')):return
    if norm(winner.get('time')) in ('time not confirmed','unknown','tba','all day'):return
    a=winner.get('ingestSource') or winner.get('source')
    b=other.get('ingestSource') or other.get('source')
    if a==b or not a or not b:return
    refs=winner.setdefault('theaterVerification',[])
    ref={'source':b,'url':other.get('url','')}
    if ref not in refs:refs.append(ref)
    eligible=not ('teentix' in str(b).lower() or 'member' in str(other.get('priceLabel','')).lower() or 'discount' in str(other.get('priceLabel','')).lower())
    if winner.get('price') is None and other.get('price') is not None and eligible:
        winner.update(price=other['price'],priceLabel=other.get('priceLabel') or str(other['price']))
    for k in ('address','area'):
        if not winner.get(k) and other.get(k):winner[k]=other[k]
    if winner.get('address'):winner['mapUrl']=map_url(winner['address'],winner.get('venue',''),winner.get('area',''))
    if (not winner.get('url') or winner.get('linkType')!='event') and other.get('url') and other.get('linkType')=='event':
        winner.update(url=other['url'],linkType='event')
def run(src,ctx):
    sid=src['id'];cfg=SOURCES[sid]
    if cfg['access']!='enabled':
        return Result([], 'not-checked','Permission review required: '+cfg['accessNote'])
    if cfg.get('seasonal') and not any(5<= (ctx.start+timedelta(days=i)).month<=7 for i in range((ctx.end-ctx.start).days+1)):
        return Result([], 'not-checked','Festival off-season; next program not assumed.')
    queue=list(cfg['urls']);seen=set();events=[];found=[];failures=0;loaded=0
    limit=cfg.get('maxPages',12)
    while queue and len(seen)<limit:
        u=queue.pop(0)
        if u in seen:continue
        seen.add(u)
        try: html,final=ctx.http.get(u)
        except Blocked:
            failures+=1
            if loaded==0:break
            continue
        except Exception:
            failures+=1
            if loaded==0:break
            continue
        if host(final)!=host(u):failures+=1;continue
        loaded+=1;page=Page(html)
        if cfg['mode']!='directory':
            events.extend(structured(src,ctx,html,final))
            parser=PARSERS.get(sid)
            if parser:events.extend(parser(src,ctx,page,final))
        found.extend(candidates(page,final,sid))
        discovered=[x for x in links(page,final,sid) if x not in seen and x not in queue]
        if sid=='theatre-map.com':
            # Production pages first, then remaining venue directory pages.
            queue=[x for x in discovered if '/show/' in x]+queue+[x for x in discovered if '/show/' not in x]
        else:queue.extend(discovered)
    unique={}
    for e in events:
        key=tuple(norm(e.get(k)) for k in ('title','date','time','venue'))
        if key not in unique:unique[key]=e
        elif unique[key].get('price') is None and e.get('price') is not None:unique[key].update(price=e['price'],priceLabel=e['priceLabel'])
    r=Result(list(unique.values()),'partial' if loaded else 'inaccessible',f'{loaded} pages read, {failures} unavailable, {len(unique)} dated events, {len(found)} review candidates. Incomplete coverage.')
    r.venue_candidates=list({c['url'] or norm(c['label'])+'|'+norm(c.get('address')):c for c in found}.values())
    return r

def review_candidates(found, sources):
    known={host(s["url"]) for s in sources if s.get("url")}
    names={norm(s.get("name")) for s in sources}
    result={}
    for c in CONFIG.get('reviewCandidates',[])+found:
        h=host(c.get('url',''))
        key=h or ('name:'+norm(c.get('label'))+'|'+norm(c.get('address')))
        if (not h or h not in known) and norm(c.get('label')) not in names and key not in result:result[key]=c
    return list(result.values())

def due(sid, previous, stamp):
    """Last attempted timestamp survives skipped runs; never infer success."""
    cfg=SOURCES.get(sid)
    if not cfg or cfg['access']!='enabled':return True
    if not previous or not previous.get('theaterLastAttempt'):return True
    try:
        elapsed=stamp-datetime.fromisoformat(previous['theaterLastAttempt'])
        return elapsed.total_seconds() >= cfg['intervalHours']*3600-60 or elapsed.total_seconds()<0
    except (ValueError,TypeError):return True
