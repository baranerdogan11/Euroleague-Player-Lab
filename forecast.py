"""Playoff race forecast: an Elo rating for every club from the games table, then the rest of the regular season played
N times to give each club's chance of finishing in the top six (straight to the playoffs) and the top ten (play-in).

Elo (FiveThirtyEight's NBA form): after each game the winner takes K * mult * (1 - p) points from the loser, p the winner's
pregame chance and mult = ln(margin + 1) * 2.2 / (elo gap of the winner * 0.001 + 2.2), so big wins count more but a
favourite's blowout counts less than an upset's. The home club plays HCA Elo points up. Every club starts a season at
1500 + CARRY * (last season's final - 1500); a club new to the league starts at 1500. K, HCA and CARRY come from the
backtest below (log loss of the pregame chance on every regular season game of 2023-24 to 2025-26).

The simulation keeps each club's rating fixed for the rest of the season; SIGMA (Elo points) can move it by a draw of
N(0, SIGMA) per simulated season, but the backtest (top-6 + top-10 Brier score from rounds 10, 15, 20, 25 of 2023-24 to
2025-26) scored 0 best, so it is off. Ties on wins are broken by the Euroleague rule, the record in games among
the tied clubs, then point difference so far, then at random.

usage: python forecast.py          print the backtest (K, HCA, CARRY grid and SIGMA)
"""
import math
import os

import numpy as np

ROOT = os.path.dirname(os.path.abspath(__file__))
K, HCA, CARRY, SIGMA = 10, 100, 0.75, 0
N = 10_000
SEASONS = ["E2022", "E2023", "E2024", "E2025", "E2026"]   # every season with a games table in warehouse/


def p_home(rh, ra, hca=HCA):
    return 1 / (1 + 10 ** ((ra - rh - hca) / 400))


def update(r, g, k=K, hca=HCA):
    """One game into the ratings r (in place); g has home, away, home_score, away_score. Returns the home club's pregame chance."""
    rh, ra = r.get(g["home"], 1500), r.get(g["away"], 1500)
    p = p_home(rh, ra, hca)
    won = g["home_score"] > g["away_score"]
    gap = rh - ra if won else ra - rh
    mult = math.log(abs(g["home_score"] - g["away_score"]) + 1) * 2.2 / (gap * .001 + 2.2)
    d = k * mult * (won - p)
    r[g["home"]], r[g["away"]] = rh + d, ra - d
    return p


def carry(r, carry=CARRY):
    return {c: 1500 + carry * (v - 1500) for c, v in r.items()}


def start(prev_seasons):
    """Ratings at the start of a season from the earlier seasons' played games (lists of game dicts in date order, oldest first)."""
    r = {}
    for games in prev_seasons:
        r = carry(r)
        for g in games:
            update(r, g)
    return carry(r)


def simulate(r, clubs, played, todo, n=N, sigma=SIGMA, seed=0):
    """The rest of the regular season n times. r: ratings now; clubs: every club code; played: the season's played regular season
    games; todo: (home, away) still to play. Returns {club: [top 6 %, top 10 %, mean wins, games in the season]}."""
    idx = {c: i for i, c in enumerate(clubs)}
    C = len(clubs)
    rng = np.random.default_rng(seed)
    base, diff, h2h = np.zeros(C), np.zeros(C), np.zeros((C, C))
    for g in played:
        h, a = idx[g["home"]], idx[g["away"]]
        w, l = (h, a) if g["home_score"] > g["away_score"] else (a, h)
        base[w] += 1; h2h[w, l] += 1
        diff[h] += g["home_score"] - g["away_score"]; diff[a] -= g["home_score"] - g["away_score"]
    R = np.array([r.get(c, 1500) for c in clubs]) + rng.normal(0, sigma, (n, C))
    W = np.repeat(base[None, :], n, 0)
    H2H = np.repeat(h2h[None], n, 0)
    if todo:
        hi = np.array([idx[h] for h, _ in todo]); ai = np.array([idx[a] for _, a in todo])
        win = rng.random((n, len(todo))) < p_home(R[:, hi], R[:, ai])
        W += win @ np.eye(C)[hi] + (~win) @ np.eye(C)[ai]
        flat = np.where(win, hi * C + ai, ai * C + hi) + (np.arange(n) * C * C)[:, None]
        H2H += np.bincount(flat.ravel(), minlength=n * C * C).reshape(n, C, C)
    tied = W[:, :, None] == W[:, None, :]
    mini = (H2H * tied).sum(2)                                   # wins in games among the clubs tied with it
    drank = np.argsort(np.argsort(diff))                          # 0 = worst point difference so far
    key = W * 1e6 + mini * 1e3 + drank * 10 + rng.random((n, C))
    place = np.argsort(np.argsort(-key, 1), 1)                    # 0 = first
    top6, top10 = (place < 6).mean(0), (place < 10).mean(0)
    gp = {c: sum(c in (g["home"], g["away"]) for g in played) + sum(c in x for x in todo) for c in clubs}
    return {c: [round(100 * float(top6[i]), 1), round(100 * float(top10[i]), 1), round(float(W[:, i].mean()), 1), gp[c]] for c, i in idx.items()}


