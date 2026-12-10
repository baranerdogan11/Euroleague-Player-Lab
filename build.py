"""Gold layer: per-club site files and index.html, produced by SQL over the warehouse (warehouse/<season>/).

A club's page lists its active roster stints; each player's games, box lines and shots come from every club
he played for this season, so a mid-season move keeps his full record under his current club.
Photos (photos/*.webp) and crests (logos/*.png, served as 128 px logos/*.webp) are referenced by path. Run after warehouse.py.

usage: python build.py E2026
"""
import datetime
import glob
import html
import json
import math
import os
import re
import sys
import duckdb
import drift
import forecast
import lab
import rapm
import winprob

SEASON = sys.argv[1] if len(sys.argv) > 1 else "E2026"
ROOT = os.path.dirname(os.path.abspath(__file__))
W = os.path.join(ROOT, "warehouse", SEASON)
OUT = os.path.join(ROOT, "teams", SEASON)
# public origin for the absolute Open Graph URLs in the share stubs: the custom domain once a CNAME file exists, GitHub Pages until then
_cname = os.path.join(ROOT, "CNAME")
SITE = f"https://{open(_cname).read().strip()}/" if os.path.exists(_cname) and open(_cname).read().strip() else "https://baranerdogan11.github.io/Euroleague-Player-Lab/"
os.makedirs(OUT, exist_ok=True)
# the previous build's leaders file, kept before the club files are cleared: every player's totals are checked against it (drift_check)
_prev = os.path.join(OUT, "leaders.json")
PREV_LEADERS = json.load(open(_prev, encoding="utf-8")) if os.path.exists(_prev) else None
for stale in glob.glob(os.path.join(OUT, "*.json")):
    if os.path.basename(stale) not in ("monitor.json",):      # club files are regenerated; the monitoring snapshot is owned by monitor.py
        os.remove(stale)
label = lambda s: f"{s[1:]}-{str(int(s[1:]) + 1)[2:]}"
STAT_KEYS = ["pts", "fgm2", "fga2", "fgm3", "fga3", "ftm", "fta", "oreb", "dreb", "reb", "ast", "stl", "tov", "blk", "blka", "pf", "fd", "pir", "plusminus"]

con = duckdb.connect()
for t in ["clubs", "players", "roster_stints", "games", "box", "shots"]:
    con.execute(f"create view {t} as select * from read_parquet('{os.path.join(W, t + '.parquet')}')")
xfg_path = os.path.join(W, "shots_xfg.parquet")
HAS_XFG = os.path.exists(xfg_path)
con.execute(f"create view shots_xfg as select * from read_parquet('{xfg_path}')" if HAS_XFG else "create view shots_xfg as select null::int game, null::int seq, null::varchar player, null::double xfg where false")
ctx_path = os.path.join(W, "shot_context.parquet")
con.execute(f"create view shot_context as select * from read_parquet('{ctx_path}')" if os.path.exists(ctx_path) else "create view shot_context as select null::int game, null::int seq, null::int assisted, null::int fouled, null::int blocked, null::int poss_sec where false")
prof_path = os.path.join(W, "player_shooting.parquet")
PROFILES = {}
if os.path.exists(prof_path):
    import pandas as pd
    pf = pd.read_parquet(prof_path)
    if "att" in pf.columns and len(pf):
        PROFILES = {r.player: r for r in pf.itertuples(index=False)}
priors_path = os.path.join(ROOT, "model", "shooting_priors.json")
PRIORS = json.load(open(priors_path)) if os.path.exists(priors_path) else None
rows = lambda q, *a: [dict(zip([d[0] for d in con.description], r)) for r in con.execute(q, a).fetchall()]
# who set up whom (events.py pairs every assist with its basket): the club page's passing network and a player's assist partners
as_path = os.path.join(W, "assists.parquet")
con.execute(f"create view assists as select * from read_parquet('{as_path}')" if os.path.exists(as_path) else "create view assists as select null::int game, null::varchar club, null::varchar passer, null::varchar scorer where false")
PNAME = dict(con.execute("select player, name from players").fetchall())
ACTIVE_CLUB = dict(con.execute("select player, club from roster_stints where active").fetchall())
# clutch time (lineups.py): the last five minutes of the fourth quarter or an overtime with the margin at five or less
for t, cols in (("clutch_players", "null::int game, null::varchar player, null::varchar club, null::int sec, null::int pm"),
                ("clutch_stints", "null::int game, null::varchar club, null::int stint, null::varchar[] players, null::int sec, null::int pts, null::int opp_pts")):
    _p = os.path.join(W, t + ".parquet")
    con.execute(f"create view {t} as select * from read_parquet('{_p}')" if os.path.exists(_p) else f"create view {t} as select {cols} where false")
CLUTCH_KEYS = ("pts", "fgm2", "fga2", "fgm3", "fga3", "ftm", "fta", "reb", "ast", "stl", "tov", "pm")
CLUTCH_P = {r[0]: dict(zip(("g", "sec") + CLUTCH_KEYS, r[1:])) for r in con.execute(
    f"select player, count(*), sum(sec)::int, {', '.join(f'sum({k})::int' for k in CLUTCH_KEYS)} from clutch_players where sec > 0 or pts + fga2 + fga3 + fta > 0 group by 1").fetchall()}

# duels (duels.py): every block, steal and personal foul paired with the opposing player on the other end of it; the blocker,
# the stealer and the player fouled win the duel. DUEL_W[(winner, loser)] = [blocks, steals, fouls drawn]
_p = os.path.join(W, "duels.parquet")
con.execute(f"create view duels as select * from read_parquet('{_p}')" if os.path.exists(_p) else "create view duels as select null::int game, null::int seq, null::varchar kind, null::varchar player, null::varchar opp, null::varchar winner where false")
DUEL_W = {}
for w, l, kind, n in con.execute("""select winner, case when winner = player then opp else player end loser, kind, count(*)::int from duels
                                    where opp is not null and winner is not null group by all""").fetchall():
    DUEL_W.setdefault((w, l), [0, 0, 0])[("blk", "stl", "foul").index(kind)] = n
DUEL_BY = {}                                     # player -> {"won": {opponent: [b, s, f]}, "lost": {opponent: [b, s, f]}}
for (w, l), v in DUEL_W.items():
    DUEL_BY.setdefault(w, {"won": {}, "lost": {}})["won"][l] = v
    DUEL_BY.setdefault(l, {"won": {}, "lost": {}})["lost"][w] = v
DUEL_TOP = 6                                     # opponents listed each way on the player page


def player_duels(player):
    """A player's duels this season: w and l = duels he won and lost; won = the opponents he beat most, lost = those who beat
    him most, each [pid, name, club page, blocks, steals, fouls drawn] by the winner; rival = the opponent he met most,
    [pid, name, club page, won, lost]. None before his first duel."""
    d = DUEL_BY.get(player)
    if not d:
        return None
    ent = lambda o, v: ["P" + o, PNAME.get(o), ACTIVE_CLUB.get(o), *v]
    top = lambda m: [ent(o, v) for o, v in sorted(m.items(), key=lambda x: (-sum(x[1]), -x[1][0], -x[1][1], x[0]))[:DUEL_TOP]]
    met = {o: (sum(d["won"].get(o, [])), sum(d["lost"].get(o, []))) for o in d["won"].keys() | d["lost"].keys()}
    r = min(met, key=lambda o: (-sum(met[o]), -met[o][0], o))
    return {"w": sum(sum(v) for v in d["won"].values()), "l": sum(sum(v) for v in d["lost"].values()), "won": top(d["won"]), "lost": top(d["lost"]),
            "rival": ["P" + r, PNAME.get(r), ACTIVE_CLUB.get(r), *met[r]]}


def duel_pairs(n=10):
    """The league's fiercest duels: the pairs of opponents with the most duels between them this season, each
    [pid a, name a, club a, pid b, name b, club b, a won, b won, blocks, steals, fouls drawn], a the one who won more."""
    pairs = {}
    for (w, l), v in DUEL_W.items():
        k = tuple(sorted((w, l)))
        p = pairs.setdefault(k, {k[0]: 0, k[1]: 0, "v": [0, 0, 0]})
        p[w] += sum(v)
        p["v"] = [a + b for a, b in zip(p["v"], v)]
    clubs = dict(con.execute("select player, any_value(club) from duels group by 1").fetchall())
    out = []
    for (x, y), p in pairs.items():
        a, b = (x, y) if p[x] >= p[y] else (y, x)
        out.append(["P" + a, PNAME.get(a), ACTIVE_CLUB.get(a) or clubs.get(a), "P" + b, PNAME.get(b), ACTIVE_CLUB.get(b) or clubs.get(b), p[a], p[b], *p["v"]])
    return sorted(out, key=lambda r: (-(r[6] + r[7]), -r[8], -r[9], r[0], r[3]))[:n]


def club_clutch(code):
    """The club's clutch time this season: record in the games that reached it, points both ways, net rating per 100 possessions
    (the site's estimate, FGA - OREB + TOV + 0.44 FTA, averaged over the two sides), the fives that closed most (most clutch seconds) and its
    clutch scorers. None before its first clutch game."""
    tm = rows("""select count(distinct c.game) g, count(distinct c.game) filter (where (c.club = g.home) = (g.home_score > g.away_score)) w, sum(sec)::int sec,
                        sum(pts)::int pts, sum(opp_pts)::int opp, sum(fga - oreb + tov + 0.44 * fta)::double po, sum(opp_fga - opp_oreb + opp_tov + 0.44 * opp_fta)::double pd
                 from clutch_stints c join games g using (game) where c.club = ?""", code)[0]
    if not tm["g"]:
        return None
    rate = lambda pts, opp, po, pd: round(200 * (pts - opp) / (po + pd), 1) if po + pd >= 2 else None   # one count for both sides, as club_ratings does
    fives = [{"p": ["P" + x for x in r["players"]], "g": r["g"], "s": r["sec"], "pm": r["pts"] - r["opp"]}
             for r in rows("""select list_sort(players) players, count(distinct game) g, sum(sec)::int sec, sum(pts)::int pts, sum(opp_pts)::int opp
                              from clutch_stints where club = ? group by 1 having sum(sec) > 0 order by sum(sec) desc, sum(pts) - sum(opp_pts) desc limit 3""", code)]
    scorers = [["P" + r["player"], r["sec"], r["pts"], r["fgm"], r["fga"], r["pm"]]
               for r in rows("""select player, sum(sec)::int sec, sum(pts)::int pts, sum(fgm2 + fgm3)::int fgm, sum(fga2 + fga3)::int fga, sum(pm)::int pm
                                from clutch_players where club = ? group by 1 having sum(pts) > 0 order by sum(pts) desc, sum(sec), player limit 5""", code)]
    pids = {x for f in fives for x in f["p"]} | {r[0] for r in scorers}
    return {"g": tm["g"], "w": tm["w"], "l": tm["g"] - tm["w"], "sec": tm["sec"], "pts": tm["pts"], "opp": tm["opp"], "n": rate(tm["pts"], tm["opp"], tm["po"], tm["pd"]),
            "fives": fives, "scorers": scorers, "names": {pid: PNAME.get(pid[1:]) for pid in pids}}


def assist_partners(player, ast):
    """A player's season assist links, most first: to = the teammates he set up, from = the teammates who set him up, each
    [pid, name, assists, club page]. x = his assists the play-by-play does not tie to a basket, so to + x = his box-score assists."""
    ent = lambda q: [["P" + r[0], PNAME.get(r[0]), r[1], ACTIVE_CLUB.get(r[0])] for r in con.execute(q, [player]).fetchall()]
    to = ent("select scorer, count(*) n from assists where passer = ? and scorer is not null group by 1 order by n desc, 1")
    frm = ent("select passer, count(*) n from assists where scorer = ? group by 1 order by n desc, 1")
    return {"to": to, "from": frm, "x": ast - sum(e[2] for e in to)} if to or frm else None


def club_assists(code):
    """The club's passing network this season: [passer pid, scorer pid, assists] for every pair, with every name it needs
    (a player who has left still appears), and the assists not tied to a basket."""
    pairs = con.execute("select passer, scorer, count(*) n from assists where club = ? and scorer is not null group by 1, 2 order by n desc, 1, 2", [code]).fetchall()
    loose = con.execute("select count(*) from assists where club = ? and scorer is null", [code]).fetchone()[0]
    return {"pairs": [["P" + a, "P" + b, n] for a, b, n in pairs], "names": {"P" + p: PNAME.get(p) for a, b, _ in pairs for p in (a, b)}, "x": loose} if pairs else None


