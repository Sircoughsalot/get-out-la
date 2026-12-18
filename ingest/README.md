# GET OUT, LA! — feed ingester

Builds `public/events.json` (same schema the site already loads) from the 162-source roster,
plus a per-source honest audit. The website is unchanged: it picks the feed up through
`publicFeedUrl` in `assets/config.json` (polled every 10 minutes, falls back to the bundled feed).

## What is actually tested vs. a candidate
| Piece | State |
|---|---|
| Feed building, dedupe, window filter, 162-source audit, 20-venue audit, robots.txt handling | **Tested** (13 unit/end-to-end tests, fake network) |
| Output accepted by the site's own `normalizeFeed()` | **Tested** (`validate_with_site.py`, Node) |
| JSON-LD adapter (generic, all roster sources) | **Tested on fixtures only**; never run against live sites |
| New Beverly, Vista, Largo adapters | **Candidates.** Written from the pages' visible text as read on 2026-12-17; **not run against live HTML** (my sandbox cannot reach those hosts). Fixture-tested only. First live run decides. |
| ICS adapter | Tested on a fixture; no source configured (no verified .ics URL yet) |
| GitHub Actions schedule + Pages hosting | **Not deployed or run.** Nothing is "active" until you set it up and see a green run. |
| Hosted-domain CORS for Event Synoptic | Still unverified |

Statuses are never inflated: generic adapter = at most `partial` (zero events is *not* "no events");
`checked` only when a site-specific adapter parsed the whole listing through the window end; denials
(robots/HTTP) = `inaccessible`, never bypassed; no attempt = `not-checked`. Sources handled in the
browser (Event Synoptic, Griffith/astronomy) are skipped here, so no duplicate rows.

## Setup (about 10 minutes)
1. Review each source's terms/robots permissions (the run requires `--allow-scan` for that reason).
2. Create a GitHub repo and push this whole folder (`index.html`, `assets/`, `ingest/`, `.github/`).
3. Repo → Settings → Pages → Source: **GitHub Actions**. Settings → Variables → add `INGEST_CONTACT` (your email or URL).
4. Actions → "Refresh events feed" → Run workflow. Check the run is green and read `ingest-report.json`
   (inside the published site) for per-source results.
5. Put the feed URL in `assets/config.json`:
   `{"publicFeedUrl": "https://YOUR-USER.github.io/YOUR-REPO/events.json"}` and redeploy the site to Netlify.
   (GitHub Pages serves permissive CORS headers, which the browser fetch needs.)
6. The workflow then refreshes every 3 hours. GitHub disables scheduled workflows after 60 days of repo inactivity.

## Run / test locally (Python 3.11+, Node for the validator)
    python -m unittest discover -s ingest/tests
    python ingest/run.py --allow-scan --only thenewbev.com --days 14   # one source
    python ingest/run.py --allow-scan                                  # all, today..+30
    python ingest/validate_with_site.py public/events.json

## Adding coverage (the real work: one adapter per important calendar)
1. Open the source's calendar in a browser; look for an official API, `.ics`, or JSON-LD first.
2. ICS: add an entry in `sources.py` (`adapter="ics"`). JSON-LD works automatically where present.
3. Otherwise write `def mysite(src, cfg, ctx) -> Result` in `adapters.py`, register it in `ADAPTERS`,
   map it in `sources.py`, add a fixture test. Use `_finish()` for honest statuses.
4. Run `--only <id>` and read the report before trusting it. Layout changes show up as `partial`
   with "expected listing structure not found" instead of silent zeros.
Priority list: Secret Movie Club, CurationsLA, 19hz, Dynasty Typewriter, UCB, Zombie Joe's, Resident Advisor/DICE
(check their API terms), theater calendars (many use Tessitura/Ovationtix/Eventbrite widgets that need their own adapters).
Sources behind JavaScript-only rendering, CAPTCHAs, or login are out of scope; use manual research files instead.

## Manual research files
Drop feed-shaped JSON (events + audit) into `ingest/manual/` (e.g. a ChatGPT/Claude research batch).
Priority: live adapter > manual file > previously published snapshot. Rows outside the window drop automatically.
