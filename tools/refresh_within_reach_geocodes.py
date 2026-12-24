"""Cache public venue street addresses with the US Census geocoder.
No visitor data or API credentials. Run from repository root.
"""
import argparse
import concurrent.futures
import datetime as dt
import json
import pathlib
import re
import time
import unicodedata
import urllib.parse
import urllib.request

BASE = "https://raw.githubusercontent.com/sircoughsalot/get-out-la/"
FEEDS = [
    ("https://sircoughsalot.github.io/get-out-la/events.json", "events", "venue"),
    (BASE + "happy-hours-data/happy-hours.json", "venues", "name"),
    (BASE + "cheap-eats-data/cheap-eats.json", "deals", "venue"),
]
REPLACEMENTS = {"street":"st","avenue":"ave","boulevard":"blvd","road":"rd","drive":"dr"}
def norm(s):
    return " ".join(re.sub(r"[^a-z0-9]+", " ", "".join(c for c in unicodedata.normalize("NFKD", str(s or "").lower()) if not unicodedata.combining(c))).split())
def key(s):
    s = re.sub(r"\b(?:suite|ste|unit|apt)\s+\w+", "", norm(s))
    return " ".join(REPLACEMENTS.get(x,x) for x in s.split())
def request(url):
    req = urllib.request.Request(url, headers={"User-Agent":"GetOutLA public venue geocoding/1.0", "Accept":"application/json"})
    with urllib.request.urlopen(req, timeout=20) as res:
        return json.load(res)
def street_address(s):
    return bool(re.match(r"^\d+\s+\S+", s.strip()) and re.search(r"\b(?:CA|California)\b",s,re.I))
def candidate(row, name):
    address=str(row.get("address") or "").strip()
    if not street_address(address):
        return None
    return {"address":address,"name":str(row.get(name) or ""), "area":str(row.get("area") or "")}
def compatible(address, match):
    parts=match.get("addressComponents",{})
    if parts.get("state")!="CA": return False
    first=address.split(",")[0].split("#")[0]
    tokens=key(first).split()
    returned=key(match.get("matchedAddress","").split(",")[0]).split()
    if not tokens or not returned or tokens[0]!=returned[0]: return False
    ignored={"n","s","e","w","north","south","east","west","st","rd","ave","blvd","dr","hwy","way","pl","ct","suite"}
    names=set(tokens[1:])-ignored
    if not names or not names.issubset(set(returned)): return False
    zip_code=re.search(r"\b(9\d{4})\b",address)
    if zip_code and str(parts.get("zip"))!=zip_code.group(1): return False
    # If no ZIP, require the named city in the original address.
    city=norm(parts.get("city"))
    if not zip_code and (not city or not re.search(r"\b"+re.escape(city)+r"\b",norm(",".join(address.split(",")[1:])))): return False
    return True
def geocode(row):
    q=urllib.parse.urlencode({"address":row["address"],"benchmark":"Public_AR_Current","format":"json"})
    try:
        payload=request("https://geocoding.geo.census.gov/geocoder/locations/onelineaddress?"+q)
        matches=payload.get("result",{}).get("addressMatches",[])
        valid=[]
        for m in matches:
            if not compatible(row["address"],m): continue
            point=m.get("coordinates",{})
            lat,lng=float(point["y"]),float(point["x"])
            if 33.3<=lat<=35 and -119<=lng<=-117:
                valid.append(dict(row,lat=lat,lng=lng,source="US Census address geocoder",precision="street address estimate"))
        if len(valid)==1:return valid[0]
    except (OSError,ValueError,KeyError,TypeError) as e:
        print("Geocoder request failed:",type(e).__name__)
    finally:
        time.sleep(.25)
    return None
def main():
    p=argparse.ArgumentParser()
    p.add_argument("--output",type=pathlib.Path,required=True)
    p.add_argument("--limit",type=int,default=150)
    args=p.parse_args()
    try: old=json.loads(args.output.read_text())
    except FileNotFoundError: old={}
    locations={key(x["address"]):x for x in old.get("locations",[]) if x.get("address")}
    attempts=old.get("attempts",{})
    rows={}
    successes=0
    for url,field,name in FEEDS:
        try:
            data=request(url)
            if not isinstance(data.get(field),list) or not data[field]: raise ValueError("missing or empty feed")
        except (OSError,ValueError,TypeError) as e:
            print("Feed unavailable",field,type(e).__name__);continue
        successes+=1
        items=data[field]+(data.get("everyday",[]) if field=="deals" else [])
        for item in items:
            row=candidate(item,name)
            if row:rows.setdefault(key(row["address"]),row)
    if not successes:raise SystemExit("All feeds unavailable; preserving previously published data.")
    todo=sorted((k for k in rows if k not in locations),key=lambda k:attempts.get(k,""))[:max(0,min(300,args.limit))]
    now=dt.datetime.now(dt.timezone.utc).isoformat()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for k,result in zip(todo,pool.map(geocode,[rows[k] for k in todo])):
            attempts[k]=now
            if result:locations[k]=result;attempts.pop(k,None)
    result={"generatedAt":now,"locations":list(locations.values()),"attempts":attempts}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    tmp=args.output.with_suffix(".tmp")
    tmp.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    tmp.replace(args.output)
    print(f"{len(locations)} cached venue addresses; {len(todo)} checked; {len(rows)} candidates; {successes}/3 feeds retrieved.")
if __name__=="__main__":main()
