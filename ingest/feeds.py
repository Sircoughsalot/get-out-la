"""Feed adapters for sources that publish structured data: iCalendar (.ics), The Events Calendar (WordPress/Tribe)
REST, and Squarespace events JSON. Python 3.11+, stdlib only.

Each adapter has the same signature as the others in adapters.py:  run_x(src, cfg, ctx) -> Result
Sources are switched to them in ingest/feeds.json (no Python edit needed):

  { "some-source-id": {"adapter": "ics", "url": "https://venue.example/calendar.ics",
                       "category": "Comedy, improv & magic", "venue": "The Venue Name"} }

Config keys:  adapter (ics | tribe | squarespace), url, category (must be one of the site's categories; default is the
"Markets, festivals..." category), venue (default: the source name), area, venue_from ("config" | "event"),
page_url (link used when an event has no URL of its own), api (tribe only: override the REST endpoint),
skip_titles (list of case-insensitive title fragments for non-public entries such as "Private Event"; never published).

Honesty rules: cancelled events are skipped; recurring ICS series with rules this module cannot expand are counted and
reported (status becomes "partial"), never guessed at.
"""
import json, re
from datetime import date, datetime, timedelta, timezone
from html import unescape
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlencode
from zoneinfo import ZoneInfo

from lib import Result, make_event, parse_time, event_key

LA = ZoneInfo('America/Los_Angeles')
MAX_PAGES = 10
DEFAULT_CATEGORY_PREFIX = 'Markets'


class Unsupported(Exception):
    pass


# ---------------------------------------------------------------- text helpers
def clean(text, limit=500):
    t = unescape(re.sub(r'<[^>]+>', ' ', str(text or '')))
    t = ' '.join(t.split())
    return t[:limit]


def price_of(text):
    t = (text or '').strip()
    if not t:
        return None, None
    amounts = re.findall(r'\$\s*(\d+(?:\.\d+)?)', t)
    if amounts:
        return min(map(float, amounts)), t
    return (0 if t.lower() == 'free' else None), t


def clock(h, m):
    return f"{(h % 12) or 12}:{m:02d} {'PM' if h >= 12 else 'AM'}"


# ---------------------------------------------------------------- iCalendar
def unfold(text):
    out = []
    for line in text.replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        if line[:1] in (' ', '\t') and out:
            out[-1] += line[1:]
        else:
            out.append(line)
    return out


def parse_prop(line):
    m = re.match(r'^([A-Za-z0-9-]+)((?:;[^:;=]+=(?:"[^"]*"|[^;:]*))*):(.*)$', line)
    if not m:
        return None
    params = {k.upper(): v.strip('"') for k, v in re.findall(r';([^:;=]+)=("[^"]*"|[^;:]*)', m[2])}
    return m[1].upper(), params, m[3]


def ics_text(s):
    return re.sub(r'\\(.)', lambda m: '\n' if m[1] in 'nN' else m[1], s)


def parse_vevents(text):
    comps, cur, depth = [], None, 0
    for line in unfold(text):
        u = line.strip().upper()
        if u == 'BEGIN:VEVENT':
            cur, depth = {'raw': {}, 'exdates': []}, 0
            continue
        if cur is None:
            continue
        if u == 'END:VEVENT':
            comps.append(cur); cur = None
            continue
        if u.startswith('BEGIN:'):
            depth += 1; continue
        if u.startswith('END:'):
            depth = max(0, depth - 1); continue
        if depth:
            continue  # inside VALARM etc.
        p = parse_prop(line)
        if not p:
            continue
        name, params, val = p
        if name == 'EXDATE':
            cur['exdates'].append((params, val))
        else:
            cur['raw'].setdefault(name, (params, val))
    return comps


