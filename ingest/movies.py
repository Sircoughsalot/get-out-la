#!/usr/bin/env python3
"""Movies in theaters now (and coming soon) for the Movies page.

The film list comes from TMDB (themoviedb.org, free key, non-commercial use, credit required).
IMDb / Rotten Tomatoes / Metacritic scores come from OMDb (omdbapi.com, free key, 1,000 requests a day).
Python 3.11+, standard library only.

  python ingest/movies.py --previous previous/movies.json --out public/movies.json

Safe by design:
  * Keys are read from the environment (TMDB_API_KEY, OMDB_API_KEY) and never printed.
  * Nothing is invented: a score that OMDb does not return stays empty.
  * If anything fails, the last good movies.json is carried forward, so the site never goes blank.
  * Scores are re-fetched at most about once a day per film, so a run uses only a handful of OMDb requests.
"""
import argparse, json, os, re, shutil, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Los_Angeles")
TMDB = "https://api.themoviedb.org/3"
OMDB = "https://www.omdbapi.com/"
IMG = "https://image.tmdb.org/t/p/w342"
VERSION = 1
MAX_NOW = 40
MAX_SOON = 20
SOON_DAYS = 45
RATING_MAX_AGE = timedelta(hours=20)
OMDB_BUDGET = 150
ID = re.compile(r"^tt\d{6,10}$")


class ApiError(Exception):
    """An API failure. The message never contains the request URL, because URLs can hold the key."""
    def __init__(self, status, what):
        super().__init__(f"{what} failed (HTTP {status})")
        self.status = status


def warn(msg):
    print(f"::warning::{msg}", flush=True)


def fetch_json(url, headers=None, timeout=25, sleep=time.sleep):
    """GET JSON. One polite retry on 429/5xx. Raises ApiError without the URL."""
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": user_agent(), **(headers or {})})
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if attempt == 1 and e.code in (429, 500, 502, 503, 504):
                try:
                    wait = min(10, int(e.headers.get("Retry-After", "3")))
                except (TypeError, ValueError):
                    wait = 3
                sleep(max(1, wait)); continue
            raise ApiError(e.code, "request") from None
        except (urllib.error.URLError, TimeoutError, ValueError, OSError):
            if attempt == 1:
                sleep(2); continue
            raise ApiError(0, "request") from None


def user_agent():
    contact = os.environ.get("INGEST_CONTACT", "").strip()
    return "GetOutLA-movies/1.0 (+https://getoutla.com" + (f"; {contact}" if contact else "") + ")"


class Tmdb:
    def __init__(self, key, get=fetch_json, sleep=time.sleep):
        self.key, self.get, self.sleep = key.strip(), get, sleep
        self.bearer = self.key.startswith("eyJ")  # the long "API Read Access Token" is a bearer token; the short key is a query parameter

    def call(self, path, **params):
        params = {k: v for k, v in params.items() if v is not None}
        headers = {}
        if self.bearer:
            headers["Authorization"] = "Bearer " + self.key
        else:
            params["api_key"] = self.key
        self.sleep(0.15)
        return self.get(f"{TMDB}{path}?{urllib.parse.urlencode(params)}", headers)

    def listing(self, kind, pages):
        out = []
        for page in range(1, pages + 1):
            d = self.call(f"/movie/{kind}", language="en-US", region="US", page=page)
            out += [m for m in d.get("results", []) if isinstance(m, dict)]
            if page >= int(d.get("total_pages", 1) or 1):
                break
        return out

    def details(self, movie_id):
        return self.call(f"/movie/{int(movie_id)}", language="en-US", append_to_response="release_dates")


def clean_text(s, limit):
    s = re.sub(r"[\x00-\x1f\x7f]+", " ", str(s or ""))
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) <= limit:
        return s
    cut = s[:limit].rsplit(" ", 1)[0].rstrip(",;:- ")
    return cut + "…"


def us_certification(details):
    for block in (details.get("release_dates") or {}).get("results", []):
        if block.get("iso_3166_1") == "US":
            for rd in block.get("release_dates", []):
                c = str(rd.get("certification") or "").strip()
                if c:
                    return c[:8]
    return None


