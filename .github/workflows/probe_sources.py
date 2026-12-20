#!/usr/bin/env python3
"""Check every roster source and report HOW (and whether) its events can be read.
Python 3.11+, standard library only. Read-only: it never edits assets/events.json or directory.json.

  python tools/probe_sources.py --allow-scan                  # all sources
  python tools/probe_sources.py --allow-scan --source thenewbev.com --source itk.la
  python tools/probe_sources.py --allow-scan --write-methods  # also save the working feeds

For each source it uses only public pages, obeys robots.txt, identifies itself, waits between requests to
the same host (default 1.5 s) and does not retry blocked or rate-limited requests.
Writes tools/source-probe-report.json and tools/source-probe-report.md. With --write-methods it also writes
tools/source-methods.json, which refresh_feed.py then uses to read those feeds directly.
"""
import argparse, json, sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import event_sources as es

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
LABEL = {
    "ok": "Readable now",
    "needs-city": "Feed found, events need a city set",
    "no-events": "Feed found, no events in the next 30 days",
    "rss-only": "Only an RSS feed (titles, no reliable dates)",
    "js-rendered": "Page builds its calendar with JavaScript (no feed found)",
    "none": "No structured data or feed found",
    "blocked": "robots.txt blocks automated reading — skipped",
    "error": "Could not be fetched",
}


def classify(a, events):
    d = a.get("detail", "")
    if a.get("status") == "inaccessible":
        return "blocked" if "robots" in d.lower() else "error"
    if events:
        return "ok"
    if a.get("raw"):
        return "needs-city"
    if "0 usable events" in d or "JSON-LD:" in d or "none usable" in d:
        return "no-events"
    if a.get("rss"):
        return "rss-only"
    if a.get("js_shell") or (a.get("html_len", 99999) < 6000):
        return "js-rendered"
    return "none"


def probe(src, fetcher, cats, start, end, aggregators):
    events, audit = es.extract(fetcher, src, cats, start, end)
    cls = classify(audit, events)
    return {"id": src["id"], "name": src.get("name", ""), "group": src.get("group", ""), "url": src["url"],
            "result": cls, "label": LABEL[cls], "method": audit.get("method") or "none",
            "feedUrl": audit.get("url", "") if cls in ("ok", "needs-city") else "",
            "usableEvents": len(events), "rawEvents": audit.get("raw", len(events)),
            "sample": [e["title"] for e in events[:3]], "rss": audit.get("rss", []),
            "aggregator": src.get("group") in aggregators, "detail": audit.get("detail", "")}


def markdown(rows, start, end):
    c = Counter(r["result"] for r in rows)
    out = [f"# Source probe — {datetime.now().strftime('%Y-%m-%d %H:%M')}", "",
           f"Window checked: {start} to {end}. {len(rows)} sources.", "", "## Summary", ""]
    for k in LABEL:
        if c.get(k):
            out.append(f"- **{LABEL[k]}:** {c[k]}")
    usable = sum(r["usableEvents"] for r in rows)
    out += ["", f"Events readable in the window across all sources: **{usable}**", ""]
    for k in ("ok", "needs-city", "no-events", "rss-only", "js-rendered", "none", "blocked", "error"):
        sel = [r for r in rows if r["result"] == k]
        if not sel:
            continue
        out += [f"## {LABEL[k]} ({len(sel)})", ""]
        for r in sel:
            line = f"- **{r['name'] or r['id']}** ({r['group']}) — {r['url']}"
            if k in ("ok", "needs-city"):
                line += f" — via `{r['method']}`: {r['usableEvents']} usable / {r['rawEvents']} found"
                if r["feedUrl"] and r["feedUrl"] != r["url"]:
                    line += f" — feed: {r['feedUrl']}"
            if r["sample"]:
                line += " — e.g. " + "; ".join(r["sample"])
            if k not in ("ok",):
                line += f" — _{r['detail'][:160]}_"
            out.append(line)
        out.append("")
    out += ["## What to do next", "",
            "- **Readable now:** run `python tools/probe_sources.py --allow-scan --write-methods`, then refresh the feed.",
            "- **Feed found, events need a city set:** add `\"city\": \"Los Angeles\"` (the venue's city) to that source in tools/source-methods.json.",
            "- **JavaScript-rendered / none / RSS only:** look for the venue's ticketing page (many use Eventbrite, Tixr, Dice, Etix, "
            "Ticketmaster, Resident Advisor or Luma) and add that URL as a source instead; or ask the venue for an .ics link.",
            "- **Blocked:** respect it. Ask the site owner for permission, or use another source for the same events.", ""]
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--allow-scan", action="store_true", help="Confirm you have reviewed source terms and want to fetch public pages")
    ap.add_argument("--source", action="append", help="Only probe these source IDs")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--delay", type=float, default=1.5, help="Seconds between requests to the same host")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--write-methods", action="store_true")
    ap.add_argument("--directory", type=Path, default=ROOT / "assets" / "directory.json")
    ap.add_argument("--out", type=Path, default=TOOLS / "source-probe-report")
    a = ap.parse_args()
    if not a.allow_scan:
        ap.error("Review source terms first; then run with --allow-scan.")
    data = json.loads(a.directory.read_text(encoding="utf-8"))
    srcs = [s for s in data["sources"] if not a.source or s["id"] in a.source]
    if not srcs:
        ap.error("No matching source IDs")
    today = datetime.now(es.TZ).date()
    start, end = today, today + timedelta(days=a.days)
    fetcher = es.Fetcher(delay=a.delay)
    aggregators = {"Aggregators & tickets"}
    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        rows = list(pool.map(lambda s: probe(s, fetcher, data["categories"], start, end, aggregators), srcs))
    for r in rows:
        print(f"{r['result']:<12} {r['id']:<40} {r['method']:<12} {r['usableEvents']:>4} usable", flush=True)
    a.out.with_suffix(".json").write_text(json.dumps({"checked": datetime.now(es.TZ).isoformat(timespec="minutes"),
                                                       "window": [start.isoformat(), end.isoformat()], "sources": rows},
                                                      ensure_ascii=False, indent=2), encoding="utf-8")
    a.out.with_suffix(".md").write_text(markdown(rows, start, end), encoding="utf-8")
    if a.write_methods:
        path = TOOLS / "source-methods.json"
        methods = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        for r in rows:
            if r["result"] in ("ok", "needs-city") and r["method"] != "none" and r["method"] != "jsonld":
                old = methods.get(r["id"], {})
                methods[r["id"]] = {"method": r["method"], "url": r["feedUrl"], "city": old.get("city", "")}
        path.write_text(json.dumps(methods, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Saved {len(methods)} feed methods to {path}")
    print(f"Report: {a.out.with_suffix('.md')}")


if __name__ == "__main__":
    main()
