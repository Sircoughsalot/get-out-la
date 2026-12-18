LA TO DO — Netlify Drop website
================================
Version 3.0 | Bubblegum & Turquoise Stamped Zine edition

QUICK START (no account keys, build tools, or installation needed)
1. Extract LA-To-Do-Bubblegum-Stamped-Zine-Green-Flash-Netlify.zip.
2. Open index.html in the extracted folder to preview the website locally.
3. Open https://app.netlify.com/drop and drag in the extracted
   folder (the one containing index.html).
4. Netlify provides a shareable URL. Rename the project in Netlify if desired.
   You can also upload the zip directly if Netlify accepts it.
5. For revisions, use the same project's Deploys page and drop the updated
   folder there rather than creating a new site.

LIVE EVENT SYNOPTIC — VERSION 2.1
- This version connects to the official public REST API, not scraped calendar
  cards. It uses explicit LA-local dates converted to UTC and retrieves every
  available page in the chosen range at a conservative pace (25 listings per
  page; 20 requests per minute anonymous API limit).
- No API key, subscription, build or additional setup is required for standard
  anonymous usage. Deploy using Netlify Drop. The website first attempts a
  direct public API connection; if browser CORS prevents it, the included
  Netlify _redirects rule provides a same-origin rewrite to the same API.
  This proxy is not used to bypass upstream HTTP denials or rate limits.
- Live listings load automatically in the background on date selection. The
  main event guide has no live-update panel. If you open Update listings,
  progress shows the number retrieved versus the API-reported total. Longer ranges may take several minutes;
  a week can be substantially larger than one day. There is no arbitrary
  display cap. Stop and Refresh live are available; rate-limit errors are
  displayed rather than retried aggressively.
- Exact duplicate performances are combined while distinct dates and times
  remain separate. Other researched/imported sources are preserved. Old
  Synoptic seed rows for a range are replaced only after complete API retrieval.
  Use the Event source filter to display Event Synoptic only.
- API source attribution and provider ticket redirects are retained. Low
  confidence, sold-out and cancelled/delisted flags are visible when supplied.
  Source confidence does not mean independent venue verification.
- Complete results are cached for 30 minutes in the current browser. Changing
  the date range requests the new range. Source changes during pagination,
  missing/duplicate rows, server failures, and quota errors prevent a claim of
  completeness. The audit indicates whether the API was fully retrieved.
- API documentation: https://eventsynoptic.com/developers
- Anonymous API limits: 20 requests/minute and 500/day per IP; the upstream
  provider may change or enforce quotas. A popular public website may require
  higher-tier API access and its own backend. No secret API key belongs in the
  public files. The direct API and pagination were verified; actual Netlify
  deployment/CORS proxy behavior has not been tested on a hosted domain.
- Local file previews may fall back to the bundled launch snapshot if external
  browser requests are blocked. Netlify deployment is recommended.

WHAT IS INCLUDED
- Full 131-attraction list, all eleven original categories.
- 157 source URLs, including the master roster and added recurring venues;
  due to ongoing changes, the supplemental URLs should be checked periodically.
- 20 individually tracked mandatory theaters, including Zombie Joe's.
- Eight event categories, price ranges, local date presets including Friday
  through Sunday, custom date range, search and filters.
- 88 researched performances/outings for Dec 17–20, 2026. This is a launch
  snapshot, not an exhaustive daily event inventory. Ticket prices and
  schedules can change. The site labels unverified fields and fallback links.
- Expandable lists, inline descriptions, source audit, map links and saved
  events/places. Bookmarks are stored only in your browser.

UPDATING EVENTS (IMPORTANT)
Event Synoptic is now loaded directly from its official public API while the site is open. A static Netlify Drop site still cannot independently crawl the other third-party websites in the background, bypass access restrictions, or perform ChatGPT research. The website does not invent events for uncovered dates.

Option A — easiest: ChatGPT-assisted research and import
1. Select a date range on the main page.
2. Click Update listings, then Copy research prompt.
3. Paste that prompt in a new ChatGPT conversation and request the JSON file.
   The prompt includes every source, the 20 mandatory theaters, exact categories
   and the expected feed schema.
4. Save the resulting events.json to your device and use Choose JSON file on
   the site to view it immediately. The site validates and deduplicates it.
   This import affects only that browser.
5. To publish the fresh data for every visitor, replace the folder's
   assets/events.json with the reviewed file and redeploy the same folder.
   The browser-imported snapshot takes precedence until restored or cleared:
   click Restore included launch feed to use the current published JSON.

Option B — hosted event feed
Connect a public HTTPS URL serving the same JSON structure with permissive
CORS headers. The site's Update listings panel will check it on load and every
10 minutes while open, retaining existing data if a refresh fails. The server
generating that JSON must be configured separately. Do not put secret API keys
in public website files. The URL is stored in the browser, so to configure it
for all visitors set publicFeedUrl in assets/config.json to the hosted HTTPS
feed URL, then redeploy the folder. A visitor's explicit connection setting
overrides that default. The default is blank.

