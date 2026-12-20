#!/usr/bin/env python3
"""Listing health audit for GET OUT LA (Python standard library only).

What it does
  1. Scores every listing for missing website / address / hours / price.
  2. Checks each listing's own website still loads (robots.txt honoured, one request per host
     every few seconds, no retries on 401/403/429, never touches queue / waiting-room pages)
     and flags permanent-closure wording for a human to review.
  3. Reads ONLY the structured data a site publishes about itself (schema.org JSON-LD) and
     proposes values for BLANK fields. Nothing is overwritten and nothing is guessed.
  4. Flags anything not verified for STALE_DAYS days.

The audit itself never edits the site's data files. The optional --apply step fills blanks only,
from the proposals file, and is run on purpose (not by the scheduled job).

Usage
  python tools/listing_audit.py --assets assets --out audit-out --state audit-state.json
  python tools/listing_audit.py --assets assets --apply audit-out/enrichment.json
"""
import argparse, json, re, sys, time, urllib.error, urllib.parse, urllib.request, urllib.robotparser
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

STALE_DAYS = 90
PER_HOST_DELAY = 3.0      # seconds between requests to one host
GLOBAL_DELAY = 0.5
MAX_BYTES = 600_000
TIMEOUT = 15
DEFAULT_BATCH = 250       # listings checked per run, oldest-checked first
UA = "GetOutLA-listing-audit/1.0 (+https://getoutla.com; {contact})"

CLOSURE = re.compile(
    r"\b(permanently closed|closed permanently|has permanently closed|"
    r"has closed (?:its|their) doors|we (?:have|'ve) (?:permanently )?closed|"
    r"no longer (?:open|operating)|out of business)\b", re.I)
WAITING_ROOM = re.compile(r"(waiting room|you are in line|queue-it|verify you are human|captcha|access denied)", re.I)
PLACE_TYPES = {"place", "localbusiness", "museum", "touristattraction", "park", "restaurant", "barorpub",
               "cafeorcoffeeshop", "store", "landmarksorhistoricalbuildings", "artgallery", "zoo",
               "aquarium", "movietheater", "performingartstheater", "amusementpark", "civicstructure",
               "stadiumorarena", "garden", "entertainmentbusiness", "foodestablishment", "touristdestination",
               "historicalbuilding"}
DAYS = {"monday": "Mon", "tuesday": "Tue", "wednesday": "Wed", "thursday": "Thu", "friday": "Fri",
        "saturday": "Sat", "sunday": "Sun"}


# ------------------------------------------------------------------ scoring
def has(v):
    return bool(str(v).strip()) if v not in (None, "", [], {}) else False


def attraction_fields(p):
    """Return {field: bool} for the fields that apply to this listing."""
    mi = p.get("museumInfo") or {}
    out = {"website": has(p.get("url")), "address": has(p.get("address")), "description": has(p.get("description"))}
    hours_expected = bool(mi) or p.get("group") in (
        "Restaurants, cafés & food", "Bars & nightlife", "Shopping, classes & creative experiences",
        "Live music, comedy, theater & cinema", "Museums, art & unusual attractions")
    if hours_expected:
        out["hours"] = has(p.get("hours")) or has(mi.get("hours"))
    return out


WEIGHTS = {"website": 30, "address": 30, "hours": 25, "description": 15, "price": 25}


def score(fields):
    total = sum(WEIGHTS[k] for k in fields)
    got = sum(WEIGHTS[k] for k, v in fields.items() if v)
    return round(100 * got / total) if total else 100


def event_fields(e):
    return {"website": has(e.get("url")), "address": has(e.get("address")),
            "price": e.get("price") is not None or bool(re.search(r"free", str(e.get("priceLabel", "")), re.I)),
            "description": has(e.get("description"))}


def parse_day(s):
    try:
        return datetime.strptime(str(s)[:10], "%Y-%m-%d").date()
    except Exception:
        return None


