"""Shared helpers for the GET OUT, LA! feed ingester (Python 3.11+, stdlib only)."""
import hashlib, os, re, threading, time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from urllib.error import HTTPError
from urllib.parse import quote_plus, urlparse
from urllib.request import Request, urlopen
from urllib.robotparser import RobotFileParser
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Los_Angeles")
UA = f"GetOutLAFeedBot/1.0 (contact: {os.environ.get('INGEST_CONTACT', 'not-set')})"
MAX_BYTES = 3_000_000
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


ART_LEGACY = "Art, galleries, workshops & makerspaces"
ART_EXHIBIT = "Art exhibitions, galleries & shows"
WORKSHOP = "Workshops & pop-ups"
MARKET_CAT = "Markets, festivals, food & social events"
THEATER_CAT = "Theater, musicals & independent performance"
COMEDY_CAT = "Comedy, improv & magic"
EL_CAT = "Electronic music, DJs & underground"
MUSIC_CAT = "Concerts & live music"
CINEMA_CAT = "Independent cinema & screenings"
SPORT_CAT = "Sports, outdoors & recreation"
# Mirrors assets/category-rules.js; ingest/tests/classify_cases.json is run by both so they cannot drift.
_I = re.I
_POPUP_RX = re.compile(r"\b(workshops?|pop[- ]?ups?)\b", _I)
_CLASSY_RX = re.compile(r"\b(workshops?|pop[- ]?ups?|classes|class|open studio|craft night|maker night)\b", _I)
_CLASS_RX = re.compile(r"\b(workshops?|classes|class|intensives?|masterclass|bootcamp|camp|auditions?|training|lessons?)\b", _I)
# A title that says it is a market, fair, tasting etc. stays in the catch-all, whatever else it mentions.
_KEEP_RX = re.compile(r"\b(markets?|festivals?|fair|faire|bazaar|swap meet|flea|food trucks?|brunch|tastings?|expo|convention|parade|block party|street party|farmers?)\b", _I)
_RULES = [
    (WORKSHOP, re.compile(r"\b(workshops?|classes|class|intensives?|masterclass|make your own|paint (?:and|&) sip|lessons?)\b", _I)),
    (COMEDY_CAT, re.compile(r"\b(comedy|stand-?up|improv|sketch (?:show|night)|magic show|magician|open mic comedy)\b", _I)),
    (CINEMA_CAT, re.compile(r"\b(screenings?|films?|movies?|cinema|documentary|double feature)\b", _I)),
    (THEATER_CAT, re.compile(r"\b(musical|theat(?:er|re)|opera|ballet|nutcracker|cabaret|burlesque|one-(?:man|woman) show|drag (?:show|queens?))\b", _I)),
    (EL_CAT, re.compile(r"\b(dj|techno|rave|edm|dance party|house music)\b", _I)),
    (MUSIC_CAT, re.compile(r"\b(concert|live music|orchestra|symphony|philharmonic|choir|chorus|jazz|quartet|quintet|acoustic|tribute (?:band|to)|band|recital|gospel)\b", _I)),
    (SPORT_CAT, re.compile(r"\b(yoga|pilates|run club|5k|10k|marathon|hik(?:e|es|ing)|cycling|bike ride|fitness|workout|pickleball|soccer|basketball|football|baseball|hockey|tennis|golf|kayak|paddle ?boarding|surf(?:ing)?|skate|walking tour|nature walk|lakers|clippers|dodgers|lafc|la galaxy|sparks|rams|chargers)\b", _I)),
    (ART_EXHIBIT, re.compile(r"\b(exhibitions?|exhibit|gallery|art walk|opening reception|art show|mural|artist talk)\b", _I)),
]


def refine_market(title):
    title = title or ""
    if _KEEP_RX.search(title):
        return MARKET_CAT
    for cat, rx in _RULES:
        if rx.search(title):
            return cat
    return MARKET_CAT


def reclassify(category, title="", description=""):
    """Sort what landed in a catch-all into the existing categories (no new ones).
    - old combined art/workshop category -> exhibitions, or workshops when the title says workshop/class/pop-up
    - Markets (the default fallback) -> the best-matching category from the title; markets, fairs, tastings stay
    - classes/camps listed under theater or comedy -> workshops; live shows stay where they are"""
    title, description = title or "", description or ""
    if category == ART_LEGACY:
        return WORKSHOP if _CLASSY_RX.search(title) or _POPUP_RX.search(description) else ART_EXHIBIT
    if category == MARKET_CAT:
        return WORKSHOP if _POPUP_RX.search(title) else refine_market(title)
    if category in (THEATER_CAT, COMEDY_CAT) and _CLASS_RX.search(title):
        return WORKSHOP
    return category


class Blocked(Exception):
    """robots.txt (or an HTTP denial) says not to fetch. Never worked around."""