def profile_of(player, gidx):
    pr = PROFILES.get(player)
    if pr is None:
        return None
    curve = [[gidx[c[0]], c[1], c[2], c[3], c[4]] for c in pr.curve if c[0] in gidx]
    g = lambda k: (None if pd.isna(getattr(pr, k, None)) else float(getattr(pr, k))) if hasattr(pr, k) else None
    return {"att": int(pr.att), "quality": pr.quality, "quality_shrunk": pr.quality_shrunk, "quality_pct": pr.quality_pct, "quality_pct_lo": g("quality_pct_lo"), "quality_pct_hi": g("quality_pct_hi"),
            "skill": pr.skill, "skill_shrunk": pr.skill_shrunk, "skill_sd": pr.skill_sd, "skill_pct": pr.skill_pct, "skill_pct_lo": g("skill_pct_lo"), "skill_pct_hi": g("skill_pct_hi"), "pae": pr.pae, "curve": curve}


# Broadcast colourways: base tints panels and the hero wedge, accent carries text, marks and controls on a dark ground.
PALETTES = {"IST": ("#002D74", "#00A7E1"),   # Anadolu Efes: navy and light blue, as on the crest
            "MIL": ("#8E1610", "#F0342B"),   # Olimpia Milano: red and white
            "BES": ("#2A2A2A", "#FFFFFF"),   # Besiktas: black and white
            "RED": ("#A3121A", "#FF3B44"),   # Crvena Zvezda: red and white
            "DUB": ("#1A1714", "#C69C4D"),   # Dubai Basketball: black and gold (white kit with black and gold trim; the crest is white, black and bronze)
            "BAR": ("#023485", "#EDBB00"),   # Barcelona: blaugrana blue with the crest's gold
            "MUN": ("#8F0F25", "#EE3149"),   # Bayern Munich: red and white
            "ULK": ("#0A2F5E", "#FFED00"),   # Fenerbahce: navy and yellow
            "HTA": ("#9E1218", "#FF3B44"),   # Hapoel Tel Aviv: red and white
            "BAS": ("#0A2240", "#E4213C"),   # Baskonia: navy and red
            "ASV": ("#1C1C1C", "#A7ABB3"),   # LDLC ASVEL: black and grey since the 2018 rebrand
            "TEL": ("#1B2F6E", "#FFD500"),   # Maccabi Tel Aviv: navy and yellow
            "OLY": ("#9B0A18", "#F03A4A"),   # Olympiacos: red and white
            "PAN": ("#0B6B3A", "#22D37A"),   # Panathinaikos: green and white
            "PRS": ("#151515", "#E63927"),   # Paris Basketball: black with the brand red
            "PAR": ("#2A2A2A", "#FFFFFF"),   # Partizan: black and white
            "MAD": ("#0B3F8F", "#FEBE10"),   # Real Madrid: the crest's blue and gold
            "PAM": ("#0A3792", "#FF6C0E"),   # Valencia: navy and orange
            "VIR": ("#2A2A2A", "#FFFFFF"),   # Virtus Bologna: black and white
            "ZAL": ("#146734", "#3FD07A")}   # Zalgiris: the official green and white
DEFAULT_PALETTE = ("#1F2B47", "#F26F21")

# ---- team and opponent totals per game (both sides of every box score), for usage, rebound shares, on/off and pace
TG = {(t["game"], t["club"]): t for t in rows("""select game, club, sum(minutes) tmin, sum(fga2 + fga3) tfga, sum(fta) tfta, sum(tov) ttov, sum(fgm2 + fgm3) tfgm, sum(fgm3) tfgm3, sum(ftm) tftm, sum(oreb) toreb, sum(dreb) tdreb,
                                                            sum(pts) tpts, sum(ast) tast from box group by game, club""")}
GAME_CLUBS = {g["game"]: (g["home"], g["away"]) for g in rows("select game, home, away from games")}
def opp_of(game, club):
    h, a = GAME_CLUBS[game]
    return a if club == h else h
def game_poss(game):
    """Possessions in a game, averaged over both sides: FGA - OREB + TOV + 0.44 FTA."""
    h, a = GAME_CLUBS[game]; th, ta = TG.get((game, h)), TG.get((game, a))
    if not th or not ta:
        return None
    return round(((th["tfga"] - th["toreb"] + th["ttov"] + 0.44 * th["tfta"]) + (ta["tfga"] - ta["toreb"] + ta["ttov"] + 0.44 * ta["tfta"])) / 2, 1)


def crest_webp(code):
    """The crest the site serves: a 128 px webp made from the feed's 160 px PNG (a fifth of the bytes), written only when missing or stale."""
    src, dst = os.path.join(ROOT, "logos", f"{code}.png"), os.path.join(ROOT, "logos", f"{code}.webp")
    if not os.path.exists(src):
        return f"logos/{code}.webp" if os.path.exists(dst) else None
    if not os.path.exists(dst) or os.path.getmtime(dst) < os.path.getmtime(src):
        from PIL import Image
        Image.open(src).convert("RGBA").resize((128, 128), Image.LANCZOS).save(dst, "WEBP", quality=85, method=6)
    return f"logos/{code}.webp"


def role_metrics(lines):
    """Usage, assist, turnover and rebound shares, shot mix, and on/off net rating from a player's box lines. None without games."""
    if not lines:
        return None
    acc = {k: 0.0 for k in ("usg_n", "usg_d", "ast", "ast_d", "tov", "tov_d", "oreb", "oreb_d", "dreb", "dreb_d", "fga", "fga3", "fta", "on_pm", "on_min", "off_pm", "off_min", "pm_games")}
    for b in lines:
        t, o = TG.get((b["game"], b["club"])), TG.get((b["game"], opp_of(b["game"], b["club"])))
        if not t or not o or not t["tmin"]:
            continue
        mp, share = b["minutes"], b["minutes"] / (t["tmin"] / 5)
        fga = b["fga2"] + b["fga3"]
        acc["usg_n"] += fga + 0.44 * b["fta"] + b["tov"]; acc["usg_d"] += (t["tfga"] + 0.44 * t["tfta"] + t["ttov"]) * share
        acc["ast"] += b["ast"]; acc["ast_d"] += share * t["tfgm"] - (b["fgm2"] + b["fgm3"])
        acc["tov"] += b["tov"]; acc["tov_d"] += fga + 0.44 * b["fta"] + b["tov"]
        acc["oreb"] += b["oreb"]; acc["oreb_d"] += share * (t["toreb"] + o["tdreb"]); acc["dreb"] += b["dreb"]; acc["dreb_d"] += share * (t["tdreb"] + o["toreb"])
        acc["fga"] += fga; acc["fga3"] += b["fga3"]; acc["fta"] += b["fta"]
        if b["plusminus"] is not None:
            margin = t["tpts"] - o["tpts"]
            acc["on_pm"] += b["plusminus"]; acc["on_min"] += mp; acc["off_pm"] += margin - b["plusminus"]; acc["off_min"] += t["tmin"] / 5 - mp; acc["pm_games"] += 1
    r = lambda n, d, s=100: round(s * n / d, 1) if d > 0 else None
    on = r(acc["on_pm"], acc["on_min"], 40); off = r(acc["off_pm"], acc["off_min"], 40)
    onoff = round(on - off, 1) if on is not None and off is not None else None
    return {"usg": r(acc["usg_n"], acc["usg_d"]), "ast_pct": r(acc["ast"], acc["ast_d"]), "tov_pct": r(acc["tov"], acc["tov_d"]), "oreb_pct": r(acc["oreb"], acc["oreb_d"]), "dreb_pct": r(acc["dreb"], acc["dreb_d"]),
            "reb_pct": r(acc["oreb"] + acc["dreb"], acc["oreb_d"] + acc["dreb_d"]), "fg3_rate": r(acc["fga3"], acc["fga"]), "ft_rate": r(acc["fta"], acc["fga"]),
            "on40": on, "off40": off, "onoff": onoff, "onoff_shrunk": round(onoff * acc["on_min"] / (acc["on_min"] + 1500), 1) if onoff is not None else None, "on_min": round(acc["on_min"]), "pm_games": int(acc["pm_games"])}


POS = {"Guard": "Guard", "Forward": "Forward", "Center": "Center"}
pos_group = lambda p: POS.get((p or "").split()[0].capitalize() if p else "", "Forward")


def zone_of(x, y, pts):
    d = (x * x + y * y) ** 0.5
    if pts == 3:
        return "c3" if y < 141.5 else "a3"
    if d < 150:
        return "rim"
    if abs(x) < 245 and y < 422.5:
        return "paint"
    return "mid"


def defence_adjustments(season):
    """Per defending club and zone, the shrunk residual (made minus context xFG) of the shots taken against it. None while thin."""
    w = os.path.join(ROOT, "warehouse", season)
    if not all(os.path.exists(os.path.join(w, t + ".parquet")) for t in ("shots", "shots_xfg", "games")):
        return None
    q = con.execute(f"""select s.club, g.home, g.away, s.x, s.y, s.pts, s.made::int, x.xfg_ctx from read_parquet('{w}/shots.parquet') s
                        join read_parquet('{w}/shots_xfg.parquet') x using (game, seq) join read_parquet('{w}/games.parquet') g using (game) where x.xfg_ctx is not null""").fetchall()
    if len(q) < 3000:
        return None
    acc = {}
    for club, home, away, x, y, pts, made, xf in q:
        d = acc.setdefault(away if club == home else home, {}).setdefault(zone_of(x, y, pts), [0, 0.0])
        d[0] += 1; d[1] += made - xf
    return {c: {z: round(v[1] / (v[0] + 200), 4) for z, v in zs.items()} for c, zs in acc.items()}


DEF_ADJ = defence_adjustments(SEASON)

clubs = rows("select * from clubs order by name")
for c in clubs:
    c["logo"] = crest_webp(c["club"])
summary = []
# regularized adjusted plus-minus from the reconstructed stints (rapm.py): one season-long fit, by player across clubs
RAPM = rapm.fit(con, os.path.join(W, "stints.parquet"))
RAPM_P = RAPM["players"] if RAPM else {}
# wins added (winprob.py): the jump in his club's win chance on every play he finished, summed over the games with a chart
WP_MODEL = winprob.load()
WPA, WPA_G = winprob.season_wins(con, W, WP_MODEL["coef"]) if WP_MODEL else ({}, {})
collected = {}
# Euroleague career as spells: consecutive seasons at one club fold into "from-to", most recent first; club names are the
# current short name where the club is in the league today, else the name the feed used that season
CAREERS = {}
career_path = os.path.join(W, "careers.parquet")
if os.path.exists(career_path):
    for pl, season, club, club_name in con.execute(f"select player, season, club, club_name from read_parquet('{career_path}') order by player, season").fetchall():
        CAREERS.setdefault(pl, []).append((int(season[1:]), club, club_name))
SHORT = {c["club"]: c["short"] for c in clubs}
SEASON_END = int(SEASON[1:]) + 1
WIKI = {}
wiki_path = os.path.join(W, "careers_wiki.parquet")
if os.path.exists(wiki_path):
    for pl, ord_, team, y0, y1, league, page in con.execute(f"select player, ord, team, from_year, to_year, league, page from read_parquet('{wiki_path}') order by player, ord").fetchall():
        WIKI.setdefault(pl, {"page": page, "spells": []})["spells"].append({"name": team, "from": y0, "to": y1, "league": league})


def el_spells(player):
    """Euroleague seasons folded into club spells, oldest first."""
    spells = []
    for year, club, club_name in CAREERS.get(player, []):
        if spells and spells[-1]["club"] == club and spells[-1]["to"] == year:
            spells[-1]["to"] = year + 1
            spells[-1]["name"] = SHORT.get(club, club_name)          # a club that changed its sponsor name is shown under its latest one
        else:
            spells.append({"club": club, "name": SHORT.get(club, club_name), "from": year, "to": year + 1})
    return spells


def career_of(player, club):
    """Most recent first. Wikipedia's full history when the player has a matched page; otherwise the Euroleague seasons
    alone. Either way the list ends on the current club for this season, named as the app names it."""
    el = el_spells(player)
    current = {"club": club, "name": SHORT.get(club, club), "from": int(SEASON[1:]), "to": SEASON_END, "league": None}
    if el and el[-1]["club"] == club:
        current["from"] = el[-1]["from"]
    w = WIKI.get(player)
    if not w:
        out = [{**s, "league": None} for s in el]
        if not out or out[-1]["club"] != club:
            out.append(current)
        else:
            out[-1] = {**out[-1], "to": max(out[-1]["to"], SEASON_END)}
        return [{"name": s["name"], "from": s["from"], "to": s["to"], "league": s["league"]} for s in out[::-1]]
    spells = []
    for s in w["spells"]:
        spells.append({"name": s["name"], "from": s["from"], "to": s["to"], "league": s["league"]})
    # the open-ended last spell is the current club: name it as the app does and close it on this season
    last = spells[-1] if spells else None
    if last and last["to"] is None:
        last["name"] = current["name"]; last["to"] = SEASON_END
        if last["from"] is None:
            last["from"] = current["from"]
    else:
        spells.append({"name": current["name"], "from": current["from"], "to": SEASON_END, "league": None})
    return spells[::-1]


