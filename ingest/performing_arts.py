"""Bounded public metadata discovery for expanded performing arts calendars.

Uses existing robots-aware HTTP and existing JSON-LD event adapter (location,
cancellation, date and price validation). Does not infer recurring shows from
a production run, parse arbitrary text dates, or follow off-site ticket links.
Zero extracted rows always means incomplete coverage, not no performances.
"""
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urlunsplit
import re
from adapters import ADAPTERS
from lib import Result
import theatre_sources

MAX_DETAILS = 6
DETAIL = re.compile(r"/(?:events?|shows?|productions?|performances?|whats-on|what-s-on|calendar|tickets-shows|on-stage|tickets|season|[0-9]{4}[-/][0-9]{4}-season)/(?:[^/?#]+)", re.I)
SKIP = re.compile(r"(?:^|/)(?:about|contact|donate|donations|support|subscribe|auditions?|jobs|careers|education|classes|workshops|rentals|press|news|blog|shop|cart|login|privacy|terms|past|archive|category|tag|search|feed|list|month|day|page)(?:/|$)", re.I)
class Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hrefs=[]
    def handle_starttag(self, tag, attrs):
        if tag=="a":
            href=dict(attrs).get("href")
            if href:self.hrefs.append(href)
def host(url):
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")
def find_links(html, base):
    p=Links();p.feed(html)
    seen=set(); ranked=[]
    for link in p.hrefs:
        try:
            x=urlsplit(urljoin(base,link))
            if x.scheme!="https" or host(x.geturl())!=host(base) or x.username or x.password or x.port not in (None,443):continue
            # Strip tracking queries. Skip files, generic browse and navigation URLs.
            path=x.path.rstrip("/")
            if not DETAIL.search(path) or SKIP.search(path) or re.search(r"\.[a-z0-9]{2,5}$",path,re.I):continue
            url=urlunsplit((x.scheme,x.netloc,path+"/" if x.path.endswith("/") else path,"",""))
            if url.rstrip("/")==base.rstrip("/") or url.rstrip("/") in seen:continue
            seen.add(url.rstrip("/"));ranked.append(url)
        except ValueError:continue
    return ranked
def run(src, cfg, ctx):
    if src.get("id") in theatre_sources.SOURCES:
        return theatre_sources.run(src, ctx)
    base=cfg.get("url") or src["url"]
    collect=ADAPTERS["jsonld"]
    first=collect(src,{"url":base},ctx)
    events=list(first.events)
    try:
        html,final=ctx.http.get(base)
        # Never crawl detail links on a redirected unrelated host.
        links=find_links(html,final) if host(final)==host(base) else []
    except Exception as exc:
        return Result(events,"partial",f"Calendar metadata: {len(events)} events; detail discovery unavailable ({type(exc).__name__}).")
    failures=0; attempted=0
    for url in links[:MAX_DETAILS]:
        attempted+=1
        try:
            res=collect(src,{"url":url},ctx)
            events.extend(res.events)
            if res.status=="inaccessible":failures+=1
        except Exception:
            failures+=1
    # Exact performance identity; preserve separate times and venues.
    seen=set(); unique=[]
    for e in events:
        k=tuple(str(e.get(v,"")).strip().casefold() for v in ("title","date","time","venue"))
        if k not in seen:
            seen.add(k);unique.append(e)
    status="partial" # even all structured detail pages cannot prove comprehensive coverage
    return Result(unique,status,f"Performing arts metadata: {len(unique)} events; {attempted}/{len(links)} linked detail pages attempted, {failures} failed. Partial coverage; zero is not evidence of no performances.")
