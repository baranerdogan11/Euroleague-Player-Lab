"""The Lab (lab.py): two-shot trips pair up, pressure free throws need the last two minutes and a close score, an 8-0 run
counts once with or without a timeout, the quarter study reads the score at the end of each period, and the season build
returns every study with consistent samples.
usage: python tests/test_lab.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import lab  # noqa: E402

G = {"game": 1, "home": "H", "away": "A", "home_score": 0, "away_score": 0}
seq = iter(range(1, 10_000))


def ev(period, clock, club, pt, h=None, a=None, player="p1"):
    return {"game": 1, "seq": next(seq), "period": period, "club": club, "player": player, "playtype": pt, "clock_sec": clock, "score_home": h, "score_away": a}


def game(evs):
    h = max([e["score_home"] or 0 for e in evs] + [0])
    a = max([e["score_away"] or 0 for e in evs] + [0])
    g = dict(G, home_score=h, away_score=a)
    return lab.timeline(evs, g), g


# free throws: a two-shot trip pairs up (miss then make), a one-shot trip doesn't; the trip in the last minute of a 1-point game is pressure
tl, g = game([ev(1, 500, "H", "FTA"), ev(1, 500, "H", "FTM", 1, None), ev(2, 300, "H", "FTM", 2, None, "p2"),
              ev(4, 60, "A", "FTM", None, 1), ev(4, 60, "A", "FTM", None, 2)])
pairs, every = lab.free_throws(tl, g)
assert sorted(pairs) == [(False, True), (True, True)], pairs
assert [p for p, _ in every] == [False, False, False, True, True], every   # the away club was down 2, then 1: both close

# a timeline that misses the final score is left out
assert lab.timeline([ev(1, 500, "H", "2FGM", 2, None)], dict(G, home_score=4)) is None

# runs: the away club scores 8 unanswered at 1:40 of Q1; the home club calls a timeout, then outscores it 4-0 within three minutes
evs = [ev(1, 590, "A", "2FGM", None, 2), ev(1, 580, "A", "2FGM", None, 4), ev(1, 570, "A", "2FGM", None, 6), ev(1, 500, "A", "2FGM", None, 8),
       ev(1, 495, "H", "TOUT"), ev(1, 480, "H", "2FGM", 2, None), ev(1, 470, "H", "2FGM", 4, None), ev(4, 10, "A", "2FGM", 4, 10)]
tl, g = game(evs)
r = lab.runs(tl, g)
assert r == [(True, 4)], r
# without the timeout the same run counts from the eighth point, as played on; a media timeout doesn't count
evs2 = [dict(e, seq=e["seq"]) for e in evs]
evs2[4] = dict(evs2[4], playtype="TOUT_TV")
tl, g = game(evs2)
assert lab.runs(tl, g) == [(False, 4)], lab.runs(tl, g)

# quarters: home wins Q1 2-0, level at half, away wins the game
tl, g = game([ev(1, 300, "H", "2FGM", 2, None), ev(2, 300, "A", "2FGM", 2, 2), ev(3, 300, "A", "2FGM", 2, 4)])
assert lab.quarters(tl, g) == (1, 0, -1), lab.quarters(tl, g)

# significance helpers
assert lab._prop_sig(800, 1000, 700, 1000) and not lab._prop_sig(8, 10, 7, 10)
assert lab._mean_sig([1.0] * 50 + [2.0] * 50, [0.0] * 50 + [1.0] * 50) and not lab._mean_sig([1.0, 2.0], [1.5, 1.6])

# the season build: five studies, rates between 0 and 100, the trips' two counts equal
b = lab.build("E2026")
assert b and [s["k"] for s in b["cur"]] == ["ft2", "ftp", "tout", "hot", "q1"], b
for span in ("cur", "all"):
    for s in b[span] or []:
        assert s["na"] > 0 and s["nb"] > 0, s
        if s["k"] in ("ft2", "ftp", "q1"):
            assert 0 <= s["a"] <= 100 and 0 <= s["b"] <= 100, s
ft2 = b["cur"][0]
assert ft2["na"] == ft2["nb"]
if b["all"]:
    assert b["all"][0]["na"] > ft2["na"]
print("lab ok")
