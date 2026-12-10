"""The Lab: small league-wide studies from the play-by-play, each a question with two numbers side by side.

  ft2    free throw % on the second shot of a two-shot trip against the first (trips of exactly two free throws by one
         player at one clock)
  ftp    free throw % under pressure (last two minutes of the fourth quarter or an overtime, margin 4 or less before the
         shot) against every other free throw
  tout   a club down an 8-0 run: its net points over the next three minutes when it calls a timeout before it scores again
         (counted from the timeout) against when it plays on (counted from the eighth point); media timeouts don't count
  hot    the hot hand: points of FG% above expected (xFG, model/) on a shot right after three straight makes by the same
         player in the game, against every other shot with three earlier shots
  q1     how often the club that won the first quarter wins the game, and the club that led at half time

Each study is run on this season (cur) and on every season with play-by-play in warehouse/ (all). sig says whether the
gap between the two numbers is clear at the 95% level (a two-proportion z test for rates, Welch's t for means, a
one-proportion z test against 50% for q1); the page says "Too early to tell" otherwise.

usage: python lab.py [season]     print the studies
"""
import math
import os
import sys

import duckdb

import winprob

ROOT = os.path.dirname(os.path.abspath(__file__))
SEASONS = ["E2025", "E2026"]       # seasons with the full play-by-play
RUN, WINDOW, PRESSURE, CLOSE = 8, 180, 120, 4
Z = 1.96


def _games(con, w):
    games = {r[0]: dict(zip(("game", "home", "away", "home_score", "away_score"), r)) for r in con.execute(
        f"select game, home, away, home_score, away_score from read_parquet('{w}/games.parquet') where played").fetchall()}
    cols = ("game", "seq", "period", "club", "player", "playtype", "clock_sec", "score_home", "score_away")
    evs = {}
    for r in con.execute(f"select {', '.join(cols)} from read_parquet('{w}/events.parquet')").fetchall():
        if r[0] in games:
            evs.setdefault(r[0], []).append(dict(zip(cols, r)))
    return games, evs


def timeline(evs, g):
    """The events of one game in game-clock order with the running score filled in (h, a before the event, H, A after) and
    the elapsed seconds t; None when the play-by-play does not end on the final score."""
    h = a = 0
    out = []
    for e in sorted(evs, key=winprob.when):
        H, A = max(h, e["score_home"] or 0), max(a, e["score_away"] or 0)
        t = winprob.elapsed(e["period"], e["clock_sec"]) if e["clock_sec"] is not None else None
        out.append(dict(e, h=h, a=a, H=H, A=A, t=t))
        h, a = H, A
    if (h, a) != (g["home_score"], g["away_score"]):
        return None
    return out


def free_throws(tl, g):
    """[(first made, second made)] of two-shot trips; [(pressure, made)] for every free throw."""
    trips, every = {}, []
    for e in tl:
        if e["playtype"] not in ("FTM", "FTA") or e["clock_sec"] is None or not e["player"]:
            continue
        made = e["playtype"] == "FTM"
        trips.setdefault((e["player"], e["period"], e["clock_sec"]), []).append((e["seq"], made))
        lead = (e["h"] - e["a"]) * (1 if e["club"] == g["home"] else -1)
        every.append((e["period"] >= 4 and e["clock_sec"] <= PRESSURE and abs(lead) <= CLOSE, made))
    pairs = [(s[0][1], s[1][1]) for s in (sorted(v) for v in trips.values()) if len(s) == 2]
    return pairs, every


def runs(tl, g):
    """[(timeout called, net points over the next WINDOW seconds)] for every 8-0 run, from the side of the club it was against."""
    out, end = [], tl[-1]["t"] if tl and tl[-1]["t"] is not None else max(e["t"] or 0 for e in tl)
    clubs = (g["home"], g["away"])
    pts = [(e["t"], e["H"] - e["h"], e["A"] - e["a"]) for e in tl if e["t"] is not None and (e["H"] > e["h"] or e["A"] > e["a"])]
    net = lambda c, t0: sum((dh - da) * (1 if c == g["home"] else -1) for t, dh, da in pts if t0 < t <= t0 + WINDOW)
    streak = {c: 0 for c in clubs}           # unanswered points against each club
    for i, e in enumerate(tl):
        dh, da = e["H"] - e["h"], e["A"] - e["a"]
        if not (dh or da) or e["t"] is None:
            continue
        hit = None
        for c, mine, theirs in ((g["home"], dh, da), (g["away"], da, dh)):
            if mine:
                streak[c] = 0
            elif theirs:
                before, streak[c] = streak[c], streak[c] + theirs
                if before < RUN <= streak[c]:
                    hit = c
        if not hit:
            continue
        t0 = e["t"]
        start = t0
        tout = False
        for f in tl[i + 1:]:   # a timeout by the club before it scores again, at most WINDOW seconds on
            if f["t"] is not None and f["t"] > t0 + WINDOW:
                break
            if (f["H"] > f["h"] and hit == g["home"]) or (f["A"] > f["a"] and hit == g["away"]):
                break
            if f["playtype"] == "TOUT" and f["club"] == hit:
                tout, start = True, f["t"] if f["t"] is not None else t0
                break
        if start + WINDOW > end:
            continue
        out.append((tout, net(hit, start)))
    return out


