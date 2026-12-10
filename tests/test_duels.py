"""duels.link_duels on a synthetic game: a block pairs with the shot it hit, a steal with the turnover a few seconds and a
rebound earlier, a foul with the foul drawn after it, an offensive foul goes to the defender who drew it, a teammate is
never the opponent, a claimed event is not paired twice, and an unpaired steal is kept with no opponent.
usage: python tests/test_duels.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from duels import link_duels  # noqa: E402

seq = iter(range(1, 100))
e = lambda club, player, pt, clock, period=1: {"seq": next(seq), "period": period, "club": club, "player": player, "playtype": pt, "clock_sec": clock}
evs = [
    e("AAA", "a1", "2FGA", 500), e("AAA", "a1", "AG", 500), e("BBB", "b5", "FV", 497),          # block 3 s after the shot it hit
    e("BBB", "b1", "TO", 450), e("AAA", "a2", "D", 448), e("AAA", "a2", "ST", 446),            # steal after a rebound typed in between
    e("AAA", "a3", "CM", 400), e("BBB", "b2", "RV", 400),                                      # foul, then the foul drawn
    e("BBB", "b3", "OF", 380), e("BBB", "b3", "TO", 380), e("AAA", "a4", "RV", 380),          # offensive foul drawn by the defender
    e("BBB", "b4", "RV", 300), e("BBB", "b1", "CM", 300),                                      # a teammate's drawn foul is never the opponent
    e("AAA", "a1", "ST", 200),                                                                 # a steal with no turnover logged
    e("BBB", "b1", "TO", 100, 2), e("AAA", "a2", "ST", 100, 3),                                # another period: no pair
]
d = {x["seq"]: x for x in link_duels(evs)}
by = lambda pt, player: next(x for x in d.values() if x["player"] == player and next(v for v in evs if v["seq"] == x["seq"])["playtype"] == pt)

blk = by("FV", "b5")
assert (blk["kind"], blk["opp"], blk["opp_club"], blk["winner"]) == ("blk", "a1", "AAA", "b5"), blk
stl = by("ST", "a2")
assert (stl["kind"], stl["opp"], stl["winner"]) == ("stl", "b1", "a2"), stl
fl = by("CM", "a3")
assert (fl["kind"], fl["opp"], fl["winner"]) == ("foul", "b2", "b2"), fl
of = by("OF", "b3")
assert (of["kind"], of["opp"], of["winner"]) == ("foul", "a4", "a4"), of
team = by("CM", "b1")
assert team["opp"] is None and team["winner"] is None, team
loose = [x for x in d.values() if x["player"] == "a1" and x["kind"] == "stl"]
assert len(loose) == 1 and loose[0]["opp"] is None and loose[0]["winner"] == "a1", loose
late = [x for x in d.values() if x["player"] == "a2" and x["kind"] == "stl" and x is not stl]
assert len(late) == 1 and late[0]["opp"] is None, late
assert len(d) == 7, len(d)
# a drawn foul is claimed once: of two fouls on one drawn foul only the first is paired
seq = iter(range(1, 100))
two = [e("AAA", "a1", "CM", 50), e("AAA", "a2", "CM", 50), e("BBB", "b1", "RV", 50)]
got = link_duels(two)
assert [x["opp"] for x in got] == ["b1", None], got
print("duels: ok")