# ------------------------------------------------------------------ http
class Http:
    """Polite fetcher. Returns dict(status, url, text, note). Never retries a refusal."""

    def __init__(self, contact="set INGEST_CONTACT", sleep=time.sleep, clock=time.monotonic,
                 per_host=PER_HOST_DELAY, global_delay=GLOBAL_DELAY, opener=None):
        self.ua = UA.format(contact=contact)
        self.sleep, self.clock, self.per_host, self.global_delay = sleep, clock, per_host, global_delay
        self.last_host, self.last_any, self.robots = {}, 0.0, {}
        self.opener = opener or urllib.request.build_opener()

    def _wait(self, host):
        now = self.clock()
        need = max(self.last_host.get(host, -1e9) + self.per_host - now, self.last_any + self.global_delay - now, 0)
        if need > 0:
            self.sleep(need)
        t = self.clock()
        self.last_host[host] = self.last_any = t

    def _raw(self, url):
        req = urllib.request.Request(url, headers={"User-Agent": self.ua, "Accept": "text/html,application/xhtml+xml,*/*;q=0.5"})
        with self.opener.open(req, timeout=TIMEOUT) as r:
            raw = r.read(MAX_BYTES)
            return r.status, r.geturl(), raw.decode(r.headers.get_content_charset() or "utf-8", "replace")

    def allowed(self, url):
        u = urllib.parse.urlparse(url)
        base = f"{u.scheme}://{u.netloc}"
        if base not in self.robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                self._wait(u.netloc)
                status, _, text = self._raw(base + "/robots.txt")
                rp.parse(text.splitlines())
            except urllib.error.HTTPError as e:
                # 404 etc.: no rules. 401/403 on robots.txt: treat as disallowed (do not argue with it).
                if e.code in (401, 403):
                    rp.parse(["User-agent: *", "Disallow: /"])
                else:
                    rp.parse([])
            except Exception:
                rp.parse([])
            self.robots[base] = rp
        return self.robots[base].can_fetch(self.ua, url)

    def get(self, url):
        u = urllib.parse.urlparse(url)
        if u.scheme not in ("http", "https") or not u.netloc:
            return {"status": None, "url": url, "text": "", "note": "invalid-url"}
        if not self.allowed(url):
            return {"status": None, "url": url, "text": "", "note": "robots-disallowed"}
        self._wait(u.netloc)
        try:
            status, final, text = self._raw(url)
        except urllib.error.HTTPError as e:
            note = "blocked" if e.code in (401, 403, 429) else ("gone" if e.code in (404, 410) else "http-error")
            return {"status": e.code, "url": url, "text": "", "note": note}
        except Exception as e:
            return {"status": None, "url": url, "text": "", "note": "unreachable:" + type(e).__name__}
        note = "ok"
        if WAITING_ROOM.search(text[:5000]) and len(text) < 20000:
            note = "blocked"   # queue / challenge page: reported, never bypassed
        return {"status": status, "url": final, "text": text, "note": note}


# ------------------------------------------------------------------ JSON-LD extraction
LD = re.compile(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.I | re.S)


def jsonld_items(html):
    out = []

    def walk(x):
        if isinstance(x, list):
            for i in x:
                walk(i)
        elif isinstance(x, dict):
            out.append(x)
            if "@graph" in x:
                walk(x["@graph"])
    for m in LD.finditer(html or ""):
        try:
            walk(json.loads(m.group(1).strip()))
        except Exception:
            continue
    return out


def types_of(item):
    t = item.get("@type")
    t = t if isinstance(t, list) else [t]
    return {str(x).rsplit("/", 1)[-1].lower() for x in t if x}


def norm_name(s):
    s = re.sub(r"[^a-z0-9 ]", " ", str(s).lower().replace("&", " and "))
    return [w for w in s.split() if w not in ("the", "of", "and", "a", "at", "la", "los", "angeles")]


