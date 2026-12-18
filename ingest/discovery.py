"""Bounded same-site calendar discovery; no access-control bypass."""
import re
from urllib.parse import urljoin, urlsplit, urldefrag
from lib import Result, parse_html, event_key
from adapters import _walk, _ld_event

CAL = re.compile(r'\b(events?|calendar|schedule|shows?|performances?|what.s on|upcoming|next|programs?|screenings?)\b', re.I)
DETAIL = re.compile(r'/(events?|shows?|performances?|programs?|screenings?|concerts?)/[^/?]+', re.I)
SKIP = re.compile(r'\.(pdf|jpg|png|zip|ics|mp4|jpeg|webp)$|/(login|cart|checkout|account|privacy|terms|search)(/|$)', re.I)

def discover(src, cfg, ctx, budget=10):
    start = cfg.get('url', src['url'])
    host = lambda u: (urlsplit(u).hostname or '').removeprefix('www.')
    queue = [(0, start, 0)]
    seen, events, errors = set(), {}, []
    pages = 0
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
            continue
        pages += 1
        if host(final) != host(start):
            errors.append('off-site redirect'); continue
        parsed = parse_html(html)
        for doc in parsed.jsonld:
            for raw in _walk(doc):
                event = _ld_event(raw, src, final, ctx)
                if event: events.setdefault(event_key(event), event)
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
    return Result(list(events.values()), 'partial', f'Calendar discovery: {pages} pages read, {len(seen)} attempted, {len(events)} valid events, {len(errors)} page failures ({", ".join(sorted(set(errors))) or "none"}); bounded discovery, coverage unverified.')
