import unittest
from datetime import datetime, timezone, timedelta
from tools.refresh_sports_scores import (
    Client, refresh, normalized, pick_games, league_season, utcstamp, season_record, regular_season_games
)

NOW = datetime(2026, 12, 20, 20, tzinfo=timezone.utc)
DODGERS, LAKERS, CLIPPERS, RAMS, CHARGERS = [
    {"id": i, "name": n, "abbreviation": a, "full_name": f"Los Angeles {n}"}
    for i, n, a in [(14,"Dodgers","LAD"),(15,"Lakers","LAL"),(13,"Clippers","LAC"),
                    (23,"Rams","LAR"),(24,"Chargers","LAC")]
]
OTHER = {"id": 50, "name": "Other", "abbreviation": "OTH", "full_name": "Other City"}
def game(id_, league, team, day, state, own=10, opp=8, home=True):
    h, a = (team, OTHER) if home else (OTHER, team)
    hs, vs = (own, opp) if home else (opp, own)
    g = {"id": id_, "date": day, "status_state": state, "home_team": h}
    if league == "mlb":
        g.update(away_team=a, home_team_data={"runs":hs}, away_team_data={"runs":vs}, season_type="regular")
    else:
        g.update(visitor_team=a, home_team_score=hs, visitor_team_score=vs, season_type=2 if league=="nfl" else "regular")
    return g

class API:
    def __init__(self):
        self.calls=[]; self.fail=set()
        self.games={
            "mlb":[game(10,"mlb",DODGERS,"2026-10-28T01:05:00Z","final",6,3,False)],
            "nba":[game(20,"nba",LAKERS,"2026-12-18T03:00:00Z","final",111,108),
                   game(21,"nba",CLIPPERS,"2026-12-19T03:00:00Z","final",103,112),
                   game(22,"nba",LAKERS,"2026-12-20T19:00:00Z","in_progress",50,55),
                   game(23,"nba",LAKERS,"2026-12-22T03:00:00Z","scheduled",None,None)],
            "nfl":[game(30,"nfl",RAMS,"2026-12-13T20:00:00Z","final",21,14),
                   game(31,"nfl",CHARGERS,"2026-12-14T01:00:00Z","final",17,17)]
        }
        self.teams={"mlb":[DODGERS],"nba":[LAKERS,CLIPPERS],"nfl":[RAMS,CHARGERS]}
    def list(self, league, resource, params):
        self.calls.append((league,resource,params))
        if league in self.fail: raise OSError("fixture outage")
        if resource=="teams": return self.teams[league]
        rows=self.games[league]
        rows=[g for g in rows if g["date"][:10] in params.get("dates[]",[]) or "seasons[]" in params]
        if "season_type" in params:
            rows=[g for g in rows if g.get("season_type")==params["season_type"]]
        if "season_types[]" in params:
            rows=[g for g in rows if g.get("season_type") in params["season_types[]"]]
        if "team_ids[]" in params:
            rows=[g for g in rows if any(g.get(k,{}).get("id") in params["team_ids[]"] for k in ("home_team","visitor_team","away_team"))]
        return rows

