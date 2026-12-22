"""Source adapters. Each: run(src, cfg, ctx) -> Result.

Status rules (never inflated):
  checked      only when a site-specific adapter parsed the whole public listing and the
               listing reaches the end of the requested window
  partial      page read, but coverage is incomplete or unproven (this is the maximum for
               the generic structured-data adapter; zero events is NOT proof of no events)
  inaccessible robots.txt/HTTP denial/network failure (recorded, never bypassed)
"""
import json
import re
from collections import Counter
from datetime import date, datetime, timedelta
from html import unescape
from urllib.parse import urljoin, urlparse
from lib import (TZ, WORKSHOP, Result, make_event, parse_html, parse_time, infer_date, month_num)

CAT = ["Electronic music, DJs & underground", "Concerts & live music",
       "Independent cinema & screenings", "Comedy, improv & magic",
       "Theater, musicals & independent performance",
       "Art, galleries, workshops & makerspaces",
       "Markets, festivals, food & social events", "Sports, outdoors & recreation"]
EL, MUSIC, CINEMA, COMEDY, THEATER, ART, MARKET, SPORT = CAT
MONTH_WORDS = {"january", "february", "march", "april", "may", "june", "july", "august", "september",
               "october", "november", "december", "jan", "feb", "mar", "apr", "jun", "jul", "aug",
               "sep", "sept", "oct", "nov", "dec"}

AREAS = {"los angeles", "hollywood", "west hollywood", "santa monica", "pasadena", "glendale",
    "long beach", "culver city", "burbank", "beverly hills", "inglewood", "north hollywood",
    "westwood", "silver lake", "echo park", "koreatown", "downtown los angeles", "el segundo",
    "torrance", "hermosa beach", "redondo beach", "manhattan beach", "venice", "sherman oaks",
    "north hills", "northridge", "studio city", "van nuys", "malibu", "woodland hills", "downey",
    "lynwood", "santa ana", "costa mesa", "la mirada", "fullerton", "anaheim", "buena park",
    "santa clarita", "san pedro", "whittier", "alhambra", "san gabriel", "monterey park",
    "arcadia", "south pasadena", "altadena", "lakewood", "carson", "compton", "gardena",
    "huntington beach", "irvine", "agoura hills", "claremont", "pomona", "west covina",
    "santa fe springs", "la cañada flintridge", "la canada flintridge", "commerce", "bellflower", "cerritos", "universal city", "rowland heights",
    # LA County cities and neighborhoods added Dec 22 2026 (events there were being dropped as "outside LA area")
    "lomita", "highland park", "eagle rock", "atwater village", "los feliz", "boyle heights", "mid-city", "mid-wilshire", "fairfax", "leimert park", "south los angeles", "watts", "mar vista", "palms", "brentwood", "pacific palisades", "playa del rey", "playa vista", "marina del rey", "westchester", "sunland", "tujunga", "sylmar", "pacoima", "san fernando", "reseda", "tarzana", "encino", "canoga park", "chatsworth", "granada hills", "porter ranch", "west hills", "valley village", "toluca lake", "sun valley", "panorama city", "arleta", "mission hills", "winnetka", "calabasas", "topanga", "hawthorne", "lawndale", "wilmington", "harbor city", "signal hill", "monrovia", "sierra madre", "duarte", "azusa", "glendora", "la verne", "san dimas", "covina", "baldwin park", "el monte", "rosemead", "temple city", "san marino", "la crescenta", "montrose", "pico rivera", "norwalk", "paramount", "bell", "bell gardens", "huntington park", "south gate", "maywood", "vernon", "cudahy", "montebello", "lancaster", "palmdale", "diamond bar", "walnut", "la puente", "hacienda heights", "hawaiian gardens", "artesia"}


def clean(x):
    return unescape(re.sub(r"<[^>]*>", " ", str(x or ""))).strip()


def _in_window(d, ctx):
    return d is not None and ctx.start <= d <= ctx.end


