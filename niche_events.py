#!/usr/bin/env python3
"""Add niche LA events to the already-built public/events.json without changing run.py."""
import argparse, json, re, sys, unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlparse, urlencode
from lib import Http, Blocked, Ctx, TZ, make_event, validate_event, event_key, parse_html, parse_time, infer_date, month_num, norm
from adapters import CAT, _walk, _ld_event
EL,MUSIC,CINEMA,COMEDY,THEATER,ART,MARKET,SPORT=CAT
HERE=Path(__file__).resolve().parent
BAD=re.compile(r'\bcancel(?:led|ed|ation)?\b|\bpostponed\b|\bprivate event\b',re.I)
MONTH=r'(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?'
def text(t): return t[2] if t[0]=='a' else t[1]
def tokens(html): return parse_html(html).tokens
def clean(s): return ' '.join(str(s or '').split())
def dt(s,ctx):
    m=re.search(MONTH+r'\s+(\d{1,2})(?:st|nd|rd|th)?(?:,\s*(20\d\d))?\b',s,re.I)
    if not m:return None
    try:
        d=date(int(m[3]),month_num(m[1]),int(m[2])) if m[3] else infer_date(month_num(m[1]),int(m[2]),ctx.today)
    except ValueError:return None
    return d
def span(s):
    s=s.replace('–','-').replace('—','-')
    m=re.search(r'(\d{1,2}(?::\d\d)?)\s*(am|pm)?\s*-\s*(\d{1,2}(?::\d\d)?)\s*([ap])\.?m',s,re.I)
    if m:
        b=parse_time(m[3]+m[4]+'m')
        meridiem=m[2] or m[4]+'m'
        if not m[2] and int(m[1].split(':')[0])%12>int(m[3].split(':')[0])%12 and int(m[3].split(':')[0])!=12:meridiem=('am' if m[4].lower()=='p' else 'pm')
        a=parse_time(m[1]+meridiem)
        return a+' – '+b if a and b else ''
    return parse_time(s)
def local(d,ctx):return d is not None and ctx.start<=d<=ctx.end
def emit(src,ctx,title,d,tm,venue,area,address='',category=MARKET,price=None,url=None,note='',description='',status=''):
    if not local(d,ctx) or not title or not venue or BAD.search(title) or BAD.search(status):return None
    e=make_event(src,title,d,tm,venue,area,address,category,price,url=url or src['url'],link_type='event' if url else 'calendar',
        description=description or 'Listed on the organizer or discovery calendar.',note=note or 'Confirm admission and any schedule changes on the linked page.',status=status)
    e['id']='niche:'+e['id']
    return e
def same_host(base,href):
    x=urljoin(base,href);return x if urlparse(x).scheme=='https' and urlparse(x).netloc==urlparse(base).netloc else ''
def ld(src,ctx,html,base):
    rows=[]
    for doc in parse_html(html).jsonld:
        for o in _walk(doc):
            e=_ld_event(o,src,base,ctx)
            if not e:continue
            # do not infer that a dinner/reservation/food promotion is free entertainment
            if src['kind']=='proper' and not re.search(r'\b(?:dj|jazz|live music|concert|performance|vinyl)\b',e['title'],re.I):continue
            e['category']=src.get('category',e['category']);e['id']='niche:'+e['id'];e['description']='Event listed in public structured calendar metadata.'
            rows.append(e)
    return rows
def linked_ld(src,ctx,html,base):
    ts=tokens(html); links={}
    for t in ts:
        if t[0]!='a' or not re.match(r'^/events/[^/?#]+$',urlparse(t[1]).path):continue
        d=dt(t[2],ctx)
        if local(d,ctx):
            u=same_host(base,t[1])
            if u:links[u]=d
    rows=[]
    for u in list(links)[:15]:
        try:
            h,b=ctx.http.get(u)
            rows.extend(ld(src,ctx,h,b))
        except Exception:continue
    return rows
