"""Playoff race forecast (forecast.py): Elo is zero-sum and favours upsets, the simulation's odds add up to six and ten
places, ties on wins go to the record among the tied clubs, and the season build agrees with the games table.
usage: python tests/test_forecast.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import forecast  # noqa: E402

g = lambda h, a, hs, as_, rnd=1: {"home": h, "away": a, "home_score": hs, "away_score": as_, "round": rnd, "phase": "RS", "played": True}

# Elo moves points from loser to winner and nothing else; an away upset moves more than a home favourite's win of the same size
r = {"A": 1500, "B": 1500}
forecast.update(r, g("A", "B", 80, 70))
assert abs(sum(r.values()) - 3000) < 1e-9 and r["A"] > 1500, r
home_win = r["A"] - 1500
r = {"A": 1500, "B": 1500}
forecast.update(r, g("A", "B", 70, 80))
assert 1500 - r["A"] > home_win, (r, home_win)

# a new season keeps CARRY of the distance from 1500
assert forecast.carry({"A": 1600}) == {"A": 1500 + forecast.CARRY * 100}

# head-to-head beats point difference: five clubs on two wins, then X and Y on one; Y beat X by a point, X won its other
# game by 50, so X has the better point difference but Y takes sixth place
S = ["S1", "S2", "S3", "S4", "S5"]
played = [g(c, "Z", 80, 70) for c in S] + [g(c, "T", 80, 70) for c in S] + [g("Y", "X", 71, 70), g("X", "Z", 110, 60)]
o = forecast.simulate({}, S + ["X", "Y", "Z", "T"], played, [], n=1, sigma=0)
assert o["Y"][0] == 100 and o["X"][0] == 0 and o["X"][1] == 100, o
assert sum(v[0] for v in o.values()) == 600 and sum(v[1] for v in o.values()) == 900, o   # nine clubs: six places, all nine in the top ten
assert o["X"][2] == 1 and o["S1"][3] == 2, o

# one game left: its odds follow the two ratings (mean wins is rounded to a tenth)
o = forecast.simulate({"A": 1700, "B": 1300}, ["A", "B"], [], [("A", "B")], n=4000, sigma=0)
assert abs(o["A"][2] - forecast.p_home(1700, 1300)) < 0.06, o

# the season build: odds add up to six and ten places, mean wins to the season's games, Elo ratings average 1500 or so
f = forecast.build("E2026")
if f:
    o = f["odds"]
    assert len(o) == 20, len(o)
    assert abs(sum(v[0] for v in o.values()) - 600) < 1, sum(v[0] for v in o.values())
    assert abs(sum(v[1] for v in o.values()) - 1000) < 1, sum(v[1] for v in o.values())
    assert all(v[1] >= v[0] for v in o.values())
    games = forecast.load("E2026")
    rs = [x for x in games if x["phase"] == "RS"]
    assert abs(sum(v[2] for v in o.values()) - len(rs)) < 1, (sum(v[2] for v in o.values()), len(rs))
    assert all(v[3] == 38 for v in o.values()), [v[3] for v in o.values()]
    # a club's mean wins is never below the wins it already has
    won = {}
    for x in rs:
        if x["played"]:
            w = x["home"] if x["home_score"] > x["away_score"] else x["away"]
            won[w] = won.get(w, 0) + 1
    assert all(o[c][2] >= won.get(c, 0) for c in o)
    # the same data gives the same odds (fixed seed), so a rebuild without new games changes nothing on the page
    assert forecast.build("E2026") == f
print("forecast ok")