def _finish(events, horizon, ctx, label, complete_ok=True):
    """Derive an honest status for a site-specific listing adapter."""
    if not events and horizon is None:
        return Result([], "partial", f"{label}: page loaded but expected listing structure not found "
                      "(layout may have changed). No events recorded; this is not evidence of none.")
    in_win = [e for e in events if ctx.start.isoformat() <= e["date"] <= ctx.end.isoformat()]
    if complete_ok and horizon is not None and horizon >= ctx.end:
        return Result(in_win, "checked", f"{label}: full public listing parsed through {horizon}; "
                      f"{len(in_win)} performances in window.")
    return Result(in_win, "partial", f"{label}: listing parsed only through {horizon}, before window end "
                  f"{ctx.end}; {len(in_win)} performances in window.")


# ---------------- generic: public JSON-LD ----------------
def _walk(o):
    if isinstance(o, dict):
        t = o.get("@type", [])
        t = [t] if isinstance(t, str) else t
        if any(str(x).split("/")[-1].endswith("Event") for x in t):
            yield o
        for v in o.values():
            if isinstance(v, (dict, list)):
                yield from _walk(v)
    elif isinstance(o, list):
        for x in o:
            yield from _walk(x)


def _ld_category(ev, src):
    t = str(ev.get("@type", "")).lower()
    g = src.get("group", "")
    if "danceevent" in t or "theaterevent" in t: return THEATER
    if "musicevent" in t: return EL if g == "Electronic & underground" else MUSIC
    if "comedyevent" in t: return COMEDY
    if "screeningevent" in t: return CINEMA
    if "sportsevent" in t: return SPORT
    if "exhibitionevent" in t or "visualartsevent" in t: return ART
    return {"Cinema": CINEMA, "Comedy": COMEDY, "Live music": MUSIC, "Electronic & underground": EL,
            "Art & galleries": ART, "Theater & dance": THEATER, "Classes & workshops": WORKSHOP}.get(g, MARKET)


_ADDR_TAIL = re.compile(r"(?:^|,)\s*([A-Za-z .'-]+?)\s*,\s*(CA|California)\b\.?(?:\s*\d{5}(?:-\d{4})?)?\s*(?:,\s*(?:USA|US|United States))?\s*$", re.I)


def _addr_parts(addr):
    """Return (street, city, region, postal) from a PostalAddress dict or a plain 'street, City, CA 90000' string.
    A string is only trusted when it ends in 'City, CA'; nothing is guessed."""
    if isinstance(addr, dict):
        return (clean(addr.get("streetAddress")), clean(addr.get("addressLocality")),
                clean(addr.get("addressRegion")), clean(addr.get("postalCode")))
    if isinstance(addr, str) and addr.strip():
        text = clean(addr)
        m = _ADDR_TAIL.search(text)
        if m:
            street = text[:m.start(1)].rstrip(" ,")
            zipm = re.search(r"\b(\d{5})(?:-\d{4})?\b", text[m.end(1):])
            return street, m.group(1).strip(), "CA", zipm.group(1) if zipm else ""
    return "", "", "", ""


