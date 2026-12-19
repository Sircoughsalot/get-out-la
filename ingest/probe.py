#!/usr/bin/env python3
"""Find out what structured event data a website offers, so zero-event sources can be switched to a working adapter.

  python ingest/probe.py --allow-scan --report ingest-report.json [--limit 40] [--out probe-report.md]
  python ingest/probe.py --allow-scan https://venue.example/events https://other.example/calendar

For each page it looks for: schema.org Event JSON-LD, iCalendar (.ics / webcal / Google Calendar embeds), The Events
Calendar (WordPress) REST, Squarespace events JSON, and notes known platforms (Wix, Eventbrite, ticketing) plus pages that
look JavaScript-rendered. Candidate feeds are fetched once to confirm they work. It reads public pages politely (same
ingest/lib.py HTTP client, robots rules and User-Agent as the main run) with a pause between sites. It never edits anything.
Stdlib only.
"""
import argparse, json, re, sys, time
from pathlib import Path
from urllib.parse import urljoin, urlsplit, unquote

sys.path.insert(0, str(Path(__file__).parent))

EVENT_TYPES = {'event', 'musicevent', 'theaterevent', 'comedyevent', 'danceevent', 'screeningevent', 'exhibitionevent',
               'festival', 'foodevent', 'sportsevent', 'socialevent', 'educationevent', 'businessevent', 'visualartsevent',
               'literaryevent', 'childrensevent', 'saleevent', 'courseinstance'}
TICKETING = ('dice.fm', 'etix.com', 'tixr.com', 'axs.com', 'ticketmaster.com', 'seetickets.us', 'universe.com', 'ticketweb.com',
             'eventbrite.com', 'posh.vip', 'tickettailor.com', 'ra.co', 'songkick.com', 'bandsintown.com', 'opentable.com')


