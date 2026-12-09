"""Proves the win probability model (winprob.py) reads a game the right way round.

A synthetic game: the home club leads all night, the feed appends a late correction with an earlier clock (as the live feed
does), and the away club scores last. Asserts the states follow the game clock, the score never runs backwards, a bigger
lead or more time gone means a higher chance for the leader, a tie at the buzzer is close to even, and the chart starts at
the pregame figure and ends on the winner. Also checks the committed coefficients point the right way, and that wins added
credits each play's jump to the right players (makes, rebounds splitting with the shooter, steals with the ball loser) and
that a game's swing adds up the curve's moves.
usage: python tests/test_winprob.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import winprob

M = winprob.load()
assert M and len(M["coef"]) == len(winprob.FEATURES), "model/winprob.json missing or out of date: run python winprob.py"
coef = M["coef"]
assert coef[0] > 0 and coef[1] > 0 and coef[2] > 0, f"margin, home court and strength must all favour the club they describe: {coef}"

e = lambda seq, per, club, pt, clk, h=None, a=None: {"seq": seq, "period": per, "club": club, "playtype": pt, "clock_sec": clk, "score_home": h, "score_away": a}
evs = [e(1, 1, None, "BP", None), e(2, 1, "H", "2FGM", 580, 2), e(3, 1, "A", "D", 560), e(4, 1, "A", "TO", 550),
       e(5, 4, "H", "3FGM", 120, 5, None), e(6, 4, "A", "2FGM", 60, 5, 2),
       e(9, 2, "H", "FTM", 300, 3, None)]                     # a late correction: seq after the fourth quarter, clock in the second
S = winprob.states(evs, "H", "A")
assert [s[0] for s in S] == sorted(s[0] for s in S), f"states must follow the game clock: {S}"
assert [s[3] for s in S] == [2, 2, 2, 3, 5, 3], f"margins: {[s[3] for s in S]}"
assert S[1][4] == -1 and S[2][4] == 1, f"the ball after a defensive rebound and a turnover: {S}"

p = lambda m, f: winprob.prob(coef, m, f, 0, 0)
assert p(5, 0.5) > p(2, 0.5) > p(0, 0.5) > p(-2, 0.5), "a bigger lead must mean a better chance"
assert p(5, 0.05) > p(5, 0.5), "the same lead must be worth more late"
assert abs(p(0, winprob.F_MIN) - 0.5) < 0.03, f"a tie at the buzzer is close to even: {p(0, winprob.F_MIN)}"

c = winprob.curve(coef, evs, {"home": "H", "away": "A", "home_score": 5, "away_score": 2, "strength": 0})
assert c["len"] == 2400 and len(c["v"]) == 2400 // winprob.STEP + 1 == len(c["m"]), "one value every STEP seconds plus the final"
assert c["v"][0] == round(1000 * winprob.prob(coef, 0, 1, 0, 0)) and c["v"][-1] == 1000 and c["m"][-1] == 3, f"start {c['v'][0]}, end {c['v'][-1]}"
assert all(0 <= v <= 1000 for v in c["v"])
sc = winprob.minute_scores(evs, 4)
assert len(sc) == 41 and sc[0] == [0, 0] and sc[-1] == [5, 2], f"one score a minute from 0-0 to the final: {sc[0]} {sc[-1]}"
assert sc[1] == [2, 0] and sc[14] == [2, 0] and sc[15] == [3, 0], f"the second-quarter free throw lands at its clock: {sc[13:16]}"
assert sc[37] == [3, 0] and sc[38] == [5, 0] and sc[39] == [5, 2], f"the fourth quarter: {sc[36:40]}"
late = winprob.minute_scores(evs + [e(7, 3, "H", "2FGM", None, 5, None)], 4)
assert late[30] == [5, 0] and late[29] == [3, 0], f"a basket the feed left without a clock counts at its period's buzzer: {late[28:31]}"
ot = winprob.minute_scores(evs + [e(10, 5, "H", "2FGM", 0, 7, 2)], 5)
assert len(ot) == 46 and ot[-1] == [7, 2] and ot[40] == [5, 2], f"an overtime adds five minutes, a basket at its buzzer counts: {ot[40:]}"

# wins added: a late game, home up 1 with the ball; each jump goes to the players who finished the play
g = {"home": "H", "away": "A", "strength": 0}
q = lambda seq, club, player, pt, clk, h=None, a=None: dict(e(seq, 4, club, pt, clk, h, a), player=player)
late = [q(1, "H", "h1", "2FGM", 100, 70, 69), q(2, "A", "a1", "3FGA", 80), q(3, "H", "h2", "D", 78), q(4, "H", "h1", "TO", 60), q(5, "A", "a2", "ST", 60),
        q(6, "A", "a1", "3FGM", 40, None, 72), q(7, "H", "h3", "2FGA", 20), q(8, "A", None, "D", 18)]
wa = winprob.wins_added(coef, late, g)
assert winprob.wins_added(coef, late[:1], g)["h1"] > 0 and wa["a1"] > 0 and wa["h2"] > 0 and wa["a2"] > 0, f"makes, rebounds and steals add: {wa}"
assert wa["h3"] < 0, f"a miss the other club rebounds costs the shooter: {wa}"
reb = winprob.wins_added(coef, late[:3], g)
miss_only = winprob.wins_added(coef, late[:2], g)
assert abs(reb["h2"] + (reb["a1"] - miss_only.get("a1", 0))) < 1e-9, f"a defensive rebound splits its jump with the shooter: {reb}"
lost = winprob.wins_added(coef, late[:4], g)
stolen = winprob.wins_added(coef, late[:5], g)
assert abs(stolen["a2"] - (stolen["h1"] - lost["h1"])) < 1e-9 and stolen["a2"] > 0, "a steal takes half the turnover's jump from the ball loser"
team = winprob.wins_added(coef, late, g)
assert None not in team, "a team rebound credits nobody but the shooter"
assert winprob.excitement([500, 700, 300, 1000]) == 1.3, "swing adds every move of the curve"
print("win probability self-test: PASS")
