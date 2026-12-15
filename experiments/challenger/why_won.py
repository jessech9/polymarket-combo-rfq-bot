"""Why are the parlays we WIN underpriced? v1 sold fills (requester BUY) pooled over the v1-test and new windows.
For each fill: our fair, our quote, the executed price (what the real winning maker charged), outcome, features.
Usage: python3 experiments/challenger/why_won.py
"""
import sys, pathlib
import numpy as np, pandas as pd
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from rfqbot.state import MarketState
from rfqbot.backtest import hours, settle_info, NORM
state = MarketState(pd.read_parquet(NORM / "markets" / "latest.parquet"))
st = pd.read_parquet(NORM / "settle" / "latest.parquet")
S = {r.market: (r.y0, None if pd.isna(r.resolved_ms) else int(r.resolved_ms)) for r in st.itertuples()}
RQ = {s: f for s, f in hours("requests").items()}
rows = []
for tag, a, b in [("rho1", "20261210-00", "20261212-04"), ("v1_ctrl", "20261212-04", "20261214-06")]:
    Q = pd.read_parquet(ROOT / "out" / f"quotes_{tag}.parquet")
    Q = Q[Q.status.isin(["EXECUTED", "LOST"]) & (Q.direction == "BUY")]
    R = pd.concat(pd.read_parquet(f, columns=["rfq_id", "condition_id", "legs", "requestor", "recv_ms"]) for s, f in RQ.items() if a <= s < b).drop_duplicates("rfq_id")
    Q = Q.merge(R, on="rfq_id"); Q["window"] = tag; rows.append(Q)
D = pd.concat(rows, ignore_index=True)
memo = {}
def hit(cid, legs):
    if cid not in memo:
        L = [(p, state.pos[p][0].id, state.pos[p][1], None, state.pos[p][0].game) for p in legs if p in state.pos]
        si = settle_info(L, S) if len(L) == len(legs) else None
        memo[cid] = np.nan if si is None or si[1] is None else float(si[1])
    return memo[cid]
D["hit"] = [hit(c, l) for c, l in zip(D.condition_id, D.legs)]
D = D[D.hit.notna()].sort_values("recv_ms")
D["won"] = D.status == "EXECUTED"
D["undercut"] = D.traded_price / D.price - 1            # how much cheaper we were than the price that actually traded
D["n_prior"] = D.groupby("condition_id").cumcount()   # how many earlier traded requests for the same combo (market-wide)
D["req_n"] = D.groupby("requestor").rfq_id.transform("size")
W, Lo = D[D.won], D[~D.won]

def tbl(d, by, title):
    g = d.groupby(by, observed=True).agg(n=("hit", "size"), fair=("fair", "mean"), executed=("traded_price", "mean"), actual=("hit", "mean"))
    g["gap (actual-fair)"] = g.actual - g.fair
    print(f"\n{title}\n" + g.to_string(float_format=lambda x: f"{x:.3f}"))

print(f"sold-side traded RFQs we quoted: {len(D):,}  won {len(W):,}  lost {len(Lo):,}")
tbl(D, "won", "1. won vs lost: is the MARKET's price also too low on the trades we win?")
tbl(W, pd.cut(W.undercut, [-1, .05, .15, .3, .6, 99]), "2. won fills by how much we undercut the executed price (adverse selection => gap grows with undercut)")
tbl(W, pd.cut(W.n_prior, [-1, 0, 2, 10, 9999]), "3. won fills by earlier traded requests for the same combo (market-wide)")
tbl(W, pd.cut(W.req_n, [0, 1, 5, 20, 99999]), "4. won fills by how many traded requests the requester made in the window")
tbl(W, pd.cut(W.fair, [0, .05, .1, .15, .25, .5, 1]), "5. won fills by our fair")
tbl(W, "n_legs", "6. won fills by number of legs")
tbl(W, "same_game", "7. won fills: same-game legs?")
tbl(W, "sport", "8. won fills by sport")
# which fills are worst: a logistic model of 'hit' on fills, with our fair as offset-like control
import statsmodels.api as sm
lg = lambda p: np.log(np.clip(p, 1e-4, 1 - 1e-4) / (1 - np.clip(p, 1e-4, 1 - 1e-4)))
X = pd.DataFrame({"logit_fair": lg(W.fair), "logit_executed": lg(W.traded_price), "log_undercut": np.log1p(W.undercut.clip(lower=0)),
                  "repeat_combo": (W.n_prior > 0).astype(float), "same_game": W.same_game.astype(float)})
m = sm.Logit(W.hit, sm.add_constant(X)).fit(disp=0, cov_type="cluster", cov_kwds={"groups": pd.factorize(W.condition_id)[0]})
print("\n9. logistic model of 'hit' on our fills (clustered by combo)\n" + pd.DataFrame({"coef": m.params, "se": m.bse}).round(2).to_string())