def names_match(a, b):
    A, B = set(norm_name(a)), set(norm_name(b))
    if not A or not B:
        return False
    return len(A & B) / min(len(A), len(B)) >= 0.7


def fmt_address(addr):
    if isinstance(addr, str):
        return None          # free-text addresses are not reliable enough to file
    if not isinstance(addr, dict):
        return None
    street, city = (addr.get("streetAddress") or "").strip(), (addr.get("addressLocality") or "").strip()
    region = (addr.get("addressRegion") or "").strip()
    if not street or not city or region.upper() not in ("CA", "CALIFORNIA"):
        return None
    zip_ = (addr.get("postalCode") or "").strip()
    return f"{street}, {city}, CA" + (f" {zip_}" if zip_ else "")


def fmt_time(t):
    m = re.match(r"^(\d{1,2}):(\d{2})", str(t or ""))
    if not m:
        return None
    h, mi = int(m.group(1)), m.group(2)
    return f"{(h % 12) or 12}:{mi} {'AM' if h < 12 else 'PM'}"


def fmt_hours(item):
    spec = item.get("openingHoursSpecification")
    parts = []
    for s in (spec if isinstance(spec, list) else [spec] if spec else []):
        if not isinstance(s, dict):
            continue
        days = s.get("dayOfWeek")
        days = days if isinstance(days, list) else [days]
        names = [DAYS.get(str(d).rsplit("/", 1)[-1].lower()) for d in days if d]
        o, c = fmt_time(s.get("opens")), fmt_time(s.get("closes"))
        if names and all(names) and o and c:
            parts.append(f"{'/'.join(names)} {o}–{c}")
    if parts:
        return "; ".join(parts)
    oh = item.get("openingHours")
    oh = oh if isinstance(oh, list) else [oh] if oh else []
    oh = [str(x).strip() for x in oh if re.match(r"^[A-Za-z]{2}", str(x).strip())]
    return "; ".join(oh) if oh else None


def extract_from_html(html, listing_name):
    """Best matching schema.org place on the page for this listing, or None."""
    best = None
    for item in jsonld_items(html):
        if not (types_of(item) & PLACE_TYPES):
            continue
        if not names_match(item.get("name", ""), listing_name):
            continue
        found = {"address": fmt_address(item.get("address")), "hours": fmt_hours(item),
                 "phone": (str(item.get("telephone")).strip() or None) if item.get("telephone") else None}
        if any(found.values()) and (best is None or sum(bool(v) for v in found.values()) > sum(bool(v) for v in best.values())):
            best = found
    return best


# ------------------------------------------------------------------ audit
def load_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def collect(assets):
    a = Path(assets)
    d = load_json(a / "directory.json", {"attractions": []})
    listings = []
    for p in d.get("attractions", []):
        listings.append({"kind": "attraction", "id": p["id"], "name": p.get("name", ""), "url": p.get("url") or "",
                         "fields": attraction_fields(p), "raw": p})
    for kind, f, key in (("food", "cheap-eats.json", "deals"), ("happy-hour", "happy-hours.json", "venues")):
        for v in load_json(a / f, {}).get(key, []):
            url = v.get("sourceUrl") or v.get("url") or ""
            listings.append({"kind": kind, "id": v.get("id", ""), "name": v.get("venue") or v.get("name", ""), "url": url,
                             "fields": {"website": has(url), "address": has(v.get("address"))}, "raw": v})
    return listings


