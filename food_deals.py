#!/usr/bin/env python3
"""Additive food feed: independently reviewed restaurant offers, conservative rechecks.

No third-party directory is crawled by default. Directory links are discovery leads,
not a license or proof of an offer. Approved directory crawling only produces
candidate URLs for review; it cannot publish unverified deals.
"""
import argparse, json, re, os, sys, unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse, urljoin
from zoneinfo import ZoneInfo
from lib import Http, Blocked

ROOT=Path(__file__).resolve().parent
TZ=ZoneInfo("America/Los_Angeles")
GRACE_DAYS=7
TIME=re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
ID=re.compile(r"^food-[a-z0-9-]+$")
def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))
def write(path, value):
    Path(path).parent.mkdir(parents=True,exist_ok=True)
    tmp=Path(str(path)+".tmp")
    tmp.write_text(json.dumps(value,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    tmp.replace(path)
def https(url):
    if not isinstance(url,str):return False
    p=urlparse(url)
    return p.scheme=="https" and bool(p.hostname) and not p.username and not p.password
def day(s):
    try:return date.fromisoformat(s)
    except (ValueError,TypeError):return None
def norm(s):
    return " ".join(unicodedata.normalize("NFKC",s).replace("\u200b","").replace("\u00ad","").lower().split())
class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts=[]; self.links=[]; self.skip=0
    def handle_starttag(self,tag,attrs):
        if tag in ("script","style","noscript","template"): self.skip+=1
        if not self.skip and tag=="a":
            self.links.append(dict(attrs).get("href",""))
    def handle_endtag(self,tag):
        if tag in ("script","style","noscript","template"):self.skip=max(0,self.skip-1)
    def handle_data(self,data):
        if not self.skip and data.strip(): self.parts.append(data)
def page(html):
    p=Page();p.feed(html);p.close();return p
def valid(e):
    if e.get("kind") not in ("cheap","happy") or not day(e.get("reviewed")):return False
    v=e.get("listing",{}); happy=e["kind"]=="happy"
    keys=("name","area","address","deal","url") if happy else ("venue","area","address","title","priceLabel","description","sourceUrl")
    if not ID.fullmatch(v.get("id","")) or not all(isinstance(v.get(k),str) and v[k].strip() for k in keys):return False
    if not https(v.get("url" if happy else "sourceUrl")):return False
    if any(k in v and not day(v[k]) for k in ("validFrom","validThrough")):return False
    if v.get("validFrom","0000")>v.get("validThrough","9999"):return False
    if not isinstance(v.get("windows"),list) or not v["windows"]:return False
    for w in v["windows"]:
        if not isinstance(w.get("days"),list) or not w["days"] or any(type(d)!=int or not 0<=d<=6 for d in w["days"]):return False
        for k in ("start","end"):
            if w.get(k) is None and not happy:continue
            if not isinstance(w.get(k),str) or not TIME.fullmatch(w[k]):return False
        if w.get("start")==w.get("end") and (happy or w.get("start") is not None):return False
    checks=e.get("checks")
    if not isinstance(checks,list) or not checks:return False
    for c in checks:
        if not https(c.get("url")) or not isinstance(c.get("all"),list) or not c["all"]:return False
        try:
            for p in c["all"]:
                if not isinstance(p,str) or not p: return False
                re.compile(p)
        except (re.error,TypeError): return False
    return True
def load_entries(folder):
    entries={}
    for p in sorted(Path(folder).glob("reviewed-*.json")):
        for e in read(p).get("entries",[]):
            if not valid(e):raise ValueError(f"Invalid reviewed offer: {p.name}: {e.get('listing',{}).get('id')}")
            entries[e["listing"]["id"]]=e
    return list(entries.values())
def fetch_page(http,url):
    try:
        html,final=http.get(url,accept="text/html")
        if not https(final):return ("unavailable",None,"Non-HTTPS response")
        p=page(html)
        txt=norm(" ".join(p.parts))
        if len(txt)<80:return ("unavailable",None,"No usable public page text")
        return ("ok",txt,"")
    except Blocked as e:return ("unavailable",None,str(e)[:180])
    except Exception as e:return ("unavailable",None,f"{type(e).__name__}: {str(e)[:120]}")
def assess(e,pages,today,snapshot=False):
    v=e["listing"];reviewed=day(e["reviewed"])
    if day(v.get("validThrough")) and day(v["validThrough"])<today:return ("expired",None,"Offer ended")
    if reviewed>today:return ("pending",None,"Review date is in the future")
    result="manual-snapshot"; last=reviewed; note="Human-reviewed original restaurant page"
    if not snapshot:
        missing=[];unavailable=[]
        for check in e["checks"]:
            state,txt,detail=pages[check["url"]]
            if state!="ok":unavailable.append(detail);continue
            if any(not re.search(p,txt,re.I) for p in check["all"]):missing.append(check["url"])
        if missing:return ("review-needed",None,"Expected price/schedule evidence missing or changed: "+"; ".join(missing))
        if unavailable:
            result="manual-fallback"; note="Source unavailable; using recent reviewed snapshot: "+"; ".join(unavailable)
        else:
            result="matched"; last=today;note="Expected offer evidence found on restaurant page; restrictions and availability can change."
    review_until=last+timedelta(days=GRACE_DAYS)
    if today>review_until:return ("stale",None,"No recent successful evidence; suppressed")
    copy=dict(v,checked=last.isoformat(),reviewThrough=review_until.isoformat(),verification=result)
    # A review deadline is distinct from the actual promotional end date.
    return (result,copy,note)
def discover(http,manifest,approved):
    report=[]
    for source in manifest["sources"]:
        row={**source,"status":"manual-only","candidateUrls":[]}
        if source["id"] in approved:
            try:
                html,final=http.get(source["url"],accept="text/html")
                p=page(html); host=urlparse(final).hostname
                urls=[]
                for link in p.links:
                    u=urljoin(final,link).split("#")[0]
                    if not https(u):continue
                    domain=urlparse(u).hostname
                    # Internal restaurant/deal pages and official website leads;
                    # links remain untrusted review candidates, not auto-fetched or published.
                    if domain==host and not re.search(r"/(?:r|d|deals|restaurant|restaurants|offers|specials|listings)(?:/|\.|$)",urlparse(u).path,re.I):continue
                    if domain and any(x in domain for x in ("facebook.com","instagram.com","apple.com","google.com","twitter.com","youtube.com")):continue
                    if u not in urls:urls.append(u)
                    if len(urls)>=150:break
                row.update(status="candidates-only",candidateUrls=urls)
            except Exception as exc:row.update(status="unavailable",detail=str(exc)[:180])
        report.append(row)
    return report
def build(folder,out,today,http=None,snapshot=False,approved=()):
    entries=load_entries(folder)
    http=http or Http(delay=1.5,timeout=12)
    urls=sorted({c["url"] for e in entries for c in e["checks"] if not (day(e["listing"].get("validThrough")) and day(e["listing"]["validThrough"])<today)})
    pages={}
    if not snapshot:
        with ThreadPoolExecutor(max_workers=3) as pool:
            pages=dict(zip(urls,pool.map(lambda u:fetch_page(http,u),urls)))
    food={"schemaVersion":1,"timezone":"America/Los_Angeles","generated":today.isoformat(),"cheapEats":[],"happyHours":[]}
    results=[]; seen=set()
    for e in entries:
        status,listing,detail=assess(e,pages,today,snapshot)
        results.append({"id":e["listing"]["id"],"discoveredVia":e["discoveredVia"],"status":status,"detail":detail})
        if listing is None:continue
        kind=e["kind"]
        # Merge identical listing text at the same venue; keep distinct offers.
        key=(kind,norm(listing.get("venue",listing.get("name",""))),norm(listing["address"]),norm(listing.get("title","")))
        if key in seen:continue
        seen.add(key);food["cheapEats" if kind=="cheap" else "happyHours"].append(listing)
    dirs=discover(http,read(ROOT/"food"/"discovery-sources.json"),approved if not snapshot else ())
    out=Path(out)
    write(out/"food-deals.json",food)
    write(out/"food-ingest-report.json",{"generated":today.isoformat(),"snapshot":snapshot,"counts":{k:len(food[k]) for k in ("cheapEats","happyHours")},"checks":results,"discoverySources":dirs})
    print("Food deals:",len(food["cheapEats"]),"Happy-hour venues:",len(food["happyHours"]),"; review report:",out/"food-ingest-report.json")
    return food
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,default=ROOT.parent/"public")
    p.add_argument("--snapshot",action="store_true",help="No network: reviewed seed only")
    p.add_argument("--allow-scan",action="store_true",help="Confirm official-source terms reviewed; respect robots")
    p.add_argument("--today",type=date.fromisoformat,help="LA date override for testing")
    a=p.parse_args()
    if not (a.snapshot or a.allow_scan):p.error("Pass --snapshot or --allow-scan after reviewing terms.")
    approved={x.strip() for x in os.getenv("FOOD_DISCOVERY_APPROVED","").split(",") if x.strip()}
    build(ROOT/"food",a.out,a.today or datetime.now(TZ).date(),snapshot=a.snapshot,approved=approved)
if __name__=="__main__":main()
