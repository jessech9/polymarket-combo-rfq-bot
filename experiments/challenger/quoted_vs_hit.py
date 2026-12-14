"""Selection check: priced vs actual hit rate on everything the bot QUOTED, vs the trades it lost, vs the trades it won.

Groups (requester BUY = we would sell the parlay; requester SELL = we would buy it):
  all quoted   - random 0.5% hash sample of RFQs the bot quoted (status QUOTED/LOST/EXECUTED/DECLINED), unbiased
  traded, lost - RFQs that traded and we quoted, but someone priced better
  traded, won  - our fills
Reported per quote and per unique combo (condition_id + direction, first quote kept). Only combos already resolved count.
Usage: python3 experiments/challenger/quoted_vs_hit.py TAG START END   (e.g. rho1 20261210-00 20261212-04)
"""
import sys, pathlib
import pandas as pd
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from rfqbot.state import MarketState
from rfqbot.backtest import hours, settle_info, NORM

tag, start, end = sys.argv[1:4]
state = MarketState(pd.read_parquet(NORM / "markets" / "latest.parquet"))
st = pd.read_parquet(NORM / "settle" / "latest.parquet")
S = {r.market: (r.y0, None if pd.isna(r.resolved_ms) else int(r.resolved_ms)) for r in st.itertuples()}
Q = pd.read_parquet(ROOT / "out" / f"quotes_{tag}.parquet",
                    columns=["rfq_id", "direction", "status", "sampled", "fair", "price", "traded_price"])
Q = Q[Q.status.isin(["QUOTED", "LOST", "EXECUTED", "DECLINED"])]
R = pd.concat(pd.read_parquet(f, columns=["rfq_id", "condition_id", "legs"]) for s, f in hours("requests").items()
              if start <= s < end).drop_duplicates("rfq_id")
Q = Q.merge(R, on="rfq_id", how="inner")
memo = {}
def hit(cid, legs):
    if cid not in memo:
        L = [(p, state.pos[p][0].id, state.pos[p][1], None, state.pos[p][0].game) for p in legs if p in state.pos]
        si = settle_info(L, S) if len(L) == len(legs) else None
        memo[cid] = None if si is None or si[1] is None else float(si[1])
    return memo[cid]
Q["hit"] = [hit(c, l) for c, l in zip(Q.condition_id, Q.legs)]
Q = Q[Q.hit.notna()]
groups = {"all quoted (random sample)": Q[Q.sampled],
          "traded, someone else won": Q[Q.status == "LOST"],
          "traded, we won (fills)": Q[Q.status == "EXECUTED"]}
print(f"{tag} {start}-{end}")
for side, lab in [("BUY", "we sell the parlay"), ("SELL", "we buy the parlay")]:
    print(f"\nrequester {side} ({lab})")
    print(f"{'group':30s} {'unit':7s} {'n':>8s} {'our fair':>9s} {'our quote':>10s} {'executed':>9s} {'actual':>8s}")
    for g, d in groups.items():
        d = d[d.direction == side]
        for unit, x in [("quote", d), ("combo", d.drop_duplicates("condition_id"))]:
            if len(x) == 0: continue
            ex = x.traded_price.mean() if x.traded_price.notna().any() else float("nan")
            print(f"{g:30s} {unit:7s} {len(x):8,d} {x.fair.mean():9.1%} {x.price.mean():10.1%} {ex:9.1%} {x.hit.mean():8.1%}")
