"""Clutch time in the lineup layer: the last five minutes of the fourth quarter or an overtime with the margin at five or less.

One synthetic game. A2 scores in Q1 (2-0), B2 ties it at 6:40 of Q4 (2-2, not clutch yet). At 5:00 A6 comes in for A1, so the second
stint starts exactly when clutch time does (t0 2100, margin0 0) and A1 gets none of it. Then, all clutch: A3 three (5-2), B3 free
throw (5-3), A4 three at 1:40 (8-3, clutch because the margin was 2 before it), A5 two at 0:50 (10-3, margin 5 before it). With the
margin at 7 the clock stops counting until B4's basket at 0:20 brings it back to 5 (that basket itself is not clutch); the last
20 seconds are clutch again. So: 250 + 20 = 270 clutch seconds, club A 8 clutch points, club B 1, A6 on for all of it at +7.

usage: python tests/test_clutch.py
"""
import json
import os
import shutil
import subprocess
import sys
import duckdb

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEASON = "TESTC"
W = os.path.join(ROOT, "warehouse", SEASON)
shutil.rmtree(W, ignore_errors=True)
os.makedirs(W)

events, seq = [], 0


def ev(period, playtype, club=None, player=None, clock_sec=None):
    global seq
    seq += 1
    events.append({"game": 1, "seq": seq, "period": period, "club": club, "player": player, "playtype": playtype, "clock_sec": clock_sec, "minute": None})


for per in (1, 2, 3, 4):
    ev(per, "BP")
    if per == 1:
        ev(1, "2FGM", "AAA", "A2", 540)
    if per == 4:
        ev(4, "2FGM", "BBB", "B2", 400)
        ev(4, "OUT", "AAA", "A1", 300)
        ev(4, "IN", "AAA", "A6", 300)
        ev(4, "3FGM", "AAA", "A3", 200)
        ev(4, "FTM", "BBB", "B3", 150)
        ev(4, "3FGM", "AAA", "A4", 100)
        ev(4, "AS", "AAA", "A6", 100)
        ev(4, "2FGM", "AAA", "A5", 50)
        ev(4, "2FGM", "BBB", "B4", 20)
    ev(per, "EP")
ev(4, "EG")
box = [{"game": 1, "club": "AAA", "player": p, "starter": p != "A6", "minutes": m} for p, m in [("A1", 35.0), ("A2", 40.0), ("A3", 40.0), ("A4", 40.0), ("A5", 40.0), ("A6", 5.0)]]
box += [{"game": 1, "club": "BBB", "player": p, "starter": True, "minutes": 40.0} for p in ("B1", "B2", "B3", "B4", "B5")]
games = [{"game": 1, "home": "AAA", "away": "BBB", "played": True}]

con = duckdb.connect()
for name, rs in (("events", events), ("box", box), ("games", games)):
    tmp = os.path.join(W, name + ".json")
    json.dump(rs, open(tmp, "w"))
    con.execute(f"copy (select * from read_json_auto('{tmp}')) to '{os.path.join(W, name + '.parquet')}' (format parquet)")
    os.remove(tmp)

r = subprocess.run([sys.executable, os.path.join(ROOT, "lineups.py"), SEASON], capture_output=True, text=True)
print(r.stdout.strip() or r.stderr.strip())
ok = r.returncode == 0
if ok:
    q = lambda s: con.execute(s.replace("{W}", W)).fetchall()
    stA = q("select stint, t0, margin0, sec from read_parquet('{W}/stints.parquet') where club = 'AAA' order by stint")
    cs = dict(q("select club, sum(sec) from read_parquet('{W}/clutch_stints.parquet') group by 1"))
    cpts = dict(q("select club, sum(pts) from read_parquet('{W}/clutch_stints.parquet') group by 1"))
    pl = {p: (s, pm, pts, ast) for p, s, pm, pts, ast in q("select player, sec, pm, pts, ast from read_parquet('{W}/clutch_players.parquet')")}
    checks = [
        ("stints carry their start (t0) and the margin then (margin0)", stA == [(0, 0, 0, 2100), (1, 2100, 0, 300)]),
        ("270 clutch seconds for both clubs", cs == {"AAA": 270, "BBB": 270}),
        ("clutch points: the basket from 5 to 7 counts, the one from 7 to 5 does not", cpts == {"AAA": 8, "BBB": 1}),
        ("A1, subbed out as clutch time began, has no clutch line", "A1" not in pl),
        ("A6 on for all of it at +7, with his assist", pl.get("A6") == (270, 7, 0, 1)),
        ("A3 and A4 have their threes, B4's late basket is not clutch", pl.get("A3", (0,) * 4)[2] == 3 and pl.get("A4", (0,) * 4)[2] == 3 and pl.get("B4", (0, 0, 0, 0))[2] == 0),
    ]
    for name, passed in checks:
        print(("PASS " if passed else "FAIL ") + name)
        ok = ok and passed
shutil.rmtree(W, ignore_errors=True)
print("ALL PASS" if ok else "FAILED")
sys.exit(0 if ok else 1)
