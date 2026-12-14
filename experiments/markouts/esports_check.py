"""Esports leg-quality checks (dev review 2026-12-09). Uses markout_legs.parquet from markouts.py.
1. calibration of pre-game leg mids: mean(y - p) per sport group, one observation per market (first pre-game sight),
   90% interval from a game bootstrap;
2. leg spreads at RFQ time, pre-game, esports vs other sports."""
import pathlib, numpy as np, pandas as pd
D = pathlib.Path(__file__).resolve().parent
L = pd.read_parquet(D / "markout_legs.parquet")
ES = {"cs2", "lol", "val", "dota2"}
L["grp"] = np.where(L.league.isin(ES), "esports", "other")
pre = L[~L.inplay]
rng = np.random.default_rng(0)
print("1. calibration, pre-game, one obs per market (first time seen):")
for g, d in pre[pre.y.notna()].sort_values("t_ms").drop_duplicates("market").groupby("grp"):
    d = d.assign(r=d.y - d.p)
    games = d.game.unique(); by = {k: v.r.values for k, v in d.groupby("game")}
    bs = [np.concatenate([by[k] for k in rng.choice(games, len(games))]).mean() for _ in range(2000)]
    lo, hi = np.percentile(bs, [5, 95])
    print(f"  {g:8s} markets={len(d):5d} games={len(games):4d} mean p={d.p.mean():.3f} hit={d.y.mean():.3f} "
          f"y-p={d.r.mean():+.3f} [90% {lo:+.3f}, {hi:+.3f}]")
print("2. leg spread at RFQ time, pre-game legs (all requests, traded RFQs):")
print(pre.groupby("grp").spread.describe(percentiles=[.5, .9]).round(3).to_string())
