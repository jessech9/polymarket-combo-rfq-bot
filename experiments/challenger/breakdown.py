"""Settled P&L of one replay by market type (sport), combo size and same-game legs, at one settlement table.
Usage: python3 experiments/challenger/breakdown.py TAG START END [SETTLE_TABLE]
  e.g. python3 experiments/challenger/breakdown.py rho1 20261210-00 20261212-04 data/norm/settle/cutoff_20261214-0630.parquet
"""
import sys, pathlib
import numpy as np, pandas as pd
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from rfqbot.state import MarketState
from rfqbot.backtest import hours, settle_info, NORM

tag, start, end = sys.argv[1:4]
table = pathlib.Path(sys.argv[4]) if len(sys.argv) > 4 else NORM / "settle" / "latest.parquet"
state = MarketState(pd.read_parquet(NORM / "markets" / "latest.parquet"))
st = pd.read_parquet(table)
S = {r.market: (r.y0, None if pd.isna(r.resolved_ms) else int(r.resolved_ms)) for r in st.itertuples()}
F = pd.read_parquet(ROOT / "out" / f"fills_{tag}.parquet")
T = pd.concat(pd.read_parquet(f, columns=["rfq_id", "legs"]) for s, f in hours("trades").items() if start <= s < end)
legs = dict(zip(T.rfq_id, T.legs))
out = []
for r in F.itertuples():
    L = [(p, state.pos[p][0].id, state.pos[p][1], None, state.pos[p][0].game) for p in legs[r.rfq_id] if p in state.pos]
    si = settle_info(L, S)
    out.append(None if si is None or si[1] is None else float(si[1]))
F["hit"] = out
sgn = np.where(F.direction == "short", 1, -1)          # short = we sold the parlay
F["pnl_settled"] = sgn * (F.price - F.hit) * F.shares   # NaN while open
F["size"] = pd.cut(F.n_legs, [1, 2, 3, 5, 8, 99], labels=["2", "3", "4-5", "6-8", "9+"])
s = F[F.hit.notna()]
print(f"{tag} {start}-{end}, settlement table {table.name}: {len(s)} of {len(F)} fills settled, P&L {s.pnl_settled.sum():,.0f}")
for by in ["sport", "size", "same_game"]:
    g = F.groupby(by, observed=True).agg(fills=("rfq_id", "size"))
    g["settled"] = s.groupby(by, observed=True).size()
    g["settled P&L"] = s.groupby(by, observed=True).pnl_settled.sum().round(0)
    g["expected on settled"] = s.groupby(by, observed=True).edge_usd.sum().round(0)
    print("\n" + g.fillna(0).astype(int).to_string())