Option C — optional local metadata collector (advanced)
tools/refresh_feed.py is a Python 3.11+ utility that can read public JSON-LD
metadata from approved source pages after checking robots.txt. It does not
scrape login-protected sites, bypass errors, interpret arbitrary layouts, or
follow event links. It gives an honest partial audit, skips ambiguous locations,
and requires manual review. Review website terms and permissions before use.
Run, from the website folder:
    python tools/refresh_feed.py --allow-scan --source thenewbev.com
To run on every roster URL (only after permission review):
    python tools/refresh_feed.py --allow-scan
It writes assets/events-new.json, not the published feed. Inspect the results,
verify each event, reconcile missing calendar coverage, then import or replace
assets/events.json. A scheduled job on your own computer/server can run this
utility, but do not publish unreviewed results or assume a scan is exhaustive.
Python is NOT required to run the website.

FILES
index.html               website shell
assets/style.css         responsive design
assets/app.js            filtering, sorting, accordions, saves, imports
assets/synoptic.js       paginated Event Synoptic public API client
_redirects               optional same-origin Netlify API proxy
assets/directory.json    all sources, categories, attractions, theater list
assets/events.json       publishable event feed
assets/config.json       optional public HTTPS feed configuration
assets/launch-data.js    fallback original snapshot for offline file preview
tools/refresh_feed.py    optional partial structured-data collector

FEED FORMAT
See assets/events.json for a real example. Categories must match the exact
eight strings in assets/directory.json. Each event requires title, date,
venue and category. Date must be YYYY-MM-DD in LA local time. Use price
null when unknown; use zero only when verified free. Price brackets use lowest
advertised amount. linkType must be event or calendar. audit[].id matches a
source ID in directory.json; status is checked, partial, inaccessible, or
not-checked. venueAudit[].name matches mandatory theatre names, not domains.
No audit item is interpreted as NOT CHECKED, not as zero events. Do not claim
checked if only one source landing page or partial calendar was read.
The map links use verified addresses when supplied and searchable venue names
otherwise, rather than inventing pin coordinates.

The complete directory comes from the original Master Configuration v1.1 and
later instructions. Directory entries are not a current endorsement of opening
status, hours, admission or official web addresses. Some entries use an official
site lookup instead of an unverified URL. No permanent film-theater category.

For a fully automated, comprehensive event aggregator, the next step is a
hosted ingestion service with individual source adapters, legitimate API
credentials where available, scheduling, editorial verification, and a durable
event database. The standalone Netlify Drop version now integrates Event Synoptic directly, but does not promise comprehensive automation of the other source calendars without the required external service.


VISUAL EDITION: BUBBLEGUM & TURQUOISE PUNK ZINE
Same event data, directory and Event Synoptic integration as the original package. The new stylesheet and headline provide the design update. Deploy this ZIP by extracting it and dragging the extracted website folder onto your existing Netlify project deploy area. No new feed or data service has been added.

FINAL APPROVED VISUAL EDITION
The stamped GET OUT, LA! headline uses the original user-provided glyph artwork. The headline has larger, spaced tiles with a small comma, and there is no tagline. Bright pink and turquoise banner graphics, handwritten marker-style headings, and legible event details match the approved mockup. The font and stamp sheet are included locally. All existing source snapshots, event directory, filters, audit and live Synoptic integration remain unchanged.

SUNSET LOADING INDICATOR
The small sun and palm illustration above the event list follows actual API pagination progress for the selected dates. It reaches the sunset endpoint only when enabled requests finish successfully. Partial, stopped or failed requests show available listings without declaring a successful completion. The detailed snapshot notice is no longer displayed on the main guide; snapshot dates and coverage remain available in Sources & audit. The original site data and Synoptic request behavior are preserved.

GREEN FLASH UPDATE
The larger sunset scene has a stylized palm tree, ocean, clouds, birds and a green flash as the sun disappears on successful completion. Motion and the flash are skipped if reduced motion is enabled. The four homepage statistic boxes are replaced by a single Matching Events counter beneath the illustration; it updates when the selected filters or loaded event data change. No event sources or records were modified.

ASTRONOMY UPDATE — December 17, 2026
The Griffith Observatory permanent listing now includes its regular Tue–Fri
and Sat–Sun Samuel Oschin Planetarium schedule, film names, durations, verified
ticket prices, on-site buying guidance, address, operating hours and official
daily-programs link. The current timetable is a verified snapshot (not live).
The Observatory is closed Mondays; holidays/special programs may differ.
To independently refresh the timetable from its official public showtime tables,
review source terms, then run:
    python tools/refresh_planetarium.py --allow-scan --dry-run
    python tools/refresh_planetarium.py --allow-scan