def audit(assets, http, today=None, state=None, batch=DEFAULT_BATCH):
    today = today or date.today()
    state = state if isinstance(state, dict) else {}
    listings = collect(assets)
    report = {"generated": today.isoformat(), "total_listings": len(listings), "checked": [], "link_problems": [],
              "robots": [], "blocked": [], "closure_flags": [], "proposals": [], "stale": [], "low_scores": [],
              "missing": {}, "events": {}}
    for l in listings:
        for f, ok in l["fields"].items():
            if not ok:
                report["missing"].setdefault(f, []).append({"id": l["id"], "name": l["name"], "kind": l["kind"]})
        s = score(l["fields"])
        l["score"] = s
        if s < 70:
            report["low_scores"].append({"id": l["id"], "name": l["name"], "kind": l["kind"], "score": s})
    # Rotate: never-checked first, then oldest. Only listings with a website can be link-checked.
    cand = [l for l in listings if l["url"]]
    cand.sort(key=lambda l: (state.get(l["id"]) or {}).get("checked", ""))
    for l in cand[:batch]:
        res = http.get(l["url"])
        entry = state.setdefault(l["id"], {})
        entry["checked"] = today.isoformat()
        entry["note"] = res["note"]
        report["checked"].append(l["id"])
        info = {"id": l["id"], "name": l["name"], "url": l["url"], "status": res["status"], "note": res["note"]}
        if res["note"] == "ok":
            entry["verified"] = today.isoformat()
            if CLOSURE.search(re.sub(r"<[^>]+>", " ", res["text"])[:200000]):
                report["closure_flags"].append(info)
            if l["kind"] == "attraction":
                found = extract_from_html(res["text"], l["name"])
                if found:
                    raw, mi = l["raw"], l["raw"].get("museumInfo") or {}
                    prop = {}
                    if found["address"] and not has(raw.get("address")):
                        prop["address"] = found["address"]
                    if found["hours"] and not (has(raw.get("hours")) or has(mi.get("hours"))):
                        prop["hours"] = found["hours"]
                    if found["phone"] and not has(raw.get("phone")):
                        prop["phone"] = found["phone"]
                    if prop:
                        report["proposals"].append({"id": l["id"], "name": l["name"], "from": res["url"], "fill": prop})
        elif res["note"] == "robots-disallowed":
            report["robots"].append(info)
        elif res["note"] == "blocked":
            report["blocked"].append(info)
        else:
            report["link_problems"].append(info)
    # Staleness is judged after this run's checks, so a listing that just loaded fine is not stale.
    for l in listings:
        last = parse_day((state.get(l["id"]) or {}).get("verified"))
        if last is None or (today - last).days > STALE_DAYS:
            report["stale"].append({"id": l["id"], "name": l["name"], "last_verified": last.isoformat() if last else None})
    # Seed events: only upcoming ones matter.
    ev = load_json(Path(assets) / "events.json", {}).get("events", [])
    up = [e for e in ev if (parse_day(e.get("date")) or today) >= today]
    miss = {"price": [], "address": [], "website": []}
    for e in up:
        for f, ok in event_fields(e).items():
            if not ok and f in miss:
                miss[f].append({"id": e.get("id"), "title": e.get("title"), "date": e.get("date")})
    old = [{"id": e.get("id"), "title": e.get("title"), "last_verified": e.get("lastVerified")} for e in up
           if (parse_day(e.get("lastVerified")) is None or (today - parse_day(e.get("lastVerified"))).days > STALE_DAYS)]
    report["events"] = {"upcoming": len(up), "missing": miss, "stale": old}
    return report, state


def apply_proposals(assets, proposals):
    """Fill BLANK fields only. Returns number of fields filled. Keeps launch-data.js mirrored."""
    a = Path(assets)
    path = a / "directory.json"
    d = json.loads(path.read_text(encoding="utf-8"))
    by = {p["id"]: p for p in d["attractions"]}
    n = 0
    for prop in proposals:
        p = by.get(prop["id"])
        if not p:
            continue
        for k, v in prop["fill"].items():
            mi = p.get("museumInfo")
            if k == "hours":
                if has(p.get("hours")) or (mi and has(mi.get("hours"))):
                    continue
                if mi is not None:
                    mi["hours"] = v
                else:
                    p["hours"] = v
                n += 1
            elif not has(p.get(k)):
                p[k] = v
                n += 1
    if n:
        path.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
        mirror = a / "launch-data.js"
        if mirror.exists():
            s = mirror.read_text(encoding="utf-8")
            pre = "window.LA_DIRECTORY="
            if s.startswith(pre):
                _, end = json.JSONDecoder().raw_decode(s[len(pre):])
                mirror.write_text(pre + json.dumps(d, ensure_ascii=False, separators=(",", ":")) + s[len(pre) + end:], encoding="utf-8")
    return n