def to_local(params, val):
    """-> (aware datetime in LA or None, local date, all_day)."""
    v = val.strip()
    if params.get('VALUE', '').upper() == 'DATE' or re.fullmatch(r'\d{8}', v):
        return None, datetime.strptime(v[:8], '%Y%m%d').date(), True
    m = re.fullmatch(r'(\d{8})T(\d{6})(Z?)', v)
    if not m:
        raise ValueError(f'bad date-time {v!r}')
    naive = datetime.strptime(m[1] + m[2], '%Y%m%d%H%M%S')
    if m[3]:
        dt = naive.replace(tzinfo=timezone.utc).astimezone(LA)
    else:
        try:
            zone = ZoneInfo(params['TZID']) if params.get('TZID') else LA
        except Exception:
            zone = LA  # unknown zone name (e.g. a Windows name): assume Los Angeles
        dt = naive.replace(tzinfo=zone).astimezone(LA)
    return dt, dt.date(), False


SUPPORTED_RULE_KEYS = {'FREQ', 'INTERVAL', 'COUNT', 'UNTIL', 'BYDAY', 'BYMONTHDAY', 'WKST'}
WD = {'MO': 0, 'TU': 1, 'WE': 2, 'TH': 3, 'FR': 4, 'SA': 5, 'SU': 6}


def parse_rrule(s):
    return {k.upper(): v for k, v in (p.split('=', 1) for p in s.split(';') if '=' in p)}


def parse_byday(s):
    out = []
    for t in s.split(','):
        m = re.fullmatch(r'([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)', t.strip().upper())
        if not m:
            raise Unsupported(f'BYDAY {t!r}')
        out.append((int(m[1]) if m[1] else 0, WD[m[2]]))
    return out


def _nth_weekday(d, n, wd):
    if d.weekday() != wd:
        return False
    if n > 0:
        return (d.day - 1) // 7 + 1 == n
    last = (date(d.year + (d.month == 12), d.month % 12 + 1, 1) - timedelta(days=1)).day
    return (last - d.day) // 7 + 1 == -n


def _occurs(d, s, r, byday):
    if d < s:
        return False
    freq, k = r['FREQ'], int(r.get('INTERVAL') or 1)
    if k < 1:
        raise Unsupported('INTERVAL')
    if freq == 'DAILY':
        return (d - s).days % k == 0
    if freq == 'WEEKLY':
        days = {w for _, w in byday} if byday else {s.weekday()}
        weeks = ((d - timedelta(days=d.weekday())) - (s - timedelta(days=s.weekday()))).days // 7
        return d.weekday() in days and weeks % k == 0
    if ((d.year - s.year) * 12 + d.month - s.month) % k:  # MONTHLY
        return False
    if byday:
        return any(_nth_weekday(d, n, w) if n else d.weekday() == w for n, w in byday)
    days = [int(x) for x in r['BYMONTHDAY'].split(',')] if 'BYMONTHDAY' in r else [s.day]
    if any(x < 1 for x in days):
        raise Unsupported('BYMONTHDAY')
    return d.day in days


def expand_series(start_d, rule, excluded, lo, hi):
    """Dates in [lo, hi] on which a series occurs. Raises Unsupported rather than guessing."""
    if rule.get('FREQ') not in ('DAILY', 'WEEKLY', 'MONTHLY') or set(rule) - SUPPORTED_RULE_KEYS:
        raise Unsupported('rule ' + ';'.join(sorted(rule)))
    if rule.get('WKST', 'MO').upper() != 'MO' and rule['FREQ'] == 'WEEKLY' and int(rule.get('INTERVAL') or 1) > 1:
        raise Unsupported('WKST')
    byday = parse_byday(rule['BYDAY']) if 'BYDAY' in rule else []
    until = to_local({}, rule['UNTIL'])[1] if 'UNTIL' in rule else None
    count = int(rule['COUNT']) if 'COUNT' in rule else None
    if count is not None and (hi - start_d).days > 5000:
        raise Unsupported('COUNT too far back')
    out, n = [], 0
    d = start_d if count is not None else max(start_d, lo)
    while d <= hi:
        if until and d > until:
            break
        if _occurs(d, start_d, rule, byday):
            n += 1
            if count is not None and n > count:
                break
            if d >= lo and d not in excluded:
                out.append(d)
        d += timedelta(days=1)
    return out


