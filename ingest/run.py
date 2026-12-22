#!/usr/bin/env python3
"""GET OUT, LA! feed builder. Python 3.11+, stdlib only.

  python ingest/run.py --allow-scan                 # rolling window: today .. today+30
  python ingest/run.py --allow-scan --only thenewbev.com --days 14
Writes public/events.json (the feed the site loads via publicFeedUrl) and
public/ingest-report.json. Layer priority when the same performance appears twice:
live adapters > manual research files (ingest/manual) > previously published snapshot.
"""
import argparse, json, sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from adapters import ADAPTERS, EL
import bar_nights
import nightlife
import foraging
import performing_arts
import theatre_sources
from discovery import discover
from sources import DISCOVERY
from health import retain, health
import feeds
from lib import TZ, Blocked, Ctx, Http, Result, event_key, validate_event, reclassify, MARKET_CAT
from sources import SKIP, SPECIFIC

ROOT = Path(__file__).resolve().parents[1]
STATUSES = {"checked", "partial", "inaccessible", "not-checked"}


DJ_IDS = {"19hz.info", "edmtrain.com", "insomniac.com", "ra.co"}
DJ_NAMES = {"19hz", "edm train", "edmtrain", "insomniac", "resident advisor"}

def force_dj(e):
    return (e.get("ingestSource") in DJ_IDS or str(e.get("id", "")).split(":", 1)[0] in DJ_IDS
            or str(e.get("source", "")).strip().lower() in DJ_NAMES or e.get("djSourceOverride") is True)

def run_source(src, ctx):
    sid = src["id"]
    cfg = dict(feeds.CONFIG.get(sid) or SPECIFIC.get(sid, {"adapter": "jsonld", "url": src["url"]}))
    cfg.setdefault("url", src["url"])
    try:
        if src.get("performingArts"):
            return performing_arts.run(src, cfg, ctx)
        if sid in foraging.BY_ID:
            return foraging.run(src, ctx)
        if sid in bar_nights.CFG:
            return bar_nights.run(src, ctx)
        adapter = cfg.pop("adapter")
        if adapter in feeds.ADAPTERS:
            return feeds.ADAPTERS[adapter](src, cfg, ctx)
        if sid == "19hz.info":
            return nightlife.run(src, cfg, ctx)
        if adapter == "jsonld" and sid in DISCOVERY:
            return discover(src, cfg, ctx)
        return ADAPTERS[adapter](src, cfg, ctx)
    except Blocked as e:
        return Result([], "inaccessible", f"Skipped: {e}.")
    except Exception as e:  # recorded honestly; never retried aggressively
        return Result([], "inaccessible", f"Attempt failed: {type(e).__name__}: {str(e)[:160]}")