def jsonld_events(html):
    count = 0
    for block in re.findall(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', html, re.S | re.I):
        try:
            data = json.loads(block.strip())
        except ValueError:
            continue
        stack = [data]
        while stack:
            x = stack.pop()
            if isinstance(x, list):
                stack += x
            elif isinstance(x, dict):
                t = x.get('@type')
                types = [str(i).lower() for i in (t if isinstance(t, list) else [t])]
                if any(i in EVENT_TYPES for i in types):
                    count += 1
                stack += [v for v in x.values() if isinstance(v, (dict, list))]
    return count


def find_ics_links(html, base):
    found = []
    for m in re.finditer(r'(?:href|src|content)=["\']([^"\']+)["\']', html, re.I):
        u = m[1].replace('&amp;', '&')
        if u.lower().startswith('webcal://'):
            u = 'https://' + u[9:]
        if re.search(r'\.ics(?:$|[?#])|[?&]ical=1|[?&]outlook-ical=1|/ical/?$|format=ical', u, re.I):
            full = urljoin(base, u)
            if full.startswith('http') and full not in found:
                found.append(full)
    for m in re.finditer(r'calendar\.google\.com/calendar/(?:u/\d+/)?embed\?[^"\']*?src=([^&"\']+)', html, re.I):
        cid = unquote(m[1])
        found.append(f'https://calendar.google.com/calendar/ical/{cid.replace("@", "%40")}/public/basic.ics')
    return list(dict.fromkeys(found))[:4]


def visible_text_len(html):
    t = re.sub(r'<(script|style|noscript)[^>]*>.*?</\1>', ' ', html, flags=re.S | re.I)
    return len(' '.join(re.sub(r'<[^>]+>', ' ', t).split()))


def check(url, http):
    """Fetch a candidate and return its text, or None."""
    try:
        text, _ = http.get(url)
    except Exception:
        return None
    return text


EVENT_WORDS = re.compile(r'(?:^|[/\-_.?=\s])(events?|calendar|shows?|schedule|tickets|lineup|whats-on|happenings|performances?|programs?)(?:$|[/\-_.?=\s])', re.I)


def event_links(html, base, limit=2):
    """Same-site links that look like an events/calendar page (path matches rank above link text)."""
    host = urlsplit(base).netloc.lower().removeprefix('www.')
    scored = {}
    for m in re.finditer(r'<a\b[^>]*?href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', html, re.S | re.I):
        href = m[1].replace('&amp;', '&').strip()
        if href.startswith(('#', 'mailto:', 'tel:', 'javascript:')):
            continue
        full = urljoin(base, href)
        p = urlsplit(full)
        if p.scheme not in ('http', 'https') or p.netloc.lower().removeprefix('www.') != host:
            continue
        if re.search(r'\.(jpe?g|png|gif|webp|svg|pdf|css|js|ics)$', p.path, re.I) or full.rstrip('/') == base.rstrip('/'):
            continue
        label = ' '.join(re.sub(r'<[^>]+>', ' ', m[2]).split())[:60]
        rank = 0 if EVENT_WORDS.search(p.path) else 1 if EVENT_WORDS.search(label) else None
        if rank is not None and full not in scored:
            scored[full] = rank
    return [u for u, _ in sorted(scored.items(), key=lambda kv: kv[1])][:limit]


def analyze(html, final, http, pause=0.0):
    """Look for structured event data in one page. -> (signals, recommendations)."""
    signals, recommend = [], []
    low = html.lower()

    n = jsonld_events(html)
    if n:
        signals.append(f'{n} schema.org Event record(s) in the page (JSON-LD)')
        recommend.append({'adapter': 'jsonld', 'note': 'Already supported by the existing jsonld adapter. If this source still returns zero, the problem is in its sources.py/discovery configuration, not the page.'})

    for ics in find_ics_links(html, final):
        time.sleep(pause)
        body = check(ics, http)
        if body and 'BEGIN:VCALENDAR' in body[:3000].upper():
            n = body.upper().count('BEGIN:VEVENT')
            if n:
                signals.append(f'iCalendar feed works: {ics} ({n} events)')
                recommend.append({'adapter': 'ics', 'url': ics, 'note': f'{n} events in the feed.'})
                break
            signals.append(f'iCalendar feed works but is empty right now: {ics}')
            recommend.append({'adapter': None, 'note': 'A calendar feed exists but has no events at the moment; check again later.'})
            break
        signals.append(f'calendar link found but did not return an iCalendar file: {ics}')

    if 'tribe-events' in low or '/wp-json/tribe/' in low or 'the-events-calendar' in low:
        time.sleep(pause)
        body = check(urljoin(final, '/wp-json/tribe/events/v1/events?per_page=1'), http)
        try:
            j = json.loads(body) if body else {}
        except ValueError:
            j = {}
        if 'events' in j:
            total = j.get('total', len(j.get('events') or []))
            if total in (0, '0'):
                signals.append('The Events Calendar (WordPress) REST API works but reports 0 upcoming events')
                recommend.append({'adapter': None, 'note': 'The events API is installed but lists nothing upcoming right now. Not worth adding yet; check again later.'})
            else:
                signals.append(f'The Events Calendar (WordPress) REST API works ({total} upcoming)')
                recommend.append({'adapter': 'tribe', 'url': final, 'note': f'{total} upcoming events reported by the API.'})
        else:
            signals.append('The Events Calendar plugin detected but its REST API did not answer')

    if 'squarespace' in low:
        time.sleep(pause)
        body = check(final + ('&' if '?' in final else '?') + 'format=json', http)
        try:
            j = json.loads(body) if body else {}
        except ValueError:
            j = {}
        rows = j.get('upcoming') or j.get('items') or []
        if rows and isinstance(rows[0], dict) and 'startDate' in rows[0]:
            signals.append(f'Squarespace events JSON works ({len(rows)} items)')
            recommend.append({'adapter': 'squarespace', 'url': final, 'note': f'{len(rows)} upcoming items.'})
        else:
            signals.append('Squarespace site, but this page has no events JSON (it may not be the events page)')

    for name, marks in (('Wix', ('wixstatic.com', 'static.parastorage.com')), ('Eventbrite embed', ('eventbrite.com/static/widgets', 'eventbrite.com/e/'))):
        if any(m in low for m in marks):
            signals.append(f'{name} detected')
    sellers = sorted({t for t in TICKETING if t in low})
    if sellers:
        signals.append('links to ticketing/listing sites: ' + ', '.join(sellers) + ' (each has its own terms; check before using)')

    text_len, scripts = visible_text_len(html), low.count('<script')
    if text_len < 1500 and scripts > 6 and not recommend:
        signals.append(f'page looks JavaScript-rendered (only {text_len} characters of visible text, {scripts} scripts)')
        recommend.append({'adapter': None, 'note': 'No structured data in the HTML. Look in the browser Network tab for a JSON/ICS request behind the calendar, or leave this source manual.'})
    return signals, recommend


def probe(url, http, pause=0.0, follow=2):
    out = {'url': url, 'error': None, 'signals': [], 'recommend': []}
    try:
        html, final = http.get(url)
    except Exception as e:
        out['error'] = f'{type(e).__name__}: {str(e)[:160]}'
        return out
    out['signals'], out['recommend'] = analyze(html, final, http, pause)
    if follow and not any(x.get('adapter') for x in out['recommend']):
        looked = []
        for link in event_links(html, final, follow):
            time.sleep(pause)
            try:
                page, page_final = http.get(link)
            except Exception:
                looked.append(link + ' (could not be fetched)')
                continue
            sig, rec = analyze(page, page_final, http, pause)
            real = [dict(x, note=f'found on {link}. ' + x.get('note', '')) for x in rec if x.get('adapter')]
            if real:
                out['signals'] += [f'on {link}: {x}' for x in sig]
                out['recommend'] = real + out['recommend']
                looked = []
                break
            looked.append(link)
        if looked:
            out['signals'].append('also looked at: ' + ', '.join(looked) + ' (nothing usable there either)')
    if not out['signals']:
        out['signals'].append('no structured event data found in the page HTML')
    return out


def snippet(sid, rec, name):
    if not rec.get('adapter') or rec['adapter'] == 'jsonld':
        return ''
    cfg = {'adapter': rec['adapter'], 'url': rec['url'], 'category': 'CHOOSE ONE SITE CATEGORY', 'venue': name}
    return f'    "{sid}": ' + json.dumps(cfg, ensure_ascii=False)


def render(results):
    lines = ['# Source probe', '', f'{len(results)} source(s) checked.', '']
    lines += ['| Source | Result |', '|---|---|']
    for r in results:
        best = next((x for x in r['recommend'] if x.get('adapter')), None)
        lines.append(f"| {r.get('id') or r['url']} | {('ERROR: ' + r['error']) if r['error'] else (('use `' + best['adapter'] + '`') if best else 'nothing usable')} |")
    ready = [snippet(r.get('id') or r['url'], x, r.get('name') or '') for r in results for x in r['recommend'][:1] if snippet(r.get('id') or r['url'], x, r.get('name') or '')]
    if ready:
        lines += ['', '## Ready-to-paste entries for ingest/feeds.json', '', 'Add each inside the braces, comma-separated. Replace CHOOSE ONE SITE CATEGORY with the right site category.', '', '```']
        lines += [x + (',' if i < len(ready) - 1 else '') for i, x in enumerate(ready)] + ['```']
    lines += ['', '## Details']
    for r in results:
        lines += ['', f"### {r.get('id') or r['url']}", f"- page: {r['url']}"]
        lines += [f"- {'ERROR: ' + r['error'] if r['error'] else s}" for s in (r['signals'] if not r['error'] else [''])][:12]
        lines += [f"- suggestion: {x['note']}" for x in r['recommend'] if x.get('note')]
    return '\n'.join(lines) + '\n'


def zero_event_sources(report, directory):
    by_id = {s['id']: s for s in directory.get('sources', [])}
    out = []
    for r in report.get('sources', []):
        if not r.get('events') and r['id'] in by_id and by_id[r['id']].get('url'):
            out.append({'id': r['id'], 'name': by_id[r['id']].get('name', ''), 'url': by_id[r['id']]['url'], 'status': r.get('status')})
    return out


def main(argv=None, http=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('urls', nargs='*')
    ap.add_argument('--report', type=Path, help='ingest-report.json: probe every source that returned zero events')
    ap.add_argument('--directory', type=Path, default=Path(__file__).resolve().parents[1] / 'assets' / 'directory.json')
    ap.add_argument('--limit', type=int, default=40)
    ap.add_argument('--out', type=Path)
    ap.add_argument('--pause', type=float, default=1.0, help='seconds between requests')
    ap.add_argument('--follow', type=int, default=2, help='events/calendar links to follow from a page that has nothing (0 = off)')
    ap.add_argument('--allow-scan', action='store_true', help='confirm you reviewed each source\'s terms and robots permissions')
    a = ap.parse_args(argv)
    if not a.allow_scan:
        ap.error('Review source terms first, then pass --allow-scan.')
    targets = [{'id': None, 'name': '', 'url': u} for u in a.urls]
    if a.report:
        targets += zero_event_sources(json.loads(a.report.read_text(encoding='utf-8')), json.loads(a.directory.read_text(encoding='utf-8')))
    if not targets:
        ap.error('Give at least one URL or --report.')
    if http is None:
        from lib import Http
        http = Http()
    results = []
    for t in targets[:a.limit]:
        r = probe(t['url'], http, a.pause, a.follow)
        r.update(id=t['id'], name=t['name'])
        results.append(r)
        print(f"{(t['id'] or t['url'])[:50]:<52}{'ERROR' if r['error'] else ', '.join(x['adapter'] or 'none' for x in r['recommend']) or '-'}", flush=True)
        if a.out:
            a.out.write_text(render(results), encoding='utf-8')   # rewritten after every source so a time-out keeps partial results
        time.sleep(a.pause)
    if not a.out:
        print(render(results))
    return 0


if __name__ == '__main__':
    sys.exit(main())