def _dates_of(values):
    out = set()
    for params, val in values:
        for part in val.split(','):
            if part.strip():
                try:
                    out.add(to_local(params, part)[1])
                except ValueError:
                    pass
    return out


def ics_occurrences(text, lo, hi):
    """Pure parser: -> (items, stats). Items are plain dicts; no site-specific logic."""
    comps = parse_vevents(text)
    stats = dict(vevents=len(comps), series=0, unsupported=0, cancelled=0, bad=0)
    overrides = {}
    for c in comps:
        if 'RECURRENCE-ID' in c['raw']:
            try:
                overrides[(c['raw'].get('UID', ({}, ''))[1], to_local(*c['raw']['RECURRENCE-ID'])[1])] = c
            except ValueError:
                pass
    items = []
    for c in comps:
        raw = c['raw']
        get = lambda k: raw.get(k, ({}, ''))[1]
        try:
            dt, d, all_day = to_local(*raw['DTSTART'])
        except (KeyError, ValueError):
            stats['bad'] += 1
            continue
        if get('STATUS').strip().upper() == 'CANCELLED':
            stats['cancelled'] += 1
            continue
        title = clean(ics_text(get('SUMMARY')), 200)
        if not title:
            stats['bad'] += 1
            continue
        uid = get('UID')
        if 'RRULE' in raw and 'RECURRENCE-ID' not in raw:
            stats['series'] += 1
            excluded = _dates_of(c['exdates']) | {rd for (u, rd) in overrides if u == uid}
            try:
                dates = expand_series(d, parse_rrule(get('RRULE')), excluded, lo, hi)
            except (Unsupported, ValueError):
                stats['unsupported'] += 1
                dates = [d] if lo <= d <= hi else []
        else:
            dates = [d]
            if all_day and 'DTEND' in raw:  # all-day end date is exclusive; list each day of a short multi-day event
                try:
                    end = to_local(*raw['DTEND'])[1]
                    dates = [d + timedelta(days=i) for i in range(min((end - d).days, 14))] or [d]
                except ValueError:
                    pass
            dates = [x for x in dates if lo <= x <= hi]
        for x in dates:
            items.append(dict(title=title, date=x, at=None if all_day else (dt.hour, dt.minute),
                              description=clean(ics_text(get('DESCRIPTION'))), location=clean(ics_text(get('LOCATION')), 200),
                              url=get('URL').strip(), uid=uid))
    items.sort(key=lambda i: (i['date'], i['at'] or (-1, 0), i['title']))
    return items, stats


# ---------------------------------------------------------------- shared event builder
def _categories(ctx):
    """The site's category list. The attribute name on Ctx is not assumed: look for a few likely names, then for any
    public attribute that is a non-empty list/tuple of strings (Ctx's only such attribute is the category list)."""
    def usable(v):
        return isinstance(v, (list, tuple)) and v and all(isinstance(x, str) for x in v)
    for name in ('cats', 'categories', 'category_names', 'cat'):
        v = getattr(ctx, name, None)
        if usable(v):
            return list(v)
    for name in dir(ctx):
        if name.startswith('_'):
            continue
        try:
            v = getattr(ctx, name)
        except Exception:
            continue
        if usable(v):
            return list(v)
    return []


def _category(cfg, ctx):
    cats, want = _categories(ctx), cfg.get('category')
    if want:
        if cats and want not in cats:
            raise ValueError(f'category {want!r} is not one of the site categories')
        return want   # if the list could not be found, validate_event() in run.py still checks it later
    pick = next((c for c in cats if c.startswith(DEFAULT_CATEGORY_PREFIX)), cats[-1] if cats else None)
    if not pick:
        raise ValueError("set a 'category' for this source in feeds.json")
    return pick


