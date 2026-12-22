#!/usr/bin/env python3
"""GET OUT, LA! - venue website finder (read-only, makes NO requests to any venue site).

Reads Overture Maps "places" (LA County, only records that list a website) and
  1. matches your seed names (tools/venue_seeds.json) to a website, by NAME + CITY only, and
  2. lists extra venues in the thin categories (music venues, comedy clubs, bars, theaters ...).
It writes:
  venue-candidates.csv   every candidate with name, city, website, how it was matched
  probe-urls.txt         unique homepages, space-separated, ready to paste into "Probe zero-event sources"
  report.md              counts, and anything it could not match (never guessed)

Data: Overture Maps Foundation, Places theme. CDLA Permissive 2.0 / Apache 2.0 (Foursquare-sourced records).
Attribution: "Places data (c) Overture Maps Foundation".
Python 3.10+, needs the free `duckdb` package.
"""
import argparse, csv, json, re, sys, unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urlparse

LA_BBOX = (-118.95, 33.70, -117.64, 34.83)       # xmin, ymin, xmax, ymax: LA County and a little margin
CATALOG = "https://stac.overturemaps.org/catalog.json"
S3 = "s3://overturemaps-us-west-2/release/{release}/theme=places/type=place/*"

# Hosts that are never a venue's own site. Not probed, never listed as a website.
NOT_A_VENUE_SITE = {
    "facebook.com", "instagram.com", "twitter.com", "x.com", "tiktok.com", "youtube.com", "linkedin.com", "linktr.ee",
    "yelp.com", "tripadvisor.com", "google.com", "goo.gl", "maps.app.goo.gl", "eventbrite.com", "ticketmaster.com",
    "livenation.com", "axs.com", "dice.fm", "ra.co", "bandsintown.com", "songkick.com", "opentable.com", "resy.com",
    "squarespace.com", "wixsite.com", "weebly.com", "business.site", "godaddysites.com", "square.site", "toasttab.com",
    "mapquest.com", "foursquare.com", "wikipedia.org", "linkin.bio", "carrd.co", "beacons.ai",
}
# Exact Overture category names that are real event venues. Loose word-matching was removed on purpose:
# it let "public_service" (pub) and "barber_shop" (bar) through.
THIN_EXACT = {
    "music_venue", "jazz_and_blues", "comedy_club", "night_club", "nightclub", "dance_club", "performing_arts",
    "performing_arts_venue", "theatre", "theater", "brewery", "brewpub", "bar", "pub", "cocktail_bar", "wine_bar", "beer_bar",
    "beer_garden", "sports_bar", "dive_bar", "gastropub", "irish_pub", "lounge", "karaoke", "art_gallery", "gallery", "museum",
    "cinema", "movie_theater", "community_center", "cultural_center", "library", "winery", "distillery", "concert_hall",
    "opera_house", "amphitheater", "arts_and_entertainment",
}
THIN_SUFFIX = ("_bar", "_pub", "_theater", "_theatre", "_gallery", "_museum", "_music_venue", "_brewery")


def is_thin_category(c):
    c = str(c or "").strip().lower()
    return c in THIN_EXACT or c.endswith(THIN_SUFFIX)


STOP = {"the", "a", "an", "of", "and", "&", "inc", "llc", "la", "los", "angeles", "theatre", "theater", "company", "co", "center", "centre"}
SUFFIX = re.compile(r"\b(inc|llc|ltd|nonprofit|foundation)\b\.?", re.I)