def load(season):
    import duckdb
    path = os.path.join(ROOT, "warehouse", season, "games.parquet")
    if not os.path.exists(path):
        return []
    cur = duckdb.sql(f"select game, round, phase, home, away, home_score, away_score, played from read_parquet('{path}') order by date_utc, game")
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def build(season):
    """The Standings page's Forecast view for build.py: {"n", "elo": {club: [elo, elo before the latest round]}, "odds": {club: [top 6 %,
    top 10 %, mean wins, games in the season]}}, or None before the season's first game. Regular season only."""
    upto = SEASONS.index(season) if season in SEASONS else len(SEASONS)
    r = start([[g for g in load(s) if g["played"]] for s in SEASONS[:upto]])
    games = [g for g in load(season) if g["phase"] == "RS"]
    played = [g for g in games if g["played"]]
    if not played:
        return None
    last = max(g["round"] for g in played)
    before = None
    for g in played:
        if before is None and g["round"] == last:
            before = dict(r)
        update(r, g)
    clubs = sorted({g["home"] for g in games} | {g["away"] for g in games})
    todo = [(g["home"], g["away"]) for g in games if not g["played"]]
    odds = simulate(r, clubs, played, todo)
    return {"n": N, "round": last, "elo": {c: [round(r.get(c, 1500)), round((before or r).get(c, 1500))] for c in clubs}, "odds": odds}


def backtest():
    seasons = {s: [g for g in load(s) if g["played"]] for s in SEASONS[:-1]}

    def loss(k, hca, cy):
        r, ll, n = {}, 0, 0
        for s, games in seasons.items():
            r = carry(r, cy)
            for g in games:
                p = update(r, g, k, hca)
                if s != SEASONS[0] and g["phase"] == "RS":
                    ll -= math.log(p if g["home_score"] > g["away_score"] else 1 - p); n += 1
        return ll / n
    grid = sorted((loss(k, h, c), k, h, c) for k in (6, 8, 10, 12, 15, 20) for h in (60, 80, 100, 120, 140) for c in (0, .5, .75, 1))
    print("Elo log loss (best five, then the chosen values):")
    for row in grid[:5]:
        print("  %.4f  K=%s HCA=%s CARRY=%s" % row)
    print("  %.4f  chosen K=%s HCA=%s CARRY=%s" % (loss(K, HCA, CARRY), K, HCA, CARRY))
    print("SIGMA, top-6 / top-10 Brier from rounds 10, 15, 20, 25:")
    names = list(seasons)
    for sg in (0, 25, 50, 75, 100):
        b6 = b10 = m = 0
        for j, s in enumerate(names[1:], 1):
            rs = [g for g in seasons[s] if g["phase"] == "RS"]
            clubs = sorted({g["home"] for g in rs})
            final = {}
            for g in rs:
                for c, won in ((g["home"], g["home_score"] > g["away_score"]), (g["away"], g["home_score"] < g["away_score"])):
                    final[c] = final.get(c, 0) + won
            # final place by the same rule as simulate(), from the whole season
            truth = simulate({}, clubs, rs, [], n=1, sigma=0)
            for cut in (10, 15, 20, 25):
                r = start([seasons[x] for x in names[:j]])
                done = [g for g in rs if g["round"] <= cut]
                for g in done:
                    update(r, g)
                o = simulate(r, clubs, done, [(g["home"], g["away"]) for g in rs if g["round"] > cut], n=2000, sigma=sg)
                for c in clubs:
                    b6 += (o[c][0] / 100 - truth[c][0] / 100) ** 2
                    b10 += (o[c][1] / 100 - truth[c][1] / 100) ** 2
                    m += 1
        print("  SIGMA=%3d  top6 %.4f  top10 %.4f" % (sg, b6 / m, b10 / m))


if __name__ == "__main__":
    backtest()