for c in clubs:
    code = c["club"]
    roster = rows("""select s.player, p.name, s.dorsal, s.position, p.height_cm, p.weight_kg, p.birth_date, p.country
                     from roster_stints s join players p using (player) where s.club = ? and s.active
                     order by try_cast(s.dorsal as integer) nulls last, p.name""", code)
    players = []
    for r in roster:
        lines = rows("""select b.*, g.round, g.phase, g.date, g.home, g.away, g.home_score, g.away_score
                        from box b join games g using (game) where b.player = ? and b.minutes > 0 order by g.date, g.game""", r["player"])
        gidx = {b["game"]: i for i, b in enumerate(lines)}
        tot = {k: sum(b[k] or 0 for b in lines) for k in STAT_KEYS}
        tot["min"] = round(sum(b["minutes"] for b in lines), 1); tot["gp"] = len(lines); tot["starts"] = sum(1 for b in lines if b["starter"])
        # log column 16: started the game
        log = [[gidx[b["game"]], round(b["minutes"], 1), b["pts"], b["reb"], b["ast"], b["stl"], b["blk"], b["tov"], b["fgm2"], b["fga2"], b["fgm3"], b["fga3"], b["ftm"], b["fta"], b["pir"], b["plusminus"], int(bool(b["starter"]))] for b in lines]
        # club games he missed: DNP when he was in the box with no minutes, NR when he was not dressed at all
        zero = {z["game"] for z in rows("select game from box where player = ? and minutes = 0", r["player"])}
        absent = [{"round": g["round"], "date": str(g["date"]), "home": g["home"], "away": g["away"], "hs": g["home_score"], "as": g["away_score"], "kind": "DNP" if g["game"] in zero else "NR"}
                  for g in rows("select game, round, date, home, away, home_score, away_score from games where played and ? in (home, away) order by date, game", code) if g["game"] not in gidx]
        # shot columns: 9 = expectation for a league-average shooter (context only), 10 = the shooter-aware probability; every
        # "expected" figure on the page uses column 9 so the season stats and the profile panel agree
        # columns 11 to 14 come from the play-by-play layer: assisted (makes only), and-one, blocked (misses only), seconds into the possession
        sh = rows("""select s.game, s.club, s.x, s.y, s.made, s.pts, s.minute, s.zone, s.fastbreak, s.second_chance, x.xfg_ctx, x.xfg, c.assisted, c.fouled, c.blocked, c.poss_sec
                     from shots s left join shots_xfg x using (game, seq) left join shot_context c using (game, seq) where s.player = ? order by s.game, s.minute, s.seq""", r["player"])
        rnd = lambda v: round(v, 3) if v is not None else None
        shots = [[gidx[s["game"]], s["x"], s["y"], int(s["made"]), s["pts"], s["minute"], s["zone"], int(s["fastbreak"]), int(s["second_chance"]), rnd(s["xfg_ctx"]), rnd(s["xfg"]), s["assisted"], s["fouled"], s["blocked"], s["poss_sec"]] for s in sh if s["game"] in gidx]
        scored = [s for s in shots if s[9] is not None]
        xfg = {"att": len(scored), "xfg": round(sum(s[9] for s in scored) / len(scored), 4) if scored else None,
               "xpts": round(sum(s[9] * s[4] for s in scored), 2), "pts": sum(s[3] * s[4] for s in scored)} if scored else None
        if xfg and DEF_ADJ:                        # schedule-adjusted expectation: the defence faced, by zone
            adj = sum((s["made"] - (s["xfg_ctx"] + DEF_ADJ.get(opp_of(s["game"], s["club"]), {}).get(zone_of(s["x"], s["y"], s["pts"]), 0.0))) * s["pts"] for s in sh if s["game"] in gidx and s["xfg_ctx"] is not None)
            xfg["pae_adj"] = round(adj, 2)
        role = role_metrics(lines)
        if role and (rp := RAPM_P.get(r["player"])):
            role.update({"rapm": rp["t"], "rapm_o": rp["o"], "rapm_d": rp["d"], "rapm_poss": rp["poss"]})
        if role and r["player"] in WPA:
            role["wpa"] = round(WPA[r["player"]], 2)
        # the same shares for each game on its own, in log order, so the stats band can show a single game
        wg = WPA_G.get(r["player"], {})
        role_g = [{**{k: m[k] for k in ("usg", "ast_pct", "tov_pct", "reb_pct")}, "wpa": round(wg[b["game"]], 2) if b["game"] in wg else None} if (m := role_metrics([b])) else None for b in lines]
        games = [{"code": b["game"], "round": b["round"], "date": str(b["date"]), "home": b["home"], "away": b["away"], "hs": b["home_score"], "as": b["away_score"], "phase": b["phase"], "own": b["club"],
                  "poss": game_poss(b["game"])} for b in lines]
        players.append({"pid": "P" + r["player"], "name": r["name"], "dorsal": r["dorsal"], "position": r["position"], "height": r["height_cm"], "weight": r["weight_kg"], "career": career_of(r["player"], code), "career_src": "wikipedia" if r["player"] in WIKI else "euroleague",
                        "birth": str(r["birth_date"]) if r["birth_date"] else None, "country": r["country"],
                        "photo": f"photos/{r['player']}.webp" if os.path.exists(os.path.join(ROOT, "photos", f"{r['player']}.webp")) else None,
                        "cur": {"tot": tot, "log": log, "absent": absent, "shots": shots, "games": games, "xfg": xfg, "profile": profile_of(r["player"], gidx), "role": role, "role_g": role_g, "pos_group": pos_group(r["position"]),
                                "partners": assist_partners(r["player"], tot["ast"]), "clutch": CLUTCH_P.get(r["player"]), "duels": player_duels(r["player"])}})
    collected[code] = players

# league percentiles among rotation players (3+ games, 10+ minutes a game), per game and per 40 minutes; turnovers inverted so higher is better
COUNTING = ("pts", "reb", "ast", "stl", "blk", "tov", "pir", "plusminus")
def per_game(tot, per40=False):
    gp = tot["gp"] or 1
    fga = tot["fga2"] + tot["fga3"]
    scale = (40 / tot["min"]) if per40 and tot["min"] else (1 / gp)
    return {**{k: tot[k] * scale for k in COUNTING},
            "fg2": tot["fgm2"] / tot["fga2"] if tot["fga2"] >= 15 else None, "fg3": tot["fgm3"] / tot["fga3"] if tot["fga3"] >= 15 else None,
            "ft": tot["ftm"] / tot["fta"] if tot["fta"] >= 10 else None, "ts": tot["pts"] / (2 * (fga + 0.44 * tot["fta"])) if fga else None}
eligible = lambda tot: tot["gp"] >= 3 and tot["min"] / tot["gp"] >= 10
pools = {False: [], True: []}
ROLE_KEYS = ("usg", "ast_pct", "tov_pct", "reb_pct", "fg3_rate", "ft_rate", "onoff_shrunk", "rapm", "wpa")
def full_rates(cur, per40=False):
    d = per_game(cur["tot"], per40)
    d.update({k: (cur["role"] or {}).get(k) for k in ROLE_KEYS})
    return d
pos_pools = {}
for ps in collected.values():
    for p in ps:
        if eligible(p["cur"]["tot"]):
            pools[False].append(full_rates(p["cur"])); pools[True].append(full_rates(p["cur"], True))
            pos_pools.setdefault(p["cur"]["pos_group"], []).append(full_rates(p["cur"]))
league_n = len(pools[False])
INVERT = {"tov", "tov_pct"}
def pct_against(pool, me):
    out = {}
    for k, v in me.items():
        if v is None:
            out[k] = None; continue
        vals = [r[k] for r in pool if r.get(k) is not None]
        out[k] = round(100 * sum(1 for x in vals if (x > v if k in INVERT else x < v)) / len(vals)) if vals else None
    return out
def percentiles(tot, per40=False):
    if league_n < 20 or not eligible(tot):
        return None
    return pct_against(pools[per40], per_game(tot, per40))


def league_refs(season):
    """League FG% and points per attempt by zone, and the shooting splits, from a season's warehouse. None while the season is thin."""
    w = os.path.join(ROOT, "warehouse", season)
    if not all(os.path.exists(os.path.join(w, t + ".parquet")) for t in ("shots", "box")):
        return None
    sh = con.execute(f"select x, y, pts, made::int from read_parquet('{os.path.join(w, 'shots.parquet')}')").fetchall()
    if len(sh) < 1000:
        return None
    acc = {k: [0, 0, 0] for k in ("rim", "paint", "mid", "c3", "a3")}
    for x, y, pts, made in sh:
        z = acc[zone_of(x, y, pts)]; z[0] += 1; z[1] += made; z[2] += made * pts
    acc["three"] = [acc["c3"][i] + acc["a3"][i] for i in range(3)]
    zones = {k: {"att": a, "fg": round(m / a, 4), "ppa": round(p / a, 3)} for k, (a, m, p) in acc.items()}
    # shot mix and finishing by position group, from the same season's roster positions
    by_pos = None
    stint_path = os.path.join(w, "roster_stints.parquet")
    if os.path.exists(stint_path):
        posmap = {p: pos_group(pos) for p, pos in con.execute(f"select player, position from read_parquet('{stint_path}') order by active, start_date").fetchall()}
        pacc = {}
        for x, y, pts, made, player in con.execute(f"select x, y, pts, made::int, player from read_parquet('{os.path.join(w, 'shots.parquet')}')").fetchall():
            z = pacc.setdefault(posmap.get(player, "Forward"), {k: [0, 0] for k in ("rim", "paint", "mid", "c3", "a3")})[zone_of(x, y, pts)]
            z[0] += 1; z[1] += made
        by_pos = {g: {"att": sum(v[0] for v in zs.values()), "zones": {k: {"share": round(v[0] / sum(q[0] for q in zs.values()), 4), "fg": round(v[1] / v[0], 4) if v[0] else None} for k, v in zs.items()}} for g, zs in pacc.items()}
    fgm2, fga2, fgm3, fga3, ftm, fta, pts = con.execute(f"select sum(fgm2), sum(fga2), sum(fgm3), sum(fga3), sum(ftm), sum(fta), sum(pts) from read_parquet('{os.path.join(w, 'box.parquet')}')").fetchone()
    splits = {"fg2": round(fgm2 / fga2, 4), "fg3": round(fgm3 / fga3, 4), "fg": round((fgm2 + fgm3) / (fga2 + fga3), 4), "ft": round(ftm / fta, 4), "ts": round(pts / (2 * (fga2 + fga3 + 0.44 * fta)), 4)}
    return {"season": season, "shots": len(sh), "zones": zones, "splits": splits, "by_pos": by_pos}


CLUTCH_C = {}
league = league_refs(SEASON) or (league_refs(PRIORS["reference_season"]) if PRIORS else None)
for code, players in collected.items():
    for p in players:
        tot = p["cur"]["tot"]
        p["cur"]["pct"] = percentiles(tot)
        p["cur"]["pct40"] = percentiles(tot, True)
        pool = pos_pools.get(p["cur"]["pos_group"], [])
        p["cur"]["pct_pos"] = pct_against(pool if len(pool) >= 20 else pools[False], full_rates(p["cur"])) if league_n >= 20 and eligible(tot) else None
        p["cur"]["pos_n"] = len(pool) if len(pool) >= 20 else league_n
        p["cur"]["per40"] = {k: round(tot[k] * 40 / tot["min"], 1) for k in COUNTING} if tot["min"] else None
    played = con.execute("select count(*) from games where played and ? in (home, away)", [code]).fetchone()[0]
    upcoming = rows("select game as code, round, cast(date as varchar) as date, home, away, phase from games where not played and ? in (home, away) order by date limit 10", code)
    CLUTCH_C[code] = club_clutch(code)
    json.dump({"code": code, "season": SEASON, "label": label(SEASON), "games_played": played, "upcoming": upcoming, "players": players, "assists": club_assists(code), "clutch": CLUTCH_C[code], "real_code": code},
              open(os.path.join(OUT, f"{code}.json"), "w"), separators=(",", ":"), ensure_ascii=False)
    summary.append((code, len(players), played, sum(len(p["cur"]["shots"]) for p in players)))
# share stubs: the app is one hash-routed page, which link previews cannot read, so every player gets a static p/<pid>.html carrying his
# Open Graph card (name, club, photo) that forwards straight to his page. "Copy link" on the page hands out these URLs.
def display_name(raw):
    sur, _, first = (raw or "").partition(",")
    fix = lambda t: re.sub(r"(^|[\s\-'.])(\S)", lambda m: m.group(1) + m.group(2).upper(), t.strip().lower())
    return f"{fix(first)} {fix(sur)}".strip()
