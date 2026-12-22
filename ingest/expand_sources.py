#!/usr/bin/env python3
"""Source expansion: offline candidate inventory, opt-in pilot, explicit promotion.

No changes to the published feed. No guessing URLs or treating a directory as
a calendar. Run from a current repository checkout (Python 3.11+).
"""
import argparse
import csv
import hashlib
import json
import re
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
SEEDS = Path(__file__).with_name("source_expansion_seeds.json")
TARGET = 1000

def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))

def write(path, doc):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)

def namekey(val):
    raw = unicodedata.normalize("NFKD", str(val)).lower()
    raw = "".join(c for c in raw if not unicodedata.combining(c))
    raw = re.sub(r"\b(?:incorporated|inc|llc|ltd|corp|corporation)\b", "", raw)
    return re.sub(r"[^a-z0-9]", "", re.sub(r"^the\b", "", raw))

def host(url):
    try:
        x = urlsplit(str(url))
        if x.scheme != "https" or not x.hostname or x.username or x.password or x.port not in (None, 443):
            return ""
        h = x.hostname.lower().removeprefix("www.")
        if "." not in h or not re.fullmatch(r"[a-z0-9.-]+", h) or h[-1].isdigit():
            return ""
        return h
    except ValueError:
        return ""

def registry_host(url):
    return host(str(url).replace("http://", "https://", 1))

