# Warehouse schema

One folder per season (`warehouse/E2026/`), six Parquet tables, queried with DuckDB. Bronze is the cached
feed JSON under `cache/<season>/`; silver is this folder (built by `warehouse.py`); gold is `teams/<season>/`
(built by `build.py` with SQL over silver). `warehouse_tests.py` asserts the invariants below on every run.

Player codes are the league's six-digit person codes (`002100`); the play-by-play feed's `P` prefix is removed.
Club codes are the league's three-letter codes (`ULK`, `OLY`). Coordinates are centimetres relative to the
basket, `x` lateral, `y` toward half court.

| Table | Grain | Key | Columns |
|---|---|---|---|
| `clubs` | one row per club | `club` | `name`, `short`, `country`, `city` |
| `players` | one row per person seen this season | `player` | `name`, `birth_date`, `country`, `height_cm`, `weight_kg` |
| `careers` | one row per Euroleague season a current player was registered | (`player`, `season`) | `club`, `club_name`, `start_date`, `end_date` |
| `careers_wiki` | one row per team in the player's Wikipedia career history, college first | (`player`, `ord`) | `team`, `from_year`, `to_year` (null while current), `league` (NBA, G League, NCAA or null), `page` |
| `roster_stints` | one row per registration of a player with a club | (`player`, `club`, `start_date`) | `end_date`, `active`, `dorsal`, `position`, `last_team` |
| `games` | one row per scheduled game | `game` | `round`, `phase`, `date_utc`, `date`, `home`, `away`, `home_score`, `away_score`, `played`, `status` |
| `box` | one row per player per played game | (`game`, `player`) | `club`, `starter`, `minutes`, `pts`, `fgm2`, `fga2`, `fgm3`, `fga3`, `ftm`, `fta`, `oreb`, `dreb`, `reb`, `ast`, `stl`, `tov`, `blk`, `blka`, `pf`, `fd`, `pir`, `plusminus` |
| `shots` | one row per field-goal attempt | (`game`, `seq`) | `player`, `club`, `x`, `y`, `made`, `pts`, `zone`, `minute`, `clock`, `fastbreak`, `second_chance`, `points_off_tov`, `score_home`, `score_away` |
| `events` | one row per play-by-play event (`events.py`) | (`game`, `seq`) | `period`, `club`, `player`, `playtype` (2FGM, 3FGA, AS, D, O, TO, ST, RV, CM, FV, AG, FTA, FTM, IN, OUT, ...), `minute`, `clock`, `clock_sec`, `score_home`, `score_away`, `info` |
| `stints` | one row per club per stretch with an unchanged five (`lineups.py`) | (`game`, `club`, `stint`) | `players` (five codes), `sec`, `pts`, `opp_pts`, `fga`, `oreb`, `tov`, `fta`, `opp_fga`, `opp_oreb`, `opp_tov`, `opp_fta` (possessions = FGA - OREB + TOV + 0.44 FTA), `t0` (seconds of play before the stint), `margin0` (club score minus opponent's when it began) |
| `clutch_stints` | the part of a stint played in clutch time: last 5 minutes of Q4 or OT, margin 5 or less (`lineups.py`) | (`game`, `club`, `stint`) | same columns as `stints` without `t0`, `margin0` |
| `clutch_players` | one row per player per game with clutch time (`lineups.py`) | (`game`, `player`) | `club`, `sec`, `pm` (on-court plus-minus), `pts`, `fgm2`, `fga2`, `fgm3`, `fga3`, `ftm`, `fta`, `reb`, `ast`, `stl`, `tov` |
| `oncourt` | one row per player per game (`lineups.py`) | (`game`, `player`) | `club`, `sec` (reconstructed seconds on the floor), `box_min` (the box-score minutes, for the check) |
| `shot_context` | one row per shot in a game with play-by-play | (`game`, `seq`) | `assisted` (makes only), `fouled` (and-one), `blocked` (misses only), `poss_sec` (seconds since the possession started, from the scorer's clock), `poss_start` (how it began: `period`, `make`, `dreb`, `oreb`, `steal`, `tov`) |

## Invariants (all enforced)

- `clubs`: exactly 20, unique codes. `players`: unique codes, non-empty names.
- `roster_stints`: player and club exist; `start_date <= end_date`; at most one active stint per player; every club has 8 to 40 active players (more than 22 is a warning: clubs register youth players). A player who moves mid-season has two stints and keeps one `player` code.
- `games`: unique codes; both clubs exist; `played` is true exactly when a score exists; no played game in the future; every club has 38 regular-season games.
- `box`: game exists and was played; club is one of the game's two; one line per player per game; makes never exceed attempts; `pts = 2*fgm2 + 3*fgm3 + ftm`.
- `shots`: game exists and was played; club is one of the game's two; coordinates inside the court; per player per game, attempts and makes reconcile exactly with the box score; every shooter has a box line.
- `stints`: five players in every stint; points per club per game equal the final score; both clubs cover the whole game; every player's reconstructed seconds agree with the box score within a minute (`oncourt`). Each stint starts where the previous one ended (`t0`) at the score they left (`margin0`).
- `clutch_*`: clutch time lies inside its stint and after 35:00; players' clutch points, seconds and plus-minus add up to the club's; no clutch line exceeds the box score.
- `events`: game exists and was played; assists per club per game reconcile exactly with the box score; every shot in a game with play-by-play has a `shot_context` row. Sequence numbers are the feed's `NUMBEROFPLAY`, shared with `shots.seq`.
- Warning only: shot value against distance (threes from 6.4 m out, twos inside 7 m).

## Querying

```python
import duckdb
con = duckdb.connect()
con.execute("create view shots as select * from 'warehouse/E2026/shots.parquet'")
con.execute("create view players as select * from 'warehouse/E2026/players.parquet'")
print(con.sql("""
  select p.name, count(*) att, round(100.0 * avg(made::int), 1) fg_pct
  from shots s join players p using (player)
  where s.pts = 3 and y < 141.5          -- corner threes
  group by 1 having att >= 20 order by fg_pct desc limit 10"""))
```

Any tool that reads Parquet (pandas, polars, R arrow, Power BI, Tableau) can open these files directly.
