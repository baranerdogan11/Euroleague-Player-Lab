"""Lineup layer: who was on the floor for every second of every game, from the box-score starters and the
substitution events, and what happened while they were there.

Reads the warehouse (box, games, events) and writes two Parquet tables:
  stints    one row per club per stretch of play with an unchanged five (game, club, stint): the five players,
            seconds, and both clubs' points, field-goal attempts, offensive rebounds, turnovers and free-throw
            attempts during the stretch (possessions = FGA - OREB + TOV + 0.44 FTA, the same estimate the site
            uses for pace), and where it began: t0, seconds of play before it, and margin0, the club's score minus the
            opponent's at that moment
  clutch_stints  the part of each stint played in clutch time (the last five minutes of the fourth quarter or an
            overtime with the margin at five points or less), same columns as stints without t0 and margin0
  clutch_players one row per player per game with clutch time on court: seconds, plus-minus, and his own points,
            shots, free throws, rebounds, assists, steals and turnovers in clutch time. A play counts as clutch when the
            game is in clutch time just before it, so the basket that takes the margin from 5 to 7 is a clutch basket.
  oncourt   one row per player per game: seconds on court from the reconstruction, next to the box-score minutes

Validation: every club has exactly five on the floor at every event, and each player's reconstructed seconds
agree with the box score to within a minute (a scorer's clock and a stat sheet never agree to the second).

A game whose reconstruction is more than three minutes off the box score for any player is left out of both tables
and listed in lineups_skipped.json: its play-by-play is broken (the feed has sent garbled clocks such as "24.?" right
after a final buzzer), so its lineups would be wrong. Its box score and shots still publish, and the game rejoins the
lineup layer by itself once the feed is corrected and the game is re-fetched (final games stay on refresh for 72 hours).

usage: python lineups.py E2026
"""
import json
import os
import sys
import duckdb
from parquet_io import add_to_manifest, write_parquet

SEASON = sys.argv[1] if len(sys.argv) > 1 else "E2026"
ROOT = os.path.dirname(os.path.abspath(__file__))
W = os.path.join(ROOT, "warehouse", SEASON)
con = duckdb.connect()
for t in ["box", "games", "events"]:
    con.execute(f"create view {t} as select * from read_parquet('{os.path.join(W, t + '.parquet')}')")
rows = lambda q: [dict(zip([d[0] for d in con.description], r)) for r in con.execute(q).fetchall()]

POINTS = {"2FGM": 2, "3FGM": 3, "FTM": 1}
FGA = {"2FGA", "2FGM", "3FGA", "3FGM"}
PERIOD_SEC = lambda per: 300 if per >= 5 else 600
CLUTCH_SEC, CLUTCH_MARGIN = 300, 5                 # clutch time: the last five minutes of the fourth quarter or an overtime, margin at most five
starters = {}
for r in rows("select game, club, player from box where starter"):
    starters.setdefault((r["game"], r["club"]), set()).add(r["player"])
box_min = {(r["game"], r["player"]): (r["club"], r["minutes"] or 0.0) for r in rows("select game, player, club, minutes from box")}
games = {g["game"]: (g["home"], g["away"]) for g in rows("select game, home, away from games where played")}

SKIP_MIN = 3.0                                     # minutes off the box score that mark a game's play-by-play as broken
stints, oncourt, problems, skipped = [], [], [], []
clutch_stints, clutch_players = [], []
by_game = {}
for e in rows("select * from events order by game, seq"):
    by_game.setdefault(e["game"], []).append(e)

def minute_window(period, minute):
    """Seconds remaining in the period at the start and end of the event's game minute (the feed's minute counts from 1 at
    tip-off), or None when the minute does not fall inside the period."""
    if minute is None:
        return None
    start = (period - 1) * 10 if period <= 4 else 40 + (period - 5) * 5
    k = minute - start                            # minute of the period, 1-based
    length = PERIOD_SEC(period)
    if not 1 <= k <= length // 60:
        return None
    return length - k * 60, length - (k - 1) * 60


def chronological(evs):
    """The feed's sequence numbers are not the order of play: a corrected or late-entered play keeps the clock it happened
    at but gets the next number. Order by period and clock instead, with the sequence breaking ties. An event without a
    readable clock (period markers, timeouts, garbled clocks such as "24.?") takes the clock of the event entered before
    it in the same period, or the start of its period when it is the first one; either way it is kept inside the game
    minute the feed gives it. Substitutions between periods are often entered before the previous period's end marker, so
    borrowing the last clock across periods would put them at the end of the new period."""
    out, last = [], None
    for e in evs:
        if e["playtype"] == "BP":
            cs = PERIOD_SEC(e["period"])
        elif e["playtype"] in ("EP", "EG"):
            cs = 0
        elif e["clock_sec"] is not None:
            cs = e["clock_sec"]
        else:
            cs = last[1] if last is not None and last[0] == e["period"] else PERIOD_SEC(e["period"])
            win = minute_window(e["period"], e.get("minute"))
            if win:
                cs = min(max(cs, win[0]), win[1])
        last = (e["period"], cs) if e["playtype"] not in ("EP", "EG") else None
        out.append((e["period"], -cs, e["seq"], e))
    out.sort(key=lambda x: x[:3])
    return [x[3] for x in out]


