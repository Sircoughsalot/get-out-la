import json, sys, tempfile, unittest, urllib.parse
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import movies

NOW = datetime(2026, 12, 20, 18, 0, tzinfo=timezone.utc)   # Sunday 10am in Los Angeles


def tm(i, title, rd, pop=10, **kw):
    return dict(id=i, title=title, release_date=rd, popularity=pop, overview="x", poster_path=f"/p{i}.jpg", vote_average=7.04, vote_count=900, adult=False, **kw)


NOW_PLAYING = [tm(1, "Big Film", "2026-12-12", 90), tm(2, "Small Film", "2026-11-28", 20), tm(3, "Tomorrow Film", "2026-12-21", 99),
               dict(tm(4, "Adult Film", "2026-12-01", 80), adult=True), tm(1, "Big Film", "2026-12-12", 90)]
UPCOMING = [tm(5, "Christmas Film", "2026-12-25", 70), tm(6, "Far Film", "2027-06-01", 70), tm(1, "Big Film", "2026-12-12", 90)]
OMDB = {"tt0000001": {"Response": "True", "Rated": "PG-13", "imdbRating": "7.4", "imdbVotes": "120,000", "Metascore": "71",
                      "Ratings": [{"Source": "Internet Movie Database", "Value": "7.4/10"}, {"Source": "Rotten Tomatoes", "Value": "93%"}, {"Source": "Metacritic", "Value": "71/100"}]},
        "tt0000002": {"Response": "True", "Rated": "N/A", "imdbRating": "N/A", "imdbVotes": "N/A", "Metascore": "N/A", "Ratings": []}}


class Fake:
    def __init__(self, omdb=None, fail_tmdb=False):
        self.calls, self.omdb, self.fail = [], OMDB if omdb is None else omdb, fail_tmdb

    def __call__(self, url, headers=None, **kw):
        self.calls.append(url)
        u = urllib.parse.urlparse(url); q = urllib.parse.parse_qs(u.query)
        if self.fail:
            raise movies.ApiError(500, "request")
        if u.netloc == "www.omdbapi.com":
            r = self.omdb.get(q["i"][0])
            if r is None:
                return {"Response": "False", "Error": "Incorrect IMDb ID."}
            return r
        if u.path.endswith("/now_playing"):
            return {"results": NOW_PLAYING, "total_pages": 1}
        if u.path.endswith("/upcoming"):
            return {"results": UPCOMING, "total_pages": 1}
        mid = int(u.path.rsplit("/", 1)[1])
        return {"title": {1: "Big Film", 2: "Small Film", 5: "Christmas Film"}[mid], "imdb_id": f"tt000000{mid}" if mid < 3 else None, "runtime": 120,
                "genres": [{"name": "Drama"}, {"name": "Comedy"}], "overview": "A film. " * 80, "poster_path": f"/p{mid}.jpg", "vote_average": 7.04, "vote_count": 900,
                "release_dates": {"results": [{"iso_3166_1": "US", "release_dates": [{"certification": ""}, {"certification": "PG-13"}]}]}}


def run(fake, prev=None, omdb="okey", tmdb="tkey"):
    t = movies.Tmdb(tmdb, fake, lambda s: None)
    return movies.build(t, omdb, prev, NOW, fake)


