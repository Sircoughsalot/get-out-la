"""Parse the public 19hz Southern California event table, not ticket sites."""
import re
from datetime import date
from html.parser import HTMLParser
from collections import Counter
from urllib.parse import urljoin, urlsplit
from adapters import AREAS, EL
from lib import Result, make_event, parse_time, infer_date, month_num, event_key

class Rows(HTMLParser):
    """Table rows -> cells. Tolerates old-style HTML where </td> or </tr> is omitted (a new <td>/<tr> closes the open one)."""
    def __init__(self):
        super().__init__(); self.rows=[]; self.row=None; self.cell=None; self.starts=[]
    def _close_cell(self):
        if self.cell is not None and self.row is not None:
            self.row.append((' '.join(''.join(self.cell[0]).split()),self.cell[1]))
        self.cell=None
    def _close_row(self):
        self._close_cell()
        if self.row is not None:
            self.rows.append(self.row)
        self.row=None
    def handle_starttag(self, tag, attrs):
        if tag=='tr':
            self._close_row(); self.row=[]; self.starts.append(self.getpos())
        elif tag in ('td','th') and self.row is not None:
            self._close_cell(); self.cell=[[],[]]
        elif tag=='a' and self.cell is not None: self.cell[1].append(dict(attrs).get('href',''))
        elif tag=='br' and self.cell is not None: self.cell[0].append(' ')
    def handle_data(self, data):
        if self.cell is not None: self.cell[0].append(data)
    def handle_endtag(self, tag):
        if tag in ('td','th'): self._close_cell()
        elif tag in ('tr','table'): self._close_row()

def raw_row(html, parser, index, limit=700):
    """Raw HTML of parsed row number `index` (only when the <tr> tags line up with the parsed rows)."""
    lines=html.split('\n')
    try:
        line,col=parser.starts[index]
        offset=sum(len(l)+1 for l in lines[:line-1])+col
    except IndexError:
        return ''
    return ' '.join(html[offset:offset+limit].split())

def parse_19hz(html, src, ctx, base):
    parser=Rows(); parser.feed(html); events={}; candidates=0; skipped=Counter(); areas=Counter(); samples=[]; raw=''
    for ri,row in enumerate(parser.rows):
        if len(row)<5: skipped['row has fewer than 5 columns']+=1; continue
        text=[c[0] for c in row]
        m=re.search(r'\b([A-Za-z]{3,9})\s+(\d{1,2})\b',text[0])
        if not m or not month_num(m[1]): continue
        candidates+=1
        explicit=re.search(r'\b(20\d\d)/(\d{1,2})/(\d{1,2})\b', ' '.join(text[5:]))
        try: d=date(*map(int,explicit.groups())) if explicit else infer_date(month_num(m[1]),int(m[2]),ctx.today)
        except ValueError: skipped['bad date']+=1; continue
        if not d or not ctx.start<=d<=ctx.end or (d.month,d.day)!=(month_num(m[1]),int(m[2])): skipped['outside date window']+=1; continue
        if re.search(r'\bcancell?ed\b|\bpostponed\b', ' '.join(text[:2]),re.I): skipped['cancelled']+=1; continue
        # the title cell is normally column 1; if the site adds a column, find it instead of assuming
        idx=next((i for i in range(1,min(len(text),4)) if ' @ ' in text[i] and re.search(r'\)\s*$',text[i])),1)
        at=lambda j: text[idx-1+j] if idx-1+j<len(text) else ''
        when=parse_time(text[0]); title,sep,venue=text[idx].partition(' @ ')
        loc=re.search(r'\(([^()]*)\)\s*$',venue)
        if not sep or not loc or not when or not title.strip():
            skipped['no \' @ \', (City) or time']+=1
            if len(samples)<3: samples.append(' | '.join(t[:40] for t in text[:7]))
            if not raw and len(parser.starts)==len(parser.rows): raw=raw_row(html,parser,ri)
            continue
        area=loc[1].strip(); venue=venue[:loc.start()].strip()
        if not venue or not any(x.strip().lower() in AREAS for x in area.split('/')):
            skipped['area not in LA list']+=1; areas[area]+=1; continue
        price=at(3); amounts=re.findall(r'\$\s*(\d+(?:\.\d+)?)',price)
        # Conditional free admission is not an unconditional zero-price event.
        amount=0 if price.lower().strip()=='free' else min(map(float,amounts)) if amounts else None
        links=[urljoin(base,h) for h in row[1][1] if h and urlsplit(urljoin(base,h)).scheme in ('http','https')]
        e=make_event(src,title,d,when,venue,area,category=EL,price=amount,price_label=price or None,url=links[0] if links else base,link_type='event' if links else 'calendar',description=at(2)); e['age']=at(4)
        events.setdefault(event_key(e),e)
    return Result(list(events.values()),'partial',f'19hz public table: {candidates} dated rows examined; {len(events)} LA-area in-window events; coverage unverified.'+(' Skipped: '+', '.join(f'{n} {k}' for k,n in skipped.most_common(4))+'.' if skipped else '')+(' Most common unrecognised areas: '+', '.join(f'{a} ({n})' for a,n in areas.most_common(5))+'.' if areas else '')+(' Example rows not parsed (first cells): '+' // '.join(samples) if samples else '')+(f' RAW HTML of first such row: {raw}' if raw else ''))

def run(src,cfg,ctx):
    html,final=ctx.http.get(cfg['url']); return parse_19hz(html,src,ctx,final)
