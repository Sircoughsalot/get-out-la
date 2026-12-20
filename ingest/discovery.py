"""Bounded same-site calendar discovery; no access-control bypass."""
import re
from urllib.parse import urljoin, urlsplit, urldefrag
from collections import Counter
from lib import Result, parse_html, event_key
from adapters import _walk, _ld_check, _ld_run, tally_text, loc_sample

CAL = re.compile(r'\b(events?|calendar|schedule|shows?|performances?|what.s on|upcoming|next|programs?|screenings?)\b', re.I)
DETAIL = re.compile(r'/(events?|shows?|performances?|programs?|screenings?|concerts?)/[^/?]+', re.I)
SKIP = re.compile(r'\.(pdf|jpg|png|zip|ics|mp4|jpeg|webp)$|/(login|cart|checkout|account|privacy|terms|search)(/|$)', re.I)

def discover(src, cfg, ctx, budget=None):
    budget = min(int(budget or cfg.get('budget') or 10), 25)
    start = cfg.get('url', src['url'])
    host = lambda u: (urlsplit(u).hostname or '').removeprefix('www.')
    # cfg['seeds']: extra same-site listing URLs known to carry events (e.g. a /events page); read first.
    queue = [(0, start, 0)] + [(0, u, 0) for u in (cfg.get('seeds') or []) if isinstance(u, str) and u.startswith('https://')]
    seen, events, errors, rejected, sample = set(), {}, [], Counter(), ''
    pages, failed = 0, ''
    while queue and len(seen) < budget:
        queue.sort(key=lambda x: x[0])
        _, url, depth = queue.pop(0)
        if url in seen: continue
        seen.add(url)
        try:
            html, final = ctx.http.get(url)
        except Exception as exc:
            if not pages: raise
            errors.append(type(exc).__name__)
            if not failed: failed = f'{urlsplit(url).path or "/"} ({str(exc)[:60]})'
            continue
        pages += 1
        if host(final) != host(start):
            errors.append(f'off-site redirect to {host(final)}'); continue
        parsed = parse_html(html)
        for doc in parsed.jsonld:
            for raw in _walk(doc):
                event, why = _ld_check(raw, src, final, ctx, cfg)
                if not event and why.startswith('run began before window'):
                    run, why = _ld_run(raw, src, final, ctx, cfg)
                    if run:
                        for item in run: events.setdefault(event_key(item), item)
                        continue
                if event: events.setdefault(event_key(event), event)
                else:
                    rejected[why] += 1
                    if why == 'no city in location' and not sample: sample = loc_sample(raw)
        if depth >= 2: continue
        for token in parsed.tokens:
            if token[0] != 'a': continue
            _, href, label = token
            target = urldefrag(urljoin(final, href))[0]
            p = urlsplit(target)
            if p.scheme != 'https' or host(target) != host(start) or p.username or p.password or target in seen or SKIP.search(p.path): continue
            if len(target) > 500: continue
            if DETAIL.search(p.path): priority = 2
            elif CAL.search(label) or CAL.search(p.path.replace('-', ' ')): priority = 1
            elif re.search(r'(?:^|[?&])page=\d+', p.query) or re.search(r'^next\b', label, re.I): priority = 3
            else: continue
            if not any(x[1] == target for x in queue): queue.append((priority, target, depth+1))
    return Result(list(events.values()), 'partial', f'Calendar discovery: {pages} pages read, {len(seen)} attempted, {len(events)} valid events, {len(errors)} page failures ({", ".join(sorted(set(errors))) or "none"}{', first failure ' + failed if failed else ''}); bounded discovery, coverage unverified.' + (f' Records not used: {tally_text(rejected)}.' if rejected else '') + (f' Example location with no city: {sample}' if sample else ''))