def _ld_check(ev, src, base, ctx, defaults=None):
    """-> (event or None, reason). reason is a short stable key used for per-source tallies."""
    if any(x in str(ev.get("eventStatus", "")).lower() for x in ("cancel", "postpone", "reschedul")):
        return None, "cancelled or postponed"
    when = ev.get("startDate")
    if not isinstance(when, str):
        return None, "no startDate"
    try:
        d = datetime.fromisoformat(when.replace("Z", "+00:00"))
        d = d.replace(tzinfo=TZ) if d.tzinfo is None else d.astimezone(TZ)
    except ValueError:
        return None, "unreadable startDate"
    if not _in_window(d.date(), ctx):
        end = ev.get("endDate")
        try:
            e = datetime.fromisoformat(str(end).replace("Z", "+00:00")).date() if end else None
        except ValueError:
            e = None
        if e and d.date() < ctx.start <= e:
            return None, "run began before window (no per-show dates)"
        return None, "outside date window"
    loc = ev.get("location", {})
    loc = next((x for x in loc if isinstance(x, dict)), {}) if isinstance(loc, list) else loc
    if isinstance(loc, str):
        loc = {"name": loc}
    if not isinstance(loc, dict):
        loc = {}
    if "virtuallocation" in str(loc.get("@type", "")).lower():
        return None, "online event"
    street, city, region, postal = _addr_parts(loc.get("address"))
    defaults = defaults or {}
    if not city and defaults.get("area"):   # single-venue site that omits the locality: use the configured one
        city, region = defaults["area"], region or "CA"
    if not city:
        return None, "no city in location"
    if city.lower() not in AREAS or region.lower() not in ("ca", "california"):
        return None, "outside LA area or not California"
    title = clean(ev.get("name"))
    venue = clean(loc.get("name")) or street or defaults.get("venue", "")
    if not title:
        return None, "no title"
    if not venue:
        return None, "no venue name"
    address = ", ".join(x for x in [street, city, region, postal] if x)
    offers = ev.get("offers", [])
    offers = [offers] if isinstance(offers, dict) else offers
    prices, ticket = [], ""
    for o in offers if isinstance(offers, list) else []:
        if not isinstance(o, dict): continue
        ticket = ticket or (o.get("url") if isinstance(o.get("url"), str) else "")
        if str(o.get("priceCurrency", "")).upper() != "USD": continue
        try:
            n = float(o.get("lowPrice", o.get("price")))
            if 0 <= n < 100000: prices.append(n)
        except (TypeError, ValueError):
            pass
    price = min(prices) if prices else None
    if ev.get("isAccessibleForFree") is True: price = 0
    url = ev.get("url") or ticket
    url = urljoin(base, url) if isinstance(url, str) and url else base
    ok = urlparse(url).scheme in ("http", "https")
    return make_event(src, title, d.date(), d.strftime("%I:%M %p").lstrip("0") if "T" in when else "",
                      venue, city, address, _ld_category(ev, src), price, url=url if ok else base,
                      link_type="event" if ok and url != base else "calendar",
                      description=clean(ev.get("description"))[:400],
                      note="Public structured metadata; verify date, price and availability on the event page."), ""


def _ld_event(ev, src, base, ctx):
    return _ld_check(ev, src, base, ctx)[0]


MAX_RUN_DAYS = 62


def _ld_run(ev, src, base, ctx, defaults=None):
    """An art exhibition that began before the window and has a real end date: one listing per day it is on view
    inside the window. Needs a real startDate and endDate; nothing is guessed. Other long runs stay skipped.
    -> (list of events, reason). reason is '' when events were produced."""
    if _ld_category(ev, src) != ART:
        return [], "run began before window (no per-show dates)"
    try:
        end = datetime.fromisoformat(str(ev.get("endDate")).replace("Z", "+00:00")).date()
    except ValueError:
        return [], "run began before window (no per-show dates)"
    first, last = max(ctx.start, ctx.today), min(end, ctx.end)
    if last < first or (last - first).days >= MAX_RUN_DAYS:
        return [], "run began before window (no per-show dates)"
    out, day = [], first
    while day <= last:
        one = dict(ev, startDate=day.isoformat())     # date only: no clock time, and inside the window by construction
        e, why = _ld_check(one, src, base, ctx, defaults)
        if e is None:
            return [], why
        e["time"] = "On view through " + end.strftime("%b %-d")
        e["note"] = "Exhibition on view through " + end.isoformat() + ". Check the venue for opening hours and closed days."
        out.append(e)
        day += timedelta(days=1)
    return out, ""