class TestScores(unittest.TestCase):
    def test_mlb_away_and_la_date(self):
        row=normalized(game(1,"mlb",DODGERS,"2026-10-29T02:00:00Z","final",4,2,False),"mlb",14,NOW)
        self.assertEqual((row["score"],row["opponentScore"],row["day"],row["home"]),(4,2,"2026-10-28",False))
    def test_no_scheduled_or_invalid_scores_as_final(self):
        bad=game(2,"nba",LAKERS,"2026-12-20T02:00:00Z","final",None,2)
        scheduled=game(3,"nba",LAKERS,"2026-12-22T02:00:00Z","scheduled",None,None)
        future=game(4,"nba",LAKERS,"2026-12-22T02:00:00Z","final",2,3)
        cancelled=game(5,"nba",LAKERS,"2026-12-20T02:00:00Z","canceled",2,3)
        rows=pick_games([bad,scheduled,future,cancelled],"nba",15,NOW)
        self.assertIsNone(rows["last"]);self.assertEqual(rows["next"]["id"],3)
    def test_correct_last_and_doubleheader(self):
        rows=[game(99,"mlb",DODGERS,"2026-08-01T19:00:00Z","final"),
              game(1,"mlb",DODGERS,"2026-08-02T02:00:00Z","final",4,5)]
        self.assertEqual(pick_games(rows,"mlb",14,NOW)["last"]["id"],1)
    def test_refresh_season_fallback_and_all_teams(self):
        api=API();result,errors,count=refresh(api,{},NOW)
        self.assertEqual((errors,count),([],5))
        self.assertEqual(result["teams"]["dodgers"]["last"]["score"],6)
        self.assertEqual(result["teams"]["lakers"]["last"]["score"],111)
        self.assertEqual(result["teams"]["lakers"]["live"]["score"],50)
        self.assertEqual(result["teams"]["lakers"]["next"]["id"],23)
        self.assertEqual(result["teams"]["chargers"]["last"]["score"],17)
        self.assertTrue(any(league=="mlb" and "seasons[]" in params for league,_,params in api.calls))
        api.calls.clear()
        result2,errors,count=refresh(api,result,NOW+timedelta(minutes=5))
        self.assertEqual(len(api.calls),3)
        self.assertEqual(result2["teams"]["dodgers"],result["teams"]["dodgers"])
        self.assertNotEqual(result2["teams"]["lakers"]["checkedAt"],result["teams"]["lakers"]["checkedAt"])
        api.games["nba"]=[g for g in api.games["nba"] if g["id"]!=22]
        result3,_,_=refresh(api,result2,NOW+timedelta(minutes=10))
        self.assertIsNone(result3["teams"]["lakers"]["live"])
        self.assertEqual(result3["teams"]["lakers"]["last"]["id"],20)
    def test_outage_preserves_previous_league(self):
        api=API();saved,_,_=refresh(api,{},NOW);api.fail={"nba"}
        new,errors,count=refresh(api,saved,NOW+timedelta(minutes=5))
        self.assertEqual(count,3);self.assertEqual(len(errors),1)
        self.assertEqual(new["teams"]["lakers"],saved["teams"]["lakers"])
        api.fail={"nba","nfl","mlb"}
        new,errors,count=refresh(api,saved,NOW+timedelta(hours=1))
        self.assertEqual(count,0);self.assertEqual(new,saved)
    def test_season_boundaries(self):
        self.assertEqual(league_season("nba",datetime(2027,1,1).date()),2026)
        self.assertEqual(league_season("nfl",datetime(2027,2,1).date()),2026)
        self.assertEqual(league_season("mlb",datetime(2027,2,1).date()),2027)
    def test_pagination(self):
        c=Client("test-key")
        calls=[]
        def fake(path,params):
            calls.append(params)
            return {"data":[{"id":1}],"meta":{"next_cursor":8}} if "cursor" not in params else {"data":[{"id":2}],"meta":{}}
        c.request=fake
        self.assertEqual(c.list("nba","games",{"team_ids[]":[15,13]}),[{"id":1},{"id":2}])
        self.assertEqual(calls[1]["cursor"],8)
    def test_record_counts_completed_regular_games_once(self):
        api=API()
        out,errors,count=refresh(api,{},NOW)
        self.assertEqual((errors,count),([],5))
        self.assertEqual(out["teams"]["lakers"]["record"]["wins"],1)
        self.assertEqual(out["teams"]["clippers"]["record"]["losses"],1)
        self.assertEqual(out["teams"]["chargers"]["record"]["ties"],1)
        win=game(100,"nba",LAKERS,"2026-12-01T19:00:00Z","final",100,90)
        cup={**win,"id":101,"season_type":"ist","ist_stage":"West Quarterfinal"}
        champ={**cup,"id":102,"ist_stage":"Championship"}
        playoff={**win,"id":103,"season_type":"playoffs"}
        record=season_record([win,win,cup,champ,playoff],"nba",15,2026,NOW)
        self.assertEqual((record["wins"],record["losses"],record["ties"]),(2,0,0))
    def test_record_refresh_after_new_final(self):
        api=API();old,_,_=refresh(api,{},NOW)
        api.games["nba"].append(game(41,"nba",LAKERS,"2026-12-20T19:30:00Z","final",120,111))
        new,errors,count=refresh(api,old,NOW+timedelta(minutes=5))
        self.assertEqual((errors,count),([],5))
        self.assertEqual(new["teams"]["lakers"]["record"]["wins"],2)
        self.assertEqual(new["teams"]["clippers"]["record"],old["teams"]["clippers"]["record"])
    def test_preseason_excluded(self):
        g=game(1,"mlb",DODGERS,"2026-03-01T21:00:00Z","final")
        g["season_type"]="spring_training"
        self.assertIsNone(normalized(g,"mlb",14,NOW))

if __name__ == "__main__":
    unittest.main()