def quarters(tl, g):
    """(won the first quarter, led at half): +1 home, -1 away, 0 level; and the winner, +1 home or -1 away."""
    at = lambda p: next(((e["h"], e["a"]) for e in tl if e["period"] > p), (tl[-1]["H"], tl[-1]["A"]))
    sign = lambda x: (x > 0) - (x < 0)
    (h1, a1), (h2, a2) = at(1), at(2)
    return sign(h1 - a1), sign(h2 - a2), sign(g["home_score"] - g["away_score"])


def hot_hand(con, w):
    """[(after three straight makes, made - xfg)] for every shot with three earlier shots by the player in the game."""
    if not os.path.exists(f"{w}/shots_xfg.parquet"):
        return []
    rows = con.execute(f"""
        with s as (select s.game, s.seq, s.player, s.made::int made, x.xfg,
                          sum(s.made::int) over w last3, count(*) over w n
                   from read_parquet('{w}/shots.parquet') s join read_parquet('{w}/shots_xfg.parquet') x using (game, seq)
                   window w as (partition by s.game, s.player order by s.seq rows between 3 preceding and 1 preceding))
        select last3 = 3, made - xfg from s where n = 3 and xfg is not null""").fetchall()
    return [(bool(a), b) for a, b in rows]


def collect(con, seasons):
    """Raw samples of every study over the seasons."""
    d = {"ft2": [], "ftp": [], "tout": [], "hot": [], "q1": []}
    for s in seasons:
        w = os.path.join(ROOT, "warehouse", s)
        if not os.path.exists(os.path.join(w, "events.parquet")):
            continue
        games, evs = _games(con, w)
        for code, g in games.items():
            tl = timeline(evs.get(code, []), g)
            if not tl:
                continue
            pairs, every = free_throws(tl, g)
            d["ft2"] += pairs
            d["ftp"] += every
            d["tout"] += runs(tl, g)
            d["q1"].append(quarters(tl, g))
        d["hot"] += hot_hand(con, w)
    return d


def _rate(xs):
    return sum(xs) / len(xs) if xs else None


def _mean_sig(a, b):
    if len(a) < 2 or len(b) < 2:
        return False
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    va = sum((x - ma) ** 2 for x in a) / (len(a) - 1)
    vb = sum((x - mb) ** 2 for x in b) / (len(b) - 1)
    se = math.sqrt(va / len(a) + vb / len(b))
    return se > 0 and abs(ma - mb) / se >= Z


def _prop_sig(ka, na, kb, nb):
    if not na or not nb:
        return False
    p = (ka + kb) / (na + nb)
    se = math.sqrt(p * (1 - p) * (1 / na + 1 / nb))
    return se > 0 and abs(ka / na - kb / nb) / se >= Z


def summarise(d):
    """[{k, a, b, na, nb, sig}]: a and b in percent (rates) or points (means), one decimal."""
    out = []
    r1 = lambda x: None if x is None else round(x, 1) + 0.0   # no -0.0
    first = [p[0] for p in d["ft2"]]
    second = [p[1] for p in d["ft2"]]
    # the two shots of a trip come from the same player, so this compares paired shots; a z test on the two rates is a
    # conservative stand-in for McNemar's test when the shooters' levels vary
    out.append({"k": "ft2", "a": r1(100 * _rate(second)) if second else None, "b": r1(100 * _rate(first)) if first else None,
                "na": len(second), "nb": len(first), "sig": _prop_sig(sum(second), len(second), sum(first), len(first))})
    pr = [m for p, m in d["ftp"] if p]
    ot = [m for p, m in d["ftp"] if not p]
    out.append({"k": "ftp", "a": r1(100 * _rate(pr)) if pr else None, "b": r1(100 * _rate(ot)) if ot else None,
                "na": len(pr), "nb": len(ot), "sig": _prop_sig(sum(pr), len(pr), sum(ot), len(ot))})
    yes = [v for tout, v in d["tout"] if tout]
    no = [v for tout, v in d["tout"] if not tout]
    out.append({"k": "tout", "a": r1(_rate(yes)), "b": r1(_rate(no)), "na": len(yes), "nb": len(no), "sig": _mean_sig(yes, no)})
    hot = [v for h, v in d["hot"] if h]
    rest = [v for h, v in d["hot"] if not h]
    out.append({"k": "hot", "a": r1(100 * _rate(hot)) if hot else None, "b": r1(100 * _rate(rest)) if rest else None,
                "na": len(hot), "nb": len(rest), "sig": _mean_sig(hot, rest)})
    q = [(q1 * w > 0) for q1, _, w in d["q1"] if q1]
    h = [(h2 * w > 0) for _, h2, w in d["q1"] if h2]
    sig = bool(q) and abs(sum(q) / len(q) - .5) / math.sqrt(.25 / len(q)) >= Z
    out.append({"k": "q1", "a": r1(100 * _rate(q)) if q else None, "b": r1(100 * _rate(h)) if h else None,
                "na": len(q), "nb": len(h), "sig": sig})
    return out


def build(season, con=None):
    """META.lab: {season: this season's studies, all: every season with play-by-play, seasons: how many}."""
    con = con or duckdb.connect()
    have = [s for s in SEASONS if s <= season and os.path.exists(os.path.join(ROOT, "warehouse", s, "events.parquet"))]
    if season not in have:
        return None
    cur = summarise(collect(con, [season]))
    every = summarise(collect(con, have)) if len(have) > 1 else None
    return {"cur": cur, "all": every, "n": len(have)}


if __name__ == "__main__":
    import json
    print(json.dumps(build(sys.argv[1] if len(sys.argv) > 1 else "E2026"), indent=1))