Review durations, prices and hours separately, then redeploy the folder.

Date-specific star parties appear in Sports, outdoors & recreation, not as
daily permanent events. Netlify-hosted browser sessions automatically check
the Observatory's public JSON event calendar (category 43), Star Party Silver
Lake's public homepage and Cosmic Happenings blog section JSON, and the Los
Angeles Astronomical Society's public Night Sky Network calendar. Exact
dated records are merged into the selected range and the event count updates.
The astronomy APIs are called only on date changes, refresh requests, or
periodic refresh while the event view is open. Direct public source pages
and per-event links are retained; no third-party scripts are executed. The
Netlify rewrites are needed for two public endpoints that do not return
cross-origin access headers. Local file preview uses the included snapshot.
The official Observatory calendar and the Silver Lake organizer's dated
announcements have priority. LAAS-only dates are marked as needing organizer
confirmation, not automatically assumed to recur. The Dec 17 and Dec 31
Silver Lake club listings have conflicting/uncertain details; check the
organizer before attending. When an endpoint fails, the saved data is
retained and the source audit shows the refresh failure. Changes to external
page templates, API restrictions or Netlify proxy behavior may require
adapter updates. No live Netlify deployment has been made or tested here.

HAPPY HOURS UPDATE — December 17, 2026
New Happy Hours navigation tab and citywide tracked-venue counter. The number
counts distinct venues whose published recurring happy-hour window includes
the current Los Angeles local time. It refreshes every 15 seconds, including
while browsing the Events view, handles multiple windows, midnight, daylight
saving time, and known date-specific closures. "Active Now" is the default;
"Today" includes earlier and later windows, and "All Schedules" shows every
tracked venue. Neighborhood and text search narrow the cards, not the
citywide counter. The original event counter and astronomy integrations remain
separate and unchanged.

This release includes 41 venue schedules in 21 neighborhoods, checked against
public sources on December 17, 2026. The counter is a calculation from posted
weekly hours, not confirmation that each bar is actually serving a promotion
at that instant. The source and venue map links are included for verification.
Holiday, sporting event, private-party, and last-minute exceptions may differ.
Known closures are excluded by service date, including overnight windows.

To update schedules, edit or replace assets/happy-hours.json with the same
schema (id, name, area, address, url, menuUrl, windows [{days,start,end}],
deal, note, closedDates, checked). Sunday = 0 to Saturday = 6; start and end
are 24-hour local HH:MM. An end earlier than the start denotes an overnight
window. Each venue is counted once even if windows overlap. Keep the top-level
verified date current and synchronize assets/happy-hours-data.js, which is the
bundled fallback for opening index.html locally. Hosted visitors fetch the
JSON. The site does not independently scrape each restaurant for changing
offers or closures; source review and redeployment are required for new
schedules. No new backend or API key is required.

CLEAN HOMEPAGE UPDATE
The public Event source selector and Sources & Audit page have been removed.
All supported calendars, event links, underlying feed/audit metadata, date,
category, budget and search filtering remain available internally as before.
Old #sources bookmark URLs return to the Events page. The Happy Hours panel
is now directly under the GET OUT, LA banner on the Events homepage, showing
the live scheduled-active count and up to three current (or upcoming) venues.
The full Happy Hours directory is accessible from both that panel and the
main navigation. Its schedules and count calculations are unchanged.
If a previous deployment remains visible after uploading the new extracted
folder, hard-refresh the deployed page.

EVENT VIEW NAVIGATION
- Events by $$$ retains the original price tiers and categories.
- All Events groups the same dated events by category, without price tiers.
- Both views have the same date, search, category and optional budget filters; prices remain visible on individual event cards. The event feed, live loading, saved items and permanent attractions are shared.
- Choose either link in the top navigation or the GET OUT, LA! banner. The URL hashes #events and #all-events open their corresponding views directly.


AUTOMATED INGESTION (added December 17, 2026) — NOT ACTIVE UNTIL YOU DEPLOY IT
- ingest/ + .github/workflows/refresh-feed.yml build a validated events.json for the roster on a schedule and
  host it for the site's existing publicFeedUrl (Option B above). See ingest/README.md for setup and for exactly
  which pieces are tested versus candidates. The site files themselves (UI, live Synoptic, astronomy, happy hours,
  loading animation, permanent attractions) are unchanged; assets/config.json still ships blank.
- ingest/manual/batch-2026-12-17.json holds 12 researched Dec 17 records (New Beverly, Vista, Largo, 19hz rows).
- Only three site-specific adapters exist so far (New Beverly, Vista, Largo; untested on live pages); every other
  roster source uses a generic public-JSON-LD reader that can only report 'partial' or 'inaccessible'.
