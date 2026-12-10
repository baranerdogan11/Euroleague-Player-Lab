"""Duels: who blocked, stripped and fouled whom, from the play-by-play events table (events.py).

Every block (FV), steal (ST) and personal foul (CM, unsportsmanlike CMU_*, offensive OF) is paired with the opposing
player on the other end of it: the shot he blocked (AG), the turnover he forced (TO), the foul drawn (RV). The scorer
logs the pair next to each other, but the steal or block can come a few seconds after the turnover or shot and a few
events away (a rebound or substitution typed in between), so the match is the nearest event of the right kind for the
other club within three events and a few seconds (two for fouls, six for steals and blocks), not already claimed.

Each row has a winner and a loser: the blocker beats the shooter, the stealer the ball handler, and the player fouled
beats the one who fouled him (an offensive foul is won by the defender who drew it). Every block, steal and foul is
kept, with the opponent left empty when no pair is found, so per-player counts reconcile with the box score.

Writes warehouse/<season>/duels.parquet: game, seq (the block, steal or foul), kind (blk, stl, foul), club and player
of the one who made it, opp_club and opp of the other end, and winner (the player who won the duel).

usage: python duels.py E2026
"""
import os
import sys
import duckdb
from parquet_io import add_to_manifest, write_parquet

KIND = {"FV": "blk", "ST": "stl", "CM": "foul", "OF": "foul", "CMU_DI": "foul", "CMU_FL": "foul"}
OTHER = {"blk": "AG", "stl": "TO", "foul": "RV"}
CLOCK_GAP = {"blk": 6, "stl": 6, "foul": 2}   # seconds between the two halves of a pair at most
NEAR = 3                                      # events apart at most


def link_duels(evs):
    """Pair the blocks, steals and fouls of one game (event dicts in seq order with seq, period, club, player, playtype,
    clock_sec) with the opposing player on the other end. Returns one dict per block, steal or foul by a known player:
    {seq, kind, club, player, opp_club, opp, winner}; opp and opp_club are None when no pair is found."""
    claimed, out = set(), []
    for i, a in enumerate(evs):
        kind = KIND.get(a["playtype"])
        if not kind or not a["club"] or not a["player"]:
            continue
        def ok(j):
            b = evs[j]
            return (b["playtype"] == OTHER[kind] and b["club"] and b["club"] != a["club"] and b["player"] and b["period"] == a["period"] and j not in claimed
                    and (b["clock_sec"] is None or a["clock_sec"] is None or abs(b["clock_sec"] - a["clock_sec"]) <= CLOCK_GAP[kind]))
        js = [j for j in range(max(0, i - NEAR), min(len(evs), i + NEAR + 1)) if j != i and ok(j)]
        j = min(js, key=lambda j: (abs(j - i), j < i if kind == "foul" else j > i), default=None)   # nearest; on a tie a foul's drawn foul follows it, a block's shot and a steal's turnover come first
        opp = evs[j] if j is not None else None
        if j is not None:
            claimed.add(j)
        out.append({"seq": a["seq"], "kind": kind, "club": a["club"], "player": a["player"], "opp_club": opp and opp["club"], "opp": opp and opp["player"],
                    "winner": (opp and opp["player"]) if kind == "foul" else a["player"]})
    return out


SCHEMA = [("game", "INTEGER"), ("seq", "INTEGER"), ("kind", "VARCHAR"), ("club", "VARCHAR"), ("player", "VARCHAR"), ("opp_club", "VARCHAR"), ("opp", "VARCHAR"), ("winner", "VARCHAR")]


def main(season):
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "warehouse", season)
    con = duckdb.connect()
    cols = ["game", "seq", "period", "club", "player", "playtype", "clock_sec"]
    rows = con.execute(f"select {', '.join(cols)} from read_parquet('{os.path.join(out, 'events.parquet')}') order by game, seq").fetchall()
    by_game = {}
    for r in rows:
        by_game.setdefault(r[0], []).append(dict(zip(cols, r)))
    duels = [{"game": g, **d} for g, evs in by_game.items() for d in link_duels(evs)]
    n = write_parquet(con, out, "duels", duels, SCHEMA)
    add_to_manifest(out, season, {"duels": n})
    paired = sum(1 for d in duels if d["opp"])
    print(f"{season}: {n} blocks, steals and fouls, {paired} paired with an opponent ({100 * paired / max(1, n):.1f}%)")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "E2026")