def markdown(r):
    m = r["missing"]
    cnt = lambda k: len(m.get(k, []))
    L = [f"# Listing health report — {r['generated']}", "",
         f"- Listings audited: **{r['total_listings']}** · website-checked this run: **{len(r['checked'])}**",
         f"- Missing website: {cnt('website')} · address: {cnt('address')} · hours: {cnt('hours')} · description: {cnt('description')}",
         f"- Not verified in {STALE_DAYS}+ days (or never): **{len(r['stale'])}**",
         f"- Dead / unreachable links: **{len(r['link_problems'])}** · possible closure wording: **{len(r['closure_flags'])}**",
         f"- Skipped (robots.txt): {len(r['robots'])} · blocked / challenge pages (not bypassed): {len(r['blocked'])}",
         f"- Safe blank-fill proposals: **{len(r['proposals'])}** (see enrichment.json)", ""]

    def sect(title, rows, fmt, n=40):
        if rows:
            L.append(f"## {title} ({len(rows)})")
            L.extend("- " + fmt(x) for x in rows[:n])
            if len(rows) > n:
                L.append(f"- …and {len(rows) - n} more in report.json")
            L.append("")
    sect("Possible permanent closures — review by hand", r["closure_flags"], lambda x: f"{x['name']} — {x['url']}")
    sect("Dead or unreachable links", r["link_problems"], lambda x: f"{x['name']} — {x['url']} ({x['note']} {x['status'] or ''})")
    sect("Lowest completeness scores", sorted(r["low_scores"], key=lambda x: x["score"]), lambda x: f"{x['name']} ({x['kind']}) — {x['score']}/100")
    sect("Proposed fills (blanks only)", r["proposals"], lambda x: f"{x['name']}: " + ", ".join(f"{k}={v}" for k, v in x["fill"].items()))
    e = r["events"]
    if e:
        L.append(f"## Seed events ({e['upcoming']} upcoming)")
        L.append(f"- Missing price: {len(e['missing']['price'])} · address: {len(e['missing']['address'])} · website: {len(e['missing']['website'])} · not re-verified in {STALE_DAYS}+ days: {len(e['stale'])}")
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--assets", default="assets")
    ap.add_argument("--out", default="audit-out")
    ap.add_argument("--state", default="audit-state.json")
    ap.add_argument("--contact", default="")
    ap.add_argument("--batch", type=int, default=DEFAULT_BATCH)
    ap.add_argument("--apply", help="enrichment.json to apply (fills blanks only)")
    a = ap.parse_args(argv)
    if a.apply:
        props = json.loads(Path(a.apply).read_text(encoding="utf-8"))
        props = props["proposals"] if isinstance(props, dict) else props
        print(f"filled {apply_proposals(a.assets, props)} blank fields")
        return 0
    state = load_json(a.state, {})
    rep, state = audit(a.assets, Http(contact=a.contact or "set INGEST_CONTACT"), state=state, batch=a.batch)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")
    (out / "report.md").write_text(markdown(rep), encoding="utf-8")
    (out / "enrichment.json").write_text(json.dumps({"generated": rep["generated"], "proposals": rep["proposals"]}, indent=1, ensure_ascii=False), encoding="utf-8")
    Path(a.state).write_text(json.dumps(state, indent=1), encoding="utf-8")
    print(markdown(rep))
    return 0


if __name__ == "__main__":
    sys.exit(main())