def fingerprint(doc):
    return hashlib.sha256(json.dumps(doc, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

def read_csv(path, label, name_column, city_column, website_column):
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if name_column not in (reader.fieldnames or []):
            raise ValueError("CSV missing name column: " + name_column)
        for row in reader:
            name = (row.get(name_column) or "").strip()
            if name:
                yield {"name": name, "city": (row.get(city_column) or "").strip(),
                       "discipline": "Imported directory", "evidence": label,
                       "website": (row.get(website_column) or "").strip()}

def inventory(directory, seed_rows):
    by_name, by_host = {}, {}
    for s in directory["sources"]:
        by_name.setdefault(namekey(s["name"]), []).append(s["id"])
        if h := registry_host(s["url"]):
            by_host.setdefault(h, []).append(s["id"])
    merged = {}
    for row in seed_rows:
        key = namekey(row.get("name",""))
        if not key: continue
        old = merged.setdefault(key, {"name": row["name"], "city": row.get("city",""),
                                      "discipline": row.get("discipline",""), "evidence": [],
                                      "calendarCandidates": [], "websites": [], "historicalWebsiteHints": []})
        if row.get("evidence") and row["evidence"] not in old["evidence"]:
            old["evidence"].append(row["evidence"])
        for field, target in (("calendar","calendarCandidates"),("website","websites")):
            if host(row.get(field)) and row[field] not in old[target]:
                old[target].append(row[field])
        if row.get("listedWebsite") and row["listedWebsite"] not in old["historicalWebsiteHints"]:
            old["historicalWebsiteHints"].append(row["listedWebsite"])
        if not old["city"]: old["city"] = row.get("city","")
    for key, row in merged.items():
        matches = set(by_name.get(key, []))
        for url in row["calendarCandidates"] + row["websites"]:
            matches.update(by_host.get(host(url), []))
        row["existingIds"] = sorted(matches)
        row["status"] = ("registry-match" if matches else "calendar-to-review" if row["calendarCandidates"]
                         else "website-to-review" if row["websites"] else "needs-official-calendar")
    items = sorted(merged.values(), key=lambda c: (c["status"] == "registry-match", c["name"].casefold()))
    existing = len({s["id"] for s in directory["sources"]})
    return {"goal": TARGET, "configuredRegistryIds": existing, "remainingConfiguredGap": max(0,TARGET-existing),
            "uniqueCandidateNames": len(items),
            "possibleNewNames": sum(r["status"] != "registry-match" for r in items),
            "knownCalendarCandidates": sum(r["status"] == "calendar-to-review" for r in items),
            "candidates": items, "note": "Candidates are NOT verified event sources; aliases may remain."}

def reviewed_sources(directory, reviews):
    """Only manually reviewed official calendars. One host/name per new source."""
    ids = {s["id"] for s in directory["sources"]}
    hosts = {registry_host(s["url"]) for s in directory["sources"]}
    names = {namekey(s["name"]) for s in directory["sources"]}
    result = []
    for row in reviews:
        h = host(row.get("url"))
        k = namekey(row.get("name",""))
        if not h or not k or h in hosts or h in ids or k in names:
            raise ValueError("Invalid or duplicate host/name: " + str(row.get("name")))
        if row.get("access") != "approved" or not str(row.get("accessNote","")).strip() or not str(row.get("localEvidence","")).strip():
            raise ValueError("Review official ownership, LA relevance, terms and robots: " + row["name"])
        result.append({"id":h,"name":row["name"],"url":row["url"],"group":"Source expansion",
                       "expansionReview":{"accessNote":row["accessNote"],"localEvidence":row["localEvidence"]}})
        hosts.add(h); ids.add(h); names.add(k)
    return result

def probe(directory, reviews, run_source, ctx, validate, limit=20):
    approved = reviewed_sources(directory, reviews)
    results = []
    for s in approved[:limit]:
        try:
            res = run_source(s, ctx)
            valid = []
            seen = set()
            for event in res.events:
                e = dict(event)
                if validate(e, ctx.categories) or not ctx.start.isoformat() <= str(e.get("date","")) <= ctx.end.isoformat():
                    continue
                key = tuple(str(e.get(k,"")).strip().casefold() for k in ("title","venue","date","time"))
                if key not in seen and e.get("url") and e.get("linkType") == "event":
                    valid.append(e); seen.add(key)
            status = "pilot-yielding" if valid and res.status in ("checked","partial") else "needs-adapter-or-review"
            results.append({"source":s,"status":status,"adapterStatus":res.status,
                            "validEventCount":len(valid),"examples":[{k:e.get(k) for k in ("title","date","venue","url")} for e in valid[:2]],
                            "detail":res.detail})
        except Exception as exc:
            results.append({"source":s,"status":"needs-adapter-or-review","validEventCount":0,
                            "detail":type(exc).__name__ + ": " + str(exc)[:160]})
    return {"registryFingerprint":fingerprint(directory),"reviewFingerprint":fingerprint(reviews),
            "window":[ctx.start.isoformat(), ctx.end.isoformat()], "run":datetime.now().astimezone().isoformat(),
            "pendingUnprobed":max(0,len(approved)-limit),"results":results}

def promote(directory, reviews, report):
    if report["registryFingerprint"] != fingerprint(directory) or report["reviewFingerprint"] != fingerprint(reviews):
        raise ValueError("Registry or approval changed since pilot; repeat pilot.")
    expiry = datetime.fromisoformat(report["run"])
    if expiry.tzinfo is None or not timedelta(0) <= datetime.now(expiry.tzinfo) - expiry <= timedelta(days=7):
        raise ValueError("Pilot is stale; repeat pilot.")
    approved = {s["id"]:s for s in reviewed_sources(directory,reviews)}
    existing = list(directory["sources"])
    seen = set()
    for r in report["results"]:
        s = r["source"]; sid = s["id"]
        if sid in seen or approved.get(sid) != s:
            raise ValueError("Invalid or duplicate pilot source: " + sid)
        seen.add(sid)
        if r["status"] == "pilot-yielding" and r.get("adapterStatus") in ("checked","partial") and r["validEventCount"] > 0 and r.get("examples"):
            existing.append(s)
    return dict(directory, sources=existing)

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--directory", type=Path, default=ROOT/"assets/directory.json")
    ap.add_argument("--seeds", type=Path, default=SEEDS)
    ap.add_argument("--out", type=Path, default=ROOT/"source-expansion-report.json")
    ap.add_argument("--csv", type=Path, action="append", default=[])
    ap.add_argument("--csv-evidence", default="")
    ap.add_argument("--name-column", default="name")
    ap.add_argument("--city-column", default="city")
    ap.add_argument("--website-column", default="website")
    ap.add_argument("--reviewed", type=Path)
    ap.add_argument("--pilot", action="store_true")
    ap.add_argument("--allow-scan", action="store_true")
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--days", type=int, default=60)
    ap.add_argument("--promote", type=Path, metavar="PILOT_REPORT")
    args = ap.parse_args(argv)
    d=load(args.directory)
    if args.pilot and args.promote: ap.error("Choose pilot OR promotion.")
    if args.pilot or args.promote:
        if not args.reviewed: ap.error("A reviewed calendar file is required.")
        reviews=load(args.reviewed)
        if not isinstance(reviews,list): ap.error("Reviewed file must be a list.")
        if args.pilot:
            if not args.allow_scan: ap.error("Review source terms first, then pass --allow-scan.")
            if not 1 <= args.limit <= 50 or not 1 <= args.days <= 90: ap.error("Limit 1–50, days 1–90.")
            from run import run_source
            from lib import Ctx, Http, TZ, validate_event
            today=datetime.now(TZ).date()
            ctx=Ctx(Http(),today,today+timedelta(days=args.days-1),today,d["categories"])
            result=probe(d,reviews,run_source,ctx,validate_event,args.limit)
            write(args.out,result)
            print("Pilot yielding:",sum(r["status"]=="pilot-yielding" for r in result["results"]),"of",len(result["results"]))
        else:
            if args.out.resolve()==args.directory.resolve(): ap.error("Promotion must write a separate candidate directory for review.")
            updated=promote(d,reviews,load(args.promote))
            write(args.out,updated)
            print("Proposed new registry IDs:",len(updated["sources"])-len(d["sources"]))
    else:
        rows=load(args.seeds)
        if args.csv and not args.csv_evidence: ap.error("Supply the downloaded public dataset's source URL via --csv-evidence.")
        for path in args.csv:
            rows.extend(read_csv(path,args.csv_evidence,args.name_column,args.city_column,args.website_column))
        result=inventory(d,rows)
        write(args.out,result)
        print({k:v for k,v in result.items() if k!="candidates"})
    return 0

if __name__=="__main__":
    raise SystemExit(main())
