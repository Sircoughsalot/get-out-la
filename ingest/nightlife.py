"""Parse the public 19hz Southern California event table, not ticket sites."""
import re
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from adapters import AREAS, EL
from lib import Result, make_event, parse_time, infer_date, month_num, event_key

class Rows(HTMLParser):
    def __init__(self):
        super().__init__(); self.rows=[]; self.row=None; self.cell=None
    def handle_starttag(self, tag, attrs):
        if tag=='tr': self.row=[]; self.cell=None
        elif tag in ('td','th') and self.row is not None: self.cell=[[],[]]
        elif tag=='a' and self.cell is not None: self.cell[1].append(dict(attrs).get('href',''))
        elif tag=='br' and self.cell is not None: self.cell[0].append(' ')
    def handle_data(self, data):
        if self.cell is not None: self.cell[0].append(data)
    def handle_endtag(self, tag):
        if tag in ('td','th') and self.cell is not None:
            self.row.append((' '.join(''.join(self.cell[0]).split()),self.cell[1])); self.cell=None
        elif tag=='tr' and self.row is not None:
            self.rows.append(self.row); self.row=None; self.cell=None

def parse_19hz(html, src, ctx, base):
    parser=Rows(); parser.feed(html); events={}; candidates=0
    for row in parser.rows:
        if len(row)<5: continue
        text=[c[0] for c in row]
        m=re.search(r'\b([A-Za-z]{3,9})\s+(\d{1,2})\b',text[0])
        if not m or not month_num(m[1]): continue
        candidates+=1
        explicit=re.search(r'\b(20\d\d)/(\d{1,2})/(\d{1,2})\b', ' '.join(text[5:]))
        try: d=date(*map(int,explicit.groups())) if explicit else infer_date(month_num(m[1]),int(m[2]),ctx.today)
        except ValueError: continue
        if not d or not ctx.start<=d<=ctx.end or (d.month,d.day)!=(month_num(m[1]),int(m[2])): continue
        if re.search(r'\bcancell?ed\b|\bpostponed\b', ' '.join(text[:2]),re.I): continue
        when=parse_time(text[0]); title,sep,venue=text[1].partition(' @ ')
        loc=re.search(r'\(([^()]*)\)\s*$',venue)
        if not sep or not loc or not when or not title.strip(): continue
        area=loc[1].strip(); venue=venue[:loc.start()].strip()
        if not venue or not any(x.strip().lower() in AREAS for x in area.split('/')): continue
        price=text[3]; amounts=re.findall(r'\$\s*(\d+(?:\.\d+)?)',price)
        # Conditional free admission is not an unconditional zero-price event.
        amount=0 if price.lower().strip()=='free' else min(map(float,amounts)) if amounts else None
        links=[urljoin(base,h) for h in row[1][1] if h and urlsplit(urljoin(base,h)).scheme in ('http','https')]
        e=make_event(src,title,d,when,venue,area,category=EL,price=amount,price_label=price or None,url=links[0] if links else base,link_type='event' if links else 'calendar',description=text[2]); e['age']=text[4]
        events.setdefault(event_key(e),e)
    return Result(list(events.values()),'partial',f'19hz public table: {candidates} dated rows examined; {len(events)} LA-area in-window events; coverage unverified.')

def run(src,cfg,ctx):
    html,final=ctx.http.get(cfg['url']); return parse_19hz(html,src,ctx,final)