class Build(unittest.TestCase):
    def test_lists_and_filters(self):
        feed, _ = run(Fake())
        self.assertEqual([m["title"] for m in feed["nowPlaying"]], ["Big Film", "Small Film"])   # popularity order; no future, adult or duplicate
        self.assertEqual([m["title"] for m in feed["comingSoon"]], ["Christmas Film"])          # inside 45 days, not already playing
        self.assertTrue(movies.valid_feed(feed))
        self.assertNotIn("popularity", feed["nowPlaying"][0])

    def test_record_fields_come_only_from_the_api(self):
        feed, _ = run(Fake())
        m = feed["nowPlaying"][0]
        self.assertEqual(m["poster"], "https://image.tmdb.org/t/p/w342/p1.jpg")
        self.assertEqual((m["runtime"], m["genres"], m["rated"], m["imdbId"]), (120, ["Drama", "Comedy"], "PG-13", "tt0000001"))
        self.assertLessEqual(len(m["overview"]), 301)
        self.assertEqual(m["ratings"]["tmdb"], {"value": 7.0, "votes": 900})
        self.assertEqual(m["ratings"]["imdb"], {"value": "7.4", "votes": "120,000"})
        self.assertEqual((m["ratings"]["rottenTomatoes"], m["ratings"]["metacritic"]), ("93%", "71"))

    def test_missing_scores_stay_empty(self):
        feed, _ = run(Fake())
        m = feed["nowPlaying"][1]    # OMDb says N/A for everything
        self.assertEqual((m["ratings"]["imdb"], m["ratings"]["rottenTomatoes"], m["ratings"]["metacritic"]), (None, None, None))

    def test_coming_soon_never_asks_omdb(self):
        f = Fake(); run(f)
        asked = [u for u in f.calls if "omdbapi" in u]
        self.assertEqual(len(asked), 2)   # only the two films in theaters

    def test_recent_scores_are_reused_not_refetched(self):
        feed, _ = run(Fake())
        f2 = Fake()
        feed2, used = run(f2, prev=feed)
        self.assertEqual(used, 1)   # the film with no scores is retried; the scored film is reused
        self.assertEqual(feed2["nowPlaying"][0]["ratings"]["rottenTomatoes"], "93%")

    def test_old_scores_are_refreshed(self):
        feed, _ = run(Fake())
        feed["nowPlaying"][0]["ratingsUpdated"] = "2026-12-18T00:00:00+00:00"
        f2 = Fake(); _, used = run(f2, prev=feed)
        self.assertEqual(used, 2)

    def test_quota_exhausted_keeps_earlier_scores(self):
        feed, _ = run(Fake())
        feed["nowPlaying"][0]["ratingsUpdated"] = "2026-12-18T00:00:00+00:00"
        limit = {"tt0000001": {"Response": "False", "Error": "Request limit reached!"}, "tt0000002": {"Response": "False", "Error": "Request limit reached!"}}
        feed2, used = run(Fake(omdb=limit), prev=feed)
        self.assertEqual(used, 1)   # stops after the first refusal
        self.assertEqual(feed2["nowPlaying"][0]["ratings"]["rottenTomatoes"], "93%")

    def test_no_omdb_key_still_lists_films(self):
        feed, used = run(Fake(), omdb="")
        self.assertEqual(used, 0)
        self.assertEqual(len(feed["nowPlaying"]), 2)
        self.assertIsNone(feed["nowPlaying"][0]["ratings"]["imdb"])
        self.assertIsNone(feed["credits"]["scores"])


class Main(unittest.TestCase):
    def go(self, fake, env, prev=None):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td); out = td / "out" / "movies.json"; pv = td / "previous.json"
            if prev is not None:
                pv.write_text(json.dumps(prev))
            rc = movies.main(["--previous", str(pv), "--out", str(out)], env=env, get=fake, sleep=lambda s: None, now=NOW)
            return rc, (json.loads(out.read_text()) if out.exists() else None)

    def test_writes_feed(self):
        rc, out = self.go(Fake(), {"TMDB_API_KEY": "k", "OMDB_API_KEY": "o"})
        self.assertEqual(rc, 0); self.assertEqual(len(out["nowPlaying"]), 2)

    def test_no_key_writes_nothing_without_a_previous_file(self):
        rc, out = self.go(Fake(), {})
        self.assertEqual((rc, out), (0, None))

    def test_no_key_keeps_previous(self):
        good, _ = run(Fake())
        rc, out = self.go(Fake(), {}, prev=good)
        self.assertEqual((rc, out["generatedAt"]), (0, good["generatedAt"]))

    def test_tmdb_failure_keeps_previous_and_does_not_crash(self):
        good, _ = run(Fake())
        rc, out = self.go(Fake(fail_tmdb=True), {"TMDB_API_KEY": "k"}, prev=good)
        self.assertEqual((rc, out["generatedAt"]), (0, good["generatedAt"]))

    def test_tmdb_failure_without_previous_writes_nothing(self):
        rc, out = self.go(Fake(fail_tmdb=True), {"TMDB_API_KEY": "k"})
        self.assertEqual((rc, out), (0, None))


class Safety(unittest.TestCase):
    def test_error_text_never_contains_the_key(self):
        e = movies.ApiError(401, "request")
        self.assertNotIn("http", str(e))

    def test_bearer_token_used_for_long_tokens(self):
        seen = {}
        def get(url, headers=None):
            seen["url"], seen["h"] = url, headers; return {"results": [], "total_pages": 1}
        movies.Tmdb("eyJhbGciOi.long.token", get, lambda s: None).listing("now_playing", 1)
        self.assertNotIn("api_key", seen["url"]); self.assertTrue(seen["h"]["Authorization"].startswith("Bearer "))
        movies.Tmdb("shortkey", get, lambda s: None).listing("now_playing", 1)
        self.assertIn("api_key=shortkey", seen["url"])

    def test_bad_poster_path_is_dropped(self):
        r = movies.movie_record(tm(9, "X", "2026-12-01"), {"poster_path": "//evil.example/x.jpg"})
        self.assertIsNone(r["poster"])


if __name__ == "__main__":
    unittest.main()