def norm(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    s = SUFFIX.sub(" ", s.replace("&", " and "))
    return " ".join(w for w in re.findall(r"[a-z0-9]+", s))


def core(s):
    return " ".join(w for w in norm(s).split() if w not in STOP)


def host_of(url):
    h = urlparse(url if "//" in url else "https://" + url).netloc.lower().split("@")[-1].split(":")[0]
    return h[4:] if h.startswith("www.") else h


def usable_site(url):
    """-> homepage like https://example.com or '' when it is missing, malformed or not a venue's own site."""
    if not isinstance(url, str) or not url.strip():
        return ""
    u = url.strip()
    p = urlparse(u if "//" in u else "https://" + u)
    h = host_of(u)
    if p.scheme not in ("http", "https") or "." not in h:
        return ""
    if any(h == b or h.endswith("." + b) for b in NOT_A_VENUE_SITE):
        return ""
    return f"https://{h}"


def match(seed, places):
    """Deterministic: exact normalized name + same city = 'exact'; core-name equality + same city = 'close'.
    Nothing else is ever accepted, so a wrong venue cannot be attached to a seed."""
    n, c, city = norm(seed["name"]), core(seed["name"]), norm(seed.get("city", ""))
    best = None
    for p in places:
        if city and p["city_n"] and p["city_n"] != city:
            continue
        if p["name_n"] == n:
            return p, "exact name + city"
        if c and p["core_n"] == c and len(c) >= 4 and best is None:
            best = p
    return (best, "close name + city") if best else (None, "")


def load_places_duckdb(source, bbox, limit=None):
    import duckdb
    con = duckdb.connect()
    if source.startswith("s3://"):
        con.execute("INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2';")
    cols = {r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{source}', hive_partitioning=1)").fetchall()}
    cat = ("categories.primary" if "categories" in cols else
           "taxonomy.primary" if "taxonomy" in cols else
           "basic_category" if "basic_category" in cols else "NULL")
    conf = "confidence" if "confidence" in cols else "NULL"
    x0, y0, x1, y1 = bbox
    q = f"""
      SELECT names.primary AS name, websites AS websites, addresses AS addresses, {cat} AS category, {conf} AS confidence
      FROM read_parquet('{source}', hive_partitioning=1)
      WHERE bbox.xmin >= {x0} AND bbox.xmax <= {x1} AND bbox.ymin >= {y0} AND bbox.ymax <= {y1}
        AND websites IS NOT NULL AND len(websites) > 0 AND names.primary IS NOT NULL
      {f'LIMIT {int(limit)}' if limit else ''}"""
    rows = con.execute(q).fetchall()
    out = []
    for name, websites, addresses, category, confidence in rows:
        site = ""
        for w in websites or []:
            site = usable_site(w)
            if site:
                break
        if not site:
            continue
        a = (addresses or [{}])[0] or {}
        region = str(a.get("region") or "").upper()
        if region and region not in ("CA", "CALIFORNIA"):
            continue
        city = str(a.get("locality") or "")
        out.append({"name": name, "city": city, "site": site, "category": category or "", "confidence": confidence,
                    "name_n": norm(name), "core_n": core(name), "city_n": norm(city)})
    return out


def latest_release():
    import urllib.request
    with urllib.request.urlopen(CATALOG, timeout=30) as r:        # one small public JSON file
        j = json.load(r)
    rel = j.get("latest")
    if not rel:
        raise SystemExit("Could not read the latest Overture release from its catalog; pass --release YYYY-MM-DD.N")
    return rel


def build(seeds, places, roster_hosts):
    rows, unmatched, seen = [], [], set()
    for s in seeds:
        p, how = match(s, places)
        if not p:
            unmatched.append(s)
            continue
        rows.append({"name": s["name"], "city": s.get("city", ""), "website": p["site"], "category": p["category"],
                     "how": how, "origin": "seed", "overture_name": p["name"]})
        seen.add(host_of(p["site"]))
    extra = 0
    for p in places:
        h = host_of(p["site"])
        if h in seen or not is_thin_category(p["category"]):
            continue
        if p["confidence"] is not None and float(p["confidence"]) < 0.7:
            continue
        rows.append({"name": p["name"], "city": p["city"], "website": p["site"], "category": p["category"],
                     "how": "category list", "origin": "overture", "overture_name": p["name"]})
        seen.add(h); extra += 1
    fresh = {}
    for r in rows:
        h = host_of(r["website"])
        if h not in roster_hosts and h not in fresh:
            fresh[h] = r["website"]
    return rows, unmatched, sorted(fresh.values()), extra


def roster_hosts_of(directory):
    d = json.loads(Path(directory).read_text(encoding="utf-8"))
    hosts = set()
    for s in d.get("sources", []) + d.get("attractions", []):
        for k in ("id", "url", "website"):
            v = s.get(k)
            if isinstance(v, str) and "." in v:
                hosts.add(host_of(v))
    return hosts


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=Path, default=Path("tools/venue_seeds.json"))
    ap.add_argument("--directory", type=Path, default=Path("assets/directory.json"))
    ap.add_argument("--places", help="parquet path or glob (default: latest Overture release on S3)")
    ap.add_argument("--release")
    ap.add_argument("--out", type=Path, default=Path("venue-out"))
    ap.add_argument("--max-probe-urls", type=int, default=150)
    a = ap.parse_args(argv)
    source = a.places or S3.format(release=a.release or latest_release())
    seeds = json.loads(a.seeds.read_text(encoding="utf-8"))
    places = load_places_duckdb(source, LA_BBOX)
    rows, unmatched, fresh, extra = build(seeds, places, roster_hosts_of(a.directory))
    a.out.mkdir(parents=True, exist_ok=True)
    with (a.out / "venue-candidates.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, ["name", "city", "website", "category", "how", "origin", "overture_name"])
        w.writeheader(); w.writerows(rows)
    batch = fresh[: a.max_probe_urls]
    (a.out / "probe-urls.txt").write_text(" ".join(batch) + "\n", encoding="utf-8")
    (a.out / "probe-urls-rest.txt").write_text("\n".join(fresh[a.max_probe_urls:]) + ("\n" if fresh[a.max_probe_urls:] else ""), encoding="utf-8")
    matched = sum(1 for r in rows if r["origin"] == "seed")
    rep = [f"# Venue website finder", "", f"Source: {source}", "Places data (c) Overture Maps Foundation (CDLA Permissive 2.0 / Apache 2.0).", "",
           f"- Overture places in LA County with a usable website: {len(places)}",
           f"- Seed names: {len(seeds)}; matched to a website by name + city: {matched}; not matched: {len(unmatched)}",
           f"- Extra venues from thin categories (confidence 0.7+): {extra}",
           f"- New homepages not already in the site's roster: {len(fresh)} ({len(batch)} in probe-urls.txt, rest in probe-urls-rest.txt)", "",
           "No venue website was contacted. Matches are exact or close name AND same city only; nothing is guessed.", "",
           "## Seeds with no match (left alone)", ""]
    rep += [f"- {s['name']} ({s.get('city', '')})" for s in unmatched[:300]]
    (a.out / "report.md").write_text("\n".join(rep) + "\n", encoding="utf-8")
    print(f"matched {matched}/{len(seeds)}; {len(fresh)} new homepages", file=sys.stderr)


if __name__ == "__main__":
    main()