for gc, evs in by_game.items():
    if gc not in games:
        continue
    evs = chronological(evs)
    first_stint, first_on, first_cs, first_cp = len(stints), len(oncourt), len(clutch_stints), len(clutch_players)
    home, away = games[gc]
    on = {c: set(starters.get((gc, c), set())) for c in (home, away)}
    if any(len(v) != 5 for v in on.values()):
        problems.append(f"game {gc}: starters {[len(v) for v in on.values()]}"); continue
    secs = {}                                     # (player) -> seconds on court
    cur = {c: {"pts": 0, "fga": 0, "oreb": 0, "tov": 0, "fta": 0} for c in (home, away)}
    ccur = {c: {"pts": 0, "fga": 0, "oreb": 0, "tov": 0, "fta": 0} for c in (home, away)}   # the same, clutch time only
    sec = csec = 0                                # seconds played in the current stint, and how many of them in clutch time
    t0 = 0                                        # seconds of play before the current stint
    score = {home: 0, away: 0}                    # running score, and the score when the current stint began
    score0 = dict(score)
    cpl = {}                                      # (club, player) -> his clutch line in this game
    per, clock = 1, 600                           # current period and last known clock (seconds remaining)
    idx = {c: 0 for c in (home, away)}

    def line(c, p):
        return cpl.setdefault((c, p), {"game": gc, "player": p, "club": c, "sec": 0, "pm": 0, "pts": 0, "fgm2": 0, "fga2": 0, "fgm3": 0, "fga3": 0,
                                       "ftm": 0, "fta": 0, "reb": 0, "ast": 0, "stl": 0, "tov": 0})

    def flush():
        """Close the current stint for both clubs if any time or any possession passed."""
        global sec, csec, t0, score0
        if sec <= 0 and all(v["fga"] + v["tov"] + v["fta"] == 0 for v in cur.values()):
            return
        clutch = csec > 0 or any(v["fga"] + v["tov"] + v["fta"] + v["pts"] > 0 for v in ccur.values())
        for c in (home, away):
            o = away if c == home else home
            row = {"game": gc, "club": c, "stint": idx[c], "players": sorted(on[c]), "sec": sec, "pts": cur[c]["pts"], "opp_pts": cur[o]["pts"],
                   "fga": cur[c]["fga"], "oreb": cur[c]["oreb"], "tov": cur[c]["tov"], "fta": cur[c]["fta"],
                   "opp_fga": cur[o]["fga"], "opp_oreb": cur[o]["oreb"], "opp_tov": cur[o]["tov"], "opp_fta": cur[o]["fta"]}
            stints.append(row | {"t0": t0, "margin0": score0[c] - score0[o]})
            if clutch:
                clutch_stints.append({**row, "sec": csec, "pts": ccur[c]["pts"], "opp_pts": ccur[o]["pts"],
                                      "fga": ccur[c]["fga"], "oreb": ccur[c]["oreb"], "tov": ccur[c]["tov"], "fta": ccur[c]["fta"],
                                      "opp_fga": ccur[o]["fga"], "opp_oreb": ccur[o]["oreb"], "opp_tov": ccur[o]["tov"], "opp_fta": ccur[o]["fta"]})
                for p in on[c]:
                    ln = line(c, p)
                    ln["sec"] += csec
                    ln["pm"] += ccur[c]["pts"] - ccur[o]["pts"]
            idx[c] += 1
            for p in on[c]:
                secs[p] = secs.get(p, 0) + sec
        t0 += sec
        score0 = dict(score)
        sec = csec = 0
        for d in (cur, ccur):
            for v in d.values():
                for k in v:
                    v[k] = 0

    def in_clutch():
        return per >= 4 and clock <= CLUTCH_SEC and abs(score[home] - score[away]) <= CLUTCH_MARGIN

    def clutch_part(p, hi, lo):
        """Seconds of clutch time between hi and lo seconds remaining in period p, at the current margin."""
        if p < 4 or abs(score[home] - score[away]) > CLUTCH_MARGIN:
            return 0
        return max(0, min(hi, CLUTCH_SEC) - max(lo, 0))

    def advance(to_per, to_clock):
        """Move the game clock forward to (period, seconds remaining), crediting the elapsed time to the current five."""
        global per, clock, sec, csec
        if to_per > per:                          # the rest of the old period, then full periods in between
            sec += clock
            csec += clutch_part(per, clock, 0)
            for p in range(per + 1, to_per):
                sec += PERIOD_SEC(p)
                csec += clutch_part(p, PERIOD_SEC(p), 0)
            per, clock = to_per, PERIOD_SEC(to_per)
        if to_clock is not None and to_clock < clock:
            sec += clock - to_clock
            csec += clutch_part(per, clock, to_clock)
            clock = to_clock

    for e in evs:
        pt, club, pl = e["playtype"], e["club"], e["player"]
        if pt == "BP":
            advance(e["period"], None); continue
        if pt == "EP" or pt == "EG":
            advance(e["period"], 0); continue
        if e["clock_sec"] is not None:
            advance(e["period"], e["clock_sec"])
        if pt in ("IN", "OUT") and club in on and pl:
            flush()
            if pt == "IN":
                on[club].add(pl)
            else:
                on[club].discard(pl)
            continue
        if club not in cur:
            continue
        if any(len(v) != 5 for v in on.values()) and pt in FGA | {"TO", "FTA", "FTM"}:
            problems.append(f"game {gc} seq {e['seq']}: {[len(v) for v in on.values()]} on court")
        clutch = in_clutch()
        for d in ((cur, ccur) if clutch else (cur,)):
            d[club]["pts"] += POINTS.get(pt, 0)
            if pt in FGA:
                d[club]["fga"] += 1
            elif pt == "O":
                d[club]["oreb"] += 1
            elif pt == "TO":
                d[club]["tov"] += 1
            elif pt in ("FTA", "FTM"):
                d[club]["fta"] += 1
        score[club] += POINTS.get(pt, 0)
        if clutch and pl:
            ln = line(club, pl)
            ln["pts"] += POINTS.get(pt, 0)
            k = {"2FGM": ("fgm2", "fga2"), "2FGA": ("fga2",), "3FGM": ("fgm3", "fga3"), "3FGA": ("fga3",), "FTM": ("ftm", "fta"), "FTA": ("fta",),
                 "O": ("reb",), "D": ("reb",), "AS": ("ast",), "ST": ("stl",), "TO": ("tov",)}.get(pt, ())
            for x in k:
                ln[x] += 1
    flush()
    clutch_players.extend(sorted(cpl.values(), key=lambda r: (r["club"], r["player"])))
    for (g, p), (c, m) in box_min.items():
        if g == gc:
            oncourt.append({"game": gc, "player": p, "club": c, "sec": secs.get(p, 0), "box_min": m})
    off = [o for o in oncourt[first_on:] if abs(o["sec"] / 60 - o["box_min"]) > SKIP_MIN]
    if off:
        skipped.append({"game": gc, "players": [{"player": o["player"], "club": o["club"], "reconstructed_min": round(o["sec"] / 60, 1), "box_min": round(o["box_min"], 2)} for o in off]})
        for o in off:
            problems.append(f"game {gc} {o['player']}: reconstructed {o['sec'] / 60:.1f} min, box {o['box_min']:.2f}")
        problems.append(f"game {gc}: left out of the lineup layer ({len(off)} player(s) more than {SKIP_MIN:.0f} minutes off the box score)")
        del stints[first_stint:], oncourt[first_on:], clutch_stints[first_cs:], clutch_players[first_cp:]

