"""Market-wide: how do the legs requesters pick do, esports vs other sports (pre-game, every executed RFQ)."""
import sys, pathlib, numpy as np, pandas as pd
ROOT = pathlib.Path(__file__).resolve().parents[2]; sys.path.insert(0, str(ROOT))
from rfqbot.state import MarketState
from rfqbot.backtest import NORM
from rfqbot.bot import start_ms
state = MarketState(pd.read_parquet(NORM / "markets" / "latest.parquet"))
mk = {}
for pos, x in state.pos.items(): mk[x[0].id] = x[0]
L = pd.read_parquet(ROOT / "experiments/markouts/markout_legs.parquet")
L = L[~L.inplay & L.y.notna()].copy()
L["es"] = L.league.isin({"cs2", "lol", "val", "dota2"})
L["mts"] = [((start_ms(mk[m]) or np.nan) - t) / 60000 if m in mk else np.nan for m, t in zip(L.market, L.t_ms)]
L["r"] = L.y - L.p
rng = np.random.default_rng(1)
def ci(d):
    by = {k: v.r.values for k, v in d.groupby("game")}; g = list(by)
    bs = [np.concatenate([by[k] for k in rng.choice(g, len(g))]).mean() for _ in range(1000)]
    return np.percentile(bs, [5, 95])
print("trade-weighted pick calibration (one row per leg of each executed RFQ):")
for nm, d in [("esports", L[L.es]), ("other", L[~L.es])]:
    lo, hi = ci(d)
    print(f"  {nm:8s} legs={len(d):6d} games={d.game.nunique():4d} price={d.p.mean():.3f} won={d.y.mean():.3f} y-p={d.r.mean():+.3f} [90% {lo:+.3f},{hi:+.3f}]")
E = L[L.es].copy()
E["mts_b"] = pd.cut(E.mts, [0, 30, 120, 600, 1e9], labels=["<30m", "30m-2h", "2h-10h", ">10h"])
print("\nesports by time to start:"); print(E.groupby("mts_b", observed=True).agg(legs=("r", "size"), games=("game", "nunique"), p=("p", "mean"), won=("y", "mean"), y_p=("r", "mean")).round(3))
O = L[~L.es].copy(); O["mts_b"] = pd.cut(O.mts, [0, 30, 120, 600, 1e9], labels=["<30m", "30m-2h", "2h-10h", ">10h"])
print("\nother sports by time to start:"); print(O.groupby("mts_b", observed=True).agg(legs=("r", "size"), games=("game", "nunique"), p=("p", "mean"), won=("y", "mean"), y_p=("r", "mean")).round(3))
E["pb"] = pd.cut(E.p, [0, .35, .5, .65, .8, 1])
print("\nesports by leg price:"); print(E.groupby("pb", observed=True).agg(legs=("r", "size"), games=("game", "nunique"), won=("y", "mean"), y_p=("r", "mean")).round(3))
print("\nesports by family:"); print(E.groupby("family").agg(legs=("r", "size"), games=("game", "nunique"), y_p=("r", "mean")).round(3))
g = E.groupby("game").agg(legs=("r", "size"), y_p=("r", "mean")).sort_values("legs", ascending=False)
print("\nesports concentration: top 5 games' share of legs", round(g.legs.head(5).sum() / g.legs.sum(), 2)); print(g.head(8).round(3))
print("\ndistinct picks (one row per market+side requesters picked, price = mean at pick):")
for nm, d in [("esports", L[L.es]), ("other", L[~L.es])]:
    u = d.groupby(["market", "side"]).agg(p=("p", "mean"), y=("y", "first"), game=("game", "first"), n=("r", "size")).reset_index()
    u["r"] = u.y - u.p; lo, hi = ci(u)
    print(f"  {nm:8s} picks={len(u):5d} games={u.game.nunique():4d} price={u.p.mean():.3f} won={u.y.mean():.3f} y-p={u.r.mean():+.3f} [90% {lo:+.3f},{hi:+.3f}]")
    gg = u.groupby("game").r.mean(); print(f"           per-game mean y-p: median {gg.median():+.3f}, share of games positive {(gg>0).mean():.2f}")