def number(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def movie_record(summary, details):
    """One film in the published shape. Only facts returned by TMDB; nothing guessed."""
    mid = int(summary["id"])
    d = details or {}
    poster = d.get("poster_path") or summary.get("poster_path")
    imdb = str(d.get("imdb_id") or "").strip()
    vote, votes = number(d.get("vote_average", summary.get("vote_average"))), d.get("vote_count", summary.get("vote_count"))
    return {
        "id": mid,
        "title": clean_text(d.get("title") or summary.get("title"), 140),
        "releaseDate": str(summary.get("release_date") or d.get("release_date") or "")[:10],
        "overview": clean_text(d.get("overview") or summary.get("overview"), 300),
        "runtime": d.get("runtime") if isinstance(d.get("runtime"), int) and d.get("runtime") > 0 else None,
        "genres": [clean_text(g.get("name"), 30) for g in d.get("genres", []) if isinstance(g, dict) and g.get("name")][:3],
        "rated": us_certification(d),
        "poster": (IMG + poster) if isinstance(poster, str) and re.fullmatch(r"/[\w.-]+\.(jpg|png)", poster) else None,
        "tmdbUrl": f"https://www.themoviedb.org/movie/{mid}",
        "imdbId": imdb if ID.fullmatch(imdb) else None,
        "popularity": number(summary.get("popularity")) or 0,
        "ratings": {
            "imdb": None, "rottenTomatoes": None, "metacritic": None,
            "tmdb": ({"value": round(vote, 1), "votes": int(votes or 0)} if vote and votes and int(votes) >= 25 else None),
        },
        "ratingsUpdated": None,
    }


def na(v):
    v = None if v is None else str(v).strip()
    return None if not v or v.upper() == "N/A" else v


def omdb_lookup(key, imdb_id, get=fetch_json):
    """Scores for one film. Returns (ratings dict, rated, quota_exhausted)."""
    url = OMDB + "?" + urllib.parse.urlencode({"apikey": key, "i": imdb_id})
    try:
        d = get(url)
    except ApiError as e:
        return None, None, e.status in (401, 429)
    if str(d.get("Response")) != "True":
        err = str(d.get("Error", "")).lower()
        return None, None, "limit" in err
    ratings = {"imdb": None, "rottenTomatoes": None, "metacritic": None}
    if na(d.get("imdbRating")):
        ratings["imdb"] = {"value": na(d.get("imdbRating")), "votes": na(d.get("imdbVotes"))}
    for r in d.get("Ratings", []) if isinstance(d.get("Ratings"), list) else []:
        src, val = str(r.get("Source", "")), na(r.get("Value"))
        if val and src == "Rotten Tomatoes" and re.fullmatch(r"\d{1,3}%", val):
            ratings["rottenTomatoes"] = val
        if val and src == "Metacritic" and re.fullmatch(r"\d{1,3}/100", val):
            ratings["metacritic"] = val.split("/")[0]
    if not ratings["metacritic"] and na(d.get("Metascore")) and re.fullmatch(r"\d{1,3}", na(d.get("Metascore"))):
        ratings["metacritic"] = na(d.get("Metascore"))
    rated = na(d.get("Rated"))
    return ratings, (rated if rated and rated.upper() not in ("NOT RATED", "UNRATED") else None), False


def parse_time(s):
    try:
        return datetime.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def previous_by_id(prev):
    out = {}
    for group in ("nowPlaying", "comingSoon"):
        for m in (prev or {}).get(group, []) if isinstance(prev, dict) else []:
            if isinstance(m, dict) and isinstance(m.get("id"), int):
                out[m["id"]] = m
    return out


def fill_ratings(movies, prev_map, omdb_key, now, get=fetch_json, budget=OMDB_BUDGET):
    """Reuse recent scores from the previous file; ask OMDb only for films that need it."""
    used, stop = 0, False
    for m in movies:
        old = prev_map.get(m["id"])
        if old and old.get("imdbId") == m.get("imdbId"):
            fresh = parse_time(old.get("ratingsUpdated"))
            have = any((old.get("ratings") or {}).get(k) for k in ("imdb", "rottenTomatoes", "metacritic"))
            if have and fresh and now - fresh < RATING_MAX_AGE:
                m["ratings"].update({k: (old["ratings"] or {}).get(k) for k in ("imdb", "rottenTomatoes", "metacritic")})
                m["ratingsUpdated"] = old.get("ratingsUpdated")
                m["rated"] = m["rated"] or old.get("rated")
                continue
        if stop or not omdb_key or not m.get("imdbId") or used >= budget:
            # keep older scores (better than none) when we cannot refresh
            if old and old.get("imdbId") == m.get("imdbId"):
                m["ratings"].update({k: (old.get("ratings") or {}).get(k) for k in ("imdb", "rottenTomatoes", "metacritic")})
                m["ratingsUpdated"] = old.get("ratingsUpdated")
            continue
        used += 1
        ratings, rated, exhausted = omdb_lookup(omdb_key, m["imdbId"], get)
        if exhausted:
            stop = True
            warn("OMDb daily limit reached or the key was refused; keeping earlier scores.")
        if ratings:
            m["ratings"].update(ratings)
            m["ratingsUpdated"] = now.isoformat(timespec="seconds")
            m["rated"] = m["rated"] or rated
        elif old and old.get("imdbId") == m.get("imdbId"):
            m["ratings"].update({k: (old.get("ratings") or {}).get(k) for k in ("imdb", "rottenTomatoes", "metacritic")})
            m["ratingsUpdated"] = old.get("ratingsUpdated")
    return used


def valid_feed(d):
    if not isinstance(d, dict) or d.get("version") != VERSION:
        return False
    for g in ("nowPlaying", "comingSoon"):
        if not isinstance(d.get(g), list):
            return False
        for m in d[g]:
            if not (isinstance(m, dict) and isinstance(m.get("id"), int) and m.get("title") and m.get("tmdbUrl", "").startswith("https://")):
                return False
    return True


def build(tmdb, omdb_key, prev, now, get=fetch_json):
    today = now.astimezone(TZ).date()
    soon_end = today + timedelta(days=SOON_DAYS)
    prev_map = previous_by_id(prev)

    def keep(m, lo, hi):
        rd = str(m.get("release_date") or "")
        try:
            d = date.fromisoformat(rd)
        except ValueError:
            return False
        return not m.get("adult") and lo <= d <= hi and bool(m.get("title"))

    now_list = [m for m in tmdb.listing("now_playing", 3) if keep(m, date(2000, 1, 1), today)]
    now_list.sort(key=lambda m: -(number(m.get("popularity")) or 0))
    soon_list = [m for m in tmdb.listing("upcoming", 2) if keep(m, today + timedelta(days=1), soon_end)]
    soon_list.sort(key=lambda m: (m["release_date"], -(number(m.get("popularity")) or 0)))
    seen, now_sel, soon_sel = set(), [], []
    for m in now_list:
        if m["id"] not in seen and len(now_sel) < MAX_NOW:
            seen.add(m["id"]); now_sel.append(m)
    for m in soon_list:
        if m["id"] not in seen and len(soon_sel) < MAX_SOON:
            seen.add(m["id"]); soon_sel.append(m)

    def records(sel):
        out = []
        for s in sel:
            try:
                det = tmdb.details(s["id"])
            except ApiError:
                det = None
            out.append(movie_record(s, det))
        return out

    now_movies, soon_movies = records(now_sel), records(soon_sel)
    used = fill_ratings(now_movies, prev_map, omdb_key, now, get)
    for m in now_movies + soon_movies:
        m.pop("popularity", None)
    return {
        "version": VERSION,
        "generatedAt": now.isoformat(timespec="seconds"),
        "region": "US",
        "credits": {"list": "TMDB", "scores": "OMDb" if omdb_key else None},
        "nowPlaying": now_movies,
        "comingSoon": soon_movies,
    }, used


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_json(path, value):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(p) + ".tmp")
    tmp.write_text(json.dumps(value, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(p)


def carry_forward(prev, out, why):
    warn(why)
    if valid_feed(prev):
        write_json(out, prev)
        print("Kept the last good movies.json.")
    return 0


def main(argv=None, env=None, get=fetch_json, sleep=time.sleep, now=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--previous", default="previous/movies.json")
    ap.add_argument("--out", default="public/movies.json")
    a = ap.parse_args(argv)
    env = os.environ if env is None else env
    now = now or datetime.now(timezone.utc)
    prev = read_json(a.previous)
    tkey, okey = env.get("TMDB_API_KEY", "").strip(), env.get("OMDB_API_KEY", "").strip()
    if not tkey:
        print("TMDB_API_KEY is not set, so the Movies page is not updated.")
        return carry_forward(prev, a.out, "Movies: add the TMDB_API_KEY secret to turn on the Movies page.")
    try:
        feed, used = build(Tmdb(tkey, get, sleep), okey, prev, now, get)
    except ApiError as e:
        return carry_forward(prev, a.out, f"Movies: TMDB {e}; kept the last good list." if valid_feed(prev) else f"Movies: TMDB {e}; no list published yet.")
    if not feed["nowPlaying"]:
        return carry_forward(prev, a.out, "Movies: TMDB returned no films in theaters; kept the last good list.")
    if not valid_feed(feed):
        return carry_forward(prev, a.out, "Movies: the new list failed its checks; kept the last good list.")
    write_json(a.out, feed)
    scored = sum(1 for m in feed["nowPlaying"] if any(m["ratings"].get(k) for k in ("imdb", "rottenTomatoes")))
    print(f"Movies: {len(feed['nowPlaying'])} in theaters, {len(feed['comingSoon'])} coming soon; "
          f"{scored} with IMDb/Rotten Tomatoes scores ({used} OMDb requests this run).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