def load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def main(argv=None, http=None, now=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--days", type=int, default=30, help="window length starting today (LA time)")
    ap.add_argument("--start", type=date.fromisoformat)
    ap.add_argument("--only", action="append", help="limit to source ID(s); other sources keep carried audit")
    ap.add_argument("--out", type=Path, default=ROOT / "public")
    ap.add_argument("--previous", type=Path)
    ap.add_argument("--previous-report", type=Path)
    ap.add_argument("--base", type=Path, default=ROOT / "assets" / "events.json")
    ap.add_argument("--manual", type=Path, default=Path(__file__).parent / "manual")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--allow-scan", action="store_true",
                    help="confirm you reviewed each source's terms and robots permissions")
    a = ap.parse_args(argv)
    if not a.allow_scan:
        ap.error("Review source terms first, then pass --allow-scan.")
    stamp = now or datetime.now(TZ)
    today = stamp.date()
    start = a.start or today
    end = start + timedelta(days=a.days - 1)
    d = load(ROOT / "assets" / "directory.json")
    cats, sources, mandatory = d["categories"], d["sources"], d["mandatory"]
    sources = list({s["id"]: s for s in [*sources, *bar_nights.SOURCES, *foraging.SOURCES]}.values())
    ctx = Ctx(http or Http(), start, end, today, cats)

    # ---- audit baseline: carried -> manual -> this run (later layers override) ----
    audit = {s["id"]: {"id": s["id"], "status": "not-checked", "detail": "No automated or manual check recorded."}
             for s in sources}
    venue_audit = {m["name"]: {"name": m["name"], "status": "not-checked",
                               "detail": "No venue-level check recorded."} for m in mandatory}
    layers = []  # (label, events)
    base = load(a.base)
    manual_files = sorted(a.manual.glob("*.json")) if a.manual.exists() else []
    for label, doc in [("base", base)] + [(f.name, load(f)) for f in manual_files]:
        for x in doc.get("audit", []):
            if x.get("id") in audit and x.get("status") in STATUSES:
                audit[x["id"]] = {"id": x["id"], "status": x["status"], "detail": str(x.get("detail", ""))}
        for x in doc.get("venueAudit", []):
            if x.get("name") in venue_audit and x.get("status") in STATUSES:
                venue_audit[x["name"]] = {"name": x["name"], "status": x["status"], "detail": str(x.get("detail", ""))}
        layers.append((label, doc.get("events", [])))
    manual_layers = layers[1:][::-1]  # later manual files win
    base_layer = layers[0]

    # ---- live adapters ----
    targets = [s for s in sources if (not a.only or s["id"] in a.only) and s["id"] not in SKIP]
    live, report, cancellations = [], [], []
    theatre_candidates = []
    stamp_s = stamp.strftime("%Y-%m-%d %H:%M %Z")
    prior_report = load(a.previous_report) if a.previous_report else {}
    prior_sources = {r["id"]:r for r in prior_report.get("sources",[]) if "id" in r}
    theatre_candidates.extend(prior_report.get("theaterVenueCandidates",[]))
    def fetch_source(src):
        sid=src["id"]
        if not a.only and a.previous and a.previous.exists() and not theatre_sources.due(sid, prior_sources.get(sid), stamp):
            return Result([], "not-checked", "Theater source not due yet; previously verified events may be retained.")
        return run_source(src, ctx)
    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        for src, res in zip(targets, pool.map(fetch_source, targets)):
            for e in res.events:
                e.update(ingestSource=src["id"], lastVerified=stamp.isoformat(), retained=False)
            live.extend(res.events)
            theatre_candidates.extend(getattr(res, "venue_candidates", []))
            cancellations.extend(getattr(res, "cancellations", []))
            audit[src["id"]] = {"id": src["id"], "status": res.status if res.status in STATUSES else "partial",
                                "detail": f"{stamp_s} · window {start}..{end} · {res.detail}"}
            report.append({"id": src["id"], "status": res.status, "events": len(res.events), "detail": res.detail})
            if src["id"] in theatre_sources.SOURCES:
                due_skip = res.detail.startswith("Theater source not due yet")
                report[-1]["theaterLastAttempt"] = (prior_sources.get(src["id"],{}).get("theaterLastAttempt") if due_skip else stamp.isoformat())
            print(f"{src['id']:<34}{res.status:<13}{len(res.events):>4}", flush=True)
    for m in mandatory:  # a source-level run is never promoted to a venue-level "checked"
        s = audit.get(m["id"], {})
        if m["id"] in {t["id"] for t in targets}:
            venue_audit[m["name"]] = {"name": m["name"], "status": "inaccessible" if s["status"] == "inaccessible" else "partial",
                                      "detail": "Source-level run only; venue calendar not separately verified. " + s["detail"]}

    # ---- merge by priority, validate, window-filter ----
    out, seen, dropped = [], {}, []
    bar_seen = set()
    cancelled_keys = {bar_nights.bar_key(e) for e in cancellations} - {""}
    live.sort(key=bar_nights.precedence, reverse=True)
    lo, hi = start.isoformat(), end.isoformat()
    previous = load(a.previous) if a.previous else {}
    retained = retain(previous, live, report, sources, stamp, lo, hi)
    for label, evs in [("live", live)] + manual_layers + [("retained", retained), base_layer]:
        for e in evs:
            if not (lo <= str(e.get("date", "")) <= hi):
                continue
            if force_dj(e):
                e = dict(e, category=EL, djSourceOverride=True)
            err = validate_event(e, cats)
            if err:
                dropped.append({"layer": label, "title": str(e.get("title"))[:80], "reason": err})
                continue
            k = event_key(e)
            bk = bar_nights.bar_key(e)
            if bk and (bk in cancelled_keys or bk in bar_seen):
                continue
            if k not in seen:
                seen[k] = e
                if bk: bar_seen.add(bk)
                out.append(e)
            else:
                theatre_sources.merge_event(seen[k], e)
                if force_dj(e):
                    seen[k].update(category=EL, djSourceOverride=True)
    # Retained, manual and base events skip make_event: sort them with the same rules (existing categories only).
    for e in out:
        if e.get("category") in cats:
            new_cat = reclassify(e["category"], e.get("title", ""), e.get("description", ""))
            if new_cat in cats: e["category"] = new_cat
    out.sort(key=lambda e: (e["date"], e["time"], e["title"]))
    counts = {s: sum(1 for x in audit.values() if x["status"] == s) for s in sorted(STATUSES)}
    # How much still sits in the catch-all, and from which sources: the quickest way to spot a source needing a better rule.
    category_counts = {}
    for e in out: category_counts[e["category"]] = category_counts.get(e["category"], 0) + 1
    market_sources = {}
    for e in out:
        if e["category"] == MARKET_CAT: market_sources[e.get("source", "?")] = market_sources.get(e.get("source", "?"), 0) + 1
    market_top = dict(sorted(market_sources.items(), key=lambda kv: -kv[1])[:15])
    feed = {
        "updated": today.isoformat(), "coverageStart": lo, "coverageEnd": hi,
        "scope": (f"Automated ingest {stamp_s}: {len(targets)} sources attempted this run. Status counts — "
                  + ", ".join(f"{k} {v}" for k, v in counts.items())
                  + ". Not exhaustive: sources marked partial or not-checked may have events missing here. "
                    "Event Synoptic and astronomy events load live in the browser."),
        "events": out, "barCancellations": [{k: e.get(k) for k in ("title", "venue", "date", "time", "barKind")} for e in cancellations], "audit": list(audit.values()), "venueAudit": list(venue_audit.values()),
    }
    health(report, load(a.previous_report) if a.previous_report else {}, out)
    for r in report:
        print(f"{r['id']}: {r['detail']} | published={r['publishedEvents']} retained={r['retainedEvents']} {r['warning']}", flush=True)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "events.json").write_text(json.dumps(feed, ensure_ascii=False, indent=1), encoding="utf-8")
    (a.out / "ingest-report.json").write_text(json.dumps(
        {"run": stamp.isoformat(timespec="minutes"), "window": [lo, hi], "sources": report,
         "dropped": dropped, "counts": counts, "events": len(out),
         "categories": category_counts, "marketsBySource": market_top,
         "theaterVenueCandidates": theatre_sources.review_candidates(theatre_candidates, sources)}, indent=1), encoding="utf-8")
    print(f"Categories: {category_counts}")
    print(f"Still in the catch-all ({MARKET_CAT}): {sum(market_sources.values())}; top sources: {market_top}")
    print(f"Wrote {len(out)} events ({len(dropped)} invalid dropped). Status counts: {counts}")
    return 0 if out else 2


if __name__ == "__main__":
    sys.exit(main())
