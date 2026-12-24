"""Read BALLDONTLIE's documented Games API; publish a small, key-free score snapshot.
Only regular-season/postseason games. Keep final scores on temporary provider failure.
"""
import argparse
from collections import deque
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

BASE = "https://api.balldontlie.io"
TEAMS = {"mlb": {"dodgers": "Dodgers"}, "nba": {"lakers": "Lakers", "clippers": "Clippers"},
         "nfl": {"rams": "Rams", "chargers": "Chargers"}}
PATHS = {"mlb": "/mlb/v1", "nba": "/v1", "nfl": "/nfl/v1"}
LA = ZoneInfo("America/Los_Angeles")
SCHEMA = 1
HEARTBEAT = timedelta(hours=2)
RECORD_REFRESH = timedelta(hours=6)
RECORD_RETRY = timedelta(minutes=30)
GAME_LIMITS = {"mlb": 162, "nba": 82, "nfl": 17}


def utcstamp(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_time(value):
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else None
    except ValueError:
        return None


def game_time(game):
    dt = parse_time(game.get("datetime")) or parse_time(game.get("date"))
    if dt:
        return utcstamp(dt)
    # NBA may supply just the game date; don't invent a tip-off time.
    try:
        return datetime.strptime(game["date"], "%Y-%m-%d").date().isoformat()
    except (KeyError, TypeError, ValueError):
        return None


def game_date(value):
    dt = parse_time(value)
    return dt.astimezone(LA).date().isoformat() if dt else value


def game_state(game):
    state = game.get("status_state")
    if state:
        return state
    # Older responses: recognize only unequivocal states, never infer from score.
    return {"FINAL": "final", "STATUS_FINAL": "final", "STATUS_IN_PROGRESS": "in_progress",
            "STATUS_SCHEDULED": "scheduled"}.get(str(game.get("status", "")).upper(), "unknown")


def valid_score(n):
    return type(n) is int and 0 <= n <= 999


def normalized(game, league, team_id, now):
    if league == "mlb" and game.get("season_type") == "spring_training":
        return None
    if league == "nba" and game.get("season_type") == "preseason":
        return None
    if league == "nfl" and game.get("season_type") in (1, "1", "preseason"):
        return None
    state = game_state(game)
    if state not in {"final", "in_progress", "scheduled"}:
        return None
    date = game_time(game)
    if not date:
        return None
    start = parse_time(date)
    today = now.astimezone(LA).date().isoformat()
    day = game_date(date)
    if state != "scheduled" and (day > today or (start and start > now + timedelta(minutes=5))):
        return None
    if state == "scheduled" and (day < today or (start and start < now - timedelta(hours=1))):
        return None
    home = game.get("home_team") or {}
    away = game.get("away_team" if league == "mlb" else "visitor_team") or {}
    if home.get("id") == team_id and away.get("id") != team_id:
        own_home, opponent = True, away
    elif away.get("id") == team_id and home.get("id") != team_id:
        own_home, opponent = False, home
    else:
        return None
    abbrev = opponent.get("abbreviation")
    name = opponent.get("full_name") or opponent.get("display_name") or opponent.get("name")
    if not isinstance(abbrev, str) or not abbrev or not isinstance(name, str) or not name:
        return None
    if type(game.get("id")) is not int:
        return None
    out = {"id": game["id"], "date": date, "day": day, "state": state,
           "opponent": name, "opponentAbbr": abbrev, "home": own_home}
    if state != "scheduled":
        if league == "mlb":
            hs = (game.get("home_team_data") or {}).get("runs")
            vs = (game.get("away_team_data") or {}).get("runs")
        else:
            hs, vs = game.get("home_team_score"), game.get("visitor_team_score")
        if not (valid_score(hs) and valid_score(vs)):
            return None
        out["score"], out["opponentScore"] = (hs, vs) if own_home else (vs, hs)
    return out


def pick_games(games, league, team_id, now):
    items = [r for g in games if (r := normalized(g, league, team_id, now))]
    items.sort(key=lambda r: (r["date"], r["id"]))
    return {
        "last": next((g for g in reversed(items) if g["state"] == "final"), None),
        "live": next((g for g in reversed(items) if g["state"] == "in_progress"), None),
        "next": next((g for g in items if g["state"] == "scheduled"), None),
    }


class Client:
    def __init__(self, key):
        self.key = key
        self.calls = deque()

    def request(self, path, params):
        # Free plan: at most five requests in any rolling 60 seconds.
        while self.calls and time.monotonic() - self.calls[0] >= 61:
            self.calls.popleft()
        if len(self.calls) >= 5:
            time.sleep(max(0, 61 - (time.monotonic() - self.calls[0])))
            self.calls.popleft()
        self.calls.append(time.monotonic())
        req = Request(BASE + path + "?" + urlencode(params, doseq=True),
                      headers={"Authorization": self.key, "Accept": "application/json",
                               "User-Agent": "GetOutLA-Scores/1.0"})
        with urlopen(req, timeout=30) as response:
            result = json.load(response)
        if not isinstance(result, dict) or not isinstance(result.get("data"), list):
            raise ValueError("Unexpected API response")
        return result

    def list(self, league, resource, params):
        result, seen = [], set()
        for _ in range(12):
            payload = self.request(PATHS[league] + "/" + resource, {**params, "per_page": 100})
            result.extend(payload["data"])
            cursor = (payload.get("meta") or {}).get("next_cursor")
            if cursor is None:
                return result
            if cursor in seen:
                raise ValueError("Repeated pagination cursor")
            seen.add(cursor)
            params = {**params, "cursor": cursor}
        raise ValueError("Pagination limit exceeded")


def league_season(league, today):
    # Season year = start year for NBA and NFL. MLB is the calendar year.
    threshold = {"nba": 10, "nfl": 9, "mlb": 1}[league]
    return today.year - (today.month < threshold)


def record_season(league, today):
    # Preseason belongs to the coming season, not last year's record.
    return today.year - (league != "mlb" and today.month < 7)


def regular_season_games(client, league, ids, season):
    params = {"team_ids[]": list(ids.values()), "seasons[]": [season]}
    if league == "nfl":
        return client.list(league, "games", {**params, "season_types[]": [2]})
    rows = client.list(league, "games", {**params, "season_type": "regular"})
    if league == "nba":
        # The NBA Cup counts except its championship. Some providers return
        # Cup games under both filters; season_record deduplicates game IDs.
        cup = client.list(league, "games", {**params, "season_type": "ist"})
        for game in cup:
            stage = game.get("ist_stage")
            if not isinstance(stage, str) or not stage:
                if game_state(game) == "final":
                    raise ValueError("Final NBA Cup stage unavailable")
                continue
            if stage.casefold() != "championship":
                rows.append(game)
    return rows


def season_record(games, league, team_id, season, now):
    seen = set()
    wins = losses = ties = 0
    has_schedule = False
    for game in games:
        if game.get("season", season) != season:
            continue
        phase = game.get("season_type")
        if league == "nfl" and phase not in (None, 2, "2", "regular"):
            continue
        if league == "mlb" and phase not in (None, "regular"):
            continue
        if league == "nba" and phase not in (None, "regular", "ist"):
            continue
        if game.get("postseason") is True or str(game.get("ist_stage") or "").casefold() == "championship":
            continue
        home = game.get("home_team") or {}
        away = game.get("away_team" if league == "mlb" else "visitor_team") or {}
        if team_id not in (home.get("id"), away.get("id")):
            continue
        has_schedule = True
        if game_state(game) != "final":
            continue
        row = normalized(game, league, team_id, now)
        if not row:
            # Don't silently undercount a completed game.
            raise ValueError("Unusable finalized game in season record")
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        if row["score"] > row["opponentScore"]:
            wins += 1
        elif row["score"] < row["opponentScore"]:
            losses += 1
        elif league == "nfl":
            ties += 1
        else:
            raise ValueError("Unexpected tied final")
    if not has_schedule or wins + losses + ties > GAME_LIMITS[league]:
        return None
    return {"season": season, "wins": wins, "losses": losses, "ties": ties,
            "checkedAt": utcstamp(now)}


def find_ids(client, league, known):
    needed = TEAMS[league]
    ids = {slug: known.get(slug, {}).get("apiId") for slug in needed}
    if all(type(i) is int and i > 0 for i in ids.values()):
        return ids
    teams = client.list(league, "teams", {})
    for slug, name in needed.items():
        matches = [t["id"] for t in teams if t.get("name") == name and type(t.get("id")) is int]
        if len(matches) != 1:
            raise ValueError("Unable to identify " + name)
        ids[slug] = matches[0]
    return ids


def refresh(client, previous, now):
    previous = previous if previous.get("schema") == SCHEMA else {}
    known = previous.get("teams", {})
    if not isinstance(known, dict):
        known = {}
    updated = dict(known)
    today = now.astimezone(LA).date()
    # Search the last two weeks and next two weeks; cover off-season with a
    # full-season fallback only on first load or if a team has no saved final.
    dates = [(today + timedelta(days=d)).isoformat() for d in range(-14, 15)]
    errors, successful = [], 0
    for league, names in TEAMS.items():
        try:
            ids = find_ids(client, league, known)
            params = {"team_ids[]": list(ids.values())}
            games = client.list(league, "games", {**params, "dates[]": dates})
            missing = [slug for slug, id_ in ids.items()
                       if not pick_games(games, league, id_, now)["last"] and (not known.get(slug, {}).get("last") or
                           not parse_time(known.get(slug, {}).get("checkedAt")) or
                           now - parse_time(known[slug]["checkedAt"]) > timedelta(days=13))]
            if missing:
                season = league_season(league, today)
                for yr in (season, season - 1):
                    games += client.list(league, "games", {"team_ids[]": [ids[s] for s in missing],
                                                           "seasons[]": [yr]})
                    missing = [s for s in missing if not pick_games(games, league, ids[s], now)["last"]]
                    if not missing:
                        break
            for slug, id_ in ids.items():
                old = known.get(slug, {})
                picked = pick_games(games, league, id_, now)
                # An empty or partial result must not erase the last valid final.
                # Compare by actual date, not API ordering.
                prior = old.get("last")
                if prior and (not picked["last"] or
                              (prior["date"], prior["id"]) > (picked["last"]["date"], picked["last"]["id"])):
                    picked["last"] = prior
                # Full-season fallback
                # can return the entire next schedule, which is still useful.
                entry = {"apiId": id_, **picked}
                for field in ("record", "recordAttemptAt"):
                    if field in old:
                        entry[field] = old[field]
                old_data = {k: v for k, v in old.items() if k != "checkedAt"}
                check = parse_time(old.get("checkedAt"))
                # Avoid unnecessary commits off-game: refresh heartbeat every two
                # hours; during live games update the heartbeat each run.
                entry["checkedAt"] = utcstamp(now) if (entry != old_data or not check or
                    now - check >= HEARTBEAT or entry["live"]) else old["checkedAt"]
                updated[slug] = entry
                successful += 1
            # Batch a season-wide records refresh on new finals or periodically
            # to avoid spending the Games API quota on every ticker poll.
            rec_season = record_season(league, today)
            due = []
            for slug in ids:
                old, entry = known.get(slug, {}), updated[slug]
                record = entry.get("record") or {}
                checked = parse_time(record.get("checkedAt"))
                attempt = parse_time(old.get("recordAttemptAt"))
                changed_final = record.get("lastFinalId") != (entry.get("last") or {}).get("id")
                if record.get("season") != rec_season:
                    entry.pop("record", None)
                retry_ok = not attempt or not checked or attempt <= checked or now - attempt >= RECORD_RETRY
                if not checked and attempt and now - attempt < RECORD_RETRY:
                    retry_ok = False
                if retry_ok and (record.get("season") != rec_season or not checked or
                                 now - checked >= RECORD_REFRESH or changed_final):
                    due.append(slug)
            if due:
                for slug in due:
                    updated[slug]["recordAttemptAt"] = utcstamp(now)
                    updated[slug]["checkedAt"] = utcstamp(now)
                try:
                    season_games = regular_season_games(client, league, {slug: ids[slug] for slug in due}, rec_season)
                    for slug in due:
                        value = season_record(season_games, league, ids[slug], rec_season, now)
                        prior = updated[slug].get("record") or {}
                        if value and (prior.get("season") != rec_season or
                                      sum(value[k] for k in ("wins","losses","ties")) >=
                                      sum(prior.get(k,0) for k in ("wins","losses","ties"))):
                            value["lastFinalId"] = (updated[slug].get("last") or {}).get("id")
                            updated[slug]["record"] = value
                except Exception as exc:
                    errors.append(f"{league} records: {type(exc).__name__}" +
                                  (f" HTTP {exc.code}" if hasattr(exc, "code") else ""))
        except Exception as exc:
            # Never log request headers, token, or response body.
            errors.append(f"{league}: {type(exc).__name__}" + (f" HTTP {exc.code}" if hasattr(exc, "code") else ""))
    output = {"schema": SCHEMA, "teams": updated}
    return output, errors, successful


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    key = os.environ.get("BALLDONTLIE_API_KEY", "").strip()
    if not key:
        print("Set the BALLDONTLIE_API_KEY GitHub Actions secret first.", file=sys.stderr)
        return 1
    previous = json.loads(args.output.read_text()) if args.output.exists() else {}
    result, errors, successful = refresh(Client(key), previous, datetime.now(timezone.utc))
    for e in errors:
        print(f"Score refresh warning: {e}", file=sys.stderr)
    if not successful:
        print("No league could be refreshed; previous snapshot retained.", file=sys.stderr)
        return 1
    # First-time total or partial absence is intentionally not made-up.
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temp = args.output.with_suffix(".tmp")
    temp.write_text(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    temp.replace(args.output)
    print(f"Refreshed {successful} of 5 teams; {len(errors)} league warnings.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