STUB = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{name} · {club} · Euroleague Player Lab</title>'
        '<meta name="description" content="{desc}"><meta property="og:type" content="profile"><meta property="og:site_name" content="Euroleague Player Lab"><meta property="og:title" content="{name} · {club}">'
        '<meta property="og:description" content="{desc}"><meta property="og:image" content="{image}"><meta property="og:image:width" content="1200"><meta property="og:image:height" content="630"><meta property="og:url" content="{url}"><meta name="twitter:card" content="summary_large_image">'
        '<link rel="canonical" href="{self}"><script>try{{sessionStorage.setItem("pl-in","1")}}catch(e){{}}location.replace({rel_js})</script>'
        '<style>body{{margin:0;background:#060708;color:#c6cbd4;font:15px/1.5 system-ui,sans-serif}}main{{max-width:720px;margin:0 auto;padding:36px 20px}}h1{{font-size:34px;line-height:1.05;margin:0 0 4px;color:#fff}}h1 span{{color:{accent}}}'
        'p{{margin:8px 0}}a{{color:{accent}}}img{{max-width:100%;height:auto;display:block;margin:18px 0}}dl{{display:grid;grid-template-columns:max-content 1fr;gap:4px 16px;margin:14px 0}}dt{{color:#8a919f;text-transform:uppercase;font-size:12px;letter-spacing:.12em}}dd{{margin:0}}'
        'ol{{padding-left:20px}}.go{{display:inline-block;margin-top:14px;padding:12px 20px;background:{accent};color:#0b0d10;font-weight:800;text-decoration:none;text-transform:uppercase;letter-spacing:.12em}}</style></head>'
        '<body><main><p>{club} · Euroleague {season}</p><h1>{first} <span>{sur}</span></h1><p>{desc}</p><img src="../cards/{pid}.jpg" alt="" width="1200" height="630">'
        '<dl>{facts}</dl>{career}<a class="go" href="{rel}">Open in Player Lab</a><p><a href="../">Euroleague Player Lab</a>: shot charts, shooting profiles and season stats for every player, rebuilt after every game.</p></main></body></html>')
# share cards: one 1200x630 JPEG per player for link previews (about 45 KB each; PNG would be five times that), drawn from the roster fields alone (name, number, club, position,
# photo) so it changes only when those do; cards/manifest.json holds each card's input hash and skips the unchanged ones
import hashlib
CARDS = os.path.join(ROOT, "cards"); os.makedirs(CARDS, exist_ok=True)
FONT_DIR = os.path.join(ROOT, "fonts")
card_manifest_path = os.path.join(CARDS, "manifest.json")
card_manifest = json.load(open(card_manifest_path)) if os.path.exists(card_manifest_path) else {}
def hex_rgb(h):
    h = h.lstrip("#"); return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
def font(name, size):
    from PIL import ImageFont
    return ImageFont.truetype(os.path.join(FONT_DIR, name), size)
def fit(draw, text, name, size, max_w, floor=40):
    """The largest size at or under `size` at which `text` fits `max_w`."""
    while size > floor:
        f = font(name, size)
        if draw.textlength(text, font=f) <= max_w:
            return f
        size -= 4
    return font(name, floor)
def draw_card(p, club, base, accent, out):
    from PIL import Image, ImageDraw
    Wc, Hc = 1200, 630
    im = Image.new("RGB", (Wc, Hc), (14, 16, 19)); d = ImageDraw.Draw(im)
    b, a = hex_rgb(base), hex_rgb(accent)
    lum = 0.2126 * b[0] + 0.7152 * b[1] + 0.0722 * b[2]
    wedge = b if lum > 18 else tuple(min(255, v + 46) for v in b)     # near-black bases lift so the wedge keeps its shape
    d.polygon([(0, 0), (560, 0), (440, Hc), (0, Hc)], fill=wedge)
    for x in range(-40, Wc + 40, 44):                                  # the hazard stripe along the top
        d.polygon([(x, 0), (x + 22, 0), (x + 10, 14), (x - 12, 14)], fill=a)
    d.rectangle([0, 14, Wc, 16], fill=(36, 39, 46))
    first_last = display_name(p["name"]).split(" ", 1)
    first, sur = (first_last[0], first_last[1]) if len(first_last) == 2 else ("", first_last[0])
    # photo on the wedge, number behind it
    if p["dorsal"]:
        fn = font("BarlowCondensed-BlackItalic.ttf", 300)
        d.text((30, Hc - 300), str(p["dorsal"]), font=fn, fill=tuple(min(255, v + 28) for v in wedge))
    if p["photo"] and os.path.exists(os.path.join(ROOT, p["photo"])):
        ph = Image.open(os.path.join(ROOT, p["photo"])).convert("RGBA")
        h = Hc - 40; w = round(ph.width * h / ph.height); ph = ph.resize((w, h), Image.BICUBIC)
        im.paste(ph, (110, Hc - h), ph)
    # name, club, position on the right
    x0 = 600
    d.text((x0, 60), f"EUROLEAGUE {label(SEASON)}", font=font("BarlowCondensed-Bold.ttf", 30), fill=(138, 145, 159))
    y = 110
    if first:
        f1 = fit(d, first.upper(), "BarlowCondensed-BlackItalic.ttf", 96, Wc - x0 - 40); d.text((x0, y), first.upper(), font=f1, fill=(255, 255, 255)); y += 96
    f2 = fit(d, sur.upper(), "BarlowCondensed-BlackItalic.ttf", 132, Wc - x0 - 40, 56); d.text((x0, y), sur.upper(), font=f2, fill=a); y += int(f2.size * 1.05) + 14
    line = " · ".join(x for x in ((f"#{p['dorsal']}" if p["dorsal"] else ""), club, p["position"] or "") if x)
    d.text((x0, y), line.upper(), font=fit(d, line.upper(), "BarlowCondensed-Bold.ttf", 34, Wc - x0 - 40, 24), fill=(198, 203, 212))
    d.text((x0, Hc - 70), "Shot chart · shooting profile · season stats", font=font("Barlow-Regular.ttf", 24), fill=(138, 145, 159))
    d.text((Wc - 40 - d.textlength("elplayerlab.com", font=font("BarlowCondensed-Bold.ttf", 28)), Hc - 46), "elplayerlab.com", font=font("BarlowCondensed-Bold.ttf", 28), fill=a)
    im.save(out, "JPEG", quality=80, optimize=True, progressive=True)
def home_card(out):
    from PIL import Image, ImageDraw
    Wc, Hc = 1200, 630
    im = Image.new("RGB", (Wc, Hc), (6, 7, 8)); d = ImageDraw.Draw(im)
    for x in range(-40, Wc + 40, 44):
        d.polygon([(x, 0), (x + 22, 0), (x + 10, 14), (x - 12, 14)], fill=(242, 111, 33))
    # a faint half court on the right
    g = (34, 38, 46); cx, by = 1000, Hc + 4                              # basket end at the bottom edge
    d.rectangle([cx - 560, 30, cx + 560, by], outline=g, width=4)         # the half court, running off the right edge
    d.rectangle([cx - 100, by - 300, cx + 100, by], outline=g, width=4)   # the key
    d.ellipse([cx - 72, by - 372, cx + 72, by - 228], outline=g, width=4) # free-throw circle
    d.arc([cx - 340, by - 340, cx + 340, by + 340], 180, 360, fill=g, width=4)   # three-point arc
    d.arc([cx - 60, by - 110, cx + 60, by + 10], 180, 360, fill=g, width=4)      # restricted area
    d.text((80, 150), "PLAYER", font=font("BarlowCondensed-BlackItalic.ttf", 180), fill=(255, 255, 255))
    d.text((80, 300), "LAB", font=font("BarlowCondensed-BlackItalic.ttf", 180), fill=(242, 111, 33))
    d.text((84, 90), f"EUROLEAGUE {label(SEASON)}", font=font("BarlowCondensed-Bold.ttf", 34), fill=(138, 145, 159))
    d.text((84, 500), "Every shot, every player, every club.", font=font("Barlow-Regular.ttf", 32), fill=(198, 203, 212))
    d.text((84, 545), "Shot charts, shooting profiles and season stats, rebuilt within minutes of every final.", font=font("Barlow-Regular.ttf", 24), fill=(138, 145, 159))
    im.save(out, "PNG", optimize=True)
os.makedirs(os.path.join(ROOT, "og"), exist_ok=True)
if not os.path.exists(os.path.join(ROOT, "og", "home.png")):
    home_card(os.path.join(ROOT, "og", "home.png"))
stub_dir = os.path.join(ROOT, "p")
os.makedirs(stub_dir, exist_ok=True)
keep = set()
cards_drawn = 0
for code, players in collected.items():
    club = next(c["name"] for c in clubs if c["club"] == code)
    for p in players:
        name = display_name(p["name"]); tot = p["cur"]["tot"]
        line = f"{tot['gp']} games · {tot['pts'] / tot['gp']:.1f} pts · {tot['reb'] / tot['gp']:.1f} reb · {tot['ast'] / tot['gp']:.1f} ast a game" if tot["gp"] else "shot chart, shooting profile and season stats"
        desc = f"{'#' + str(p['dorsal']) + ' · ' if p['dorsal'] else ''}{p['position'] or p['cur']['pos_group']} · {club} · {label(SEASON)} · {line}"
        rel = f"../#{code}/{p['pid']}"
        photo_path = os.path.join(ROOT, p["photo"]) if p["photo"] else None
        digest = hashlib.sha1(json.dumps([p["name"], p["dorsal"], p["position"], club, code, p["photo"], hashlib.sha1(open(photo_path, "rb").read()).hexdigest() if photo_path and os.path.exists(photo_path) else None, 2]).encode()).hexdigest()[:16]
        card = os.path.join(CARDS, f"{p['pid']}.jpg")
        if card_manifest.get(p["pid"]) != digest or not os.path.exists(card):
            base, accent = PALETTES.get(code, DEFAULT_PALETTE); draw_card(p, club, base, accent, card); card_manifest[p["pid"]] = digest; cards_drawn += 1
        parts = name.split(" ", 1); first, sur = (parts[0], parts[1]) if len(parts) == 2 else ("", parts[0])
        facts = "".join(f"<dt>{k}</dt><dd>{html.escape(str(v))}</dd>" for k, v in (("Number", p["dorsal"]), ("Position", p["position"]), ("Height", f"{p['height']} cm" if p["height"] else None), ("Weight", f"{p['weight']} kg" if p["weight"] else None), ("Born", p["birth"]), ("Country", p["country"])) if v)
        spell = lambda s: f"{s['name']}{' (' + s['league'] + ')' if s.get('league') else ''} {s['from'] or ''}{('-' + str(s['to'])) if s.get('to') and s['to'] != s['from'] else ''}".strip()
        career_html = f"<h2>Career</h2><ol>{''.join(f'<li>{html.escape(spell(s))}</li>' for s in p['career'])}</ol>" if p.get("career") else ""
        page = STUB.format(name=html.escape(name), first=html.escape(first), sur=html.escape(sur), club=html.escape(club), desc=html.escape(desc), image=f"{SITE}cards/{p['pid']}.jpg", pid=p["pid"],
                           url=f"{SITE}#{code}/{p['pid']}", self=f"{SITE}p/{p['pid']}.html", rel=rel, rel_js=json.dumps(rel), accent=PALETTES.get(code, DEFAULT_PALETTE)[1], season=label(SEASON), facts=facts, career=career_html)
        fn = f"{p['pid']}.html"; keep.add(fn)
        path = os.path.join(stub_dir, fn)
        if not os.path.exists(path) or open(path, encoding="utf-8").read() != page:
            open(path, "w", encoding="utf-8").write(page)
for fn in os.listdir(stub_dir):
    if fn.endswith(".html") and fn not in keep:
        os.remove(os.path.join(stub_dir, fn))
for pid in [k for k in card_manifest if f"{k}.html" not in keep]:      # a player who left the league loses his card
    card_manifest.pop(pid, None)
    if os.path.exists(os.path.join(CARDS, f"{pid}.jpg")): os.remove(os.path.join(CARDS, f"{pid}.jpg"))