def _http_url(u, base):
    u = urljoin(base, (u or '').strip())
    return u if urlsplit(u).scheme in ('http', 'https') else ''


class Builder:
    def __init__(self, src, cfg, ctx):
        self.src, self.cfg, self.ctx = src, cfg, ctx
        self.category = _category(cfg, ctx)
        self.page = cfg.get('page_url') or cfg.get('url') or src.get('url') or ''
        self.events, self.skipped, self.last_error = {}, 0, ''
        self.filtered = 0
        self.skip_titles = [str(t).lower() for t in (cfg.get('skip_titles') or []) if str(t).strip()]

    def add(self, title, d, at, venue, address='', price_text='', url='', description='', area=None):
        if any(t in (title or '').lower() for t in self.skip_titles):
            self.filtered += 1   # config-listed non-public entries (e.g. "Private Event"); counted, never published
            return
        when = parse_time(clock(*at)) if at else None
        price, label = price_of(price_text)
        link = _http_url(url, self.page)
        try:
            e = make_event(self.src, title, d, when, venue or self.src.get('name', ''), area if area is not None else self.cfg.get('area', ''),
                           category=self.category, price=price, price_label=label, url=link or self.page,
                           link_type='event' if link else 'calendar', description=description)
        except Exception as err:
            self.skipped += 1  # e.g. an all-day event the pipeline cannot represent; counted and reported
            self.last_error = f'{type(err).__name__}: {str(err)[:80]}'
            return
        if address:
            e['address'] = address
        self.events.setdefault(event_key(e), e)


def _result(b, label, found, extra, complete):
    detail = f"{label}: {found} in-window listings parsed; {len(b.events)} published"
    if b.filtered:
        detail += f"; {b.filtered} non-public entries filtered by config"
    if b.skipped:
        detail += f"; {b.skipped} could not be built (last error: {b.last_error})"
    if extra:
        detail += '; ' + extra
    status = 'checked' if complete and found and not b.skipped else 'partial'
    return Result(list(b.events.values()), status, detail + ('' if status == 'checked' else '; coverage unverified.'))


# ---------------------------------------------------------------- adapter: ics
def run_ics(src, cfg, ctx):
    text, final = ctx.http.get(cfg['url'])
    if 'BEGIN:VCALENDAR' not in text[:2000].upper() and 'BEGIN:VEVENT' not in text.upper():
        raise ValueError('response is not an iCalendar feed')
    b = Builder(src, cfg, ctx)
    items, st = ics_occurrences(text, ctx.start, ctx.end)
    from_location = cfg.get('venue_from') == 'event'
    for i in items:
        venue = (i['location'].split(',')[0].strip() if from_location and i['location'] else None) or cfg.get('venue')
        addr = i['location'] if i['location'] and venue != i['location'] else ''
        b.add(i['title'], i['date'], i['at'], venue, addr, '', i['url'], i['description'])
    extra = f"{st['vevents']} VEVENTs, {st['series']} recurring series expanded"
    if st['cancelled']:
        extra += f", {st['cancelled']} cancelled skipped"
    if st['unsupported']:
        extra += f", {st['unsupported']} recurring series with unsupported rules NOT expanded"
    if st['bad']:
        extra += f", {st['bad']} unreadable"
    return _result(b, 'iCalendar feed', len(items), extra, st['vevents'] > 0 and not st['unsupported'] and not st['bad'])