def market_schedule(src,ctx,html):
    s=' '.join(text(t) for t in tokens(html));cfg=src['schedule'];rows=[]
    if not all(re.search(x,s,re.I) for x in cfg['proof']):return []
    d=ctx.start
    while d<=ctx.end and d<=ctx.today+timedelta(days=14 if not cfg.get('nth') else 30):
        if d.weekday() in cfg['days'] and (not cfg.get('nth') or (d.day-1)//7+1==cfg['nth']) and d.month not in cfg.get('skipMonths',[]) and (d.month,d.day) not in {(12,24),(12,25),(12,31),(1,1)}:
            rows.append(emit(src,ctx,src['name'],d,cfg['time'],cfg['venue'],cfg['area'],cfg['address'],price=cfg.get('price'),note='Recurring published schedule; verify holiday exceptions, entry and weather before going.',status='Recurring — confirm'))
        d+=timedelta(days=1)
    return rows
def pcc(src,ctx,html):
    ts=tokens(html);rows=[];on=False
    for t in ts:
        x=text(t)
        if 'Upcoming Market Dates' in x:on=True;continue
        if on and 'typically held' in x:break
        if on and re.fullmatch(MONTH+r'\s+\d{1,2},\s*20\d\d',x,re.I):
            rows.append(emit(src,ctx,src['name'],dt(x,ctx),'8:00 AM – 3:00 PM','Pasadena City College','Pasadena','1570 E Colorado Blvd, Pasadena, CA',price=0,note='Free admission; parking may cost extra.'))
    return rows
def flea(src,ctx,html):
    # Only explicit month/date listings; independently scheduled markets handled by official source.
    aliases={'eagle rock night mrkt':('Eagle Rock Night Market','Eagle Rock'),
             'second time around mrkt':('Second Time Around Market','Los Angeles'),
             'la record fair':('LA Record Fair','Los Angeles'),
             'torrance antique faire':('Torrance Antique Faire','Torrance')}
    ts=tokens(html); m=None;rows=[]
    for i,t in enumerate(ts):
        x=text(t)
        if t[0]=='h':
            m=re.fullmatch(MONTH+r'\s+(20\d\d)',x,re.I)
        if not m or t[0]!='a' or i<1 or norm(x) not in aliases:continue
        p=re.fullmatch(r'(\d{1,2})(?:\s*[-–]\s*(\d{1,2}))?(?:st|nd|rd|th)?',text(ts[i-1]).strip(),re.I)
        if not p:continue
        name,area=aliases[norm(x)]
        for n in range(int(p[1]),int(p[2] or p[1])+1):
            try:d=date(int(m[2]),month_num(m[1]),n)
            except ValueError:continue
            rows.append(emit(src,ctx,name,d,'',name,area,url=urljoin(src['url'],t[1]),note='Date listed by regional flea calendar. Check organizer for address, time and admission.',status='Organizer confirmation needed'))
    return rows
def row(src,ctx,html,base):
    rows=[]
    for t in tokens(html):
        if t[0]!='a' or not re.match(r'^/events/[^/?]+$',t[1]):continue
        m=re.match(MONTH+r'\s+(\d+),\s*(20\d\d)\s*[–-]\s*\w+\s+\d+\s+\w+\s+\d+\s+(.+?)\s+(\d{1,2}:\d{2}\s*[ap]m)\s*[–-]\s*(\d{1,2}:\d{2}\s*[ap]m)',t[2],re.I)
        if not m:continue
        title=m[4]; cat=MUSIC if re.search('jazz|live music|concert',title,re.I) else ART if re.search('workshop|dye party',title,re.I) else MARKET
        rows.append(emit(src,ctx,title,dt(t[2],ctx),span(m[5]+' - '+m[6]),'ROW DTLA','Downtown','777 S Alameda St, Los Angeles, CA',cat,url=urljoin(base,t[1])))
    return rows
def gallery(src,ctx,html,base):
    ts=tokens(html); d=None;rows=[]
    for i,t in enumerate(ts):
        x=text(t)
        if re.fullmatch(r'\d{2}\.\d{2}\.\d{2}',x):
            try:d=datetime.strptime(x,'%m.%d.%y').date()
            except ValueError:d=None
        if t[0]!='a' or not re.search(r'/galleries/[^/]+/(events|exhibitions)/[^/]+',t[1]) or not local(d,ctx):continue
        n=ts[i+1:i+7]
        if len(n)<5 or any(y[0]=='a' for y in n[:4]):continue
        vals=[text(y) for y in n];tm=span(vals[2])
        if not tm or dt(vals[1],ctx)!=d:continue
        venue=vals[3];region=next((z for z in vals[4:] if z in ('East','West','Central','Downtown','South')),'Los Angeles')
        if 'karaoke' in x.lower():continue # already handled by existing bar-night feed
        cat=ART
        rows.append(emit(src,ctx,x,d,tm,venue,'Downtown' if region=='Downtown' else 'Los Angeles',category=cat,url=urljoin(base,t[1]),note='Gallery calendar; check event page for address, RSVP and admission.'))
    return rows
def luz(src,ctx,html):
    rows=[];toks=tokens(html)
    for i,t in enumerate(toks):
        if t[0]!='t' or 'Opening Reception ' not in t[1] or i==0 or toks[i-1][0]!='h':continue
        m=re.search(r'Opening Reception\s+(.+?)\s*\|\s*(.+)',t[1])
        if not m:continue
        link=next((y[1] for y in toks[i+1:i+3] if y[0]=='a' and y[2]=='Read More'),src['url'])
        rows.append(emit(src,ctx,toks[i-1][1]+' — opening reception',dt(m[1],ctx),span(m[2]),'La Luz de Jesus Gallery','Los Feliz','4633 Hollywood Blvd, Los Angeles, CA',ART,url=link))
    return rows
def advance(src,ctx,html,base):
    ts=tokens(html);links=set();d=None; rows=[]
    for t in ts:
        if t[0]=='h' and t[2]==5:d=dt(t[1],ctx)
        if local(d,ctx) and t[0]=='a' and t[2]=='RSVP' and '/screening/' in t[1]:
            u=same_host(base,t[1].split('#')[0])
            if u:links.add(u)
    for u in sorted(links)[:12]:
        try:h,b=ctx.http.get(u);r=tokens(h)
        except Exception:continue
        title=next((t[1].split(' in ')[0] for t in r if t[0]=='h' and t[2]==1),'')
        for i,t in enumerate(r):
            if t[0]!='h' or t[2]!=4 or not t[1].startswith('RSVP from '):continue
            block=r[i+1:i+8]
            if len(block)<5 or block[2][0]!='a' or 'maps.google' not in block[2][1]:continue
            d=dt(text(block[0]),ctx);tm=parse_time(text(block[1]));addr=text(block[3]).lstrip('- ')
            if not tm or not re.search(r'\bCA\b',addr) or not block[2][2]:continue
            link=next((y[1] for y in block if y[0]=='a' and y[2]=='RSVP Form'),None)
            if not link:continue
            rows.append(emit(src,ctx,title+' — RSVP screening',d,tm,block[2][2],'Los Angeles',addr,CINEMA,url=urljoin(b,link),note='Promotional RSVP opportunity, not guaranteed admission. Check price, eligibility and availability on the booking page.',status='RSVP required'))
    return rows
def fingerprints(src,ctx,html,base):
    rows=[]
    for t in tokens(html):
        if t[0]!='a' or '/in-store-events/' not in t[1] or not t[2] or 'comments' in t[1]:continue
        if not re.search('performance|signing|listening party|meet & greet',t[2],re.I):continue
        d=dt(t[2],ctx); tm=parse_time(t[2])
        if tm and local(d,ctx): rows.append(emit(src,ctx,t[2],d,tm,'Fingerprints Music','Long Beach','3811 Atlantic Ave, Long Beach, CA',MUSIC,url=urljoin(base,t[1])))
    return rows
def ucla(src,ctx,html):
    rows=[]
    for t in tokens(html):
        if t[0]!='a' or 'No Shows' in t[2]:continue
        m=re.search(r'\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun),\s*'+MONTH+r'\s+\d+\s+at\s+\d{1,2}:\d\d\s*[AP]M',t[2],re.I)
        if m:
            rows.append(emit(src,ctx,'UCLA public planetarium show',dt(m[0],ctx),parse_time(m[0]),'UCLA Planetarium','Westwood','Mathematical Sciences Building, UCLA, Los Angeles, CA',SPORT,0,note='Free public show; tickets are limited. Check the calendar for reservation and seating instructions.',status='Free tickets / capacity limited'))
    return rows
def smc(src,ctx,html):
    rows=[];title=None;active=False
    for t in tokens(html):
        x=text(t)
        if t[0]=='h' and t[2]==2:active=bool(re.fullmatch(MONTH+r'\s+Programs',x,re.I))
        if active and t[0]=='h' and t[2]==3:title=x
        if active and title and re.match(r'^(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),\s*'+MONTH+r'\s+\d+',x,re.I):
            d=dt(x,ctx)
            for tm in re.findall(r'\d{1,2}(?::\d\d)?\s*[ap]\.?m\.?',x,re.I):
                rows.append(emit(src,ctx,title,d,parse_time(tm),'Santa Monica College Planetarium','Santa Monica','1900 Pico Blvd, Santa Monica, CA',SPORT,note='Advance ticket may be required; check the college calendar.'))
    return rows
def amoeba(src,ctx,html):
    rows=[];ts=tokens(html);hollywood=False;title=''
    for i,t in enumerate(ts):
        x=text(t)
        if t[0]=='h' and x in ('Hollywood','Berkeley','San Francisco'):
            hollywood=x=='Hollywood';title='';continue
        if not hollywood:continue
        if t[0]=='h':title=x;continue
        if title and re.match(r'^(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\s+'+MONTH+r'\s+\d+',x,re.I):
            d=dt(x,ctx);tm=parse_time(x)
            if tm and local(d,ctx):
                nearby=' '.join(text(y) for y in ts[i+1:i+7]);price=0 if re.search(r'live show is free|show is free|free live performance',nearby,re.I) else None
                rows.append(emit(src,ctx,title+' — in-store event',d,tm,'Amoeba Music Hollywood','Hollywood','6200 Hollywood Blvd, Los Angeles, CA',MUSIC,price,note='Check the event details; artist signings may require a record purchase.'))
            title=''
    return rows
def desert(src,ctx,html):
    ts=tokens(html);rows=[];joined=' '.join(text(t) for t in ts)
    venue='Desert 5 Spot';addr='6516 Selma Ave, Los Angeles, CA'
    for i,t in enumerate(ts):
        if t[0]=='t' and re.match(r'^(?:MONDAY|TUESDAY|WEDNESDAY|THURSDAY|FRIDAY|SATURDAY|SUNDAY),\s*'+MONTH,t[1],re.I):
            d=dt(t[1],ctx)
            if i+1<len(ts) and local(d,ctx):
                title=text(ts[i+1]);link=next((v[1] for v in ts[i+2:i+5] if v[0]=='a' and 'TICKETS' in v[2]),None)
                if link:rows.append(emit(src,ctx,title,d,'',venue,'Hollywood',addr,MUSIC,url=link))
    # The venue explicitly advertises this weekly music program. Cover and start time unknown.
    if re.search(r'FRIDAYS & SATURDAYS IN LA.*?The Desert 5 Band, Country DJs',joined,re.I):
        d=ctx.start
        while d<=min(ctx.end,ctx.today+timedelta(days=14)):
            if d.weekday() in (4,5) and (d.month,d.day) not in {(12,25),(12,31),(1,1)}:
                rows.append(emit(src,ctx,'The Desert 5 Band & Country DJs',d,'',venue,'Hollywood',addr,MUSIC,note='Published recurring rooftop entertainment; confirm start time, cover charge and reservations.',status='Recurring — confirm'))
            d+=timedelta(days=1)
    return rows
def godfrey(src,ctx,html,base):
    ts=tokens(html);rows=[]
    for i,t in enumerate(ts):
        if t[0]!='a' or not re.search(r'/happenings/',t[1]) or not re.search(r'FROM\s+\d{1,2}:\d{2}\s*[ap]m',t[2],re.I):continue
        d=dt(t[2],ctx);m=re.search(r'FROM\s+(\d{1,2}:\d{2}\s*[ap]m)',t[2],re.I)
        title=next((x[2] for x in ts[i+1:i+18] if x[0]=='a' and x[1]==t[1] and x[2]!='Read more'),'')
        if re.search(r'rooftop|jazz|live music|dj|screening',title,re.I) and m:
            rows.append(emit(src,ctx,title,d,parse_time(m[1]),'The Godfrey Hotel','Hollywood','1400 Cahuenga Blvd, Los Angeles, CA',CINEMA if 'screening' in title.lower() else EL,url=urljoin(base,t[1])))
    return rows
def laas(src,ctx):
    rows=[];offset=0
    for _ in range(10):
        u=src['url']+'?'+urlencode(dict(club_id=451,event_date_begin=ctx.start.isoformat(),event_date_end=ctx.end.isoformat(),view='list',offset=offset,limit=100))
        raw,_=ctx.http.get(u,'application/json');j=json.loads(raw)
        if not isinstance(j.get('events'),list) or not isinstance(j.get('has_more'),bool):raise ValueError('unexpected NSN response')
        for o in j['events']:
            title=o.get('title','')
            if not o.get('public') or BAD.search(str(o.get('event_status_display',''))) or o.get('state')!='CA' or o.get('event_type') not in ('community','observing'):continue
            if re.search(r'griffith|silver\s*lake',title,re.I):continue # already handled by browser
            try:d=datetime.strptime(o['date'],'%m-%d-%Y').date()
            except (KeyError,ValueError):continue
            city=o.get('city','');addr=', '.join(x for x in [o.get('address1'),city,o.get('state'),o.get('zip_code')] if x)
            tm=parse_time(o.get('start_time_display',''))
            if not (city and addr and tm):continue
            venue='Garvey Ranch Observatory' if 'garvey observatory' in title.lower() else title
            rows.append(emit(src,ctx,title,d,span(o['start_time_display']+' - '+o.get('end_time_display','')),venue,city,addr,SPORT,url=o.get('member_site_url'),note='Public astronomy club event; confirm admission and weather.'))
        if not j['has_more']:return rows
        if not j['events']:raise ValueError('pagination empty before completion')
        offset+=len(j['events'])
    raise ValueError('pagination limit')
def run(src,ctx):
    k=src['kind']
    if k=='manual':return [],'not-checked','Manual discovery only: '+src.get('why','No verified public automated feed.')
    try:
        if k=='laas':rows=laas(src,ctx)
        else:
            html,base=ctx.http.get(src['url'])
            if re.search(r'<title>\s*(?:Just a moment|Access Denied|Attention Required|Checking your browser)',html,re.I):raise Blocked('challenge page or access denial')
            if k in ('jsonld','proper'):rows=ld(src,ctx,html,base)
            elif k in ('linked_ld','advance','row','gallery','fingerprints','godfrey'):rows=globals()[k](src,ctx,html,base)
            else:rows=globals()[k](src,ctx,html)
        rows=list({event_key(e):e for e in rows if e and not validate_event(e,ctx.categories)}.values())
        return rows,'partial',f'{len(rows)} dated or labeled recurring listings; public page parsed, coverage not exhaustive.'
    except Exception as e:return [],'inaccessible',f'{type(e).__name__}: {str(e)[:150]}'
def site_key(e):
    return tuple(re.sub(r"[^a-z0-9]+"," ",unicodedata.normalize("NFKD",str(e.get(k, ""))).lower()).strip() for k in ("title","date","time","venue"))
def main(argv=None,http=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--feed',type=Path,default=Path('public/events.json'));p.add_argument('--allow-scan',action='store_true');p.add_argument('--only',action='append');p.add_argument('--today',type=date.fromisoformat);p.add_argument('--workers',type=int,default=4);a=p.parse_args(argv)
    if not a.allow_scan:p.error('Review respective source terms before enabling scans.')
    f=json.loads(a.feed.read_text());today=a.today or datetime.now(TZ).date()
    start=date.fromisoformat(f['coverageStart']);end=date.fromisoformat(f['coverageEnd'])
    cats=CAT+['Trivia & Karaoke'];ctx=Ctx(http or Http(),start,end,today,cats)
    sources=json.loads((HERE/'niche/sources.json').read_text());sources=[s for s in sources if not a.only or s['id'] in a.only]
    audit={x['id']:x for x in f.get('audit',[])};report=[];rows=[]
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for src,(ev,status,detail) in zip(sources,ex.map(lambda s:run(s,ctx),sources)):
            rows.extend(ev);audit[src['id']]=dict(id=src['id'],status=status,detail=detail);report.append(dict(id=src['id'],status=status,events=len(ev),detail=detail));print(src['id'],status,len(ev),flush=True)
    # Fallback only for recently reviewed, explicitly dated events from inaccessible sources.
    for item in json.loads((HERE/'niche/reviewed.json').read_text()):
        src=next((s for s in sources if s['id']==item['sourceId']),None)
        if not src or audit[src['id']]['status'] not in ('inaccessible','not-checked') or not (0<=(today-date.fromisoformat(item['reviewed'])).days<=7):continue
        e=emit(src,ctx,item['title'],date.fromisoformat(item['date']),item['time'],item['venue'],item['area'],item['address'],item['category'],item['price'],item['url'],note=item['note'],status='Recently reviewed; live check unavailable')
        if e:
            rows.append(e)
            for rr in report:
                if rr['id']==src['id']:
                    rr['reviewedFallback']=rr.get('reviewedFallback',0)+1
                    break
            audit[src['id']]['detail'] += ' Recently reviewed dated listing retained (not live-confirmed).'
    # Existing pipeline remains authoritative. Exact duplicate check matches existing site loader.
    old=[e for e in f['events'] if not str(e.get('id','')).startswith('niche:') or (a.only and not any(str(e.get('id','')).startswith('niche:'+s['id']+':') for s in sources))]
    seen={site_key(e) for e in old};out=list(old)
    for e in rows:
        key=site_key(e)
        if key not in seen and len(out)<20000 and not validate_event(e,cats):out.append(e);seen.add(key)
    out.sort(key=lambda e:(e['date'],e['time'],e['title']));f['events']=out;f['audit']=list(audit.values())
    f['scope']=str(f.get('scope','')).split(' | Niche sources:')[0]+f' | Niche sources: {len(out)-len(old)} added rows; source coverage partial.'
    tmp=a.feed.with_suffix('.niche.tmp');tmp.write_text(json.dumps(f,ensure_ascii=False,indent=1));tmp.replace(a.feed)
    (a.feed.parent/'niche-ingest-report.json').write_text(json.dumps({'date':today.isoformat(),'sources':report,'added':len(out)-len(old)},indent=1))
    print('Added',len(out)-len(old),'events; preserved',len(old),'existing.')
    return 0
if __name__=='__main__':sys.exit(main())