json.dump(card_manifest, open(card_manifest_path, "w"), indent=0, sort_keys=True)
print(f"share stubs: {len(keep)} under p/, cards drawn: {cards_drawn}")
# search engines: every player page listed, the code and data folders kept out, and a 404 in house style with the club grid and the search
status_path = os.path.join(W, "status.json")
_st = json.load(open(status_path)) if os.path.exists(status_path) else {}
lastmod = (_st.get("checked_at") or datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"))[:10]
urls = [SITE, SITE + "monitor.html"] + [f"{SITE}p/{fn[:-5]}.html" for fn in sorted(keep)]
open(os.path.join(ROOT, "sitemap.xml"), "w", encoding="utf-8").write('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
    + "".join(f"  <url><loc>{u}</loc><lastmod>{lastmod}</lastmod></url>\n" for u in urls) + "</urlset>\n")
open(os.path.join(ROOT, "robots.txt"), "w", encoding="utf-8").write("User-agent: *\nAllow: /\nDisallow: /build.py\nDisallow: /README.md\nDisallow: /model/\nDisallow: /tests/\nDisallow: /warehouse/\nDisallow: /cache/\nDisallow: /service/\nDisallow: /teams/\nDisallow: /data/\n"
    + f"Sitemap: {SITE}sitemap.xml\n")
club_grid = "".join(f'<a href="/#{c["club"]}"><img src="/{c["logo"]}" alt="" width="34" height="34" loading="lazy">{html.escape(c["short"] or c["club"])}</a>' for c in clubs if c["logo"])
open(os.path.join(ROOT, "404.html"), "w", encoding="utf-8").write(f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Page not found · Euroleague Player Lab</title><meta name="robots" content="noindex"><link rel="icon" href="/icons/icon-192.png">
<style>@font-face{{font-family:'Barlow Condensed';font-style:italic;font-weight:900;font-display:swap;src:url(/fonts/cond-900i.woff2) format('woff2')}}@font-face{{font-family:'Barlow Condensed';font-weight:700;font-display:swap;src:url(/fonts/cond-700.woff2) format('woff2')}}
body{{margin:0;background:#f4f6f8;color:#2b3038;font:15px/1.5 Barlow,system-ui,sans-serif}}.bar{{height:6px;background:repeating-linear-gradient(-60deg,#1f2b47 0 18px,#f26f21 18px 22px,#1f2b47 22px 40px)}}main{{max-width:1180px;margin:0 auto;padding:48px 20px 64px}}
h1{{font-family:'Barlow Condensed',Impact,sans-serif;font-style:italic;font-weight:900;font-size:clamp(56px,10vw,120px);line-height:.85;margin:0;text-transform:uppercase;color:#0b0d10}}h1 span{{color:#f26f21;display:block}}p{{max-width:56ch;font-size:17px}}
.q{{margin:24px 0 8px;max-width:440px;position:relative}}.q input{{width:100%;box-sizing:border-box;background:transparent;border:0;border-bottom:2px solid #c5c9d2;color:#0b0d10;font:700 19px 'Barlow Condensed',sans-serif;letter-spacing:.06em;text-transform:uppercase;padding:8px 0 6px;outline:0}}.q input:focus{{border-bottom-color:#f26f21}}
.q ul{{list-style:none;margin:0;padding:6px 0;background:#ffffff;border:1px solid #d9dee6;border-top:3px solid #f26f21;position:absolute;left:0;right:0;z-index:2}}.q li a{{display:flex;gap:12px;padding:9px 14px;color:#2b3038;text-decoration:none;font:700 16px 'Barlow Condensed',sans-serif;text-transform:uppercase}}.q li a:hover{{background:#191c22;color:#fff}}.q li small{{margin-left:auto;color:#8a919f;font-size:12px;letter-spacing:.08em}}
h2{{font-family:'Barlow Condensed',sans-serif;font-weight:700;font-size:14px;letter-spacing:.2em;text-transform:uppercase;color:#5d6573;margin:36px 0 12px}}.clubs{{display:grid;grid-template-columns:repeat(auto-fill,minmax(104px,1fr));gap:1px;background:#d9dee6;border:1px solid #d9dee6}}
.clubs a{{display:flex;flex-direction:column;align-items:center;gap:8px;padding:14px 6px 11px;background:#ffffff;color:#2b3038;text-decoration:none;font:700 11px 'Barlow Condensed',sans-serif;letter-spacing:.1em;text-transform:uppercase;text-align:center}}.clubs a:hover{{background:#eef1f5;color:#0b0d10}}.clubs img{{filter:drop-shadow(0 0 2.5px rgba(255,255,255,.45))}}
.home{{display:inline-block;margin-top:28px;padding:14px 26px;background:#f26f21;color:#0b0d10;font:800 16px 'Barlow Condensed',sans-serif;letter-spacing:.16em;text-transform:uppercase;text-decoration:none;clip-path:polygon(10px 0,100% 0,calc(100% - 10px) 100%,0 100%)}}</style></head>
<body><div class="bar"></div><main><h1>Not<span>found</span></h1><p>That address has no page. Find a player below, pick a club, or start from the opening page.</p>
<div class="q"><input type="search" id="q" placeholder="Find a player" aria-label="Find a player" autocomplete="off"><ul id="hits" hidden></ul></div>
<h2>Clubs</h2><div class="clubs">{club_grid}</div><a class="home" href="/">Opening page</a></main>
<script>
const fold = s => (s || '').normalize('NFD').replace(/[\\u0300-\\u036f]/g, '').toLowerCase();
const cap = s => s.toLowerCase().replace(/(^|[\\s\\-'.])(\\S)/g, (m, p, c) => p + c.toUpperCase());
let roster = null; const q = document.getElementById('q'), hits = document.getElementById('hits');
q.addEventListener('input', async () => {{
  if (!roster) {{ try {{ roster = await (await fetch('/teams/{SEASON}/roster.json')).json(); }} catch (e) {{ roster = []; }} }}
  const t = fold(q.value).trim().split(/\\s+/).filter(Boolean); if (!t.length) {{ hits.hidden = true; return; }}
  const rows = roster.filter(r => {{ const w = fold(r.name + ' ' + r.club); return t.every(x => w.includes(x)); }}).slice(0, 8);
  hits.innerHTML = rows.map(r => {{ const [sur, first] = r.name.split(',').map(s => s.trim()); return `<li><a href="/p/${{r.pid}}.html">${{cap(first || '')}} ${{cap(sur)}}<small>${{r.club}}</small></a></li>`; }}).join('') || '<li><a>No player matches</a></li>';
  hits.hidden = false;
}});
</script></body></html>''')
print("sitemap.xml, robots.txt, 404.html written")
# build feed: one item per build that changed the game or shot count, newest first, as JSON Feed and RSS
hist_path = os.path.join(W, "run_history.jsonl")
runs = [json.loads(l) for l in open(hist_path, encoding="utf-8") if l.strip()] if os.path.exists(hist_path) else []
items, prev = [], None
for r in runs:
    if not r.get("ok"):
        continue
    key = (r.get("games"), r.get("shots"))
    if key != prev:
        items.append(r)
    prev = key
items = items[-40:][::-1]
def item_text(r):
    return f"{r.get('games', 0)} games in, {r.get('shots', 0):,} shots charted, {r.get('players', 0)} players with stats."
feed = {"version": "https://jsonfeed.org/version/1.1", "title": "Euroleague Player Lab: updates", "home_page_url": SITE, "feed_url": SITE + "feed.json",
        "description": "One entry per rebuild that added games or shots.",
        "items": [{"id": r.get("run_id") or r["at"], "url": SITE, "title": f"Update {r['at'][:16].replace('T', ' ')} UTC: {r.get('games', 0)} games, {r.get('shots', 0):,} shots", "content_text": item_text(r), "date_published": r["at"]} for r in items]}
json.dump(feed, open(os.path.join(ROOT, "feed.json"), "w"), indent=1)
def rfc822(iso):
    return datetime.datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").strftime("%a, %d %b %Y %H:%M:%S +0000")
open(os.path.join(ROOT, "feed.xml"), "w", encoding="utf-8").write('<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0"><channel>'
    f"<title>Euroleague Player Lab: updates</title><link>{SITE}</link><description>One entry per rebuild that added games or shots.</description>"
    + "".join(f"<item><title>{html.escape(i['title'])}</title><link>{SITE}</link><guid isPermaLink=\"false\">{html.escape(i['id'])}</guid><pubDate>{rfc822(i['date_published'])}</pubDate><description>{html.escape(i['content_text'])}</description></item>" for i in feed["items"])
    + "</channel></rss>\n")
# fixture calendars: one .ics per club with every game of the season, results filled in as they land
CAL = os.path.join(ROOT, "cal"); os.makedirs(CAL, exist_ok=True)
club_name = {c["club"]: c["name"] for c in clubs}
ics_esc = lambda s: str(s).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
stamp = datetime.datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
for c in clubs:
    code = c["club"]
    gs = rows("select game, round, phase, date_utc, home, away, home_score, away_score, played from games where ? in (home, away) order by date_utc", code)
    ev = []
    for g in gs:
        if not g["date_utc"]:
            continue
        start = g["date_utc"]; end = start + datetime.timedelta(hours=2)
        title = f"R{g['round']} {club_name.get(g['home'], g['home'])} vs {club_name.get(g['away'], g['away'])}"
        desc = f"Final {g['home_score']}-{g['away_score']}" if g["played"] else "Euroleague fixture"
        ev.append("BEGIN:VEVENT\r\n" + f"UID:el{SEASON}-g{g['game']}@elplayerlab.com\r\nDTSTAMP:{stamp}\r\nDTSTART:{start.strftime('%Y%m%dT%H%M%SZ')}\r\nDTEND:{end.strftime('%Y%m%dT%H%M%SZ')}\r\n"
                  f"SUMMARY:{ics_esc(title)}\r\nDESCRIPTION:{ics_esc(desc)}\r\nURL:{SITE}#{code}\r\nEND:VEVENT\r\n")
    body = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Euroleague Player Lab//EN\r\nCALSCALE:GREGORIAN\r\nMETHOD:PUBLISH\r\n"
            f"X-WR-CALNAME:{ics_esc(c['name'])} · Euroleague {label(SEASON)}\r\nX-WR-TIMEZONE:UTC\r\n" + "".join(ev) + "END:VCALENDAR\r\n")
    path = os.path.join(CAL, f"{code}.ics")
    old = open(path, encoding="utf-8", newline="").read() if os.path.exists(path) else ""   # newline="" keeps the CRLF so the compare below is exact
    if re.sub(r"DTSTAMP:\S+", "", old) != re.sub(r"DTSTAMP:\S+", "", body):   # rewrite only when a fixture or result changed, not on every build
        open(path, "w", encoding="utf-8", newline="").write(body)
print(f"feed.json, feed.xml ({len(items)} items), cal/*.ics ({len(clubs)} clubs) written")

# position medians for the compare table (same labels as the page)
def compare_metrics(cur):
    tot, role, pr = cur["tot"], cur["role"] or {}, cur["profile"]
    per40 = lambda k: tot[k] * 40 / tot["min"] if tot["min"] else None
    zs = {}
    for s in cur["shots"]:
        k = zone_of(s[1], s[2], s[4]); z = zs.setdefault(k, [0, 0]); z[0] += 1; z[1] += s[3]
    natt = sum(v[0] for v in zs.values()); rim = zs.get("rim", [0, 0]); three = zs.get("c3", [0, 0])[0] + zs.get("a3", [0, 0])[0]
    fga = tot["fga2"] + tot["fga3"]
    return {"Minutes a game": tot["min"] / tot["gp"] if tot["gp"] else None, "Points per 40": per40("pts"), "Usage": role.get("usg"),
            "True shooting": tot["pts"] / (2 * (fga + 0.44 * tot["fta"])) if fga else None, "3P%": tot["fgm3"] / tot["fga3"] if tot["fga3"] >= 15 else None,
            "Assists per 40": per40("ast"), "Assist rate": role.get("ast_pct"), "Turnover rate": role.get("tov_pct"),
            "Rebounds per 40": per40("reb"), "Rebound rate": role.get("reb_pct"), "Rim FG%": rim[1] / rim[0] if rim[0] >= 10 else None, "Share of shots from three": three / natt if natt else None,
            "Shot quality": pr["quality_shrunk"] if pr else None, "Shooting skill per 100": 100 * pr["skill_shrunk"] if pr else None, "On / off per 40": role.get("onoff_shrunk"), "PIR per 40": per40("pir")}
medians = {}
for grp, ps in pos_pools.items():
    vals = {}
    for code, players in collected.items():
        for p in players:
            if p["cur"]["pos_group"] == grp and eligible(p["cur"]["tot"]):
                for k, v in compare_metrics(p["cur"]).items():
                    if v is not None:
                        vals.setdefault(k, []).append(v)
    medians[grp] = {k: round(sorted(v)[len(v) // 2], 3) for k, v in vals.items() if len(v) >= 10}

# ---- league leaderboards: points, rebounds and assists a game, and three-point percentage.
# Qualification is pro-rated off the player's own club's played games, the way the NBA pro-rates its 70%-of-games
# rule in season, so the size of the qualifying pool stays flat as the season grows instead of tripling. The
# three-point board is gated on attempts alone (volume is near-independent of accuracy) and ranked on the raw
# percentage; the gate starts at the 15 attempts the rest of this file already requires before it will print a 3P%.
LB_TOP = 10
LB_MPG = 10.0                     # the minutes half of the app's own pool rule
LB_GAME_SHARE = 0.7               # share of his club's played games a player must have appeared in
LB_ATT_FLOOR = 15                 # the settled gate, matching the attempts per_game() and compare_metrics() require
LB_ATT_PER_ROUND = 2.0
LB_ATT_EARLY = 5                  # floor of the provisional gate used before anyone can reach the settled one


def leaderboards():
    """Four boards plus the per-player ranks the page pins under them. Built from `collected`, not from SQL, so every
    pid on a board resolves to a player the site actually has a page for."""
    cg = {}
    for (game, club) in TG:
        cg[club] = cg.get(club, 0) + 1
    if not cg:
        return None, {}
    counts = sorted(cg.values())
    rounds = counts[len(counts) // 2]                       # median club, so one moved fixture cannot overstate progress
    min_3pa = max(LB_ATT_FLOOR, int(LB_ATT_PER_ROUND * rounds))
    min_gp = max(1, math.ceil(LB_GAME_SHARE * rounds))
    cands = [(p["pid"], p["cur"]["tot"], code) for code, ps in collected.items() for p in ps if p["cur"]["tot"]["gp"]]
    pg_pool = [(pid, t) for pid, t, code in cands
               if t["gp"] >= max(1, math.ceil(LB_GAME_SHARE * cg.get(code, rounds))) and t["min"] / t["gp"] >= LB_MPG]
    a3_pool = [(pid, t) for pid, t, _ in cands if t["fga3"] >= min_3pa]
    # Early in the season nobody has reached the settled gate yet, so rather than show an empty board, drop to the
    # highest attempt count that still fields a full ten. It lifts itself back to the settled gate within a few rounds.
    provisional = False
    if len(a3_pool) < LB_TOP:
        for t in range(min_3pa - 1, LB_ATT_EARLY - 1, -1):
            pool = [(pid, tt) for pid, tt, _ in cands if tt["fga3"] >= t]
            if len(pool) >= LB_TOP:
                min_3pa, a3_pool, provisional = t, pool, True
                break
        else:
            min_3pa, a3_pool, provisional = LB_ATT_EARLY, [(pid, tt) for pid, tt, _ in cands if tt["fga3"] >= LB_ATT_EARLY], True

    def order(key):
        return sorted(pg_pool, key=lambda x: (-x[1][key] / x[1]["gp"], -x[1]["gp"], x[1]["min"], x[0]))

    ranked = {k: order(k) for k in ("pts", "reb", "ast")}
    ranked["fg3"] = sorted(a3_pool, key=lambda x: (-x[1]["fgm3"] / x[1]["fga3"], -x[1]["fga3"], x[0]))
    rank_of = {k: {pid: i + 1 for i, (pid, _) in enumerate(v)} for k, v in ranked.items()}
    out = {"rounds": rounds, "min_gp": min_gp, "min_3pa": min_3pa, "min_mpg": LB_MPG,
           "att_settled": max(LB_ATT_FLOOR, int(LB_ATT_PER_ROUND * rounds)), "provisional": provisional,
           "n": {"pg": len(pg_pool), "fg3": len(a3_pool)},
           "top_3pa": max((t["fga3"] for _, t, _ in cands), default=0),
           "pts": [[pid, t["pts"], t["gp"]] for pid, t in ranked["pts"][:LB_TOP]],
           "reb": [[pid, t["reb"], t["gp"]] for pid, t in ranked["reb"][:LB_TOP]],
           "ast": [[pid, t["ast"], t["gp"]] for pid, t in ranked["ast"][:LB_TOP]],
           "fg3": [[pid, t["fgm3"], t["fga3"]] for pid, t in ranked["fg3"][:LB_TOP]]}
    return out, rank_of


FF_SUMS = ("tfga", "tfgm", "tfgm3", "tfta", "tftm", "ttov", "toreb", "tdreb")
def four_factors(t, o):
    """Dean Oliver's four factors from season (or game) box totals, offence then defence, each a percentage to one decimal:
    eFG%, TOV%, OREB%, FT/FGA for the club, then the opponent's eFG%, TOV%, the club's DREB% and the opponent's FT/FGA.
    The game page computes the same figures from a game's box totals (FF in template.html)."""
    r = lambda n, d: round(100 * n / d, 1) if d else None
    side = lambda a, b: [r(a["tfgm"] + 0.5 * a["tfgm3"], a["tfga"]), r(a["ttov"], a["tfga"] + 0.44 * a["tfta"] + a["ttov"]), r(a["toreb"], a["toreb"] + b["tdreb"]), r(a["tftm"], a["tfga"])]
    off, opp = side(t, o), side(o, t)
    return off + [opp[0], opp[1], r(t["tdreb"], t["tdreb"] + o["toreb"]), opp[3]]


def club_ratings():
    """Season-to-date pace, offensive and defensive rating per club, from the box totals, and the four factors (ff) from the
    same totals summed over the season."""
    out = {}
    for (game, club), t in TG.items():
        o = TG.get((game, opp_of(game, club))); poss = game_poss(game)
        if not o or not poss:
            continue
        r = out.setdefault(club, {"g": 0, "poss": 0.0, "pf": 0, "pa": 0, "t": dict.fromkeys(FF_SUMS, 0), "o": dict.fromkeys(FF_SUMS, 0)})
        r["g"] += 1; r["poss"] += poss; r["pf"] += t["tpts"]; r["pa"] += o["tpts"]
        for k in FF_SUMS:
            r["t"][k] += t[k] or 0; r["o"][k] += o[k] or 0
    return {c: {"g": r["g"], "pace": round(r["poss"] / r["g"], 1), "ortg": round(100 * r["pf"] / r["poss"], 1), "drtg": round(100 * r["pa"] / r["poss"], 1),
                "ff": four_factors(r["t"], r["o"])} for c, r in out.items() if r["poss"]}


def lineups_json():
    """Five-man lineups and per-player on/off from the reconstructed stints (lineups.py), written to teams/<season>/lineups.json
    for the Lineups page, which fetches it on demand. Possessions follow the site's estimate (FGA - OREB + TOV + 0.44 FTA), one
    count per side, so offensive rating divides by the lineup's own possessions and defensive rating by the opponent's."""
    st_path = os.path.join(W, "stints.parquet")
    if not os.path.exists(st_path):
        return None
    con.execute(f"create or replace view stints as select * from read_parquet('{st_path}')")
    poss = lambda r, k="": round(r[k + "fga"] - r[k + "oreb"] + r[k + "tov"] + 0.44 * r[k + "fta"], 1)
    def rate(pts, opp, po, pd):
        o = round(100 * pts / po, 1) if po >= 1 else None; d = round(100 * opp / pd, 1) if pd >= 1 else None
        return {"o": o, "d": d, "n": round(o - d, 1) if o is not None and d is not None else None}
    names = {}                                  # raw "SURNAME, FIRST" as the feed gives it; the page splits and cases it like every other name
    def name_of(pid):
        if pid not in names:
            r = rows("select name from players where player = ?", pid)
            names[pid] = r[0]["name"] if r else pid
        return names[pid]
    sums = "count(distinct game) g, sum(sec) sec, sum(pts) pts, sum(opp_pts) opp, sum(fga) fga, sum(oreb) oreb, sum(tov) tov, sum(fta) fta, sum(opp_fga) opp_fga, sum(opp_oreb) opp_oreb, sum(opp_tov) opp_tov, sum(opp_fta) opp_fta"
    lineups = []
    for r in rows(f"select club, players, {sums} from stints group by club, players having sum(sec) >= 120"):
        po, pd = poss(r), poss(r, "opp_")
        lineups.append({"c": r["club"], "p": sorted(r["players"], key=lambda pid: name_of(pid).partition(",")[0].strip()), "g": r["g"], "s": r["sec"], "pts": r["pts"], "opp": r["opp"], "poss": round((po + pd) / 2), **rate(r["pts"], r["opp"], po, pd)})
    lineups.sort(key=lambda l: (-(l["n"] if l["n"] is not None else -999), -l["s"]))
    team = {r["club"]: r for r in rows(f"select club, {sums} from stints group by club")}
    onoff = {}
    for r in rows(f"select club, player, {sums} from (select club, unnest(players) player, * exclude (club, players) from stints) group by club, player having sum(sec) >= 60"):
        tm = team[r["club"]]
        off = {k: tm[k] - r[k] for k in ("sec", "pts", "opp", "fga", "oreb", "tov", "fta", "opp_fga", "opp_oreb", "opp_tov", "opp_fta")}
        on_r, off_r = rate(r["pts"], r["opp"], poss(r), poss(r, "opp_")), rate(off["pts"], off["opp"], poss(off), poss(off, "opp_"))
        onoff.setdefault(r["club"], []).append({"pid": r["player"], "g": r["g"], "s": r["sec"], "off_s": off["sec"], "pm": r["pts"] - r["opp"], "off_pm": off["pts"] - off["opp"], "on": on_r, "off": off_r,
                                                "diff": round(on_r["n"] - off_r["n"], 1) if on_r["n"] is not None and off_r["n"] is not None else None, "tg": tm["g"]})
        name_of(r["player"])
    for ps in onoff.values():
        ps.sort(key=lambda p: -p["s"])
    # ---- every five a club used in each game and when it was on the floor, for the By game tab. Stints are contiguous and
    # in order of play, so the running sum of a club's stint seconds places each one on the game clock (0 .. game length).
    # A zero-second stint (a substitution around a free throw) keeps its points and its count but gets no segment.
    surname = lambda pid: name_of(pid).partition(",")[0].strip()
    counts = ("fga", "oreb", "tov", "fta", "opp_fga", "opp_oreb", "opp_tov", "opp_fta")
    gmeta = {g["game"]: g for g in rows("select game, round, cast(date as varchar) as date, home, away, home_score, away_score from games where played")}
    club_games = {}
    for r in rows("select * from stints order by club, game, stint"):
        club_games.setdefault((r["club"], r["game"]), []).append(r)
    bygame, n_bygame = {}, 0
    for (club, game), sts in club_games.items():
        g, fives, t = gmeta[game], {}, 0
        for s in sts:
            f = fives.setdefault(tuple(sorted(s["players"])), {"s": 0, "k": 0, "pts": 0, "opp": 0, "seg": [], "first": s["stint"], **{k: 0 for k in counts}})
            f["s"] += s["sec"]; f["k"] += 1; f["pts"] += s["pts"]; f["opp"] += s["opp_pts"]
            for k in counts:
                f[k] += s[k]
            if s["sec"]:
                f["seg"].append([t, t + s["sec"]])
            t += s["sec"]
        tot = {k: sum(s[k] for s in sts) for k in counts}
        lus = []
        for five, f in sorted(fives.items(), key=lambda kv: (-kv[1]["s"], kv[1]["first"])):
            po, pd = poss(f), poss(f, "opp_")
            lus.append({"p": sorted(five, key=surname), "s": f["s"], "k": f["k"], "pts": f["pts"], "opp": f["opp"], "po": po, "pd": pd, **rate(f["pts"], f["opp"], po, pd), "seg": f["seg"]})
        bygame.setdefault(club, []).append({"code": game, "round": g["round"], "date": g["date"], "home": g["home"], "away": g["away"], "hs": g["home_score"], "as": g["away_score"], "len": t,
                                            "pts": sum(s["pts"] for s in sts), "opp": sum(s["opp_pts"] for s in sts), "poss": round((poss(tot) + poss(tot, "opp_")) / 2), "lineups": lus})
        n_bygame += len(lus)
    for gs in bygame.values():
        gs.sort(key=lambda x: (x["date"], x["code"]), reverse=True)
    # player ids leave with the site's "P" prefix, the key the club files, roster.json and the #CLUB/PID routes use; the
    # feed's bare number never reaches the page (a bare id in a link lands the reader on the club's first player)
    P = lambda pid: "P" + pid
    for l in lineups:
        l["p"] = [P(x) for x in l["p"]]
    for ps in onoff.values():
        for pl in ps:
            pl["pid"] = P(pl["pid"])
    for gs in bygame.values():
        for g in gs:
            for l in g["lineups"]:
                l["p"] = [P(x) for x in l["p"]]
    names = {P(k): v for k, v in names.items()}
    BYGAME.update(bygame)                       # the game pages (games_json) carry each game's fives from here
    out = {"season": SEASON, "built": datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"), "games": {c: t["g"] for c, t in team.items()}, "names": names, "lineups": lineups, "onoff": onoff,
           "n_all": con.execute("select count(*) from (select club, players from stints group by 1, 2)").fetchone()[0], "bygame": bygame}
    json.dump(out, open(os.path.join(OUT, "lineups.json"), "w"), separators=(",", ":"), ensure_ascii=False)
    club_lineups(out)
    return {"n": len(lineups), "n_all": out["n_all"], "players": sum(len(v) for v in onoff.values()), "bygame": n_bygame}


def club_lineups(out):
    """One small file per club (teams/<season>/lineups/<CLUB>.json) for the club page, which shows only that club's fives and
    on/off: the full lineups.json grows every round and stays for the #lineups page alone. Same keys, cut to the one club."""
    ldir = os.path.join(OUT, "lineups")
    os.makedirs(ldir, exist_ok=True)
    for c in sorted(set(out["games"]) | set(out["onoff"])):
        ls = [l for l in out["lineups"] if l["c"] == c]
        oo = out["onoff"].get(c, [])
        pids = {p for l in ls for p in l["p"]} | {p["pid"] for p in oo}
        club = {"season": out["season"], "built": out["built"], "games": {c: out["games"].get(c, 0)}, "names": {k: v for k, v in out["names"].items() if k in pids},
                "lineups": ls, "onoff": {c: oo}}
        json.dump(club, open(os.path.join(ldir, c + ".json"), "w"), separators=(",", ":"), ensure_ascii=False)


BYGAME = {}


def game_star(g, lines):
    """The game's best player, named on the cover's board and story line: the winner's best line by PIR, then points, then name,
    so the player named never comes from the losing side. None when no winner's player had minutes."""
    win = g["home"] if g["home_score"] > g["away_score"] else g["away"]
    ls = [b for b in lines if b["club"] == win and b["minutes"]]
    return min(ls, key=lambda b: (-b["pir"], -b["pts"], b["name"])) if ls else None


def round_state(played, todo):
    """The latest round with a final: its unplayed games, the Next tile's games and whether the round is still open. The round is
    over, and its game of the round can be named, once every game is final; a game moved past the next round's first date (or
    more than a week past the round's last final when no later round is scheduled) counts as postponed and does not hold the
    round open. The Next tile lists the open round's remaining games, otherwise the following round's. Rows are
    [game, round, date, home, away]; played and todo are dicts with those keys, dates as ISO strings."""
    row = lambda g: [g["game"], g["round"], g["date"], g["home"], g["away"]]
    cur = max(g["round"] for g in played)
    rest = [g for g in todo if g["round"] == cur]
    later = [g for g in todo if g["round"] > cur]
    first = later and min(g["round"] for g in later)
    cutoff = min((g["date"] for g in later if g["round"] == first), default=None)
    if cutoff is None:
        cutoff = str(datetime.date.fromisoformat(max(g["date"] for g in played if g["round"] == cur)) + datetime.timedelta(days=7))
    waiting = [g for g in rest if g["date"] <= cutoff]
    nxt = [row(g) for g in waiting] if waiting else [row(g) for g in later if g["round"] == first]
    return [row(g) for g in rest], nxt, bool(waiting)


def games_json():
    """One file per played game for the game pages (teams/<season>/games/<game>.json, fetched when a game is opened): the
    score by quarter from the play-by-play, both box scores straight from the box table (the same lines the player pages
    log), every shot with its context-only xFG, and the fives each club used (lineups_json). Returns the latest game
    day for the cover's Last night strip. Every club's box points must add up to its final score, and the quarters to
    the final, or the build stops: a game page never disagrees with the standings."""
    gdir = os.path.join(OUT, "games")
    os.makedirs(gdir, exist_ok=True)
    for stale in glob.glob(os.path.join(gdir, "*.json")):
        os.remove(stale)
    ev_path = os.path.join(W, "events.parquet")
    if os.path.exists(ev_path):
        con.execute(f"create or replace view events as select * from read_parquet('{ev_path}')")
    played = rows("select game, round, phase, cast(date as varchar) as date, date_utc, home, away, home_score, away_score from games where played order by date_utc, game")
    if not played:
        return None
    # the club a player's page lives under (his active stint), so a box line links to it; a player who has left has no page
    page_club = {r["player"]: r["club"] for r in rows("select player, club from roster_stints where active")}
    photo = lambda pid: f"photos/{pid}.webp" if os.path.exists(os.path.join(ROOT, "photos", f"{pid}.webp")) else None
    by_round = {}
    for g in played:
        by_round.setdefault(g["round"], []).append([g["game"], g["home"], g["away"], g["home_score"], g["away_score"]])
    quarters = {}
    if os.path.exists(ev_path):
        for r in rows("""select game, period, max(score_home) h, max(score_away) a from events where score_home is not null or score_away is not null
                         group by 1, 2 order by 1, 2"""):
            quarters.setdefault(r["game"], []).append(r)
    # win probability (winprob.py): the play-by-play of each game, and each club's form from its earlier games this season
    WP = WP_MODEL
    wp_events = {}
    if os.path.exists(ev_path):
        for r in rows("select game, seq, period, club, playtype, clock_sec, score_home, score_away from events order by game, seq"):
            wp_events.setdefault(r["game"], []).append(r)
    wp_strength = winprob.strengths(played)
    keys = ("minutes", "pts", "fgm2", "fga2", "fgm3", "fga3", "ftm", "fta", "oreb", "dreb", "reb", "ast", "stl", "tov", "blk", "blka", "pf", "fd", "pir", "plusminus")
    tops, stars, story, n_lines = {}, {}, {}, 0
    for g in played:
        code, sides = g["game"], (g["home"], g["away"])
        score = {g["home"]: g["home_score"], g["away"]: g["away_score"]}
        # box lines in the order the league prints them: starters first, then by minutes; players without minutes stay listed (DNP)
        lines = rows(f"""select b.player, p.name, b.club, b.starter, {', '.join('b.' + k for k in keys)}, s.dorsal
                         from box b join players p using (player)
                         left join (select player, club, max_by(dorsal, start_date) dorsal from roster_stints group by 1, 2) s on s.player = b.player and s.club = b.club
                         where b.game = ? order by b.club, b.starter desc, b.minutes desc, p.name""", code)
        box, tot = {}, {}
        for c in sides:
            ls = [b for b in lines if b["club"] == c]
            t = {k: sum(b[k] or 0 for b in ls) for k in keys if k not in ("minutes", "plusminus")}
            t["min"] = round(sum(b["minutes"] or 0 for b in ls), 1)
            if t["pts"] != score[c]:
                raise SystemExit(f"game {code}: {c} box points add up to {t['pts']}, the final score says {score[c]}")
            tot[c] = t
            box[c] = [["P" + b["player"], b["name"], b["dorsal"], int(bool(b["starter"])), round(b["minutes"] or 0, 1), *[b[k] for k in keys[1:]],
                       page_club.get(b["player"]), photo(b["player"])] for b in ls]
            n_lines += len(ls)
        # the score at the end of each period, from the running score on the play-by-play (carried forward over periods with no basket)
        q, h, a = [], 0, 0
        for r in quarters.get(code, []):
            h, a = max(h, r["h"] or 0), max(a, r["a"] or 0)
            q.append([h, a])
        if q and q[-1] != [g["home_score"], g["away_score"]]:
            print(f"game {code}: play-by-play ends {q[-1]}, final {g['home_score']}-{g['away_score']}; quarter scores left out")
            q = []
        # the score at every minute for the game page's timeline; left out unless it passes each period's score at the period's end
        sc = winprob.minute_scores(wp_events[code], len(q)) if q and wp_events.get(code) else None
        if sc and any(sc[winprob.elapsed(i + 1, 0) // 60] != x for i, x in enumerate(q)):
            print(f"game {code}: minute scores do not meet the period scores; timeline left out")
            sc = None
        q = [[x[0] - (q[i - 1][0] if i else 0), x[1] - (q[i - 1][1] if i else 0)] for i, x in enumerate(q)]
        sh = rows("""select s.club, s.player, s.x, s.y, s.made, s.pts, s.minute, x.xfg_ctx, c.assisted from shots s left join shots_xfg x using (game, seq)
                     left join shot_context c using (game, seq) where s.game = ? order by s.minute, s.seq""", code)
        shots = [[sides.index(s["club"]), "P" + s["player"], s["x"], s["y"], int(s["made"]), s["pts"], s["minute"], round(s["xfg_ctx"], 3) if s["xfg_ctx"] is not None else None, s["assisted"]] for s in sh]
        # the chance the home club wins, sampled every few seconds of game time; left out when the feed does not end on the final score
        wp = None
        if WP and wp_events.get(code):
            S = winprob.states(wp_events[code], g["home"], g["away"])
            if S and S[-1][3] == g["home_score"] - g["away_score"]:
                wp = winprob.curve(WP["coef"], wp_events[code], dict(g, strength=wp_strength[code]))
            else:
                print(f"game {code}: play-by-play margin does not end on the final score; win probability left out")
        # the shape of the game for the cover's headlines: overtime, the winner's lowest win chance (%), the biggest lead each
        # side held (winner, loser) and how often the lead changed hands; None where the play-by-play does not end on the final
        story[code] = [int(len(q) > 4), None, None, None, None, None]
        if wp:
            story[code][1] = round(min(v if g["home_score"] > g["away_score"] else 1000 - v for v in wp["v"]) / 10)
            story[code][5] = round(winprob.excitement(wp["v"]), 1)
        S = winprob.states(wp_events[code], g["home"], g["away"]) if wp_events.get(code) else None
        if S and S[-1][3] == g["home_score"] - g["away_score"]:
            sign = 1 if g["home_score"] > g["away_score"] else -1
            ms = [s[3] * sign for s in S]
            leads = [m for m in ms if m]
            story[code][2:5] = [max([0, *ms]), max([0, *(-m for m in ms)]), sum(1 for a, b in zip(leads, leads[1:]) if (a > 0) != (b > 0))]
        # three standout lines: PIR, the league's own efficiency figure, then points
        top = sorted((b for b in lines if b["minutes"]), key=lambda b: (-b["pir"], -b["pts"], b["name"]))[:3]
        line = lambda b: ["P" + b["player"], b["name"], b["club"], b["pts"], b["reb"], b["ast"], b["pir"], page_club.get(b["player"]), photo(b["player"])]
        tops[code] = [line(b) for b in top]
        # the game's best player for the cover comes from the winning club only
        star = game_star(g, lines)
        stars[code] = line(star) if star else None
        fives = {c: next((x for x in BYGAME.get(c, []) if x["code"] == code), None) for c in sides}
        out = {"season": SEASON, "code": code, "round": g["round"], "phase": g["phase"], "date": g["date"], "home": g["home"], "away": g["away"], "hs": g["home_score"], "as": g["away_score"],
               "q": q, "wp": wp, "sc": sc, "box": box, "tot": tot, "shots": shots, "top": tops[code], "poss": game_poss(code),
               "fives": {c: ({k: f[k] for k in ("len", "pts", "opp", "poss", "lineups")} if f else None) for c, f in fives.items()},
               "round_games": by_round[g["round"]]}
        json.dump(out, open(os.path.join(gdir, f"{code}.json"), "w"), separators=(",", ":"), ensure_ascii=False)
    last_date = played[-1]["date"]
    day = [g for g in played if g["date"] == last_date]
    # every played game for the cover's Games section, newest first, kept compact because it rides in the page:
    # [game, round, date, home, away, home score, away score, best line's name, points, PIR, photo,
    #  overtime, winner's lowest win chance %, winner's biggest lead, loser's biggest lead, lead changes, swing]; the best line is the winner's
    best = lambda code: (lambda b: [b[1], b[3], b[6], b[8]] if b else [None] * 4)(stars[code])
    every = [[g["game"], g["round"], g["date"], g["home"], g["away"], g["home_score"], g["away_score"], *best(g["game"]), *story[g["game"]]] for g in reversed(played)]
    todo = rows("select game, round, cast(date as varchar) as date, home, away from games where not played order by round, date, game")
    rest, nxt, still = round_state(played, todo)
    return {"n": len(played), "lines": n_lines, "every": every, "next": nxt, "rest": rest, "open": still, "last": {"date": last_date, "games": [{"code": g["game"], "round": g["round"], "home": g["home"], "away": g["away"], "hs": g["home_score"], "as": g["away_score"], "top": stars[g["game"]]} for g in day]}}


def leaders_json():
    """One line per player with minutes this season, for the Leaders page (teams/<season>/leaders.json, fetched on demand).
    The numbers are the season totals and role rates the club files already carry, so the page agrees with every player
    page to the decimal; `q` is the leaderboards() gate (his share of the club's games at LB_MPG minutes a game). The Advanced
    group reads RAPM from the role rates and `pax`, points above a league-average shooter on his shots (xfg pts - xpts)."""
    L = LEADERS or {}
    cg = {}
    for (game, club) in TG:
        cg[club] = cg.get(club, 0) + 1
    rounds = L.get("rounds") or 0
    out_rows = []
    for code, ps in collected.items():
        need = max(1, math.ceil(LB_GAME_SHARE * cg.get(code, rounds)))
        for p in ps:
            t = p["cur"]["tot"]
            if not t["gp"]:
                continue
            role, xf = p["cur"]["role"] or {}, p["cur"]["xfg"]
            out_rows.append({"pid": p["pid"], "c": code, "name": p["name"], "d": p["dorsal"], "pos": p["cur"]["pos_group"], "gp": t["gp"], "gs": t["starts"], "min": t["min"],
                             **{k: t[k] for k in ("pts", "reb", "oreb", "dreb", "ast", "stl", "blk", "tov", "pir", "fgm2", "fga2", "fgm3", "fga3", "ftm", "fta", "pf")}, "pm": t["plusminus"],
                             "usg": role.get("usg"), "ast_pct": role.get("ast_pct"), "tov_pct": role.get("tov_pct"), "reb_pct": role.get("reb_pct"),
                             "rapm": role.get("rapm"), "rapm_o": role.get("rapm_o"), "rapm_d": role.get("rapm_d"), "wpa": role.get("wpa"), "pax": round(xf["pts"] - xf["xpts"], 2) if xf else None,
                             "q": int(t["gp"] >= need and t["min"] / t["gp"] >= LB_MPG),
                             **({"cl": [cl[k] for k in ("g", "sec") + CLUTCH_KEYS]} if (cl := p["cur"].get("clutch")) else {}),
                             **({"du": [du["w"], du["l"], *du["rival"]]} if (du := p["cur"].get("duels")) else {})})
    out = {"season": SEASON, "built": datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"), "rounds": rounds, "min_gp": L.get("min_gp"), "min_mpg": L.get("min_mpg", LB_MPG),
           "min_3pa": L.get("min_3pa"), "provisional": bool(L.get("provisional")), "games": cg, "rows": out_rows, "duels": duel_pairs()}
    drift_check(PREV_LEADERS, out)
    json.dump(out, open(os.path.join(OUT, "leaders.json"), "w"), separators=(",", ":"), ensure_ascii=False)
    return {"n": len(out_rows)}


def drift_check(old, new):
    """Build-to-build plausibility of every player's totals against the previous build (drift.py); the verdict goes to
    teams/<season>/drift.json and the log, a failure stops the build (PL_NO_DRIFT=1 overrides, for a known reset)."""
    if not old:
        return
    fails, warns = drift.check(old, new)
    json.dump({"checked": new["built"], "against": old.get("built"), "failures": fails, "warnings": warns}, open(os.path.join(OUT, "drift.json"), "w"), indent=1, ensure_ascii=False)
    for w in warns:
        print("drift warning:", w)
    for f in fails:
        print("DRIFT FAILURE:", f)
    print(f"drift check against the build of {old.get('built')}: {len(fails)} failure(s), {len(warns)} warning(s)")
    if fails and not os.environ.get("PL_NO_DRIFT"):
        raise SystemExit("drift check failed: the new build disagrees with the previous one beyond what new games explain (PL_NO_DRIFT=1 to override)")


def standings():
    """Record and standings from the played games: wins first, then point difference, then points for; every club listed."""
    rec = {c["club"]: {"code": c["club"], "gp": 0, "w": 0, "l": 0, "pf": 0, "pa": 0, "hw": 0, "hl": 0, "aw": 0, "al": 0, "form": [], "streak": 0} for c in clubs}
    for g in rows("select home, away, home_score, away_score, date, game from games where played order by date, game"):
        for side, own, opp, home in ((g["home"], g["home_score"], g["away_score"], True), (g["away"], g["away_score"], g["home_score"], False)):
            r = rec.get(side)
            if not r:
                continue
            won = own > opp
            r["gp"] += 1; r["pf"] += own; r["pa"] += opp; r["w" if won else "l"] += 1
            r[("h" if home else "a") + ("w" if won else "l")] += 1
            r["form"].append(1 if won else 0)
            r["streak"] = (r["streak"] + 1) if (won and r["streak"] >= 0) else (r["streak"] - 1) if (not won and r["streak"] <= 0) else (1 if won else -1)
    out = sorted(rec.values(), key=lambda r: (-r["w"], r["l"], -(r["pf"] - r["pa"]), -r["pf"]))
    for i, r in enumerate(out):
        r["pos"] = i + 1; r["diff"] = r["pf"] - r["pa"]; r["form"] = r["form"][-5:]
    return out


LEADERS, LB_RANK = leaderboards()
leaders_json()   # writes the Leaders page's data file
if LEADERS is None:
    LEADERS, LB_RANK = None, {k: {} for k in ("pts", "reb", "ast", "fg3")}

status_path = os.path.join(W, "status.json")
status = json.load(open(status_path)) if os.path.exists(status_path) else None
if status:
    json.dump(status, open(os.path.join(OUT, "status.json"), "w"), indent=1)
card_path = os.path.join(ROOT, "model", "model_card.json")
card = json.load(open(card_path)) if os.path.exists(card_path) else None
meta = {"season": SEASON, "label": label(SEASON), "model": {"version": card["version"], "trained_on": card["trained_on"], "training_seasons": card.get("training_seasons", [card["trained_on"]]), "logloss": card["metrics_test"][card["chosen"]]["logloss"],
                                                           "auc": card["metrics_test"][card["chosen"]]["auc"], "n_shots": card["n_shots"]} if card else None, "clubs": [{"code": c["club"], "name": c["name"], "short": c["short"], "country": c["country"], "city": c["city"], "logo": c["logo"], "base": PALETTES.get(c["club"], DEFAULT_PALETTE)[0], "accent": PALETTES.get(c["club"], DEFAULT_PALETTE)[1]} for c in clubs],
        "league_n": league_n, "pool_rule": "3+ games, 10+ minutes a game", "league": league, "def_adjusted": DEF_ADJ is not None,
        "ratings": club_ratings(), "clutch": {c: [v["g"], v["w"], v["l"], v["n"]] for c, v in CLUTCH_C.items() if v}, "standings": standings(), "forecast": forecast.build(SEASON), "lab": lab.build(SEASON, con), "lineups": lineups_json(), "medians": medians, "leaders": LEADERS,
        "roster": [{"pid": p["pid"], "name": p["name"], "club": code, "dorsal": p["dorsal"], "pos": p["cur"]["pos_group"], "ph": 1 if p["photo"] else 0,
                    "lr": [LB_RANK[k].get(p["pid"], 0) for k in ("pts", "reb", "ast", "fg3")]} for code, ps in collected.items() for p in ps],
        "priors": {"league_quality": PRIORS["league_quality"], "k_skill": PRIORS["k_skill"], "k_quality": PRIORS["k_quality"], "reference_season": PRIORS["reference_season"],
                   "tau_skill": PRIORS["tau_skill"]} if PRIORS else None,
        "built": datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"), "path": f"teams/{SEASON}/",
        "status": {k: status.get(k) for k in ("checked_at", "games", "shots", "players", "tests", "ok", "failures", "warnings")} if status else None}
GAMES = games_json()             # the game pages' files; the latest game day rides in the page for the cover strip
meta["last_night"] = GAMES and GAMES["last"]
meta["games"] = GAMES and GAMES["every"]
meta["next_round"] = GAMES and GAMES["next"]
meta["round_rest"] = GAMES and GAMES["rest"]   # the latest round's unplayed games, postponed ones too
meta["round_open"] = bool(GAMES and GAMES["open"])   # true while that round still has games to play
json.dump(meta, open(os.path.join(OUT, "index.json"), "w"), ensure_ascii=False)
# app icons drawn from the house mark (a dark square, the orange ball, court lines), written once
def draw_icons():
    from PIL import Image, ImageDraw
    os.makedirs(os.path.join(ROOT, "icons"), exist_ok=True)
    def mark(size, pad):
        im = Image.new("RGBA", (size, size), (6, 7, 8, 255)); d = ImageDraw.Draw(im)
        r = size * (22 / 64) * (1 - pad); cx = cy = size / 2; w = max(2, round(size * 3 / 64))
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(242, 111, 33, 255))
        d.line([cx - r, cy, cx + r, cy], fill=(6, 7, 8, 255), width=w); d.line([cx, cy - r, cx, cy + r], fill=(6, 7, 8, 255), width=w)
        a = r * 0.68
        d.arc([cx - r - a, cy - a * 1.05, cx - r + a, cy + a * 1.05], 300, 60, fill=(6, 7, 8, 255), width=w)
        d.arc([cx + r - a, cy - a * 1.05, cx + r + a, cy + a * 1.05], 120, 240, fill=(6, 7, 8, 255), width=w)
        return im
    for name, size, pad in (("icon-192.png", 192, 0.0), ("icon-512.png", 512, 0.0), ("icon-maskable-512.png", 512, 0.22), ("apple-touch-icon.png", 180, 0.06)):
        path = os.path.join(ROOT, "icons", name)
        if not os.path.exists(path):
            mark(size, pad).save(path, "PNG", optimize=True)
draw_icons()
# the service worker carries the build stamp so every build replaces the cached page and JSON
sw = open(os.path.join(ROOT, "sw.js"), encoding="utf-8").read()
assert "<<<<<<<" not in sw and ">>>>>>>" not in sw, "sw.js carries git conflict markers; the service worker would not parse"
if "/*BUILT*/" not in sw:
    sw = re.sub(r"const V = 'pl-[^']*';", "const V = 'pl-/*BUILT*/';", sw, count=1)
open(os.path.join(ROOT, "sw.js"), "w", encoding="utf-8").write(sw.replace("/*BUILT*/", meta["built"].replace(" ", "_").replace(":", "")))
# the roster (search index, compare peers, leaderboard names) is 40 KB the cover never needs, so the page fetches it after first paint
json.dump(meta["roster"], open(os.path.join(OUT, "roster.json"), "w"), separators=(",", ":"), ensure_ascii=False)
inline = {k: v for k, v in meta.items() if k != "roster"}; inline["n_players"] = len(meta["roster"])
tpl = open(os.path.join(ROOT, "template.html"), encoding="utf-8").read()
# usage and error reporting: analytics.txt holds a GoatCounter endpoint (https://<site>.goatcounter.com/count); without the file nothing is loaded.
# Every hash route counts as a page view, an uncaught error or rejection as an event named error/<message>. No cookies, no personal data.
_an = os.path.join(ROOT, "analytics.txt")
ANALYTICS = open(_an, encoding="utf-8").read().strip() if os.path.exists(_an) else ""
if ANALYTICS and not re.fullmatch(r"https://[A-Za-z0-9.-]+/count", ANALYTICS):
    raise SystemExit("analytics.txt must hold a GoatCounter endpoint such as https://site.goatcounter.com/count")
ANALYTICS_SNIPPET = ("""<script>
(function(){
  var pend = [], seen = null;
  window.goatcounter = {no_onload: true, endpoint: %s};
  function count(v){ if (window.goatcounter && goatcounter.count) goatcounter.count(v); else if (pend.length < 50) pend.push(v); }
  function view(){ var p = '/' + location.hash.replace(/^#/, ''); if (p === seen) return; seen = p; count({path: p, title: document.title}); }
  addEventListener('load', view);
  addEventListener('hashchange', function(){ setTimeout(view, 400); });
  addEventListener('error', function(e){ count({path: 'error/' + String(e.message || 'script error').slice(0, 120), title: (e.filename || '').replace(location.origin, '') + ':' + (e.lineno || 0), event: true}); });
  addEventListener('unhandledrejection', function(e){ var r = e.reason; count({path: 'error/' + String(r && r.message || r || 'rejection').slice(0, 120), event: true}); });
  var s = document.createElement('script'); s.async = true; s.src = 'https://gc.zgo.at/count.js';
  s.onload = function(){ pend.splice(0).forEach(count); };
  document.head.appendChild(s);
})();
</script>
""" % json.dumps(ANALYTICS)) if ANALYTICS else ""
open(os.path.join(ROOT, "index.html"), "w", encoding="utf-8").write(tpl.replace("/*META*/", json.dumps(inline, ensure_ascii=False)).replace("/*OG*/", SITE + "og/home.png").replace("<!--ANALYTICS-->", ANALYTICS_SNIPPET).replace("/*TR*/{}", json.dumps(json.load(open(os.path.join(ROOT, "lang", "tr.json"), encoding="utf-8")), ensure_ascii=False)))   # the Turkish dictionary, keyed by the English text
for s in summary:
    print("%-4s players %2d  games %2d  shots %4d" % s)
print("index.html + teams/%s/*.json written from warehouse" % SEASON)
# the built site opens in headless Chrome and must draw its pages without an error before anything is published (tests/test_site.py)
if not os.environ.get("PL_NO_SMOKE"):
    import subprocess
    if subprocess.run([sys.executable, os.path.join(ROOT, "tests", "test_site.py"), SEASON]).returncode:
        raise SystemExit("site smoke test failed: the built page does not open cleanly (PL_NO_SMOKE=1 skips it)")