def loc_sample(ev):
    """Short look at a record's raw location, shown once per source when records are skipped for lacking a city."""
    loc = ev.get("location")
    try:
        text = json.dumps(loc, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        text = str(loc)
    return text[:160]


def tally_text(rejected):
    """'3 outside date window, 2 no city in location' (most common first); '' when nothing was rejected."""
    return ", ".join(f"{n} {k}" for k, n in rejected.most_common(4))


def jsonld(src, cfg, ctx):
    html, final = ctx.http.get(cfg.get("url", src["url"]))
    s = parse_html(html)
    events, rejected, seen, sample = [], Counter(), 0, ""
    for doc in s.jsonld:
        for ev in _walk(doc):
            seen += 1
            e, why = _ld_check(ev, src, final, ctx, cfg)
            if not e and why.startswith("run began before window"):
                run, why = _ld_run(ev, src, final, ctx, cfg)
                if run:
                    events.extend(run); continue
            if e: events.append(e)
            else:
                rejected[why] += 1
                if why == "no city in location" and not sample: sample = loc_sample(ev)
    why_text = f" Not used: {tally_text(rejected)}." if rejected else ""
    if sample: why_text += f" Example location with no city: {sample}"
    detail = (f"Fetched {final}; {seen} event records in public JSON-LD, {len(events)} usable in-window LA-area events."
              f"{why_text} Interactive calendars, linked pages and pagination were not followed." if s.jsonld else
              f"Fetched {final}; no public structured event data found. A site-specific adapter or "
              "manual review is needed; this is not evidence of no events.")
    return Result(events, "partial", detail)


# ---------------- generic: iCalendar ----------------
def _unfold(text):
    return re.sub(r"\r?\n[ \t]", "", text).splitlines()


def ics(src, cfg, ctx):
    """Configured ICS feeds only (cfg['url'] must be an .ics URL). RRULE recurrences are NOT expanded."""
    text, final = ctx.http.get(cfg["url"], "text/calendar")
    events, rrules, cur = [], 0, None
    for line in _unfold(text):
        if line == "BEGIN:VEVENT": cur = {}
        elif line == "END:VEVENT" and cur is not None:
            if "RRULE" in cur: rrules += 1
            e = _ics_event(cur, src, cfg, ctx)
            if e: events.append(e)
            cur = None
        elif cur is not None and ":" in line:
            k, v = line.split(":", 1)
            cur[k.split(";")[0].upper()] = v
            if k.upper().startswith("DTSTART"): cur["_dtparams"] = k.upper()
    note = f" {rrules} recurring series not expanded." if rrules else ""
    return Result(events, "partial", f"ICS {final}: {len(events)} in-window events.{note}")


def _ics_event(p, src, cfg, ctx):
    raw = p.get("DTSTART", "")
    m = re.match(r"(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2})(\d{2})?(Z?))?$", raw)
    if not m or not p.get("SUMMARY"):
        return None
    y, mo, d = map(int, m.groups()[:3])
    if m.group(4):
        dt = datetime(y, mo, d, int(m.group(4)), int(m.group(5)))
        dt = dt.replace(tzinfo=__import__("datetime").timezone.utc).astimezone(TZ) if m.group(7) else dt.replace(tzinfo=TZ)
        day, tm = dt.date(), dt.strftime("%I:%M %p").lstrip("0")
    else:
        day, tm = date(y, mo, d), ""
    if not _in_window(day, ctx):
        return None
    t = lambda s: re.sub(r"\\([,;nN\\])", lambda x: "\n" if x.group(1) in "nN" else x.group(1), s)
    return make_event(src, t(p["SUMMARY"]), day, tm, cfg["venue"], cfg["area"], cfg.get("address", ""),
                      cfg["category"], url=p.get("URL") or cfg.get("calendar", src["url"]),
                      link_type="event" if p.get("URL") else "calendar",
                      description=t(p.get("DESCRIPTION", ""))[:400])


# ---------------- New Beverly Cinema ----------------
_NB = re.compile(r"^(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\w*,?\s+([A-Za-z]+)\s+(\d{1,2})\s+"
                 r"((?:\d{1,2}(?::\d{2})?\s*[ap]m\s*/?\s*)+)(.+?)\s*(More Info / Buy Tickets|Sold Out.*)?$", re.I)


def newbev(src, cfg, ctx):
    html, final = ctx.http.get(cfg["url"])
    events, horizon = [], None
    for t in parse_html(html).tokens:
        if t[0] != "a" or "/program/" not in t[1]:
            continue
        m = _NB.match(t[2])
        if not m or not month_num(m.group(1)):
            continue
        d = infer_date(month_num(m.group(1)), int(m.group(2)), ctx.today)
        if not d:
            continue
        horizon = max(horizon or d, d)
        times = re.findall(r"\d{1,2}(?::\d{2})?\s*[ap]m", m.group(3), re.I)
        sold = "sold out" in (m.group(5) or "").lower()
        note = "Double feature; further start time(s): " + ", ".join(parse_time(x) for x in times[1:]) if len(times) > 1 else ""
        events.append(make_event(src, m.group(4), d, parse_time(times[0]), cfg["venue"], cfg["area"],
                      cfg.get("address", ""), CINEMA, url=urljoin(final, t[1]),
                      description="Screening on the New Beverly Cinema monthly schedule.",
                      note=note, status="Sold out online (some tickets at door)" if sold else ""))
    return _finish(events, horizon, ctx, "New Beverly monthly schedule")


# ---------------- Vista Theatre ----------------
def vista(src, cfg, ctx):
    """Date/time grids appear before the film heading they belong to (h3)."""
    html, final = ctx.http.get(cfg["url"])
    events, horizon, month, day, group = [], None, None, None, []
    for t in parse_html(html).tokens:
        if t[0] == "t":
            if t[1].lower() in MONTH_WORDS: month = month_num(t[1])
            elif re.fullmatch(r"\d{1,2}(st|nd|rd|th)", t[1]): day = int(t[1][:-2])
        elif t[0] == "a" and "veezi.com/purchase/" in t[1] and parse_time(t[2]) and month and day:
            group.append((month, day, parse_time(t[2]), t[1]))
        elif t[0] == "h" and t[2] == 3:
            for mo, dy, tm, href in group:
                d = infer_date(mo, dy, ctx.today)
                if not d: continue
                horizon = max(horizon or d, d)
                events.append(make_event(src, t[1], d, tm, cfg["venue"], cfg["area"], cfg["address"], CINEMA,
                              url=href, description="Screening on the Vista Theatre schedule.",
                              note="Film matched to showtimes by page order; confirm on the ticket page."))
            group = []
    return _finish(events, horizon, ctx, "Vista Theatre now-playing grid")


# ---------------- Largo at the Coronet ----------------
_DATE = re.compile(r"^(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\w*\s+([A-Za-z]{3,9})\s+(\d{1,2})\b")
_FUNNY = re.compile(r"friends|improv|stand-?up|comedy|\bhour\b.*live|live!|how did this get made|"
                    r"bamford|silverman|oswalt|maron|gulman|apatow|holmes|garofalo|berlant", re.I)


def largo(src, cfg, ctx):
    html, final = ctx.http.get(cfg["url"])
    toks = parse_html(html).tokens
    starts = [i for i, t in enumerate(toks) if t[0] == "a" and "/event/" in t[1] and t[2]
              and t[2].lower() != "buy tickets" and not re.search(r" - [A-Z][a-z]{2} [A-Z][a-z]{2} \d{1,2}$", t[2])]
    seen, events, horizon = set(), [], None
    for n, i in enumerate(starts):
        href, title = toks[i][1], toks[i][2]
        if href in seen: continue
        seen.add(href)
        stop = starts[n + 1] if n + 1 < len(starts) else len(toks)
        d = show = None
        for t in toks[i + 1:stop]:
            if t[0] != "t": continue
            if d is None and (m := _DATE.match(t[1])) and month_num(m.group(1)):
                d = infer_date(month_num(m.group(1)), int(m.group(2)), ctx.today)
            if (m := re.search(r"Show:\s*(\d{1,2}(?::\d{2})?\s*[ap]m)", t[1], re.I)): show = parse_time(m.group(1))
        if not d: continue
        price = None
        for t in reversed(toks[max(0, i - 3):i]):
            if t[0] == "t" and (m := re.fullmatch(r"\$(\d+(?:\.\d\d)?)", t[1])): price = float(m.group(1)); break
        horizon = max(horizon or d, d)
        events.append(make_event(src, title, d, show, cfg["venue"], cfg["area"], cfg["address"],
                      COMEDY if _FUNNY.search(title) else MUSIC, price, url=href,
                      description="Show listed on the Largo at the Coronet calendar.",
                      note="Category auto-assigned from the title (Largo books music and comedy); advertised price is the base ticket."))
    return _finish(events, horizon, ctx, "Largo calendar")


ADAPTERS = {"jsonld": jsonld, "ics": ics, "newbev": newbev, "vista": vista, "largo": largo}