# ---------------------------------------------------------------- adapter: tribe (WordPress "The Events Calendar")
def run_tribe(src, cfg, ctx):
    base = cfg.get('api') or urljoin(cfg['url'], '/wp-json/tribe/events/v1/events')
    host = urlsplit(base).netloc
    url = base + '?' + urlencode({'start_date': ctx.start.isoformat(), 'end_date': ctx.end.isoformat(), 'per_page': 50})
    rows, total, pages, complete = [], None, 0, True
    while url and pages < MAX_PAGES:
        try:
            text, _ = ctx.http.get(url)
            j = json.loads(text)
        except Exception:
            if pages == 0:
                raise
            complete = False  # a later page failed: keep what we have, report partial
            break
        pages += 1
        rows += j.get('events') or []
        total = j.get('total', total)
        nxt = j.get('next_rest_url')
        url = nxt if nxt and urlsplit(nxt).netloc == host else None
    if url:
        complete = False  # page cap reached
    if total is not None and len(rows) < int(total):
        complete = False
    b = Builder(src, cfg, ctx)
    found = cancelled = 0
    for e in rows:
        if str(e.get('status', '')).lower() in ('canceled', 'cancelled'):
            cancelled += 1; continue
        m = re.match(r'(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2}))?', str(e.get('start_date', '')))
        if not m:
            continue
        d = date(int(m[1]), int(m[2]), int(m[3]))
        if not ctx.start <= d <= ctx.end:
            continue
        found += 1
        at = None if e.get('all_day') or m[4] is None else (int(m[4]), int(m[5]))
        v = e.get('venue') if isinstance(e.get('venue'), dict) else {}
        addr = ', '.join(x for x in (clean(v.get('address'), 80), clean(v.get('city'), 40), clean(v.get('state') or v.get('stateprovince'), 20)) if x)
        venue = clean(v.get('venue'), 120) if cfg.get('venue_from', 'event') == 'event' and v.get('venue') else cfg.get('venue')
        b.add(clean(e.get('title'), 200), d, at, venue, addr, str(e.get('cost') or ''), e.get('url', ''), clean(e.get('description') or e.get('excerpt')))
    extra = f"{pages} page(s), API total {total if total is not None else 'unknown'}" + (f", {cancelled} cancelled skipped" if cancelled else '')
    return _result(b, 'The Events Calendar API', found, extra, complete)


# ---------------------------------------------------------------- adapter: squarespace
def run_squarespace(src, cfg, ctx):
    sep = '&' if '?' in cfg['url'] else '?'
    text, final = ctx.http.get(cfg['url'] + sep + 'format=json')
    j = json.loads(text)
    rows = j.get('upcoming') or j.get('items') or []
    b = Builder(src, cfg, ctx)
    found = 0
    for e in rows:
        ms = e.get('startDate')
        if not isinstance(ms, (int, float)):
            continue
        dt = datetime.fromtimestamp(ms / 1000, timezone.utc).astimezone(LA)
        if not ctx.start <= dt.date() <= ctx.end:
            continue
        found += 1
        loc = e.get('location') if isinstance(e.get('location'), dict) else {}
        addr = ', '.join(x for x in (clean(loc.get('addressLine1'), 80), clean(loc.get('addressLine2'), 60)) if x)
        venue = cfg.get('venue') or clean(loc.get('addressTitle'), 120) or None
        b.add(clean(e.get('title'), 200), dt.date(), (dt.hour, dt.minute), venue, addr, '', e.get('fullUrl', ''), clean(e.get('excerpt') or e.get('body')))
    return _result(b, 'Squarespace events JSON', found, f"{len(rows)} upcoming items in the response", bool(rows))


ADAPTERS = {'ics': run_ics, 'tribe': run_tribe, 'squarespace': run_squarespace}


def load_config(path=None):
    path = Path(path) if path else Path(__file__).with_name('feeds.json')
    if not path.exists():
        return {}
    cfg = json.loads(path.read_text(encoding='utf-8'))
    for sid, c in cfg.items():
        if c.get('adapter') not in ADAPTERS or not str(c.get('url', '')).startswith('https://'):
            raise ValueError(f'feeds.json: {sid!r} needs adapter in {sorted(ADAPTERS)} and an https url')
    return cfg


CONFIG = load_config()