bad = [o for o in oncourt if abs(o["sec"] / 60 - o["box_min"]) > 1.0]
for o in bad[:10]:
    problems.append(f"game {o['game']} {o['player']}: reconstructed {o['sec'] / 60:.1f} min, box {o['box_min']}")


def to_parquet(name, rs, schema):
    return write_parquet(con, W, name, rs, schema)


ST_COLS = [("game", "INTEGER"), ("club", "VARCHAR"), ("stint", "INTEGER"), ("players", "VARCHAR[]"), ("sec", "INTEGER"), ("pts", "INTEGER"), ("opp_pts", "INTEGER"),
           ("fga", "INTEGER"), ("oreb", "INTEGER"), ("tov", "INTEGER"), ("fta", "INTEGER"), ("opp_fga", "INTEGER"), ("opp_oreb", "INTEGER"), ("opp_tov", "INTEGER"), ("opp_fta", "INTEGER")]
n_st = to_parquet("stints", stints, ST_COLS + [("t0", "INTEGER"), ("margin0", "INTEGER")])
n_cs = to_parquet("clutch_stints", clutch_stints, ST_COLS)
n_cp = to_parquet("clutch_players", clutch_players, [("game", "INTEGER"), ("player", "VARCHAR"), ("club", "VARCHAR"), ("sec", "INTEGER"), ("pm", "INTEGER")]
                  + [(k, "INTEGER") for k in ("pts", "fgm2", "fga2", "fgm3", "fga3", "ftm", "fta", "reb", "ast", "stl", "tov")])
n_on = to_parquet("oncourt", oncourt, [("game", "INTEGER"), ("player", "VARCHAR"), ("club", "VARCHAR"), ("sec", "INTEGER"), ("box_min", "DOUBLE")])
add_to_manifest(W, SEASON, {"stints": n_st, "oncourt": n_on, "clutch_stints": n_cs, "clutch_players": n_cp})
json.dump(skipped, open(os.path.join(W, "lineups_skipped.json"), "w"), indent=1)
for p in problems[:20]:
    print("WARN", p)
print(f"{SEASON}: {len(by_game)} games, {n_st} stints, {n_on} player-games, {len({s['game'] for s in clutch_stints})} games with clutch time; {len(bad)} player-games off the box score by more than a minute; "
      f"{len(skipped)} game(s) left out: {', '.join(str(g['game']) for g in skipped) or 'none'}")