class Http:
    """Polite fetcher: robots.txt, per-host spacing, size cap. No retries past a denial."""
    def __init__(self, delay=1.5, timeout=20):
        self.delay, self.timeout = delay, timeout
        self._last, self._robots, self._lock = {}, {}, threading.Lock()

    def _wait(self, host):
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._last.get(host, 0) + self.delay)
            self._last[host] = slot
        if slot > now:
            time.sleep(slot - now)

    def _raw(self, url, accept):
        self._wait(urlparse(url).netloc)
        req = Request(url, headers={"User-Agent": UA, "Accept": accept})
        with urlopen(req, timeout=self.timeout) as r:
            raw = r.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise ValueError("response exceeds size limit")
            return raw.decode(r.headers.get_content_charset() or "utf-8", "replace"), r.geturl()

    def allowed(self, url):
        p = urlparse(url)
        base = f"{p.scheme}://{p.netloc}"
        if base not in self._robots:
            rp = RobotFileParser()
            try:
                txt, _ = self._raw(base + "/robots.txt", "text/plain")
                rp.parse(txt.splitlines())
            except HTTPError as e:
                if e.code in (401, 403) or e.code >= 500:
                    rp = None  # cannot confirm permission -> treat as disallowed
                else:
                    rp.parse([])  # 404 etc. -> no robots rules
            except Exception:
                rp = None
            self._robots[base] = rp
        rp = self._robots[base]
        return bool(rp and rp.can_fetch(UA, url))

    def get(self, url, accept="text/html,application/json,text/calendar"):
        if not self.allowed(url):
            raise Blocked("robots.txt disallows or could not be confirmed")
        return self._raw(url, accept)


@dataclass
class Ctx:
    http: object
    start: date
    end: date
    today: date
    categories: list


@dataclass
class Result:
    events: list = field(default_factory=list)
    status: str = "partial"
    detail: str = ""


# ---------- HTML token stream ----------
class Stream(HTMLParser):
    """Linear tokens: ('t',text) ('a',href,text) ('h',text,level); plus JSON-LD documents."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tokens, self.jsonld = [], []
        self._a = self._h = None
        self._skip = 0
        self._ld = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "script" and a.get("type", "").lower() == "application/ld+json":
            self._ld = []
        elif tag in ("script", "style", "noscript"):
            self._skip += 1
        elif tag == "a":
            self._a = {"href": a.get("href", ""), "text": []}
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._h = {"level": int(tag[1]), "text": []}

    def handle_endtag(self, tag):
        if tag == "script" and self._ld is not None:
            import json
            try:
                self.jsonld.append(json.loads("".join(self._ld)))
            except ValueError:
                pass
            self._ld = None
        elif tag in ("script", "style", "noscript"):
            self._skip = max(0, self._skip - 1)
        elif tag == "a" and self._a is not None:
            self.tokens.append(("a", self._a["href"], " ".join(self._a["text"])))
            self._a = None
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6") and self._h is not None:
            if self._h["text"]:
                self.tokens.append(("h", " ".join(self._h["text"]), self._h["level"]))
            self._h = None

    def handle_data(self, data):
        if self._ld is not None:
            self._ld.append(data)
            return
        if self._skip:
            return
        t = " ".join(data.split())
        if not t:
            return
        if self._a is not None:
            self._a["text"].append(t)
        if self._h is not None:
            self._h["text"].append(t)
        if self._a is None and self._h is None:
            self.tokens.append(("t", t))


def parse_html(html):
    s = Stream()
    s.feed(html)
    s.close()
    return s


# ---------- dates, times, prices ----------
def parse_time(text):
    m = re.search(r"(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m\b", text or "", re.I)
    if not m:
        return ""
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    if not (1 <= h <= 12 and mi < 60):
        return ""
    return f"{h}:{mi:02d} {m.group(3).upper()}M"


def infer_date(month, day, today, back=14, ahead=330):
    for y in (today.year - 1, today.year, today.year + 1):
        try:
            d = date(y, month, day)
        except ValueError:
            continue
        if today - timedelta(days=back) <= d <= today + timedelta(days=ahead):
            return d
    return None


def month_num(word):
    return MONTHS.get(word[:3].lower())


def price_fields(n):
    if n is None:
        return None, "Price not confirmed"
    if n == 0:
        return 0, "Free"
    return n, f"${n:,.0f}" if float(n).is_integer() else f"${n:,.2f}"


def map_url(address, venue, area):
    q = address or f"{venue} {area} CA".strip()
    return "https://www.google.com/maps/search/?api=1&query=" + quote_plus(q)


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()


def event_key(e):
    return "|".join((norm(e.get("title")), e.get("date", ""), norm(e.get("time")), norm(e.get("venue"))))


def make_event(src, title, d, time_, venue, area, address="", category="", price=None,
               price_label=None, url="", link_type="event", description="", note="", status=""):
    category = reclassify(category, title, description)
    p, label = price_fields(price)
    stable = hashlib.sha1(f"{title}|{d}|{time_}|{venue}".encode()).hexdigest()[:12]
    return {
        "id": f"{src['id']}:{stable}", "title": title.strip(), "date": d.isoformat(),
        "time": time_ or "Time not confirmed", "venue": venue, "area": area, "address": address,
        "category": category, "price": p, "priceLabel": price_label or label,
        "url": url, "linkType": link_type, "source": src["name"],
        "description": description, "note": note, "age": "",
        "mapUrl": map_url(address, venue, area), "statusLabel": status,
    }


def validate_event(e, categories):
    """Mirror of assets/app.js normalizeFeed: one bad row would reject the whole feed."""
    if not isinstance(e, dict) or not e.get("title") or not e.get("venue"):
        return "missing title or venue"
    try:
        date.fromisoformat(str(e.get("date")))
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(e["date"])):
            return "bad date"
    except ValueError:
        return "bad date"
    if e.get("category") not in categories:
        return "invalid category"
    pr = e.get("price")
    if pr not in (None, ""):
        try:
            if float(pr) < 0 or float(pr) != float(pr):
                return "invalid price"
        except (TypeError, ValueError):
            return "invalid price"
    for k in ("url", "mapUrl"):
        if e.get(k) and urlparse(e[k]).scheme not in ("http", "https"):
            e[k] = ""
    if e.get("linkType") not in ("event", "calendar"):
        e["linkType"] = "calendar"
    return None
